/**
 * FlitKey Placeholders Engine
 * Render dynamic tokens: {{date}}, {{time}}, {{datetime}}, {{clipboard}}, {{cursor}}
 */

const FlitKeyPlaceholders = {
  formatDate(date = new Date()) {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, '0');
    const day = String(date.getDate()).padStart(2, '0');
    return `${year}-${month}-${day}`;
  },

  formatTime(date = new Date()) {
    const hours = String(date.getHours()).padStart(2, '0');
    const minutes = String(date.getMinutes()).padStart(2, '0');
    return `${hours}:${minutes}`;
  },

  formatDateTime(date = new Date()) {
    return `${this.formatDate(date)} ${this.formatTime(date)}`;
  },

  async getClipboardText() {
    try {
      if (navigator.clipboard && navigator.clipboard.readText) {
        return (await navigator.clipboard.readText()) || '';
      }
    } catch (e) {
      console.warn('FlitKey: Clipboard read access not available or denied:', e);
    }
    return '';
  },

  _replaceDateTime(text) {
    const now = new Date();
    return text
      .replaceAll('{{date}}', this.formatDate(now))
      .replaceAll('{{time}}', this.formatTime(now))
      .replaceAll('{{datetime}}', this.formatDateTime(now));
  },

  _resolveCursor(text) {
    let cursorIndex = -1;
    if (text.includes('{{cursor}}')) {
      cursorIndex = text.indexOf('{{cursor}}');
      text = text.replaceAll('{{cursor}}', '');
    }
    return { renderedText: text, cursorIndex };
  },

  /**
   * Renders placeholders synchronously (for tokens that don't need async API).
   * Returns object { renderedText, cursorIndex }
   */
  renderSync(expansionText) {
    if (!expansionText) return { renderedText: '', cursorIndex: -1 };

    const text = this._replaceDateTime(expansionText);
    return this._resolveCursor(text);
  },

  hasClipboard(text) {
    return typeof text === 'string' && text.includes('{{clipboard}}');
  },

  /**
   * Renders placeholders in expansionText.
   * Returns object { renderedText, cursorIndex, clipboardBlocked }
   * cursorIndex is relative to the start of renderedText, or -1 if {{cursor}} is not present.
   */
  async render(expansionText, options = {}) {
    if (!expansionText) return { renderedText: '', cursorIndex: -1 };

    if (!expansionText.includes('{{clipboard}}')) {
      return this.renderSync(expansionText);
    }

    let text = this._replaceDateTime(expansionText);

    // Enforce per-snippet clipboard permission flag
    if (!options.allowClipboard) {
      text = text.replaceAll('{{clipboard}}', '');
      const { renderedText, cursorIndex } = this._resolveCursor(text);
      return {
        renderedText,
        cursorIndex,
        clipboardBlocked: true
      };
    }

    const clip = await this.getClipboardText();
    text = text.replaceAll('{{clipboard}}', clip);
    const { renderedText, cursorIndex } = this._resolveCursor(text);

    return { renderedText, cursorIndex, clipboardBlocked: false };
  }
};

if (typeof module !== 'undefined' && module.exports) {
  module.exports = FlitKeyPlaceholders;
}
