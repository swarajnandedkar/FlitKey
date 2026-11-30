/**
 * FlitKey Content Script
 * Listens to typing on web pages, expands typed keywords into snippets,
 * and handles direct text insertion into active inputs/editable elements.
 * Supports unlimited word count expansion (multi-line & multi-paragraph).
 */

(function () {
  if (window.__flitkey_content_script_injected) return;
  window.__flitkey_content_script_injected = true;

  let keyBuffer = '';
  let typedSinceReset = 0;
  let activeElement = null;
  let lastSelectionRange = null;
  let lastSelectionElement = null;
  let cachedSnippets = [];

  const defaultSettings = (typeof FlitKeyStorage !== 'undefined' && FlitKeyStorage.DEFAULT_SETTINGS)
    ? FlitKeyStorage.DEFAULT_SETTINGS
    : {
        paused: false,
        case_sensitive: false,
        show_toast: true,
        sound_notification: false,
        site_mode: 'denylist',
        disabled_domains: [],
        disabled_domains_customized: false,
        enabled_domains: [],
        confirm_clipboard: true
      };
  let cachedSettings = { ...defaultSettings };

  function resetKeyTracking() {
    keyBuffer = '';
    typedSinceReset = 0;
  }

  function getEventTarget(e) {
    return (e.composedPath && e.composedPath()[0]) || e.target;
  }

  function getDeepActiveElement() {
    let el = document.activeElement;
    while (el && el.shadowRoot && el.shadowRoot.activeElement) {
      el = el.shadowRoot.activeElement;
    }
    return el;
  }

  // Load state from background service worker
  function updateState() {
    chrome.runtime.sendMessage({ action: 'GET_STATE' }, (response) => {
      if (response && response.snippets) {
        cachedSnippets = response.snippets;
        cachedSettings = response.settings
          ? { ...defaultSettings, ...response.settings }
          : { ...defaultSettings };
      }
    });
  }

  updateState();

  // Listen for storage changes
  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName === 'local') {
      if (changes.snippets) cachedSnippets = changes.snippets.newValue || [];
      if (changes.settings) {
        cachedSettings = {
          ...defaultSettings,
          ...(changes.settings.newValue || {})
        };
      }
    }
  });

  function isSiteAllowed() {
    if (typeof FlitKeyStorage !== 'undefined' && FlitKeyStorage.isDomainAllowed) {
      return FlitKeyStorage.isDomainAllowed(window.location.hostname, cachedSettings);
    }
    const host = (window.location.hostname || '').toLowerCase();
    const sensitive = [
      'accounts.google.com',
      'login.microsoftonline.com',
      'login.live.com',
      'appleid.apple.com',
      'auth0.com',
      'okta.com',
      'onelogin.com',
      'github.com',
      'gitlab.com',
      'bitwarden.com',
      'vault.bitwarden.com',
      '1password.com',
      'lastpass.com',
      'dashlane.com',
      'keepersecurity.com',
      'paypal.com',
      'chase.com',
      'bankofamerica.com',
      'wellsfargo.com',
      'citi.com',
      'capitalone.com'
    ];
    return !sensitive.some(d => host === d || host.endsWith('.' + d));
  }

  function isSensitiveField(el) {
    if (!el) return false;

    // 1. Explicit password inputs
    const type = (el.type || el.getAttribute?.('type') || '').toLowerCase();
    if (type === 'password') return true;

    // 2. Sensitive autocomplete attribute values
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

    // 3. Name, ID, placeholder, or aria attributes matching sensitive patterns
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

    // 4. Custom data-sensitive flag
    if (el.getAttribute?.('data-sensitive') === 'true' || el.closest?.('[data-sensitive="true"]')) {
      return true;
    }

    // 5. Inputmode numeric with sensitive identifier
    const inputMode = (el.getAttribute?.('inputmode') || '').toLowerCase();
    if (inputMode === 'numeric' && (id.includes('pin') || name.includes('pin') || id.includes('otp') || name.includes('otp'))) {
      return true;
    }

    return false;
  }

  function isContentEditableElement(el) {
    if (!el) return false;
    return Boolean(
      el.isContentEditable ||
      el.getAttribute?.('contenteditable') === 'true' ||
      el.closest?.('[contenteditable="true"]')
    );
  }

  function saveCurrentSelection(targetEl = null) {
    const el = targetEl || activeElement || getDeepActiveElement();
    if (!el || isSensitiveField(el) || !isContentEditableElement(el)) return;
    if (typeof window.getSelection !== 'function') return;
    const sel = window.getSelection();
    if (sel && sel.rangeCount > 0) {
      const range = sel.getRangeAt(0);
      const rootEditable = el.closest?.('[contenteditable="true"]') || el;
      if (rootEditable && rootEditable.contains?.(range.commonAncestorContainer)) {
        lastSelectionRange = range.cloneRange();
        lastSelectionElement = el;
      }
    }
  }

  // Track focused element (including open Shadow DOM)
  document.addEventListener('focusin', (e) => {
    const target = getEventTarget(e);
    if (isSensitiveField(target) || !isSiteAllowed()) {
      activeElement = null;
      lastSelectionRange = null;
      lastSelectionElement = null;
      resetKeyTracking();
      return;
    }
    if (isEditable(target)) {
      activeElement = target;
      resetKeyTracking();
      if (isContentEditableElement(target)) {
        saveCurrentSelection(target);
      } else {
        lastSelectionRange = null;
        lastSelectionElement = null;
      }
    }
  });

  // Track contenteditable selection changes
  document.addEventListener('selectionchange', () => saveCurrentSelection());
  document.addEventListener('keyup', () => saveCurrentSelection());
  document.addEventListener('pointerup', () => saveCurrentSelection());

  // Clear keybuffer when pointer/mouse clicks anywhere to prevent stale trigger sequences
  document.addEventListener('pointerdown', () => {
    resetKeyTracking();
  });

  function isEditable(el) {
    if (!el) return false;
    if (isSensitiveField(el)) return false;
    const tagName = el.tagName ? el.tagName.toLowerCase() : '';
    return (
      tagName === 'input' ||
      tagName === 'textarea' ||
      isContentEditableElement(el)
    );
  }

  let isExpanding = false;
  let suppressTriggerKey = null;
  let suppressTimeout = null;

  function clearTriggerKeySuppression() {
    suppressTriggerKey = null;
    clearTimeout(suppressTimeout);
    suppressTimeout = null;
  }

  function setTriggerKeySuppression(key) {
    suppressTriggerKey = key;
    clearTimeout(suppressTimeout);
    suppressTimeout = setTimeout(() => {
      suppressTriggerKey = null;
    }, 150);
  }

  // Intercept beforeinput in capture phase so neither the browser nor rich-text editors insert the trigger character
  window.addEventListener('beforeinput', (e) => {
    if (suppressTriggerKey !== null && e.data === suppressTriggerKey) {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();
      clearTriggerKeySuppression();
    }
  }, true);

  // Intercept legacy keypress in capture phase
  window.addEventListener('keypress', (e) => {
    if (suppressTriggerKey !== null && e.key === suppressTriggerKey) {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();
    }
  }, true);

  // Intercept keyup in capture phase
  window.addEventListener('keyup', (e) => {
    if (suppressTriggerKey !== null && e.key === suppressTriggerKey) {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();
      clearTriggerKeySuppression();
    }
  }, true);

  // Find enabled snippet matching the end of the key buffer
  function findMatchingSnippet(buffer) {
    if (!buffer || cachedSettings.paused) return null;
    const enabledKeywords = cachedSnippets
      .filter(s => s.enabled && s.trigger_type === 'keyword' && s.keyword)
      .sort((a, b) => b.keyword.length - a.keyword.length); // Longest match first

    for (const snippet of enabledKeywords) {
      const kw = snippet.keyword;
      let matched = false;

      if (cachedSettings.case_sensitive) {
        matched = buffer.endsWith(kw);
      } else {
        matched = buffer.toLowerCase().endsWith(kw.toLowerCase());
      }

      if (matched) {
        if (snippet.word_boundary) {
          const prefixIdx = buffer.length - kw.length;
          if (prefixIdx > 0 && /[\p{L}\p{N}_]/u.test(buffer[prefixIdx - 1])) {
            continue;
          }
        }
        return snippet;
      }
    }
    return null;
  }

  // Monitor keydown events in capture phase to intercept keystrokes before any web app editor processes them
  window.addEventListener('keydown', (e) => {
    clearTriggerKeySuppression();
    if (cachedSettings.paused || isExpanding) return;
    if (!isSiteAllowed()) {
      resetKeyTracking();
      return;
    }
    const el = getEventTarget(e);
    if (isSensitiveField(el) || !isEditable(el)) {
      resetKeyTracking();
      return;
    }

    activeElement = el;

    if (e.key === 'Backspace') {
      keyBuffer = keyBuffer.slice(0, -1);
      typedSinceReset = Math.max(0, typedSinceReset - 1);
      return;
    }

    if (
      e.key === 'Escape' ||
      e.key === 'Tab' ||
      e.key === 'Enter' ||
      e.key === 'ArrowLeft' ||
      e.key === 'ArrowRight' ||
      e.key === 'ArrowUp' ||
      e.key === 'ArrowDown' ||
      e.key === 'Home' ||
      e.key === 'End'
    ) {
      resetKeyTracking();
      return;
    }

    if (e.isComposing) return;

    if (e.key.length === 1 && !e.ctrlKey && !e.altKey && !e.metaKey) {
      const nextBuffer = (keyBuffer + e.key).slice(-100);
      const matchedSnippet = findMatchingSnippet(nextBuffer);

      if (matchedSnippet) {
        // Prevent the trigger key from being natively inserted into the element
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();

        setTriggerKeySuppression(e.key);

        const typedBeforeTrigger = typedSinceReset;
        resetKeyTracking();
        expandSnippetInElement(
          el,
          matchedSnippet.keyword,
          matchedSnippet.expansion_text,
          matchedSnippet.label,
          true,
          matchedSnippet,
          typedBeforeTrigger
        );
        return;
      }

      keyBuffer = nextBuffer;
      typedSinceReset += 1;
    }
  }, true);

  function computeMatchLen(textBefore, keyword, isKeydownTrigger, typedCharsCount) {
    if (!keyword) return 0;
    let matchLen = isKeydownTrigger ? Math.max(0, keyword.length - 1) : keyword.length;

    if (typeof textBefore === 'string') {
      const prefix = keyword.slice(0, -1);
      const matchesExact = (s) => textBefore.endsWith(s);
      const matchesInsensitive = (s) => !cachedSettings.case_sensitive && textBefore.toLowerCase().endsWith(s.toLowerCase());

      if (matchesExact(keyword) || matchesInsensitive(keyword)) {
        matchLen = keyword.length;
      } else if (matchesExact(prefix) || matchesInsensitive(prefix)) {
        matchLen = keyword.length - 1;
      }
    }

    if (isKeydownTrigger) {
      matchLen = Math.min(matchLen, Math.max(0, typedCharsCount));
    }
    return matchLen;
  }

  function saveElementSelection(el) {
    const tagName = el.tagName ? el.tagName.toLowerCase() : '';
    if (tagName === 'input' || tagName === 'textarea') {
      return {
        type: 'input',
        start: el.selectionStart,
        end: el.selectionEnd
      };
    }
    if (isContentEditableElement(el) && typeof window.getSelection === 'function') {
      const sel = window.getSelection();
      if (sel && sel.rangeCount > 0) {
        return { type: 'range', range: sel.getRangeAt(0).cloneRange() };
      }
      if (lastSelectionRange) {
        return { type: 'range', range: lastSelectionRange.cloneRange() };
      }
    }
    return null;
  }

  function restoreElementSelection(el, savedSelection) {
    if (!el) return;
    if (typeof el.focus === 'function') {
      el.focus();
    }
    if (!savedSelection) return;
    if (savedSelection.type === 'input') {
      if (typeof savedSelection.start === 'number' && typeof savedSelection.end === 'number') {
        try {
          el.setSelectionRange(savedSelection.start, savedSelection.end);
        } catch (e) {}
      }
    } else if (savedSelection.type === 'range' && typeof window.getSelection === 'function') {
      const sel = window.getSelection();
      if (sel) {
        try {
          sel.removeAllRanges();
          sel.addRange(savedSelection.range);
        } catch (e) {}
      }
    }
  }

  async function expandSnippetInElement(
    el,
    keyword,
    expansionText,
    label,
    isKeydownTrigger = false,
    snippet = null,
    typedCharsCount = 0
  ) {
    if (isExpanding) return false;
    if (isSensitiveField(el)) {
      showToast('Expansion declined: sensitive/password field');
      return false;
    }
    isExpanding = true;

    try {
      const hasClipboard = expansionText?.includes('{{clipboard}}');
      if (hasClipboard) {
        // Enforce per-snippet clipboard permission flag
        if (snippet && !snippet.read_clipboard) {
          showToast(`Clipboard blocked: snippet "${label || keyword}" lacks clipboard permission`);
          return false;
        }

        // Warn or require confirmation before expanding clipboard on sites
        if (cachedSettings.confirm_clipboard !== false) {
          const savedSelection = saveElementSelection(el);
          const host = window.location.hostname || 'this site';
          const allowed = window.confirm(
            `FlitKey Security Warning:\nSnippet "${label || keyword}" wants to insert your system clipboard contents into ${host}.\n\nAllow clipboard insertion?`
          );
          if (!allowed) {
            showToast('Clipboard expansion cancelled');
            return false;
          }
          restoreElementSelection(el, savedSelection);
        }
      }

      let renderedText = '';
      let cursorIndex = -1;

      if (FlitKeyPlaceholders.renderSync && !hasClipboard) {
        ({ renderedText, cursorIndex } = FlitKeyPlaceholders.renderSync(expansionText));
      } else {
        const renderResult = await FlitKeyPlaceholders.render(expansionText, {
          allowClipboard: Boolean(!snippet || snippet.read_clipboard)
        });
        renderedText = renderResult.renderedText;
        cursorIndex = renderResult.cursorIndex;
        if (renderResult.clipboardBlocked) {
          showToast('Clipboard blocked: snippet lacks permission');
          return false;
        }
      }

      const tagName = el.tagName ? el.tagName.toLowerCase() : '';
      let inserted = false;

      if (tagName === 'input' || tagName === 'textarea') {
        const start = el.selectionStart || 0;
        const end = el.selectionEnd || 0;
        const val = el.value || '';

        // Dynamically detect how much of the keyword actually exists in the element before cursor
        const textBefore = val.substring(0, start);
        const matchLen = computeMatchLen(textBefore, keyword, isKeydownTrigger, typedCharsCount);

        const replaceStart = Math.max(0, start - matchLen);
        const before = val.substring(0, replaceStart);
        const after = val.substring(end);

        // Enforce maxlength constraint: never remove or bypass maxlength
        const maxLenAttr = el.getAttribute?.('maxlength');
        const maxLen = (maxLenAttr !== null && maxLenAttr !== '') ? parseInt(maxLenAttr, 10) : -1;
        if (maxLen >= 0) {
          const totalLength = before.length + renderedText.length + after.length;
          if (totalLength > maxLen) {
            showToast(`Expansion declined: exceeds maximum length (${maxLen} characters)`);
            return false;
          }
        }

        // Try inserting with document.execCommand first (preserves native undo stack)
        try {
          if (typeof el.focus === 'function') el.focus();
          if (typeof el.setSelectionRange === 'function') el.setSelectionRange(replaceStart, end);
          inserted = typeof document.execCommand === 'function'
            ? document.execCommand('insertText', false, renderedText)
            : false;
        } catch (e) {
          inserted = false;
        }

        if (!inserted) {
          // Fallback: direct assignment with support for framework prototype setters
          const proto = Object.getPrototypeOf(el);
          const protoDesc = Object.getOwnPropertyDescriptor(proto, 'value');
          if (protoDesc && protoDesc.set) {
            protoDesc.set.call(el, before + renderedText + after);
          } else {
            el.value = before + renderedText + after;
          }

          let newCursorPos = replaceStart + renderedText.length;
          if (cursorIndex !== -1) {
            newCursorPos = replaceStart + cursorIndex;
          }

          try {
            if (typeof el.setSelectionRange === 'function') {
              el.setSelectionRange(newCursorPos, newCursorPos);
            }
          } catch (e) {
            // Ignore for input types that don't support selection range (e.g. email, number)
          }

          // Trigger standard input/change events for framework compatibility (React/Vue/Angular)
          el.dispatchEvent(new Event('beforeinput', { bubbles: true, cancelable: true }));
          el.dispatchEvent(new Event('input', { bubbles: true }));
          el.dispatchEvent(new Event('change', { bubbles: true }));
          inserted = true;
        } else if (cursorIndex !== -1) {
          const customPos = replaceStart + cursorIndex;
          try {
            if (typeof el.setSelectionRange === 'function') {
              el.setSelectionRange(customPos, customPos);
            }
          } catch (e) {}
        }
      } else if (isContentEditableElement(el)) {
        // Robust ContentEditable insertion
        const sel = typeof window.getSelection === 'function' ? window.getSelection() : null;
        const hadActiveSelection = Boolean(sel && sel.rangeCount > 0);
        if (typeof el.focus === 'function') {
          el.focus();
        }
        if (sel && (!hadActiveSelection || sel.rangeCount === 0) && lastSelectionRange) {
          const rootEditable = el.closest?.('[contenteditable="true"]') || el;
          const ancestor = lastSelectionRange.commonAncestorContainer;
          if (!rootEditable.contains || rootEditable.contains(ancestor)) {
            try {
              sel.removeAllRanges();
              sel.addRange(lastSelectionRange.cloneRange());
            } catch (e) {}
          }
        }

        if (sel && sel.rangeCount > 0) {
          const range = sel.getRangeAt(0);
          const textBefore = (range.startContainer && range.startContainer.nodeType === Node.TEXT_NODE)
            ? range.startContainer.nodeValue.slice(0, range.startOffset)
            : null;
          const matchLen = computeMatchLen(textBefore, keyword, isKeydownTrigger, typedCharsCount);

          // Delete the typed keyword sequence
          for (let i = 0; i < matchLen; i++) {
            if (typeof document.execCommand === 'function') {
              document.execCommand('delete', false, null);
            }
          }

          try {
            // Primary method: native execCommand insertion preserves paragraph structure and doesn't split lines
            inserted = typeof document.execCommand === 'function'
              ? document.execCommand('insertText', false, renderedText)
              : false;
            if (inserted && cursorIndex !== -1) {
              const moveBack = renderedText.length - cursorIndex;
              for (let i = 0; i < moveBack; i++) {
                sel.modify('move', 'backward', 'character');
              }
            }
          } catch (e) {
            inserted = false;
          }

          if (!inserted) {
            // Safe DOM Range fallback with clean text node boundary positioning
            try {
              const currentRange = window.getSelection().getRangeAt(0);
              currentRange.deleteContents();

              const fragment = document.createDocumentFragment();
              const lines = renderedText.split('\n');
              let cursorTargetNode = null;
              let cursorTargetOffset = 0;
              let charCounter = 0;

              lines.forEach((line, idx) => {
                if (idx > 0) {
                  fragment.appendChild(document.createElement('br'));
                  charCounter += 1;
                }
                if (line.length > 0) {
                  const textNode = document.createTextNode(line);
                  fragment.appendChild(textNode);

                  if (cursorIndex !== -1 && !cursorTargetNode) {
                    if (charCounter + line.length >= cursorIndex) {
                      cursorTargetNode = textNode;
                      cursorTargetOffset = cursorIndex - charCounter;
                    }
                  }
                  charCounter += line.length;
                }
              });

              const lastNode = fragment.lastChild;
              currentRange.insertNode(fragment);

              if (cursorTargetNode) {
                currentRange.setStart(cursorTargetNode, cursorTargetOffset);
                currentRange.setEnd(cursorTargetNode, cursorTargetOffset);
              } else if (lastNode) {
                // Place cursor INSIDE the text node at the end, not after it, so it does not start a new paragraph
                if (lastNode.nodeType === Node.TEXT_NODE) {
                  currentRange.setStart(lastNode, lastNode.nodeValue.length);
                  currentRange.setEnd(lastNode, lastNode.nodeValue.length);
                } else {
                  currentRange.setStartAfter(lastNode);
                  currentRange.setEndAfter(lastNode);
                }
              }

              sel.removeAllRanges();
              sel.addRange(currentRange);
              inserted = true;
            } catch (err) {
              console.warn('FlitKey DOM Range insertion fallback:', err);
            }
          }

          if (inserted) {
            el.dispatchEvent(new Event('input', { bubbles: true }));
            saveCurrentSelection(el);
          }
        }
      }

      if (!inserted) {
        return false;
      }

      if (cachedSettings.show_toast) {
        showToast(`Expanded: ${label || keyword}`);
      }
      return true;
    } finally {
      isExpanding = false;
    }
  }

  // Listen for direct insertion messages from popup/background
  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message.action === 'INSERT_SNIPPET') {
      if (!isSiteAllowed()) {
        showToast('FlitKey is disabled on this site');
        sendResponse({ success: false, error: 'Site disabled' });
        return true;
      }
      const targetEl = (activeElement && activeElement.isConnected !== false)
        ? activeElement
        : getDeepActiveElement();
      if (isSensitiveField(targetEl)) {
        showToast('Expansion declined: sensitive/password field');
        sendResponse({ success: false, error: 'Target is a sensitive field' });
        return true;
      }
      if (isEditable(targetEl)) {
        (async () => {
          const snippetObj = message.snippet || {
            expansion_text: message.snippetText,
            read_clipboard: Boolean(message.read_clipboard)
          };
          const inserted = await expandSnippetInElement(
            targetEl,
            '',
            message.snippetText,
            'FlitKey Quick Insert',
            false,
            snippetObj
          );
          sendResponse(
            inserted
              ? { success: true }
              : { success: false, error: 'Failed to insert snippet at current cursor position' }
          );
        })();
        return true;
      } else {
        // Fallback: Copy to clipboard if no editable element is focused
        (async () => {
          const { renderedText, clipboardBlocked } = await FlitKeyPlaceholders.render(message.snippetText, {
            allowClipboard: Boolean(message.read_clipboard)
          });
          if (clipboardBlocked) {
            showToast('Clipboard blocked: snippet lacks permission');
            sendResponse({ success: false, error: 'Clipboard blocked' });
            return;
          }
          try {
            await navigator.clipboard.writeText(renderedText);
            showToast('Snippet copied to clipboard!');
            sendResponse({ success: true, copied: true });
          } catch (err) {
            showToast('Failed to copy snippet to clipboard');
            sendResponse({ success: false, error: err.message });
          }
        })();
        return true;
      }
    }
  });

  // UI Toast Notification
  function showToast(text) {
    let toast = document.getElementById('flitkey-toast');
    if (!toast) {
      toast = document.createElement('div');
      toast.id = 'flitkey-toast';
      toast.style.cssText = `
        position: fixed;
        bottom: 24px;
        right: 24px;
        background: #102a43;
        color: #ffffff;
        padding: 10px 16px;
        border-radius: 8px;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        font-size: 13px;
        font-weight: 500;
        box-shadow: 0 4px 16px rgba(0, 0, 0, 0.2);
        z-index: 2147483647;
        transition: opacity 0.3s ease, transform 0.3s ease;
        opacity: 0;
        transform: translateY(10px);
        pointer-events: none;
      `;
      document.body.appendChild(toast);
    }

    toast.textContent = text;
    toast.style.opacity = '1';
    toast.style.transform = 'translateY(0)';

    clearTimeout(toast._timeout);
    toast._timeout = setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(10px)';
    }, 2500);
  }
})();
