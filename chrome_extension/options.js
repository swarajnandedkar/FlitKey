/**
 * FlitKey Options Page Controller
 */

document.addEventListener('DOMContentLoaded', async () => {
  let snippets = [];
  let settings = {};
  let editingId = null;

  const tableBody = document.getElementById('table-body');
  const searchInput = document.getElementById('search-main');

  const btnAddMain = document.getElementById('btn-add-main');
  const btnExport = document.getElementById('btn-export');
  const btnImportTrigger = document.getElementById('btn-import-trigger');
  const fileImport = document.getElementById('file-import');

  const chkCaseSensitive = document.getElementById('chk-case-sensitive');
  const chkShowToast = document.getElementById('chk-show-toast');
  const chkPaused = document.getElementById('chk-paused');
  const chkConfirmClipboard = document.getElementById('chk-confirm-clipboard');
  const selectSiteMode = document.getElementById('select-site-mode');
  const inputNewDomain = document.getElementById('input-new-domain');
  const btnAddDomain = document.getElementById('btn-add-domain');
  const domainsList = document.getElementById('domains-list');

  const modalOverlay = document.getElementById('modal-overlay');
  const modalTitle = document.getElementById('modal-title');
  const inputLabel = document.getElementById('input-label');
  const inputTriggerType = document.getElementById('input-trigger-type');
  const inputKeyword = document.getElementById('input-keyword');
  const inputExpansion = document.getElementById('input-expansion');
  const groupKeyword = document.getElementById('group-keyword');
  const groupClipboard = document.getElementById('group-clipboard');
  const inputClipboard = document.getElementById('input-clipboard');
  const btnSaveModal = document.getElementById('btn-save-modal');
  const btnCancelModal = document.getElementById('btn-cancel-modal');

  async function loadData() {
    const state = await FlitKeyStorage.getState();
    snippets = state.snippets || [];
    settings = state.settings || {};

    chkCaseSensitive.checked = !!settings.case_sensitive;
    chkShowToast.checked = settings.show_toast !== false;
    chkPaused.checked = !!settings.paused;
    chkConfirmClipboard.checked = settings.confirm_clipboard !== false;
    selectSiteMode.value = settings.site_mode || 'denylist';

    renderDomainsList();
    renderTable();
  }

  function getDenylistDomains() {
    if (settings.disabled_domains_customized) {
      return [...(settings.disabled_domains || [])];
    }
    return Array.from(new Set([
      ...(settings.disabled_domains || []),
      ...FlitKeyStorage.DEFAULT_SENSITIVE_DOMAINS
    ]));
  }

  function renderDomainsList() {
    domainsList.innerHTML = '';
    const isAllowlist = selectSiteMode.value === 'allowlist';
    const currentList = isAllowlist
      ? (settings.enabled_domains || [])
      : getDenylistDomains();

    if (!currentList || currentList.length === 0) {
      domainsList.innerHTML = `<span style="color: var(--text-muted); font-size: 11px;">No domains currently configured.</span>`;
      return;
    }

    currentList.forEach(domain => {
      const item = document.createElement('div');
      item.style.cssText = 'display: flex; align-items: center; justify-content: space-between; padding: 2px 4px;';
      item.innerHTML = `
        <span style="font-family: monospace; font-size: 11px;">${escapeHtml(domain)}</span>
        <button class="btn btn-sm btn-del-domain" style="padding: 1px 6px; font-size: 10px; color: #ef4444;">Remove</button>
      `;

      item.querySelector('.btn-del-domain').addEventListener('click', async () => {
        if (isAllowlist) {
          settings.enabled_domains = (settings.enabled_domains || []).filter(d => d !== domain);
        } else {
          settings.disabled_domains = getDenylistDomains().filter(d => d !== domain);
          settings.disabled_domains_customized = true;
        }
        await saveSettings();
        renderDomainsList();
      });

      domainsList.appendChild(item);
    });
  }

  function renderTable() {
    const query = (searchInput.value || '').toLowerCase().trim();
    tableBody.innerHTML = '';

    const filtered = snippets.filter(s => {
      if (!query) return true;
      return (
        s.label.toLowerCase().includes(query) ||
        (s.keyword && s.keyword.toLowerCase().includes(query)) ||
        (s.expansion_text && s.expansion_text.toLowerCase().includes(query))
      );
    });

    if (filtered.length === 0) {
      tableBody.innerHTML = `
        <tr>
          <td colspan="5" style="text-align: center; color: var(--text-muted); padding: 30px;">
            No snippets found.
          </td>
        </tr>
      `;
      return;
    }

    filtered.forEach(s => {
      const tr = document.createElement('tr');
      const triggerDisplay = (s.trigger_type === 'keyword' && s.keyword) ? s.keyword : 'Quick Insert';

      tr.innerHTML = `
        <td><strong>${escapeHtml(s.label)}</strong></td>
        <td><span class="snippet-trigger">${escapeHtml(triggerDisplay)}</span></td>
        <td style="max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">${escapeHtml(s.expansion_text)}</td>
        <td>
          <label class="toggle-switch">
            <input type="checkbox" class="chk-enable" ${s.enabled ? 'checked' : ''}>
            <span>${s.enabled ? 'Enabled' : 'Disabled'}</span>
          </label>
        </td>
        <td>
          <button class="btn btn-sm btn-edit">Edit</button>
          <button class="btn btn-sm btn-delete" style="color: #ef4444;">Delete</button>
        </td>
      `;

      tr.querySelector('.chk-enable').addEventListener('change', async (e) => {
        s.enabled = e.target.checked;
        await saveSnippets();
        renderTable();
      });

      tr.querySelector('.btn-edit').addEventListener('click', () => {
        openModal(s);
      });

      tr.querySelector('.btn-delete').addEventListener('click', async () => {
        if (confirm(`Delete snippet "${s.label}"?`)) {
          snippets = snippets.filter(item => item.id !== s.id);
          await saveSnippets();
          renderTable();
        }
      });

      tableBody.appendChild(tr);
    });
  }

  async function saveSnippets() {
    await FlitKeyStorage.saveSnippets(snippets);
    chrome.runtime.sendMessage({ action: 'SAVE_SNIPPETS', snippets });
  }

  async function saveSettings() {
    await FlitKeyStorage.saveSettings(settings);
    chrome.runtime.sendMessage({ action: 'SAVE_SETTINGS', settings });
  }

  // Preferences Change Listeners
  chkCaseSensitive.addEventListener('change', () => {
    settings.case_sensitive = chkCaseSensitive.checked;
    saveSettings();
  });

  chkShowToast.addEventListener('change', () => {
    settings.show_toast = chkShowToast.checked;
    saveSettings();
  });

  chkPaused.addEventListener('change', () => {
    settings.paused = chkPaused.checked;
    saveSettings();
  });

  chkConfirmClipboard.addEventListener('change', () => {
    settings.confirm_clipboard = chkConfirmClipboard.checked;
    saveSettings();
  });

  selectSiteMode.addEventListener('change', () => {
    settings.site_mode = selectSiteMode.value;
    saveSettings();
    renderDomainsList();
  });

  btnAddDomain.addEventListener('click', async () => {
    const val = inputNewDomain.value.trim().toLowerCase();
    if (!val) return;
    const isAllowlist = selectSiteMode.value === 'allowlist';
    if (isAllowlist) {
      settings.enabled_domains = settings.enabled_domains || [];
      if (!settings.enabled_domains.includes(val)) {
        settings.enabled_domains.push(val);
      }
      settings.disabled_domains = (settings.disabled_domains || []).filter(d => d !== val);
    } else {
      const list = getDenylistDomains();
      if (!list.includes(val)) {
        list.push(val);
      }
      settings.disabled_domains = list;
      settings.disabled_domains_customized = true;
      settings.enabled_domains = (settings.enabled_domains || []).filter(d => d !== val);
    }
    inputNewDomain.value = '';
    await saveSettings();
    renderDomainsList();
  });

  inputNewDomain.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      btnAddDomain.click();
    }
  });

  searchInput.addEventListener('input', renderTable);

  // Export JSON
  btnExport.addEventListener('click', () => {
    const payload = {
      version: '0.6.1',
      exported_at: new Date().toISOString(),
      snippets,
      settings
    };
    const jsonStr = JSON.stringify(payload, null, 2);
    const blob = new Blob([jsonStr], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `flitkey_snippets_${Date.now()}.json`;
    a.click();
    URL.revokeObjectURL(url);
  });

  // Import Snippets
  btnImportTrigger.addEventListener('click', () => {
    fileImport.click();
  });

  fileImport.addEventListener('change', (e) => {
    const file = e.target.files[0];
    if (!file) return;

    const reader = new FileReader();
    reader.onload = async (evt) => {
      try {
        const content = evt.target.result;
        const imported = FlitKeyImporter.parseFile(content, file.name);

        if (!imported || imported.length === 0) {
          alert('No valid snippets found in selected file.');
          return;
        }

        snippets.push(...imported);
        await saveSnippets();
        renderTable();
        alert(`Successfully imported ${imported.length} snippet(s)!`);
      } catch (err) {
        alert(`Failed to import file: ${err.message}`);
      } finally {
        fileImport.value = '';
      }
    };
    reader.readAsText(file);
  });

  // Modal Dialog Logic
  btnAddMain.addEventListener('click', () => openModal(null));

  function openModal(snippet = null) {
    editingId = snippet ? snippet.id : null;
    modalTitle.textContent = snippet ? 'Edit Snippet' : 'Add New Snippet';
    inputLabel.value = snippet ? snippet.label : '';
    inputTriggerType.value = (snippet && snippet.trigger_type !== 'keyword') ? 'manual' : 'keyword';
    inputKeyword.value = snippet ? (snippet.keyword || '') : '';
    inputExpansion.value = snippet ? snippet.expansion_text : '';
    inputClipboard.checked = Boolean(snippet ? snippet.read_clipboard : false);

    updateModalFields();
    modalOverlay.classList.add('active');
  }

  function closeModal() {
    modalOverlay.classList.remove('active');
    editingId = null;
  }

  inputTriggerType.addEventListener('change', updateModalFields);
  inputExpansion.addEventListener('input', updateModalFields);

  function updateModalFields() {
    groupKeyword.style.display = inputTriggerType.value === 'keyword' ? 'flex' : 'none';

    if (inputExpansion.value.includes('{{clipboard}}')) {
      groupClipboard.style.display = 'block';
    } else {
      groupClipboard.style.display = 'none';
    }
  }

  btnCancelModal.addEventListener('click', closeModal);

  btnSaveModal.addEventListener('click', async () => {
    const label = inputLabel.value.trim();
    const trigger_type = inputTriggerType.value === 'keyword' ? 'keyword' : 'manual';
    const keyword = trigger_type === 'keyword' ? inputKeyword.value.trim() : '';
    const hotkey = '';
    const expansion_text = inputExpansion.value;
    const read_clipboard = expansion_text.includes('{{clipboard}}') && inputClipboard.checked;

    if (!label) {
      alert('Snippet Label is required.');
      return;
    }
    if (!expansion_text) {
      alert('Expansion Text is required.');
      return;
    }
    if (trigger_type === 'keyword' && !keyword) {
      alert('Keyword trigger is required for keyword snippets.');
      return;
    }

    if (read_clipboard && chrome.permissions && chrome.permissions.request) {
      try {
        await chrome.permissions.request({ permissions: ['clipboardRead'] });
      } catch (e) {}
    }

    if (editingId) {
      const idx = snippets.findIndex(s => s.id === editingId);
      if (idx !== -1) {
        snippets[idx] = {
          ...snippets[idx],
          label,
          trigger_type,
          keyword,
          hotkey,
          expansion_text,
          read_clipboard
        };
      }
    } else {
      snippets.push({
        id: FlitKeyStorage.generateId(),
        label,
        trigger_type,
        keyword,
        hotkey,
        expansion_text,
        enabled: true,
        read_clipboard
      });
    }

    await saveSnippets();
    closeModal();
    renderTable();
  });

  function escapeHtml(str) {
    if (!str) return '';
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  await loadData();
});
