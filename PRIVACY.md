# FlitKey privacy notice

**Status:** draft for legal review. This notice describes the current open-source desktop application and is not legal advice.

## What FlitKey processes

FlitKey stores snippets, triggers, and settings locally on the device. It does not create an account, send snippets to a FlitKey server, or include telemetry in this repository. The optional `{{clipboard}}` placeholder reads the operating-system clipboard only when the user expands a snippet containing that placeholder; the value is held in memory for that operation and is not persisted by FlitKey. In the browser extension, clipboard-enabled snippets are disabled by default and require explicit user authorization.

### Global input threat model & sensitive context guards

On X11 and Windows, FlitKey observes keyboard events locally to detect enabled triggers. FlitKey implements the following defense-in-depth security controls:
- **Ephemeral ring buffer**: Only trailing characters needed to match triggers (up to 100 characters) are held in memory. Events are never recorded to a keystroke history, persisted to disk, or sent over a network. The buffer is immediately cleared on navigation keys (Arrows, Tab, Enter, Escape), mouse clicks, and window focus changes.
- **Sensitive field & control detection**:
  - On Windows, FlitKey inspects focused controls via `GetGUIThreadInfo`, testing for `EM_GETPASSWORDCHAR` and `ES_PASSWORD`. Keystrokes inside password fields are completely ignored and never buffered. FlitKey also detects the Windows Secure Desktop (UAC elevation / Windows Logon) via `OpenInputDesktop`.
  - On Linux (X11), FlitKey inspects active window classes, titles, and process names, automatically ignoring keystrokes inside sensitive authentication tools (e.g. `pinentry`, `polkit`, `ssh-askpass`, password managers).
  - On Wayland, the compositor blocks global keystroke capture by design; FlitKey uses on-demand Quick Insert without monitoring background keystrokes.
- **Credential pause hotkey (`Ctrl+Alt+P`)**: Users can press `Ctrl+Alt+P` globally at any time to immediately suspend all input interception before typing passwords, MFA tokens, or sensitive data.
- **Default application exclusions**: Password managers (1Password, Bitwarden, KeePassXC), authentication dialogs, remote desktop sessions, and administrative shells are excluded by default.
- **Browser extension protections**: Content scripts explicitly reject `input[type=password]`, sensitive `autocomplete` tokens (`current-password`, `new-password`, `one-time-code`, credit cards), and sensitive financial/identity domains. Client-side `maxlength` attributes are strictly respected and never removed.

## User controls

The configuration file can be exported with `text_expander.config.export_state()` and deleted with `text_expander.config.delete_state()` (or from the **Data** menu and system tray via **Export data…** / **Delete all data…**, which also removes pre-import backup snapshots and disables login autostart). Local configuration files and directories are protected by strict permissions (`0700`/`0600` on POSIX, explicit user-only DACLs via `icacls` on Windows). Users can also remove the FlitKey configuration directory using their operating system file tools. The application does not provide a hosted account portal, so access, deletion, and portability requests for local data are performed on the device.

## Retention and sharing

Data remains on the device until the user deletes it. FlitKey has no network sharing path in the current repository. Distribution services, operating-system components, or future hosted features may have separate privacy terms and must be added to the data inventory before release.

## Regulated data

Do not enter protected health information, payment-card data, secrets, or other regulated information unless your organization has completed its own risk assessment and approved the device, operating system, deployment, and support process. A local-only application is not automatically HIPAA, GDPR, CCPA, SOC, or FSQS compliant.

## Contact and changes

Before production publication, the legal entity must add a privacy contact, applicable controller/processor role, legal bases, jurisdictional disclosures, and an effective date. Review this notice whenever a network, account, synchronization, analytics, crash-reporting, or support feature is added.
