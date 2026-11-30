from __future__ import annotations

import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from text_expander.models import Snippet
from text_expander.runtime.x11_backend import X11Backend

LINUX_ONLY = unittest.skipIf(sys.platform == "win32", "X11 backend is Linux-only")


@LINUX_ONLY
class X11BackendSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        keymap = {
            38: ("a", "A"),
            39: ("s", "S"),
            50: ("Shift_L", "Shift_L"),
            37: ("Control_L", "Control_L"),
            64: ("Alt_L", "Alt_L"),
        }
        self.enterContext(patch.object(X11Backend, "_load_keymap", return_value=keymap))
        self.enterContext(patch("text_expander.runtime.x11_backend.probe_binary", return_value=True))
        self.backend = X11Backend()

    def test_inject_text_clipboard_passes_untrusted_text_safely(self) -> None:
        inputs_received = []

        def fake_run(cmd, input=None, **kwargs):
            if input is not None:
                inputs_received.append(input.decode("utf-8"))
            return SimpleNamespace(returncode=0, stdout=b"")

        payload = '$(touch /tmp/pwned); rm -rf / ; "quotes"'
        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.assertTrue(self.backend.inject_text(payload))

        self.assertIn(payload, inputs_received)

    def test_inject_text_fallback_typing_passes_untrusted_text_as_single_argument(self) -> None:
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return SimpleNamespace(returncode=0)

        payload = '$(touch /tmp/pwned); rm -rf / ; "quotes"'
        with patch("text_expander.runtime.x11_backend.probe_binary", side_effect=lambda name: name == "xdotool"):
            with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
                self.assertTrue(self.backend.inject_text(payload))

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-1], payload)
        self.assertEqual(calls[0][:4], ["xdotool", "type", "--clearmodifiers", "--delay"])

    def test_expand_keyword_passes_payload_safely(self) -> None:
        calls = []
        inputs_received = []

        def fake_run(cmd, input=None, **kwargs):
            calls.append(cmd)
            if input is not None:
                inputs_received.append(input.decode("utf-8"))
            return SimpleNamespace(returncode=0, stdout=b"")

        snippet = Snippet(
            label="unsafe",
            trigger_type="keyword",
            keyword="/x",
            expansion_text='$(notify-send hacked) && echo bad',
        )
        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.backend._expand_keyword(snippet)

        self.assertEqual(calls[0], ["xdotool", "key", "--clearmodifiers", "BackSpace", "BackSpace"])
        self.assertIn(snippet.expansion_text, inputs_received)

    def test_longest_keyword_match_wins(self) -> None:
        triggered = []
        self.backend._snippets = [
            Snippet(label="short", trigger_type="keyword", keyword="abc", expansion_text="SHORT"),
            Snippet(label="long", trigger_type="keyword", keyword="zabc", expansion_text="LONG"),
        ]
        self.backend._buffer = "prefixzabc"
        self.backend._case_sensitive = False

        with patch.object(self.backend, "_expand_keyword", side_effect=lambda snippet: triggered.append(snippet.label)):
            self.backend._check_keyword_match()

        self.assertEqual(triggered, ["long"])

    def test_hotkey_match_requires_explicit_modifier_combo(self) -> None:
        snippet = Snippet(label="paste", trigger_type="hotkey", hotkey="Ctrl+Alt+A", expansion_text="hello")
        self.backend._snippets = [snippet]
        self.backend._pressed_keycodes = {37, 64, 38}

        with patch.object(self.backend, "inject_text", return_value=True) as inject_mock:
            matched = self.backend._is_hotkey_match(38)

        self.assertTrue(matched)
        inject_mock.assert_called_once_with("hello")

    def test_command_shortcuts_ignored_and_clear_buffer(self) -> None:
        self.backend._snippets = [
            Snippet(label="short", trigger_type="keyword", keyword="as", expansion_text="EXPANDED")
        ]
        self.backend._buffer = "a"
        with patch.object(self.backend, "_active_window_name", return_value="gedit"):
            # Hold Ctrl (37) and press 's' (39)
            self.backend._handle_press(37)
            self.backend._handle_press(39)
            self.backend._handle_release(39)
            self.backend._handle_release(37)
        self.assertEqual(self.backend._buffer, "")

        # Alt (64) and Super should also clear buffer and ignore key
        self.backend._modifier_keycodes["super"] = {133}
        self.backend._buffer = "a"
        with patch.object(self.backend, "_active_window_name", return_value="gedit"):
            self.backend._handle_press(133)
            self.backend._handle_press(39)
            self.backend._handle_release(39)
            self.backend._handle_release(133)
        self.assertEqual(self.backend._buffer, "")

    def test_altgr_is_not_treated_as_command_modifier(self) -> None:
        keymap = {
            92: ("ISO_Level3_Shift", "NoSymbol", "ISO_Level3_Shift"),
            24: ("q", "Q", "q", "Q", "at", "Greek_OMEGA"),
        }
        with patch.object(X11Backend, "_load_keymap", return_value=keymap):
            with patch("text_expander.runtime.x11_backend.probe_binary", return_value=True):
                backend = X11Backend()
        backend._buffer = "hi"
        with patch.object(backend, "_active_window_name", return_value="gedit"):
            backend._handle_press(92)
            backend._handle_press(24)
            backend._handle_release(24)
            backend._handle_release(92)
        self.assertEqual(backend._buffer, "hi@")

    def test_hotkey_name_for_keycode_supports_extended_keys_and_punctuation(self) -> None:
        self.backend.keymap.update(
            {
                67: ("F1", "F1"),
                96: ("F12", "F12"),
                192: ("F24", "F24"),
                119: ("Delete", "Delete"),
                22: ("BackSpace", "BackSpace"),
                110: ("Home", "Home"),
                115: ("End", "End"),
                112: ("Prior", "Prior"),
                117: ("Next", "Next"),
                118: ("Insert", "Insert"),
                113: ("Left", "Left"),
                114: ("Right", "Right"),
                111: ("Up", "Up"),
                116: ("Down", "Down"),
                59: ("comma", "less"),
                60: ("period", "greater"),
                61: ("slash", "question"),
                20: ("minus", "underscore"),
                21: ("equal", "plus"),
                47: ("semicolon", "colon"),
                48: ("apostrophe", "quotedbl"),
                34: ("bracketleft", "braceleft"),
                35: ("bracketright", "braceright"),
                51: ("backslash", "bar"),
                49: ("grave", "asciitilde"),
            }
        )
        expected = {
            67: "F1",
            96: "F12",
            192: "F24",
            119: "Delete",
            22: "Backspace",
            110: "Home",
            115: "End",
            112: "PageUp",
            117: "PageDown",
            118: "Insert",
            113: "Left",
            114: "Right",
            111: "Up",
            116: "Down",
            59: ",",
            60: ".",
            61: "/",
            20: "-",
            21: "=",
            47: ";",
            48: "'",
            34: "[",
            35: "]",
            51: "\\",
            49: "`",
        }
        for kc, name in expected.items():
            self.assertEqual(self.backend._hotkey_name_for_keycode(kc), name)

    def test_set_clipboard_preserves_primary_selection(self) -> None:
        cmds = []

        def fake_run(cmd, **kwargs):
            cmds.append(cmd)
            return SimpleNamespace(returncode=0)

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.assertTrue(self.backend._set_clipboard("hello"))
        self.assertEqual(cmds, [["xclip", "-selection", "clipboard"]])
        self.assertFalse(any("primary" in arg for cmd in cmds for arg in cmd))

        cmds.clear()
        with patch("text_expander.runtime.x11_backend.probe_binary", side_effect=lambda n: n == "xsel"):
            with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
                self.assertTrue(self.backend._set_clipboard("hello"))
        self.assertEqual(cmds, [["xsel", "--clipboard", "--input"]])

    def test_is_terminal_window_guards_missing_xprop(self) -> None:
        cmds = []

        def fake_run(cmd, **kwargs):
            cmds.append(cmd)
            if "getwindowpid" in cmd:
                return SimpleNamespace(returncode=1, stdout="")
            if "getactivewindow" in cmd:
                return SimpleNamespace(returncode=0, stdout="12345\n")
            return SimpleNamespace(returncode=0, stdout="")

        with patch("text_expander.runtime.x11_backend.probe_binary", side_effect=lambda n: n == "xdotool"):
            with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
                self.assertFalse(self.backend._is_terminal_window())
        self.assertFalse(any(cmd[0] == "xprop" for cmd in cmds))

    def test_read_events_clears_buffer_on_button_release_and_reports_unexpected_exit(self) -> None:
        statuses = []
        self.backend.status_changed.connect(statuses.append)
        self.backend._buffer = "abc"
        self.backend._running = True
        self.backend._process = SimpleNamespace(
            stdout=iter(["EVENT type 5 (RawButtonRelease)\n", "  detail: 1\n"])
        )
        self.backend._read_events()
        self.assertEqual(self.backend._buffer, "")
        self.assertFalse(self.backend._running)
        self.assertEqual(statuses, ["X11 keyboard listener stopped unexpectedly."])


if __name__ == "__main__":
    unittest.main()
