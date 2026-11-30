/**
 * FlitKey Snippet Importer Engine
 * Supports JSON, Espanso (YAML/JSON), AutoHotkey (.ahk), and CSV/TSV
 * Hardened with schema validation, length limits, and cryptographically strong IDs.
 */

const MAX_IMPORT_FILE_SIZE = 2 * 1024 * 1024; // 2 MB
const MAX_SNIPPET_COUNT = 1000;
const MAX_LABEL_LENGTH = 255;
const MAX_KEYWORD_LENGTH = 100;
const MAX_HOTKEY_LENGTH = 50;
const MAX_EXPANSION_LENGTH = 50000;

function _safeId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return 'snip_' + crypto.randomUUID();
  }
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return 'snip_' + Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
  }
  return 'snip_' + Date.now().toString(36) + '_' + Math.random().toString(36).substring(2, 9);
}

function _sanitizeSnippet(raw) {
  if (!raw || typeof raw !== 'object') return null;

  const label = String(raw.label || raw.name || raw.trigger || 'Imported Snippet').trim().slice(0, MAX_LABEL_LENGTH);
  const rawType = String(raw.trigger_type || '').toLowerCase().trim();
  const trigger_type = (rawType === 'hotkey' || rawType === 'manual') ? rawType : 'keyword';
  const keyword = String(raw.keyword || raw.trigger || '').trim().slice(0, MAX_KEYWORD_LENGTH);
  const hotkey = String(raw.hotkey || '').trim().slice(0, MAX_HOTKEY_LENGTH);
  const expansion_text = String(raw.expansion_text || raw.expansion || raw.replace || raw.text || '').slice(0, MAX_EXPANSION_LENGTH);
  const enabled = raw.enabled !== false;
  const read_clipboard = Boolean(raw.read_clipboard);
  const word_boundary = Boolean(raw.word_boundary);

  if (!keyword && !hotkey && !expansion_text) return null;

  return {
    id: _safeId(),
    label,
    trigger_type,
    keyword,
    hotkey,
    expansion_text,
    enabled,
    read_clipboard,
    word_boundary
  };
}

function _parseYamlScalar(rawVal) {
  const trimmed = rawVal.trim();
  if (!trimmed) return '';
  const quote = trimmed[0];
  if (quote === '"' || quote === "'") {
    let out = '';
    for (let i = 1; i < trimmed.length; i++) {
      const ch = trimmed[i];
      if (quote === '"' && ch === '\\' && i + 1 < trimmed.length) {
        const next = trimmed[i + 1];
        if (next === 'n') out += '\n';
        else if (next === 't') out += '\t';
        else if (next === 'r') out += '\r';
        else out += next;
        i += 1;
      } else if (quote === "'" && ch === "'" && trimmed[i + 1] === "'") {
        out += "'";
        i += 1;
      } else if (ch === quote) {
        return out;
      } else {
        out += ch;
      }
    }
    return out;
  }
  return trimmed.replace(/\s+#.*$/, '').trim();
}

function _parseCSVRows(content, delimiter = ',') {
  const rows = [];
  let row = [];
  let field = '';
  let inQuotes = false;

  for (let i = 0; i < content.length; i++) {
    const ch = content[i];

    if (inQuotes) {
      if (ch === '"') {
        if (content[i + 1] === '"') {
          field += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else if (ch === '"' && field.trim() === '') {
      field = '';
      inQuotes = true;
    } else if (ch === delimiter) {
      row.push(field);
      field = '';
    } else if (ch === '\r' || ch === '\n') {
      if (ch === '\r' && content[i + 1] === '\n') {
        i += 1;
      }
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
    } else {
      field += ch;
    }
  }

  if (field !== '' || row.length > 0) {
    row.push(field);
    rows.push(row);
  }

  return rows;
}

const FlitKeyImporter = {
  MAX_IMPORT_FILE_SIZE,
  MAX_SNIPPET_COUNT,
  MAX_LABEL_LENGTH,
  MAX_KEYWORD_LENGTH,
  MAX_HOTKEY_LENGTH,
  MAX_EXPANSION_LENGTH,

  parseFile(content, fileName = '') {
    if (typeof content !== 'string') {
      throw new Error('Import content must be a text string.');
    }
    if (content.length > MAX_IMPORT_FILE_SIZE) {
      throw new Error(`Import file exceeds size limit of 2 MB (${Math.round(content.length / 1024)} KB).`);
    }

    const lowerName = fileName.toLowerCase();
    let snippets = [];

    if (lowerName.endsWith('.json')) {
      snippets = this.parseJSON(content);
    } else if (lowerName.endsWith('.yaml') || lowerName.endsWith('.yml')) {
      snippets = this.parseEspanso(content);
    } else if (lowerName.endsWith('.ahk')) {
      snippets = this.parseAutoHotkey(content);
    } else if (lowerName.endsWith('.csv') || lowerName.endsWith('.tsv') || lowerName.endsWith('.txt')) {
      snippets = this.parseCSV(content, lowerName.endsWith('.tsv') ? '\t' : ',');
    } else {
      // Default fallback try JSON then CSV
      try {
        snippets = this.parseJSON(content);
      } catch (e) {
        snippets = this.parseCSV(content, ',');
      }
    }

    return (snippets || []).slice(0, MAX_SNIPPET_COUNT);
  },

  parseJSON(content) {
    const data = JSON.parse(content);
    if (!data || typeof data !== 'object') return [];
    const rawList = Array.isArray(data) ? data : (Array.isArray(data.snippets) ? data.snippets : []);
    const result = [];

    for (const item of rawList) {
      const sanitized = _sanitizeSnippet(item);
      if (sanitized) {
        result.push(sanitized);
        if (result.length >= MAX_SNIPPET_COUNT) break;
      }
    }
    return result;
  },

  parseEspanso(content) {
    const result = [];
    const lines = content.split(/\r?\n/);
    let currentTrigger = '';
    let currentReplace = '';
    let currentLabel = '';

    const flush = () => {
      if (currentTrigger && currentReplace && result.length < MAX_SNIPPET_COUNT) {
        const s = _sanitizeSnippet({
          label: currentLabel || currentTrigger,
          keyword: currentTrigger,
          expansion_text: currentReplace
        });
        if (s) result.push(s);
      }
      currentTrigger = '';
      currentReplace = '';
      currentLabel = '';
    };

    for (const rawLine of lines) {
      let line = rawLine.trim();
      if (!line || line.startsWith('#')) continue;

      if (line.startsWith('- ')) {
        flush();
        if (result.length >= MAX_SNIPPET_COUNT) break;
        line = line.slice(2).trim();
      }

      if (line.startsWith('trigger:')) {
        if (currentTrigger) {
          flush();
          if (result.length >= MAX_SNIPPET_COUNT) break;
        }
        currentTrigger = _parseYamlScalar(line.slice('trigger:'.length));
      } else if (line.startsWith('replace:')) {
        if (currentReplace) {
          flush();
          if (result.length >= MAX_SNIPPET_COUNT) break;
        }
        currentReplace = _parseYamlScalar(line.slice('replace:'.length));
      } else if (line.startsWith('label:')) {
        if (currentTrigger && currentReplace) {
          flush();
          if (result.length >= MAX_SNIPPET_COUNT) break;
        }
        currentLabel = _parseYamlScalar(line.slice('label:'.length));
      }
    }

    flush();
    return result;
  },

  parseAutoHotkey(content) {
    const result = [];
    const lines = content.split('\n');
    const ahkRegex = /^::([^:]+)::(.+)$/;
    const ahkRegexOptions = /^:([^:]*):([^:]+)::(.+)$/;

    for (let line of lines) {
      line = line.trim();
      if (line.startsWith(';') || !line) continue;

      let match = line.match(ahkRegexOptions) || line.match(ahkRegex);
      if (match) {
        const keyword = (match[2] || match[1]).trim();
        const replacement = (match[3] || match[2]).trim();
        if (keyword && replacement) {
          const s = _sanitizeSnippet({ label: keyword, keyword, expansion_text: replacement });
          if (s) result.push(s);
          if (result.length >= MAX_SNIPPET_COUNT) break;
        }
      }
    }

    return result;
  },

  parseCSV(content, delimiter = ',') {
    const result = [];
    const rows = _parseCSVRows(content, delimiter);
    const headerNames = new Set(['label', 'trigger', 'keyword', 'shortcut', 'name']);
    let sawNonEmptyRow = false;

    for (const row of rows) {
      if (!row || row.every(cell => !cell.trim())) continue;

      const firstCell = row[0].trim().toLowerCase();
      if (!sawNonEmptyRow) {
        sawNonEmptyRow = true;
        if (headerNames.has(firstCell)) {
          continue;
        }
      }

      let label = '';
      let keyword = '';
      let replacement = '';

      if (row.length === 2) {
        keyword = row[0].trim();
        replacement = row[1].trim();
        label = keyword;
      } else if (row.length >= 3) {
        label = row[0].trim();
        keyword = row[1].trim();
        replacement = row[2].trim();
      } else {
        continue;
      }

      if (keyword && replacement) {
        const s = _sanitizeSnippet({
          label: label || keyword,
          keyword,
          expansion_text: replacement
        });
        if (s) {
          result.push(s);
          if (result.length >= MAX_SNIPPET_COUNT) break;
        }
      }
    }

    return result;
  }
};

if (typeof module !== 'undefined' && module.exports) {
  module.exports = FlitKeyImporter;
}
