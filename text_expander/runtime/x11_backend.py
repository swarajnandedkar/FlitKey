from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import threading
import time
from uuid import uuid4

from ..models import CapabilityReport, Snippet, normalize_hotkey
from ..placeholders import collect_fields, render_placeholders
from ..platform import probe_binary
from .base import RuntimeBackend


class X11Backend(RuntimeBackend):
    _DETAIL_RE = re.compile(r"detail:\s+(\d+)")
    _KEYMAP_REFRESH_INTERVAL = 30.0

    # Keys that move the cursor or otherwise invalidate what's on screen,
    # mirroring the Windows backend's _BUFFER_RESET_VKS.
    _BUFFER_RESET_SYMBOLS = frozenset(
        {
            "Left",
            "Right",
            "Up",
            "Down",
            "Home",
            "End",
            "Prior",
            "Next",
            "Delete",
            "Escape",
            "KP_Left",
            "KP_Right",
            "KP_Up",
            "KP_Down",
            "KP_Home",
            "KP_End",
            "KP_Prior",
            "KP_Next",
            "KP_Delete",
            "KP_Begin",
        }
    )

    _TERMINAL_NAMES = frozenset(
        {
            "gnome-terminal",
            "gnome-terminal-server",
            "ptyxis",
            "konsole",
            "alacritty",
            "kitty",
            "wezterm-gui",
            "xterm",
            "uxterm",
            "rxvt",
            "urxvt",
            "tilix",
            "xfce4-terminal",
            "terminator",
            "foot",
            "st",
            "mate-terminal",
            "lxterminal",
            "qterminal",
            "tilda",
            "guake",
            "yakuake",
            "hyper",
            "tabby",
        }
    )

    _TERMINAL_CLASSES = frozenset(
        {
            "terminal",
            "konsole",
            "alacritty",
            "kitty",
            "wezterm",
            "xterm",
            "urxvt",
            "tilix",
            "terminator",
            "ptyxis",
            "qterminal",
            "tilda",
            "guake",
            "yakuake",
        }
    )

    def __init__(self) -> None:
        self.keymap = self._load_keymap()
        self.required_tools = {
            "xinput": probe_binary("xinput"),
            "xmodmap": probe_binary("xmodmap"),
            "xdotool": probe_binary("xdotool"),
        }
        self.has_clipboard_tool = probe_binary("xclip") or probe_binary("xsel")
        ready = all(self.required_tools.values())
        report = CapabilityReport(
            session_type="x11",
            backend_name="x11-native",
            typed_expansion_supported=ready,
            global_hotkeys_supported=ready,
            tray_supported=True,
            autostart_supported=True,
            status_message=(
                "X11 backend ready."
                if ready
                else "X11 detected, but required tools are missing: "
                + ", ".join(name for name, ok in self.required_tools.items() if not ok)
            ),
        )
        super().__init__(report)
        self._snippets: list[Snippet] = []
        self._case_sensitive = False
        self._process: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._buffer = ""
        self._pressed_keycodes: set[int] = set()
        self._caps_lock_on = False
        self._modifier_keycodes = self._detect_modifier_keycodes()
        self._suppress_until = 0.0
        # True while an expansion round-trip is in flight; prevents
        # keystrokes queued during injection from re-triggering the snippet.
        self._expanding = False
        # Keymap is rebuilt by the listener thread on layout change; readers
        # take a snapshot reference so they always see a consistent map.
        self._keymap_lock = threading.RLock()
        self._last_keymap_check = 0.0
        self._terminal_cache: dict[str, tuple[bool, float]] = {}
        self._last_active_win: tuple[str, bool, float] | None = None
        self._active_win_cache: tuple[str, str, float] = ("0", "", 0.0)

    def _load_keymap(self) -> dict[int, tuple[str, ...]]:
        try:
            result = subprocess.run(
                ["xmodmap", "-pke"],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        except (FileNotFoundError, subprocess.CalledProcessError):
            return {}

        mapping: dict[int, tuple[str, ...]] = {}
        for line in result.stdout.splitlines():
            if not line.startswith("keycode"):
                continue
            parts = line.split("=")
            if len(parts) != 2:
                continue
            keycode = int(parts[0].split()[1])
            symbols = parts[1].split()[:6]
            if not symbols:
                continue
            mapping[keycode] = tuple(symbols)
        return mapping

    def _detect_modifier_keycodes(self) -> dict[str, set[int]]:
        modifiers: dict[str, set[int]] = {
            "shift": set(),
            "ctrl": set(),
            "alt": set(),
            "super": set(),
            "altgr": set(),
            "caps": set(),
        }
        for keycode, symbols in self.keymap.items():
            if not symbols:
                continue
            primary = symbols[0]
            if primary.startswith("Shift"):
                modifiers["shift"].add(keycode)
            elif primary.startswith("Control"):
                modifiers["ctrl"].add(keycode)
            elif primary.startswith("Alt") or primary.startswith("Meta"):
                modifiers["alt"].add(keycode)
            elif primary.startswith("Super"):
                modifiers["super"].add(keycode)
            elif primary in ("ISO_Level3_Shift", "Mode_switch"):
                modifiers["altgr"].add(keycode)
            elif primary == "Caps_Lock":
                modifiers["caps"].add(keycode)
        return modifiers

    def _maybe_reload_keymap(self) -> None:
        """Re-run xmodmap if the keymap changed (layout switch, remap).

        Runs on interval or when encountering unmapped keycodes.
        Also rebuilds the modifier-keycode sets so hotkey detection tracks the new map.
        Debounced to avoid repeated subprocess flooding on rapid unmapped key events.
        """
        now = time.time()
        with self._keymap_lock:
            if now - self._last_keymap_check < 2.0:
                return
            self._last_keymap_check = now
        fresh = self._load_keymap()
        if not fresh:
            return
        with self._keymap_lock:
            if fresh == self.keymap:
                return
            self.keymap = fresh
            self._modifier_keycodes = self._detect_modifier_keycodes()
            # Buffer may contain characters decoded under the old layout.
            self._buffer = ""
        self.status_changed.emit("Keyboard layout changed; keymap refreshed.")

    def start(self, snippets: list[Snippet], case_sensitive: bool) -> None:
        with self._state_lock:
            self._snippets = list(snippets)
            self._case_sensitive = case_sensitive
        if not all(self.required_tools.values()):
            self.status_changed.emit(self.capability_report.status_message)
            return
        with self._state_lock:
            if self._running:
                return
            self._running = True
            self._process = subprocess.Popen(
                ["xinput", "test-xi2", "--root"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        self._thread = threading.Thread(target=self._read_events, daemon=True)
        self._thread.start()
        self.status_changed.emit(self.capability_report.status_message)

    def reload(self, snippets: list[Snippet], case_sensitive: bool) -> None:
        # Snippets are snapshotted under the lock by every handler, so a
        # running listener can pick up new data without being torn down —
        # no keystroke gap, no xinput respawn per edit.
        if self._is_running():
            with self._state_lock:
                self._snippets = list(snippets)
                self._case_sensitive = case_sensitive
            return
        self.stop()
        self.start(snippets, case_sensitive)

    def stop(self) -> None:
        with self._state_lock:
            self._running = False
            process = self._process
            self._process = None
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
        self._thread = None
        with self._state_lock:
            self._buffer = ""
            self._pressed_keycodes.clear()

    def can_inject_text(self) -> bool:
        return self.required_tools.get("xdotool", False)

    def _get_clipboard(self) -> str | None:
        if probe_binary("xclip"):
            try:
                res = subprocess.run(
                    ["xclip", "-selection", "clipboard", "-o"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=0.5,
                )
                if res.returncode == 0:
                    return res.stdout.decode("utf-8", errors="replace")
            except Exception:
                pass
        if probe_binary("xsel"):
            try:
                res = subprocess.run(
                    ["xsel", "--clipboard", "--output"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=0.5,
                )
                if res.returncode == 0:
                    return res.stdout.decode("utf-8", errors="replace")
            except Exception:
                pass
        return None

    def _set_clipboard(self, text: str) -> bool:
        encoded = text.encode("utf-8")
        if probe_binary("xclip"):
            try:
                res = subprocess.run(
                    ["xclip", "-selection", "clipboard"],
                    input=encoded,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=1.0,
                )
                if res.returncode == 0:
                    return True
            except Exception:
                pass
        if probe_binary("xsel"):
            try:
                res = subprocess.run(
                    ["xsel", "--clipboard", "--input"],
                    input=encoded,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=1.0,
                )
                if res.returncode == 0:
                    return True
            except Exception:
                pass
        return False

    def _is_terminal_window(self) -> bool:
        now = time.time()
        # Fast path: check cached result for active window within 1.0s TTL
        with self._state_lock:
            if self._last_active_win is not None:
                _, is_term, ts = self._last_active_win
                if now - ts < 1.0:
                    return is_term

        if not probe_binary("xdotool"):
            with self._state_lock:
                self._last_active_win = ("unknown", False, now)
            return False

        try:
            pid_res = subprocess.run(
                ["xdotool", "getactivewindow", "getwindowpid"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=0.3,
            )
            if pid_res.returncode == 0 and pid_res.stdout.strip().isdigit():
                pid = int(pid_res.stdout.strip())
                comm_path = Path(f"/proc/{pid}/comm")
                if comm_path.exists():
                    comm = comm_path.read_text(encoding="utf-8", errors="ignore").strip().lower()
                    if any(term in comm for term in self._TERMINAL_NAMES):
                        with self._state_lock:
                            self._last_active_win = (str(pid), True, now)
                        return True
        except Exception:
            pass

        try:
            win_res = subprocess.run(
                ["xdotool", "getactivewindow"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=0.3,
            )
            if win_res.returncode == 0 and win_res.stdout.strip().isdigit():
                win_id = win_res.stdout.strip()
                with self._state_lock:
                    cached = self._terminal_cache.get(win_id)
                if cached is not None:
                    is_term, ts = cached
                    if now - ts < 5.0:
                        with self._state_lock:
                            self._last_active_win = (win_id, is_term, now)
                        return is_term

                if probe_binary("xprop"):
                    prop_res = subprocess.run(
                        ["xprop", "-id", win_id, "WM_CLASS"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        timeout=0.3,
                    )
                    if prop_res.returncode == 0:
                        prop_lower = prop_res.stdout.lower()
                        is_term = any(term in prop_lower for term in self._TERMINAL_CLASSES)
                        with self._state_lock:
                            self._terminal_cache[win_id] = (is_term, now)
                            self._last_active_win = (win_id, is_term, now)
                        return is_term
        except Exception:
            pass

        with self._state_lock:
            self._last_active_win = ("unknown", False, now)
        return False

    def _active_window_name(self) -> str:
        now = time.time()
        with self._state_lock:
            win_id, name, ts = self._active_win_cache
            if now - ts < 1.0 and win_id != "0":
                return name

        if not probe_binary("xdotool"):
            return ""

        parts: list[str] = []
        current_win_id = "0"
        try:
            pid_res = subprocess.run(
                ["xdotool", "getactivewindow", "getwindowpid"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=0.3,
            )
            if pid_res.returncode == 0 and pid_res.stdout.strip().isdigit():
                pid = int(pid_res.stdout.strip())
                current_win_id = str(pid)
                comm_path = Path(f"/proc/{pid}/comm")
                if comm_path.exists():
                    comm = comm_path.read_text(encoding="utf-8", errors="ignore").strip()
                    if comm:
                        parts.append(comm)
        except Exception:
            pass

        try:
            win_res = subprocess.run(
                ["xdotool", "getactivewindow"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=0.3,
            )
            if win_res.returncode == 0 and win_res.stdout.strip().isdigit():
                wid = win_res.stdout.strip()
                if current_win_id == "0":
                    current_win_id = wid
                if probe_binary("xprop"):
                    prop_res = subprocess.run(
                        ["xprop", "-id", wid, "WM_CLASS"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        timeout=0.3,
                    )
                    if prop_res.returncode == 0:
                        parts.append(prop_res.stdout)
        except Exception:
            pass

        combined = " ".join(parts).strip()
        with self._state_lock:
            self._active_win_cache = (current_win_id, combined, now)
        return combined

    def inject_text(
        self, text: str, preserve_trailing_newline: bool = True, values: dict[str, str] | None = None
    ) -> bool:
        if not self.can_inject_text():
            return False
        with self._state_lock:
            self._suppress_until = time.time() + 1.0
        if "{{clipboard}}" in text and threading.current_thread() is not threading.main_thread():
            clipboard_text = self._get_clipboard() or ""
            try:
                rendered = render_placeholders(text, values, clipboard_text=clipboard_text)
            except TypeError:
                sentinel = f"\x00__FLITKEY_CLIP_{uuid4().hex}__\x00"
                masked = re.sub(r"\{\{clipboard(?::[^{}]*)?\}\}", lambda _: sentinel, text)
                rendered = render_placeholders(masked, values).replace(sentinel, clipboard_text)
        else:
            rendered = render_placeholders(text, values)
        rendered = rendered.replace("\r\n", "\n").replace("\r", "\n")
        if not preserve_trailing_newline:
            rendered = self._strip_single_trailing_newline(rendered)

        cursor_index = rendered.find("{{cursor}}")
        if cursor_index != -1:
            before_cursor = rendered[:cursor_index]
            after_cursor = rendered[cursor_index + len("{{cursor}}"):].replace("{{cursor}}", "")
            typed_text = before_cursor + after_cursor
            move_left = len(after_cursor)
        else:
            typed_text = rendered
            move_left = 0

        # Fast atomic clipboard injection: avoids slow character-by-character typing
        # and prevents chat/web text fields from submitting on paragraph newlines.
        if self._inject_via_clipboard(typed_text, move_left):
            return True

        # Fallback to simulated typing if clipboard tools are unavailable
        return self._inject_via_typing(typed_text, move_left)

    def _inject_via_clipboard(self, text: str, move_left: int = 0) -> bool:
        if not (probe_binary("xclip") or probe_binary("xsel")):
            return False

        if not text:
            return True

        old_clipboard = self._get_clipboard()

        if not self._set_clipboard(text):
            return False

        # Brief pause to ensure X11 clipboard ownership is settled
        time.sleep(0.02)

        is_terminal = self._is_terminal_window()
        paste_key = "ctrl+shift+v" if is_terminal else "ctrl+v"

        pasted = False
        try:
            subprocess.run(
                ["xdotool", "key", "--clearmodifiers", paste_key],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
            pasted = True
        except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            try:
                subprocess.run(
                    ["xdotool", "key", "--clearmodifiers", "Shift+Insert"],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.0,
                )
                pasted = True
            except Exception:
                pasted = False

        if not pasted:
            if old_clipboard is not None:
                self._set_clipboard(old_clipboard)
            return False

        # Allow target application (including Electron/Chromium/LibreOffice)
        # to finish reading X11 SelectionRequest before cursor moves or restore.
        time.sleep(0.15)

        if move_left > 0:
            try:
                subprocess.run(
                    ["xdotool", "key", "--clearmodifiers", "--repeat", str(move_left), "Left"],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.0,
                )
            except Exception:
                pass

        if old_clipboard is not None:
            self._set_clipboard(old_clipboard)

        return True

    def _inject_via_typing(self, text: str, move_left: int = 0) -> bool:
        try:
            # If text has multiple paragraphs/lines, never send Return keys.
            # Split by line and type line by line with Shift+Return to avoid early submit.
            lines = text.split("\n")
            for i, line in enumerate(lines):
                if line:
                    subprocess.run(
                        ["xdotool", "type", "--clearmodifiers", "--delay", "0", line],
                        check=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10.0,
                    )
                if i < len(lines) - 1:
                    # Use Shift+Return instead of plain Return so it creates a line break
                    # without submitting forms or sending chat messages
                    subprocess.run(
                        ["xdotool", "key", "--clearmodifiers", "Shift+Return"],
                        check=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=2.0,
                    )

            if move_left > 0:
                subprocess.run(
                    ["xdotool", "key", "--clearmodifiers", "--repeat", str(move_left), "Left"],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.0,
                )
        except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return False
        return True

    def _strip_single_trailing_newline(self, text: str) -> str:
        if text.endswith("\r\n"):
            return text[:-2]
        if text.endswith("\n") or text.endswith("\r"):
            return text[:-1]
        return text

    def _read_events(self) -> None:
        with self._state_lock:
            process = self._process
        if not process or not process.stdout:
            return
        stream = process.stdout
        current_event: str | None = None
        current_detail: int | None = None
        last_keymap_check = time.time()
        for line in stream:
            if not self._is_running():
                break
            # Periodically refresh the keymap so layout switches and
            # remaps are picked up without an app restart.
            if time.time() - last_keymap_check >= self._KEYMAP_REFRESH_INTERVAL:
                last_keymap_check = time.time()
                self._maybe_reload_keymap()

            stripped = line.strip()
            # EVENT type 4/5 are XI2 raw button press/release; a mouse click
            # moves the cursor, so the typed-text buffer is no longer valid.
            if stripped.startswith("EVENT type 4"):
                current_event = "button_press"
                current_detail = None
            elif stripped.startswith("EVENT type 5"):
                current_event = None
                current_detail = None
                with self._state_lock:
                    self._buffer = ""
                    self._last_active_win = None
                    self._active_win_cache = ("0", "", 0.0)
            elif stripped.startswith("EVENT type 13"):
                current_event = "raw_press"
                current_detail = None
            elif stripped.startswith("EVENT type 14"):
                current_event = "raw_release"
                current_detail = None
            elif current_event and stripped.startswith("detail:"):
                match = self._DETAIL_RE.search(stripped)
                if match:
                    current_detail = int(match.group(1))
                    if current_event == "raw_press":
                        self._handle_press(current_detail)
                    elif current_event == "raw_release":
                        self._handle_release(current_detail)
                    current_event = None
                    current_detail = None

        unexpected_exit = False
        with self._state_lock:
            if self._running:
                self._running = False
                if self._process is process:
                    self._process = None
                unexpected_exit = True
        if unexpected_exit:
            self.status_changed.emit("X11 keyboard listener stopped unexpectedly.")

    def _is_running(self) -> bool:
        with self._state_lock:
            return self._running and self._process is not None

    def _is_pause_hotkey_match(self, keycode: int) -> bool:
        key_name = self._hotkey_name_for_keycode(keycode)
        if not key_name:
            return False

        active_modifiers = []
        if self._pressed_keycodes & self._modifier_keycodes["ctrl"]:
            active_modifiers.append("Ctrl")
        if self._pressed_keycodes & self._modifier_keycodes["alt"]:
            active_modifiers.append("Alt")
        if self._pressed_keycodes & self._modifier_keycodes["shift"]:
            active_modifiers.append("Shift")
        if self._pressed_keycodes & self._modifier_keycodes["super"]:
            active_modifiers.append("Win")

        pressed = "+".join(active_modifiers + [key_name])
        return self._normalize_hotkey(pressed) == self._normalize_hotkey(self._pause_hotkey)

    def _is_sensitive_window(self) -> bool:
        win_name = self._active_window_name().lower()
        if not win_name:
            return False
        sensitive_patterns = (
            "pinentry",
            "polkit",
            "sudo",
            "gcr-prompter",
            "ssh-askpass",
            "ksshaskpass",
            "gnome-keyring",
            "kwallet",
            "1password",
            "keepass",
            "keepassxc",
            "bitwarden",
            "authenticator",
            "password",
            "passphrase",
            "credential",
            "authentication",
            "unlock",
        )
        return any(pattern in win_name for pattern in sensitive_patterns)

    def _has_command_modifier_pressed(self) -> bool:
        """Return True when Ctrl, Alt, or Super (excluding AltGr) is held."""
        command_keycodes = (
            self._modifier_keycodes.get("ctrl", set())
            | self._modifier_keycodes.get("alt", set())
            | self._modifier_keycodes.get("super", set())
        )
        return bool(self._pressed_keycodes & command_keycodes)

    def _handle_press(self, keycode: int) -> None:
        with self._state_lock:
            self._pressed_keycodes.add(keycode)
            if keycode in self._modifier_keycodes.get("caps", set()):
                self._caps_lock_on = not self._caps_lock_on
                return
            # Check pause hotkey first even when paused
            if self._is_pause_hotkey_match(keycode):
                self.toggle_pause()
                self._buffer = ""
                return

            if self._paused or self._expanding or time.time() < self._suppress_until:
                return
            has_exclusions = bool(self._excluded_apps)

        if has_exclusions and self.is_app_excluded(self._active_window_name()):
            with self._state_lock:
                self._buffer = ""
            return

        if self._is_sensitive_window():
            with self._state_lock:
                self._buffer = ""
            return

        with self._state_lock:
            if self._is_hotkey_match(keycode):
                return

            if self._has_command_modifier_pressed():
                self._buffer = ""
                self._last_active_win = None
                self._active_win_cache = ("0", "", 0.0)
                return

            # Navigation/clearing keys invalidate the on-screen text the buffer
            # is modelling, same as the Windows backend.
            symbol = self._resolve_symbol(keycode)
            if symbol in self._BUFFER_RESET_SYMBOLS:
                self._buffer = ""
                return

            text = self._symbol_to_char(symbol) if symbol else None
            if text is None:
                return
            if text == "\b":
                self._buffer = self._buffer[:-1]
                return
            if text in {"\n", "\t"}:
                self._buffer = ""
                return

            self._buffer = (self._buffer + text)[-100:]
        self._check_keyword_match()

    def _handle_release(self, keycode: int) -> None:
        with self._state_lock:
            self._pressed_keycodes.discard(keycode)

    def _is_hotkey_match(self, keycode: int) -> bool:
        key_name = self._hotkey_name_for_keycode(keycode)
        if not key_name:
            return False

        active_modifiers = []
        if self._pressed_keycodes & self._modifier_keycodes["ctrl"]:
            active_modifiers.append("Ctrl")
        if self._pressed_keycodes & self._modifier_keycodes["alt"]:
            active_modifiers.append("Alt")
        if self._pressed_keycodes & self._modifier_keycodes["shift"]:
            active_modifiers.append("Shift")
        if self._pressed_keycodes & self._modifier_keycodes["super"]:
            active_modifiers.append("Win")

        pressed = "+".join(active_modifiers + [key_name])
        for snippet in self._snippets:
            if not snippet.enabled or snippet.trigger_type != "hotkey" or not snippet.hotkey:
                continue
            if self._normalize_hotkey(snippet.hotkey) != self._normalize_hotkey(pressed):
                continue
            if collect_fields(snippet.expansion_text):
                self.fill_requested.emit(snippet.id, True)
            elif self.inject_text(snippet.expansion_text):
                self.snippet_triggered.emit(snippet.id)
            return True
        return False

    # Shared normalizer lives in models so duplicate detection and
    # trigger matching can never diverge.
    _normalize_hotkey = staticmethod(normalize_hotkey)

    def _hotkey_name_for_keycode(self, keycode: int) -> str | None:
        with self._keymap_lock:
            symbols = self.keymap.get(keycode)
        if not symbols:
            # Unknown keycode: the layout may have changed since startup.
            self._maybe_reload_keymap()
            with self._keymap_lock:
                symbols = self.keymap.get(keycode)
        if not symbols:
            return None
        primary = symbols[0]
        if (
            primary.startswith(("Shift", "Control", "Alt", "Super", "Meta"))
            or primary in ("ISO_Level3_Shift", "Mode_switch", "Caps_Lock", "NoSymbol")
        ):
            return None
        if len(primary) == 1:
            return primary.upper()
        if primary.startswith("F") and primary[1:].isdigit() and 1 <= int(primary[1:]) <= 24:
            return primary
        special_map = {
            "space": "Space",
            "Return": "Enter",
            "KP_Enter": "Enter",
            "Tab": "Tab",
            "Escape": "Escape",
            "Delete": "Delete",
            "BackSpace": "Backspace",
            "Home": "Home",
            "End": "End",
            "Prior": "PageUp",
            "Next": "PageDown",
            "Insert": "Insert",
            "Left": "Left",
            "Right": "Right",
            "Up": "Up",
            "Down": "Down",
            "comma": ",",
            "period": ".",
            "slash": "/",
            "minus": "-",
            "equal": "=",
            "semicolon": ";",
            "apostrophe": "'",
            "bracketleft": "[",
            "bracketright": "]",
            "backslash": "\\",
            "grave": "`",
        }
        return special_map.get(primary)

    _TRANSLATION: dict[str, str] = {
        "space": " ",
        "BackSpace": "\b",
        "Return": "\n",
        "Tab": "\t",
        "minus": "-",
        "underscore": "_",
        "equal": "=",
        "plus": "+",
        "bracketleft": "[",
        "braceleft": "{",
        "bracketright": "]",
        "braceright": "}",
        "semicolon": ";",
        "colon": ":",
        "apostrophe": "'",
        "quotedbl": '"',
        "comma": ",",
        "less": "<",
        "period": ".",
        "greater": ">",
        "slash": "/",
        "question": "?",
        "backslash": "\\",
        "bar": "|",
        "grave": "`",
        "asciitilde": "~",
        "exclam": "!",
        "at": "@",
        "numbersign": "#",
        "dollar": "$",
        "percent": "%",
        "asciicircum": "^",
        "ampersand": "&",
        "asterisk": "*",
        "parenleft": "(",
        "parenright": ")",
        "EuroSign": "€",
        "sterling": "£",
        "yen": "¥",
        "cent": "¢",
        "section": "§",
        "degree": "°",
        "mu": "µ",
        "plusminus": "±",
        "twosuperior": "²",
        "threesuperior": "³",
        "onesuperior": "¹",
        "onequarter": "¼",
        "onehalf": "½",
        "threequarters": "¾",
        "brokenbar": "¦",
        "currency": "¤",
        "notsign": "¬",
        "copyright": "©",
        "registered": "®",
        "trademark": "™",
        "guillemotleft": "«",
        "guillemotright": "»",
        "questiondown": "¿",
        "exclamdown": "¡",
        "ssharp": "ß",
        "adiaeresis": "ä",
        "Adiaeresis": "Ä",
        "odiaeresis": "ö",
        "Odiaeresis": "Ö",
        "udiaeresis": "ü",
        "Udiaeresis": "Ü",
        "eacute": "é",
        "Eacute": "É",
        "egrave": "è",
        "Egrave": "È",
        "ecircumflex": "ê",
        "Ecircumflex": "Ê",
        "agrave": "à",
        "Agrave": "À",
        "ccedilla": "ç",
        "Ccedilla": "Ç",
        "ntilde": "ñ",
        "Ntilde": "Ñ",
        "KP_0": "0",
        "KP_1": "1",
        "KP_2": "2",
        "KP_3": "3",
        "KP_4": "4",
        "KP_5": "5",
        "KP_6": "6",
        "KP_7": "7",
        "KP_8": "8",
        "KP_9": "9",
        "KP_Decimal": ".",
        "KP_Separator": ",",
        "KP_Add": "+",
        "KP_Subtract": "-",
        "KP_Multiply": "*",
        "KP_Divide": "/",
        "KP_Equal": "=",
        "KP_Space": " ",
        "KP_Enter": "\n",
        "KP_Tab": "\t",
    }

    def _symbol_to_char(self, symbol: str) -> str | None:
        if not symbol or symbol == "NoSymbol":
            return None
        if len(symbol) == 1:
            return symbol
        if symbol in self._TRANSLATION:
            return self._TRANSLATION[symbol]
        if symbol.startswith("U") and len(symbol) >= 5:
            hex_part = symbol[1:]
            if all(ch in "0123456789abcdefABCDEF" for ch in hex_part):
                codepoint = int(hex_part, 16)
                if 0x20 <= codepoint <= 0x10FFFF and not (0xD800 <= codepoint <= 0xDFFF):
                    return chr(codepoint)
        return None

    def _resolve_symbol(self, keycode: int) -> str | None:
        with self._keymap_lock:
            symbols = self.keymap.get(keycode)
        if not symbols:
            # Unknown keycode: the layout may have changed since startup.
            self._maybe_reload_keymap()
            with self._keymap_lock:
                symbols = self.keymap.get(keycode)
        if not symbols:
            return None

        shift_active = bool(self._pressed_keycodes & self._modifier_keycodes.get("shift", set()))
        altgr_active = bool(self._pressed_keycodes & self._modifier_keycodes.get("altgr", set()))

        def pick(*indices: int) -> str | None:
            for idx in indices:
                if idx < len(symbols):
                    sym = symbols[idx]
                    if sym and sym != "NoSymbol":
                        return sym
            return None

        if altgr_active:
            if shift_active:
                return pick(5, 3, 1, 0)
            return pick(4, 2, 0)

        primary = pick(0)
        if primary is None:
            return None
        shifted = pick(1, 0)
        if self._caps_lock_on:
            base_char = self._symbol_to_char(primary)
            if base_char and base_char.isalpha():
                effective_shift = not shift_active
                return shifted if effective_shift else primary
        return shifted if shift_active else primary

    def _keycode_to_text(self, keycode: int) -> str | None:
        symbol = self._resolve_symbol(keycode)
        if not symbol:
            return None
        return self._symbol_to_char(symbol)

    def _check_keyword_match(self) -> None:
        with self._state_lock:
            if self._expanding:
                return
            buffer_value = self._buffer if self._case_sensitive else self._buffer.lower()
            matches = []
            for snippet in self._snippets:
                if not snippet.enabled or snippet.trigger_type != "keyword" or not snippet.keyword:
                    continue
                keyword = snippet.keyword if self._case_sensitive else snippet.keyword.lower()
                if buffer_value.endswith(keyword):
                    if snippet.word_boundary:
                        idx = len(buffer_value) - len(keyword)
                        if idx > 0 and (buffer_value[idx - 1].isalnum() or buffer_value[idx - 1] == "_"):
                            continue
                    matches.append((len(keyword), snippet))
            if not matches:
                return
            _, snippet = max(matches, key=lambda item: item[0])
            # Claim the expansion so queued keypresses during the injection
            # round-trip cannot trigger a second (duplicate) expansion.
            self._expanding = True
        try:
            self._expand_keyword(snippet)
        finally:
            with self._state_lock:
                self._expanding = False

    def _expand_keyword(self, snippet: Snippet) -> None:
        trigger_length = len(snippet.keyword)
        with self._state_lock:
            self._suppress_until = time.time() + 1.0
        try:
            subprocess.run(
                ["xdotool", "key", "--clearmodifiers", *["BackSpace"] * trigger_length],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
        except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return
        time.sleep(0.015)
        if collect_fields(snippet.expansion_text):
            with self._state_lock:
                self._buffer = ""
            self.fill_requested.emit(snippet.id, False)
            return
        injected = self.inject_text(snippet.expansion_text, preserve_trailing_newline=False)
        with self._state_lock:
            self._buffer = ""
            self._suppress_until = time.time() + 0.1
        if injected:
            self.snippet_triggered.emit(snippet.id)
