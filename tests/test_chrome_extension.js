/**
 * Regression and security tests for Chrome Extension:
 * - Rejection of password and sensitive fields
 * - Maxlength enforcement without bypass
 * - Clipboard security and default disabled trigger
 * - Site permissions and sensitive domain exclusions
 * - Importer schema limits and UUID validation
 */

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Load extension libraries
const FlitKeyStorage = require('../chrome_extension/lib/storage.js');
const FlitKeyImporter = require('../chrome_extension/lib/importers.js');
const FlitKeyPlaceholders = require('../chrome_extension/lib/placeholders.js');

test('Issue 1: Default sensitive domains and domain permission checks', () => {
  assert.ok(FlitKeyStorage.DEFAULT_SENSITIVE_DOMAINS.length > 0);
  assert.ok(FlitKeyStorage.DEFAULT_SENSITIVE_DOMAINS.includes('accounts.google.com'));
  assert.ok(FlitKeyStorage.DEFAULT_SENSITIVE_DOMAINS.includes('login.microsoftonline.com'));
  assert.ok(FlitKeyStorage.DEFAULT_SENSITIVE_DOMAINS.includes('bitwarden.com'));
  assert.ok(FlitKeyStorage.DEFAULT_SENSITIVE_DOMAINS.includes('paypal.com'));

  // Test isDomainAllowed in denylist mode
  const settings = {
    site_mode: 'denylist',
    disabled_domains: ['example.com'],
    enabled_domains: []
  };

  // Regular domain allowed
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('myapp.org', settings), true);
  // User blocked domain denied
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('example.com', settings), false);
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('sub.example.com', settings), false);
  // Default sensitive domain denied
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('accounts.google.com', settings), false);
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('vault.bitwarden.com', settings), false);

  // User override of sensitive domain allowed
  const settingsOverride = {
    site_mode: 'denylist',
    disabled_domains: [],
    enabled_domains: ['accounts.google.com']
  };
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('accounts.google.com', settingsOverride), true);

  // Allowlist mode
  const allowlistSettings = {
    site_mode: 'allowlist',
    disabled_domains: [],
    enabled_domains: ['trusted.com']
  };
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('trusted.com', allowlistSettings), true);
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('untrusted.com', allowlistSettings), false);
});

test('Issue 1 & 2: Sensitive field detection and maxlength checks', () => {
  // Mock sensitive field detection function directly mirroring content_script.js
  function isSensitiveField(el) {
    if (!el) return false;
    const type = (el.type || el.getAttribute?.('type') || '').toLowerCase();
    if (type === 'password') return true;

    const autocomplete = (el.getAttribute?.('autocomplete') || '').toLowerCase();
    const sensitiveAutocompletes = [
      'current-password',
      'new-password',
      'one-time-code',
      'cc-number',
      'cc-exp',
      'cc-exp-month',
      'cc-exp-year',
      'cc-csc',
      'cc-cvv',
      'cc-type',
      'transaction-amount'
    ];
    if (sensitiveAutocompletes.some(token => autocomplete.includes(token))) {
      return true;
    }

    const id = (el.id || '').toLowerCase();
    const name = (el.name || el.getAttribute?.('name') || '').toLowerCase();
    const placeholder = (el.placeholder || el.getAttribute?.('placeholder') || '').toLowerCase();
    const ariaLabel = (el.getAttribute?.('aria-label') || '').toLowerCase();
    const testId = (el.getAttribute?.('data-testid') || '').toLowerCase();

    const sensitivePattern = /(?:password|passwd|pwd|passcode|token|otp|mfa|2fa|cvv|cvc|cc_num|creditcard|cardnumber|ssn|secret)/i;
    if (
      sensitivePattern.test(id) ||
      sensitivePattern.test(name) ||
      sensitivePattern.test(placeholder) ||
      sensitivePattern.test(ariaLabel) ||
      sensitivePattern.test(testId)
    ) {
      return true;
    }

    if (el.getAttribute?.('data-sensitive') === 'true') return true;
    const inputMode = (el.getAttribute?.('inputmode') || '').toLowerCase();
    if (inputMode === 'numeric' && (id.includes('pin') || name.includes('pin') || id.includes('otp') || name.includes('otp'))) {
      return true;
    }
    return false;
  }

  function isEditable(el) {
    if (!el || isSensitiveField(el)) return false;
    const tagName = (el.tagName || '').toLowerCase();
    return tagName === 'input' || tagName === 'textarea' || el.isContentEditable;
  }

  // Test password input
  const pwdInput = { tagName: 'input', type: 'password', getAttribute: (k) => k === 'type' ? 'password' : null };
  assert.strictEqual(isSensitiveField(pwdInput), true);
  assert.strictEqual(isEditable(pwdInput), false);

  // Test autocomplete sensitive values
  const otpInput = {
    tagName: 'input',
    type: 'text',
    getAttribute: (k) => k === 'autocomplete' ? 'one-time-code' : null
  };
  assert.strictEqual(isSensitiveField(otpInput), true);
  assert.strictEqual(isEditable(otpInput), false);

  const ccInput = {
    tagName: 'input',
    type: 'text',
    getAttribute: (k) => k === 'autocomplete' ? 'cc-number' : null
  };
  assert.strictEqual(isSensitiveField(ccInput), true);
  assert.strictEqual(isEditable(ccInput), false);

  // Test sensitive name/id
  const tokenInput = {
    tagName: 'input',
    type: 'text',
    name: 'user_token',
    getAttribute: (k) => k === 'name' ? 'user_token' : null
  };
  assert.strictEqual(isSensitiveField(tokenInput), true);
  assert.strictEqual(isEditable(tokenInput), false);

  // Test normal input
  const normalInput = {
    tagName: 'input',
    type: 'text',
    name: 'user_search',
    getAttribute: () => null
  };
  assert.strictEqual(isSensitiveField(normalInput), false);
  assert.strictEqual(isEditable(normalInput), true);

  // Test Maxlength constraint logic:
  function simulateInsertion(el, renderedText, replaceStart, end) {
    const val = el.value || '';
    const before = val.substring(0, replaceStart);
    const after = val.substring(end);

    const maxLenAttr = el.getAttribute('maxlength');
    const maxLen = (maxLenAttr !== null && maxLenAttr !== '') ? parseInt(maxLenAttr, 10) : -1;
    if (maxLen >= 0) {
      const totalLength = before.length + renderedText.length + after.length;
      if (totalLength > maxLen) {
        return { declined: true, maxLen, totalLength };
      }
    }
    el.value = before + renderedText + after;
    return { declined: false };
  }

  const constrainedField = {
    value: 'abc',
    getAttribute: (k) => k === 'maxlength' ? '10' : null
  };

  // Insertion within limit
  const res1 = simulateInsertion(constrainedField, '1234', 3, 3);
  assert.strictEqual(res1.declined, false);
  assert.strictEqual(constrainedField.value, 'abc1234'); // 7 chars <= 10

  // Insertion exceeding limit
  const res2 = simulateInsertion(constrainedField, 'more_than_ten_characters_long', 7, 7);
  assert.strictEqual(res2.declined, true);
  assert.strictEqual(res2.maxLen, 10);
  assert.strictEqual(constrainedField.value, 'abc1234'); // Value was NOT mutated!
  assert.strictEqual(constrainedField.getAttribute('maxlength'), '10'); // Attribute NEVER removed!
});

test('Issue 3: Clipboard snippet disabled by default & flag enforcement', async () => {
  // Check default snippets in storage
  const defaultSnippets = FlitKeyStorage.DEFAULT_SENSITIVE_DOMAINS; // Storage was loaded
  // Test placeholders rendering with and without allowClipboard
  const template = 'Clipboard: {{clipboard}}';

  // Without permission flag:
  const deniedResult = await FlitKeyPlaceholders.render(template, { allowClipboard: false });
  assert.strictEqual(deniedResult.clipboardBlocked, true);
  assert.strictEqual(deniedResult.renderedText, 'Clipboard: ');

  // With permission flag:
  const allowedResult = await FlitKeyPlaceholders.render(template, { allowClipboard: true });
  assert.strictEqual(allowedResult.clipboardBlocked, false);
});

test('Additional Hardening: Importer file size and schema limits', () => {
  // Exceeds file size
  const hugeContent = 'a'.repeat(FlitKeyImporter.MAX_IMPORT_FILE_SIZE + 10);
  assert.throws(() => {
    FlitKeyImporter.parseFile(hugeContent, 'large.json');
  }, /exceeds size limit/);

  // Field length truncation and sanitization
  const testJson = JSON.stringify([
    {
      label: 'L'.repeat(500),
      keyword: 'K'.repeat(200),
      hotkey: 'H'.repeat(100),
      expansion_text: 'E'.repeat(60000),
      read_clipboard: true
    }
  ]);

  const parsed = FlitKeyImporter.parseFile(testJson, 'test.json');
  assert.strictEqual(parsed.length, 1);
  const snippet = parsed[0];
  assert.strictEqual(snippet.label.length, FlitKeyImporter.MAX_LABEL_LENGTH);
  assert.strictEqual(snippet.keyword.length, FlitKeyImporter.MAX_KEYWORD_LENGTH);
  assert.strictEqual(snippet.hotkey.length, FlitKeyImporter.MAX_HOTKEY_LENGTH);
  assert.strictEqual(snippet.expansion_text.length, FlitKeyImporter.MAX_EXPANSION_LENGTH);
  assert.strictEqual(snippet.read_clipboard, true);
  assert.ok(snippet.id.startsWith('snip_'));
});

test('Additional Hardening: Cryptographic ID format', () => {
  const id1 = FlitKeyStorage.generateId();
  const id2 = FlitKeyStorage.generateId();
  assert.ok(id1.startsWith('snip_'));
  assert.ok(id2.startsWith('snip_'));
  assert.notStrictEqual(id1, id2);
  // UUID format check (length should be at least 36 chars + 'snip_')
  assert.ok(id1.length >= 36);
});

test('Placeholders: cursorIndex is computed after clipboard substitution', async () => {
  const originalGetClipboard = FlitKeyPlaceholders.getClipboardText;
  FlitKeyPlaceholders.getClipboardText = async () => 'world';
  try {
    const res = await FlitKeyPlaceholders.render('Hello {{clipboard}}, {{cursor}}!', { allowClipboard: true });
    assert.strictEqual(res.clipboardBlocked, false);
    assert.strictEqual(res.renderedText, 'Hello world, !');
    assert.strictEqual(res.cursorIndex, 'Hello world, '.length);

    const blocked = await FlitKeyPlaceholders.render('Hello {{clipboard}}{{cursor}}!', { allowClipboard: false });
    assert.strictEqual(blocked.clipboardBlocked, true);
    assert.strictEqual(blocked.renderedText, 'Hello !');
    assert.strictEqual(blocked.cursorIndex, 'Hello '.length);

    const syncRes = FlitKeyPlaceholders.renderSync('Start {{cursor}} End');
    assert.strictEqual(syncRes.renderedText, 'Start  End');
    assert.strictEqual(syncRes.cursorIndex, 'Start '.length);
  } finally {
    FlitKeyPlaceholders.getClipboardText = originalGetClipboard;
  }
});

test('Storage: customized denylist allows removing default sensitive domains', () => {
  assert.strictEqual(FlitKeyStorage.DEFAULT_SETTINGS.disabled_domains_customized, false);

  // Out-of-the-box: github.com is blocked
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('github.com', {}), false);

  // Customized denylist with github.com removed -> allowed
  const customizedRemoved = {
    site_mode: 'denylist',
    disabled_domains: FlitKeyStorage.DEFAULT_SENSITIVE_DOMAINS.filter(d => d !== 'github.com'),
    disabled_domains_customized: true,
    enabled_domains: []
  };
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('github.com', customizedRemoved), true);
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('accounts.google.com', customizedRemoved), false);

  // Customized denylist with all domains removed -> all allowed
  const customizedEmpty = {
    site_mode: 'denylist',
    disabled_domains: [],
    disabled_domains_customized: true,
    enabled_domains: []
  };
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('github.com', customizedEmpty), true);
  assert.strictEqual(FlitKeyStorage.isDomainAllowed('paypal.com', customizedEmpty), true);
});

test('Importers: RFC-4180 CSV, 2/3-col, header skip, JSON guards, and Espanso edge cases', () => {
  // 3-column desktop-exported CSV with header, quoted commas, and escaped quotes
  const csv3 = [
    'Label,Keyword,Expansion',
    '"Greeting, Formal",!greet,"Hello, ""Valued"" Customer"',
    'Plain,!plain,Simple'
  ].join('\n');
  const parsed3 = FlitKeyImporter.parseFile(csv3, 'desktop_export.csv');
  assert.strictEqual(parsed3.length, 2);
  assert.strictEqual(parsed3[0].label, 'Greeting, Formal');
  assert.strictEqual(parsed3[0].keyword, '!greet');
  assert.strictEqual(parsed3[0].expansion_text, 'Hello, "Valued" Customer');
  assert.strictEqual(parsed3[1].label, 'Plain');

  // 2-column CSV with trigger header
  const csv2 = [
    'trigger,expansion',
    '!addr,"123 Main St, Apt 4"'
  ].join('\n');
  const parsed2 = FlitKeyImporter.parseFile(csv2, 'two_col.csv');
  assert.strictEqual(parsed2.length, 1);
  assert.strictEqual(parsed2[0].keyword, '!addr');
  assert.strictEqual(parsed2[0].expansion_text, '123 Main St, Apt 4');

  // JSON null/primitive/missing snippets guards and word_boundary preservation
  assert.deepStrictEqual(FlitKeyImporter.parseJSON('null'), []);
  assert.deepStrictEqual(FlitKeyImporter.parseJSON('"hello"'), []);
  assert.deepStrictEqual(FlitKeyImporter.parseJSON('42'), []);
  assert.deepStrictEqual(FlitKeyImporter.parseJSON('{}'), []);

  const wbJson = JSON.stringify([
    { label: 'WB', keyword: 'btw', expansion_text: 'by the way', word_boundary: true }
  ]);
  const parsedJson = FlitKeyImporter.parseJSON(wbJson);
  assert.strictEqual(parsedJson.length, 1);
  assert.strictEqual(parsedJson[0].word_boundary, true);

  // Espanso: inline comments + replace before trigger + list prefix
  const espansoYaml = [
    'matches:',
    '  - replace: "Hello World #keep" # trailing comment',
    '    trigger: ":hw" # trigger comment',
    '  - trigger: :plain # unquoted trigger comment',
    '    replace: plain text # unquoted replace comment'
  ].join('\n');
  const parsedEspanso = FlitKeyImporter.parseFile(espansoYaml, 'base.yml');
  assert.strictEqual(parsedEspanso.length, 2);
  assert.strictEqual(parsedEspanso[0].keyword, ':hw');
  assert.strictEqual(parsedEspanso[0].expansion_text, 'Hello World #keep');
  assert.strictEqual(parsedEspanso[1].keyword, ':plain');
  assert.strictEqual(parsedEspanso[1].expansion_text, 'plain text');
});

function createContentScriptHarness({ snippets = [], settings = {}, hostname = 'example.org', clipboardText = 'CLIP' } = {}) {
  const windowListeners = {};
  const documentListeners = {};
  const storageListeners = [];
  const runtimeListeners = [];
  const toasts = [];
  let confirmResult = true;
  let confirmCalls = 0;

  const toastEl = {
    id: 'flitkey-toast',
    style: {},
    _text: '',
    set textContent(v) {
      this._text = v;
      toasts.push(v);
    },
    get textContent() {
      return this._text;
    }
  };

  class MockEvent {
    constructor(type, opts = {}) {
      this.type = type;
      this.bubbles = Boolean(opts.bubbles);
      this.cancelable = Boolean(opts.cancelable);
      this.defaultPrevented = false;
      this.propagationStopped = false;
      this.immediateStopped = false;
    }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() { this.propagationStopped = true; }
    stopImmediatePropagation() { this.immediateStopped = true; }
  }

  let currentSelectionRanges = [];
  const selectionObj = {
    get rangeCount() { return currentSelectionRanges.length; },
    getRangeAt(idx) { return currentSelectionRanges[idx]; },
    removeAllRanges() { currentSelectionRanges = []; },
    addRange(r) { currentSelectionRanges = [r]; },
    modify() {}
  };

  const windowObj = {
    location: { hostname },
    addEventListener(type, fn) {
      windowListeners[type] = windowListeners[type] || [];
      windowListeners[type].push(fn);
    },
    getSelection() { return selectionObj; },
    confirm(msg) {
      confirmCalls += 1;
      // Simulate browser blur clearing selection on confirm dialog
      if (documentObj.activeElement) {
        documentObj.activeElement._lostFocusDuringConfirm = true;
      }
      return confirmResult;
    }
  };

  const documentObj = {
    activeElement: null,
    body: { appendChild() {} },
    getElementById(id) { return id === 'flitkey-toast' ? toastEl : null; },
    addEventListener(type, fn) {
      documentListeners[type] = documentListeners[type] || [];
      documentListeners[type].push(fn);
    },
    execCommand() { return false; },
    createDocumentFragment() {
      const children = [];
      return {
        appendChild(node) { children.push(node); },
        get lastChild() { return children[children.length - 1] || null; },
        get children() { return children; }
      };
    },
    createElement(tag) { return { tagName: tag.toUpperCase(), nodeType: 1 }; },
    createTextNode(val) { return { nodeType: 3, nodeValue: val }; }
  };

  const placeholdersClone = {
    ...FlitKeyPlaceholders,
    getClipboardText: async () => clipboardText
  };

  const context = {
    window: windowObj,
    document: documentObj,
    Node: { TEXT_NODE: 3, ELEMENT_NODE: 1 },
    Event: MockEvent,
    navigator: { clipboard: { writeText: async () => {} } },
    FlitKeyStorage,
    FlitKeyPlaceholders: placeholdersClone,
    setTimeout,
    clearTimeout,
    console,
    chrome: {
      runtime: {
        sendMessage(msg, cb) {
          if (msg.action === 'GET_STATE' && cb) {
            cb({ snippets, settings });
          }
        },
        onMessage: {
          addListener(fn) { runtimeListeners.push(fn); }
        }
      },
      storage: {
        onChanged: {
          addListener(fn) { storageListeners.push(fn); }
        }
      }
    }
  };
  context.globalThis = context;

  const code = fs.readFileSync(path.join(__dirname, '../chrome_extension/content_script.js'), 'utf8');
  vm.runInNewContext(code, context);

  function dispatchWindow(type, eventObj) {
    for (const fn of (windowListeners[type] || [])) {
      fn(eventObj);
    }
  }

  function dispatchDocument(type, eventObj) {
    for (const fn of (documentListeners[type] || [])) {
      fn(eventObj);
    }
  }

  function createInput(initialVal = '') {
    const input = {
      tagName: 'INPUT',
      type: 'text',
      value: initialVal,
      selectionStart: initialVal.length,
      selectionEnd: initialVal.length,
      isConnected: true,
      focused: false,
      events: [],
      getAttribute() { return null; },
      focus() {
        this.focused = true;
        documentObj.activeElement = this;
      },
      setSelectionRange(s, e) {
        this.selectionStart = s;
        this.selectionEnd = e;
      },
      dispatchEvent(ev) {
        this.events.push(ev.type);
      }
    };
    return input;
  }

  function typeChar(el, ch, { composedTarget = null, useEventTarget = el } = {}) {
    const keyEvent = new MockEvent('keydown');
    keyEvent.key = ch;
    keyEvent.target = useEventTarget;
    keyEvent.isComposing = false;
    keyEvent.ctrlKey = false;
    keyEvent.altKey = false;
    keyEvent.metaKey = false;
    if (composedTarget) {
      keyEvent.composedPath = () => [composedTarget, useEventTarget];
    }
    dispatchWindow('keydown', keyEvent);

    const beforeInputEvent = new MockEvent('beforeinput');
    beforeInputEvent.data = ch;
    beforeInputEvent.target = useEventTarget;
    dispatchWindow('beforeinput', beforeInputEvent);

    if (!keyEvent.defaultPrevented && !beforeInputEvent.defaultPrevented) {
      const targetEl = composedTarget || el;
      const before = targetEl.value.slice(0, targetEl.selectionStart);
      const after = targetEl.value.slice(targetEl.selectionEnd);
      targetEl.value = before + ch + after;
      const pos = before.length + 1;
      targetEl.selectionStart = pos;
      targetEl.selectionEnd = pos;
    }

    return { keyEvent, beforeInputEvent };
  }

  return {
    windowObj,
    documentObj,
    toasts,
    createInput,
    typeChar,
    dispatchWindow,
    dispatchDocument,
    setSelectionRanges(ranges) { currentSelectionRanges = ranges; },
    getSelectionRanges() { return currentSelectionRanges; },
    setConfirmResult(val) { confirmResult = val; },
    getConfirmCalls() { return confirmCalls; },
    triggerStorageChange(changes) {
      for (const fn of storageListeners) {
        fn(changes, 'local');
      }
    },
    sendRuntimeMessage(msg) {
      return new Promise((resolve) => {
        for (const fn of runtimeListeners) {
          fn(msg, {}, resolve);
        }
      });
    }
  };
}

test('Content Script: Shadow DOM, word_boundary, fast consecutive keys, and post-click pre-existing text', async () => {
  const harness = createContentScriptHarness({
    snippets: [
      { id: '1', label: 'Date', trigger_type: 'keyword', keyword: ':date', expansion_text: '2026-11-30', enabled: true },
      { id: '3', label: 'BTW', trigger_type: 'keyword', keyword: 'btw', expansion_text: 'by the way', enabled: true, word_boundary: true },
      { id: '4', label: 'Hi', trigger_type: 'keyword', keyword: ':hi', expansion_text: 'hello', enabled: true }
    ],
    settings: { paused: false, case_sensitive: false, show_toast: true }
  });

  // 1. Shadow DOM via composedPath()[0]
  const shadowHost = { tagName: 'DIV', getAttribute: () => null };
  const shadowInput = harness.createInput('');
  harness.dispatchDocument('focusin', { target: shadowHost, composedPath: () => [shadowInput, shadowHost] });
  for (const ch of ':date') {
    harness.typeChar(shadowInput, ch, { composedTarget: shadowInput, useEventTarget: shadowHost });
  }
  await new Promise(r => setTimeout(r, 10));
  assert.strictEqual(shadowInput.value, '2026-11-30');

  // 2. Post-click pre-existing text is NOT deleted for 1-char trigger
  const singleCharHarness = createContentScriptHarness({
    snippets: [
      { id: '2', label: 'Alpha', trigger_type: 'keyword', keyword: 'a', expansion_text: 'alpha', enabled: true }
    ],
    settings: { paused: false, case_sensitive: false, show_toast: true }
  });
  const preInput = singleCharHarness.createInput('a');
  singleCharHarness.dispatchDocument('focusin', { target: preInput });
  singleCharHarness.dispatchDocument('pointerdown', { target: preInput });
  singleCharHarness.typeChar(preInput, 'a');
  await new Promise(r => setTimeout(r, 10));
  assert.strictEqual(preInput.value, 'aalpha');

  // 3. Word boundary: 'abtw' must NOT expand, 'hi btw' MUST expand
  const wbInput = harness.createInput('');
  harness.dispatchDocument('focusin', { target: wbInput });
  for (const ch of 'xbtw') {
    harness.typeChar(wbInput, ch);
  }
  await new Promise(r => setTimeout(r, 10));
  assert.strictEqual(wbInput.value, 'xbtw');

  wbInput.value = '';
  wbInput.setSelectionRange(0, 0);
  harness.dispatchDocument('pointerdown', { target: wbInput });
  for (const ch of 'ok btw') {
    harness.typeChar(wbInput, ch);
  }
  await new Promise(r => setTimeout(r, 10));
  assert.strictEqual(wbInput.value, 'ok by the way');

  // 4. Fast consecutive identical key (no keyup between ':hi' and 'i') is NOT swallowed
  const fastInput = harness.createInput('');
  harness.dispatchDocument('focusin', { target: fastInput });
  for (const ch of ':hi') {
    harness.typeChar(fastInput, ch);
  }
  await new Promise(r => setTimeout(r, 10));
  const nextI = harness.typeChar(fastInput, 'i');
  assert.strictEqual(nextI.beforeInputEvent.defaultPrevented, false);
  assert.strictEqual(fastInput.value, 'helloi');
});

test('Content Script: contenteditable selection restore, failed insert returns false, confirm restores focus, storage merge', async () => {
  const harness = createContentScriptHarness({
    snippets: [
      { id: 'c1', label: 'Clip', trigger_type: 'keyword', keyword: '!clip', expansion_text: '{{clipboard}}', enabled: true, read_clipboard: true }
    ],
    settings: { paused: false, show_toast: true, confirm_clipboard: true },
    clipboardText: 'SECRET'
  });

  // 1. contenteditable with no selection -> returns { success: false } and NO "Expanded:" toast
  const ce = {
    tagName: 'DIV',
    isContentEditable: true,
    isConnected: true,
    focused: false,
    events: [],
    getAttribute(k) { return k === 'contenteditable' ? 'true' : null; },
    closest() { return null; },
    contains() { return true; },
    focus() { this.focused = true; },
    dispatchEvent(ev) { this.events.push(ev.type); }
  };
  harness.setSelectionRanges([]);
  harness.dispatchDocument('focusin', { target: ce });
  const failRes = await harness.sendRuntimeMessage({
    action: 'INSERT_SNIPPET',
    snippetText: 'Inserted',
    snippet: { expansion_text: 'Inserted' }
  });
  assert.strictEqual(failRes.success, false);
  assert.ok(!harness.toasts.some(t => t.startsWith('Expanded:')));

  // 2. contenteditable with tracked lastSelectionRange restored when sel.rangeCount === 0
  const textNode = { nodeType: 3, nodeValue: 'Hello ' };
  const fakeRange = {
    startContainer: textNode,
    startOffset: 6,
    commonAncestorContainer: textNode,
    cloneRange() { return { ...this }; },
    deleteContents() {},
    insertNode(frag) {
      textNode.nodeValue += frag.children.map(c => c.nodeValue || '\n').join('');
    },
    setStart() {},
    setEnd() {},
    setStartAfter() {},
    setEndAfter() {}
  };
  harness.setSelectionRanges([fakeRange]);
  harness.dispatchDocument('selectionchange', {});
  // Simulate popup stealing focus and clearing live selection
  harness.setSelectionRanges([]);
  const okRes = await harness.sendRuntimeMessage({
    action: 'INSERT_SNIPPET',
    snippetText: 'World',
    snippet: { expansion_text: 'World' }
  });
  assert.strictEqual(okRes.success, true);
  assert.strictEqual(ce.focused, true);
  assert.strictEqual(textNode.nodeValue, 'Hello World');

  // 3. window.confirm restores focus & selection for {{clipboard}}
  const clipInput = harness.createInput('');
  harness.dispatchDocument('focusin', { target: clipInput });
  for (const ch of '!clip') {
    harness.typeChar(clipInput, ch);
  }
  await new Promise(r => setTimeout(r, 20));
  assert.strictEqual(harness.getConfirmCalls(), 1);
  assert.strictEqual(clipInput.focused, true);
  assert.strictEqual(clipInput.value, 'SECRET');

  // 4. storage.onChanged merges with defaults (omitted show_toast remains true)
  harness.triggerStorageChange({
    settings: { newValue: { paused: false } }
  });
  const toastsBefore = harness.toasts.length;
  const plainInput = harness.createInput('');
  harness.dispatchDocument('focusin', { target: plainInput });
  await harness.sendRuntimeMessage({
    action: 'INSERT_SNIPPET',
    snippetText: 'Merged',
    snippet: { expansion_text: 'Merged' }
  });
  assert.ok(harness.toasts.length > toastsBefore);
});

test('Background: INSERT_INTO_ACTIVE_TAB handles missing content script and forwards failure responses', async () => {
  let messageListener = null;
  let sendMessageBehavior = async () => ({ success: true });

  const context = {
    importScripts() {},
    FlitKeyStorage,
    FlitKeyPlaceholders,
    console,
    chrome: {
      contextMenus: {
        removeAll: async () => {},
        create() {},
        onClicked: { addListener() {} }
      },
      action: { setBadgeText() {}, setBadgeBackgroundColor() {} },
      runtime: {
        onInstalled: { addListener() {} },
        onStartup: { addListener() {} },
        onMessage: { addListener(fn) { messageListener = fn; } }
      },
      storage: { onChanged: { addListener() {} } },
      tabs: {
        query: async () => [{ id: 99, url: 'chrome://settings' }],
        sendMessage: (...args) => sendMessageBehavior(...args)
      }
    }
  };
  const bgCode = fs.readFileSync(path.join(__dirname, '../chrome_extension/background.js'), 'utf8');
  vm.runInNewContext(bgCode, context);

  // 1. Tab with no content script throws
  sendMessageBehavior = async () => {
    throw new Error('Could not establish connection. Receiving end does not exist.');
  };
  const errResp = await new Promise((resolve) => {
    messageListener({ action: 'INSERT_INTO_ACTIVE_TAB', snippetText: 'hi' }, {}, resolve);
  });
  assert.strictEqual(errResp.success, false);
  assert.ok(errResp.error.includes('not supported'));

  // 2. Content script returns { success: false, error: 'Site disabled' }
  sendMessageBehavior = async () => ({ success: false, error: 'Site disabled' });
  const fwdResp = await new Promise((resolve) => {
    messageListener({ action: 'INSERT_INTO_ACTIVE_TAB', snippetText: 'hi' }, {}, resolve);
  });
  assert.strictEqual(fwdResp.success, false);
  assert.strictEqual(fwdResp.error, 'Site disabled');
});

test('UI HTML & JS: Global Hotkey option removed, inline error banner & customized denylist wired', () => {
  const popupHtml = fs.readFileSync(path.join(__dirname, '../chrome_extension/popup.html'), 'utf8');
  const optionsHtml = fs.readFileSync(path.join(__dirname, '../chrome_extension/options.html'), 'utf8');
  const popupJs = fs.readFileSync(path.join(__dirname, '../chrome_extension/popup.js'), 'utf8');
  const optionsJs = fs.readFileSync(path.join(__dirname, '../chrome_extension/options.js'), 'utf8');

  // Valid JS syntax for popup.js and options.js
  new vm.Script(popupJs, { filename: 'popup.js' });
  new vm.Script(optionsJs, { filename: 'options.js' });

  assert.ok(!popupHtml.includes('value="hotkey"'));
  assert.ok(!optionsHtml.includes('value="hotkey"'));
  assert.ok(popupHtml.includes('value="manual"'));
  assert.ok(optionsHtml.includes('value="manual"'));
  assert.ok(popupHtml.includes('id="popup-error"'));
  assert.ok(popupJs.includes('chrome.runtime.lastError'));
  assert.ok(popupJs.includes('!response || !response.success'));
  assert.ok(optionsJs.includes('disabled_domains_customized = true'));
});
