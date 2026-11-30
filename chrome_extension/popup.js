/**
 * FlitKey Popup Controller
 */

document.addEventListener('DOMContentLoaded', async () => {
  let snippets = [];
  let settings = {};
  let editingId = null;

  const searchInput = document.getElementById('search-input');
  const snippetList = document.getElementById('snippet-list');
  const btnPause = document.getElementById('btn-pause');
  const btnAdd = document.getElementById('btn-add');
  const btnOptions = document.getElementById('btn-options');

  const siteIndicator = document.getElementById('site-indicator');
  const siteDomain = document.getElementById('site-domain');
  const siteBadge = document.getElementById('site-badge');
  const btnToggleSite = document.getElementById('btn-toggle-site');
  const popupError = document.getElementById('popup-error');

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

  function showPopupError(message) {
    if (popupError) {
      popupError.textContent = message;
      popupError.style.display = 'block';
    } else {
      alert(message);
    }
  }

  function clearPopupError() {
    if (popupError) {
      popupError.textContent = '';
      popupError.style.display = 'none';
    }
  }

  let currentHostname = '';

  async function checkCurrentTabSite() {
    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (tab && tab.url) {
        try {
          const u = new URL(tab.url);
          if (u.protocol.startsWith('http')) {
            currentHostname = u.hostname;
          } else {
            currentHostname = '';
          }
        } catch (e) {
          currentHostname = '';
        }
      }
    } catch (e) {}
    updateSiteUI();
  }

  function updateSiteUI() {
    const siteBar = document.getElementById('site-security-bar');
    if (!siteBar) return;
    if (!currentHostname) {
      siteBar.style.display = 'none';
      return;
    }
    siteBar.style.display = 'flex';
    siteDomain.textContent = currentHostname;

    const isSensitive = FlitKeyStorage.isSensitiveDomain(currentHostname);
    siteBadge.style.display = isSensitive ? 'inline-block' : 'none';

    const isAllowed = FlitKeyStorage.isDomainAllowed(currentHostname, settings);
    if (isAllowed) {
      siteIndicator.style.background = '#22c55e';
      btnToggleSite.textContent = 'Disable on site';
      btnToggleSite.style.color = '#dc2626';
    } else {
      siteIndicator.style.background = '#ef4444';
      btnToggleSite.textContent = 'Enable on site';
      btnToggleSite.style.color = '#16a34a';
    }
  }

  btnToggleSite.addEventListener('click', async () => {
    if (!currentHostname) return;
    const isAllowed = FlitKeyStorage.isDomainAllowed(currentHostname, settings);
    settings.disabled_domains = settings.disabled_domains || [];
    settings.enabled_domains = settings.enabled_domains || [];

    if (isAllowed) {
      if (!settings.disabled_domains.includes(currentHostname)) {
        settings.disabled_domains.push(currentHostname);
      }
      settings.enabled_domains = settings.enabled_domains.filter(d => d !== currentHostname);
    } else {
      if (!settings.enabled_domains.includes(currentHostname)) {
        settings.enabled_domains.push(currentHostname);
      }
      settings.disabled_domains = settings.disabled_domains.filter(d => d !== currentHostname);
    }

    await FlitKeyStorage.saveSettings(settings);
    chrome.runtime.sendMessage({ action: 'SAVE_SETTINGS', settings });
    updateSiteUI();
  });

  async function refreshData() {
    const state = await FlitKeyStorage.getState();
    snippets = state.snippets || [];
    settings = state.settings || {};
    updatePauseUI();
    await checkCurrentTabSite();
    renderSnippets();
  }

  function updatePauseUI() {
    if (settings.paused) {
      btnPause.textContent = 'Resume';
      btnPause.style.background = '#e2e8f0';
      btnPause.style.color = '#475569';
    } else {
      btnPause.textContent = 'Pause';
      btnPause.style.background = '';
      btnPause.style.color = '';
    }
  }

  function renderSnippets() {
    const query = (searchInput.value || '').toLowerCase().trim();
    snippetList.innerHTML = '';

    const filtered = snippets.filter(s => {
      if (!query) return true;
      return (
        s.label.toLowerCase().includes(query) ||
        (s.keyword && s.keyword.toLowerCase().includes(query)) ||
        (s.expansion_text && s.expansion_text.toLowerCase().includes(query))
      );
    });

    if (filtered.length === 0) {
      snippetList.innerHTML = `
        <div class="empty-state">
          ${query ? 'No matching snippets found.' : 'No snippets configured yet. Click "+ Add" to create one.'}
        </div>
      `;
      return;
    }

    filtered.forEach(s => {
      const card = document.createElement('div');
      card.className = 'snippet-card';

      const triggerText = (s.trigger_type === 'keyword' && s.keyword) ? s.keyword : 'Quick Insert';

      card.innerHTML = `
        <div class="snippet-header">
          <span class="snippet-label">${escapeHtml(s.label)}</span>
          <span class="snippet-trigger">${escapeHtml(triggerText)}</span>
        </div>
        <div class="snippet-preview">${escapeHtml(s.expansion_text)}</div>
        <div class="snippet-actions">
          <label class="toggle-switch">
            <input type="checkbox" class="chk-enable" ${s.enabled ? 'checked' : ''}>
            <span>Enabled</span>
          </label>
          <div>
            <button class="btn btn-sm btn-insert" title="Insert into active input">Insert</button>
            <button class="btn btn-sm btn-edit" title="Edit Snippet">✏️</button>
            <button class="btn btn-sm btn-delete" title="Delete Snippet">🗑️</button>
          </div>
        </div>
      `;

      // Quick Insert click handler
      card.querySelector('.btn-insert').addEventListener('click', (e) => {
        e.stopPropagation();
        clearPopupError();
        chrome.runtime.sendMessage({
          action: 'INSERT_INTO_ACTIVE_TAB',
          snippetText: s.expansion_text,
          snippet: s,
          read_clipboard: Boolean(s.read_clipboard)
        }, (response) => {
          if (chrome.runtime.lastError) {
            showPopupError(chrome.runtime.lastError.message || 'Unable to insert snippet on this tab.');
            return;
          }
          if (!response || !response.success) {
            showPopupError((response && response.error) || 'Insertion is not supported on this tab.');
            return;
          }
          window.close();
        });
      });

      // Enable Toggle handler
      card.querySelector('.chk-enable').addEventListener('change', async (e) => {
        s.enabled = e.target.checked;
        await saveSnippetsState();
      });

      // Edit handler
      card.querySelector('.btn-edit').addEventListener('click', (e) => {
        e.stopPropagation();
        openModal(s);
      });

      // Delete handler
      card.querySelector('.btn-delete').addEventListener('click', async (e) => {
        e.stopPropagation();
        if (confirm(`Are you sure you want to delete "${s.label}"?`)) {
          snippets = snippets.filter(item => item.id !== s.id);
          await saveSnippetsState();
          renderSnippets();
        }
      });

      snippetList.appendChild(card);
    });
  }

  async function saveSnippetsState() {
    await FlitKeyStorage.saveSnippets(snippets);
    chrome.runtime.sendMessage({ action: 'SAVE_SNIPPETS', snippets });
  }

  // Search filter typing listener
  searchInput.addEventListener('input', () => {
    renderSnippets();
  });

  // Pause toggle button listener
  btnPause.addEventListener('click', async () => {
    settings.paused = !settings.paused;
    await FlitKeyStorage.saveSettings(settings);
    chrome.runtime.sendMessage({ action: 'SAVE_SETTINGS', settings });
    updatePauseUI();
  });

  // Open Full Manager Options Page
  btnOptions.addEventListener('click', () => {
    if (chrome.runtime.openOptionsPage) {
      chrome.runtime.openOptionsPage();
    } else {
      window.open(chrome.runtime.getURL('options.html'));
    }
  });

  // Modal Dialog Handlers
  btnAdd.addEventListener('click', () => {
    openModal(null);
  });

  function openModal(snippet = null) {
    clearPopupError();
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

    await saveSnippetsState();
    closeModal();
    renderSnippets();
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

  await refreshData();
});
