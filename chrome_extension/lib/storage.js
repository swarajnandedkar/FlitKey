/**
 * FlitKey Storage Manager using chrome.storage.local
 */

const DEFAULT_SNIPPETS = [
  {
    id: 'default-1',
    label: 'Current Date',
    trigger_type: 'keyword',
    keyword: '!date',
    hotkey: '',
    expansion_text: '{{date}}',
    enabled: true
  },
  {
    id: 'default-2',
    label: 'Current Time',
    trigger_type: 'keyword',
    keyword: '!time',
    hotkey: '',
    expansion_text: '{{time}}',
    enabled: true
  },
  {
    id: 'default-3',
    label: 'Meeting Notes Template',
    trigger_type: 'keyword',
    keyword: '!meeting',
    hotkey: '',
    expansion_text: '## Meeting Notes - {{datetime}}\n\nAttendees:\n- {{cursor}}\n\nAgenda:\n1. \n\nAction Items:\n- ',
    enabled: true
  },
  {
    id: 'default-4',
    label: 'Quick Email Signoff',
    trigger_type: 'keyword',
    keyword: '!ty',
    hotkey: '',
    expansion_text: 'Thank you and best regards,\n{{cursor}}',
    enabled: true
  },
  {
    id: 'default-5',
    label: 'Insert Clipboard (Disabled by default)',
    trigger_type: 'keyword',
    keyword: '!clip',
    hotkey: '',
    expansion_text: '{{clipboard}}',
    enabled: false,
    read_clipboard: true
  }
];

const DEFAULT_SENSITIVE_DOMAINS = [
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

const DEFAULT_SETTINGS = {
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

const FlitKeyStorage = {
  DEFAULT_SENSITIVE_DOMAINS,
  DEFAULT_SETTINGS,

  isDomainAllowed(hostnameOrUrl, settings = {}) {
    if (!hostnameOrUrl) return true;
    let hostname = hostnameOrUrl;
    try {
      if (hostnameOrUrl.includes('://')) {
        hostname = new URL(hostnameOrUrl).hostname;
      }
    } catch (e) {}
    hostname = hostname.toLowerCase().trim();

    const siteMode = settings.site_mode || 'denylist';
    const disabledList = Array.isArray(settings.disabled_domains) ? settings.disabled_domains : [];
    const enabledList = Array.isArray(settings.enabled_domains) ? settings.enabled_domains : [];

    const matchesList = (list) => list.some(item => {
      const lower = item.toLowerCase().trim();
      return hostname === lower || hostname.endsWith('.' + lower);
    });

    if (siteMode === 'allowlist') {
      return matchesList(enabledList);
    }

    if (matchesList(enabledList)) return true;
    if (matchesList(disabledList)) return false;
    if (!settings.disabled_domains_customized && matchesList(DEFAULT_SENSITIVE_DOMAINS)) return false;

    return true;
  },

  isSensitiveDomain(hostnameOrUrl) {
    if (!hostnameOrUrl) return false;
    let hostname = hostnameOrUrl;
    try {
      if (hostnameOrUrl.includes('://')) {
        hostname = new URL(hostnameOrUrl).hostname;
      }
    } catch (e) {}
    hostname = hostname.toLowerCase().trim();
    return DEFAULT_SENSITIVE_DOMAINS.some(d => hostname === d || hostname.endsWith('.' + d));
  },

  async getState() {
    return new Promise((resolve) => {
      chrome.storage.local.get(['snippets', 'settings'], (result) => {
        let snippets = result.snippets;
        let settings = result.settings;

        if (!snippets || !Array.isArray(snippets)) {
          snippets = DEFAULT_SNIPPETS;
          chrome.storage.local.set({ snippets });
        }
        if (!settings || typeof settings !== 'object') {
          settings = DEFAULT_SETTINGS;
          chrome.storage.local.set({ settings });
        }

        resolve({ snippets, settings: { ...DEFAULT_SETTINGS, ...settings } });
      });
    });
  },

  async saveSnippets(snippets) {
    return new Promise((resolve) => {
      chrome.storage.local.set({ snippets }, () => {
        resolve(snippets);
      });
    });
  },

  async saveSettings(settings) {
    return new Promise((resolve) => {
      chrome.storage.local.set({ settings }, () => {
        resolve(settings);
      });
    });
  },

  async saveState(snippets, settings) {
    return new Promise((resolve) => {
      chrome.storage.local.set({ snippets, settings }, () => {
        resolve();
      });
    });
  },

  generateId() {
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
};

if (typeof module !== 'undefined' && module.exports) {
  module.exports = FlitKeyStorage;
}
