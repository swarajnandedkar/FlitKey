from __future__ import annotations

import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from text_expander.models import Snippet
from text_expander.runtime.x11_backend import X11Backend

LINUX_ONLY = unittest.skipIf(sys.platform == "win32", "X11 backend is Linux-only")


@LINUX_ONLY
class LinuxExpansionTests(unittest.TestCase):
    def setUp(self) -> None:
        keymap = {
            38: ("a", "A"),
            39: ("s", "S"),
            22: ("BackSpace", "BackSpace"),
            36: ("Return", "Return"),
        }
        self.enterContext(patch.object(X11Backend, "_load_keymap", return_value=keymap))
        self.enterContext(patch("text_expander.runtime.x11_backend.probe_binary", return_value=True))
        self.backend = X11Backend()

    def test_multi_paragraph_expansion_uses_atomic_clipboard_paste(self) -> None:
        multi_paragraph_text = (
            "Dear Team,\n\n"
            "This is paragraph one with important information.\n\n"
            "This is paragraph two with further details.\n\n"
            "Best regards,\n"
            "Swaraj"
        )
        calls = []
        clipboard_set = []

        def fake_run(cmd, input=None, **kwargs):
            calls.append((cmd, input))
            if input is not None:
                clipboard_set.append(input.decode("utf-8"))
            return SimpleNamespace(returncode=0, stdout=b"")

        snippet = Snippet(
            label="Team Update",
            trigger_type="keyword",
            keyword=":update",
            expansion_text=multi_paragraph_text,
        )
        self.backend._snippets = [snippet]

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.backend._expand_keyword(snippet)

        # 1. Backspaces were sent to erase trigger keyword
        self.assertEqual(calls[0][0], ["xdotool", "key", "--clearmodifiers", *["BackSpace"] * len(":update")])

        # 2. Entire multi-paragraph text was copied to clipboard intact (no character-by-character typing)
        self.assertIn(multi_paragraph_text, clipboard_set)

        # 3. Paste key was sent
        paste_calls = [cmd for cmd, _ in calls if cmd[:3] == ["xdotool", "key", "--clearmodifiers"] and "ctrl+v" in cmd]
        self.assertEqual(len(paste_calls), 1)

    def test_terminal_window_uses_terminal_paste_key(self) -> None:
        calls = []

        def fake_run(cmd, input=None, **kwargs):
            calls.append(cmd)
            # If xdotool getactivewindow getwindowpid or xprop is called, mock terminal response
            if "getwindowpid" in cmd:
                return SimpleNamespace(returncode=0, stdout="99999\n")
            return SimpleNamespace(returncode=0, stdout=b"")

        with patch("text_expander.runtime.x11_backend.Path.exists", return_value=True):
            with patch("text_expander.runtime.x11_backend.Path.read_text", return_value="gnome-terminal-server\n"):
                with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
                    self.assertTrue(self.backend.inject_text("ls -la"))

        paste_calls = [cmd for cmd in calls if cmd == ["xdotool", "key", "--clearmodifiers", "ctrl+shift+v"]]
        self.assertEqual(len(paste_calls), 1)

    def test_cursor_placement_in_multi_paragraph_snippet(self) -> None:
        snippet_text = "Header\n\n{{cursor}}\n\nFooter"
        calls = []

        def fake_run(cmd, input=None, **kwargs):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout=b"")

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.assertTrue(self.backend.inject_text(snippet_text))

        # after_cursor is "\n\nFooter" which has len 8
        cursor_calls = [cmd for cmd in calls if cmd == ["xdotool", "key", "--clearmodifiers", "--repeat", "8", "Left"]]
        self.assertEqual(len(cursor_calls), 1)

    def test_fallback_to_typing_when_clipboard_fails(self) -> None:
        calls = []

        def fake_run(cmd, input=None, **kwargs):
            calls.append(cmd)
            # Simulate xclip error
            if "xclip" in cmd[0] or "xsel" in cmd[0]:
                raise FileNotFoundError("xclip not found")
            return SimpleNamespace(returncode=0)

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.assertTrue(self.backend.inject_text("multi\nline"))

        # Fallback typing was used with --delay 0 and Shift+Return for line break (no plain Return)
        type_calls = [cmd for cmd in calls if cmd[:4] == ["xdotool", "type", "--clearmodifiers", "--delay"]]
        self.assertEqual(len(type_calls), 2)
        self.assertEqual(type_calls[0][5], "multi")
        self.assertEqual(type_calls[1][5], "line")

        newline_calls = [cmd for cmd in calls if cmd == ["xdotool", "key", "--clearmodifiers", "Shift+Return"]]
        self.assertEqual(len(newline_calls), 1)

    def test_keystrokes_ignored_while_expanding(self) -> None:
        self.backend._buffer = "test"
        self.backend._expanding = True
        # Press key 'a' (keycode 38) while expanding
        self.backend._handle_press(38)
        # Buffer should remain unchanged because _expanding was True
        self.assertEqual(self.backend._buffer, "test")

    def test_terminal_window_cache_avoids_repeated_subprocess(self) -> None:
        calls = []

        def fake_run(cmd, input=None, **kwargs):
            calls.append(cmd)
            if "getactivewindow" in cmd:
                return SimpleNamespace(returncode=0, stdout="123456\n")
            if "xprop" in cmd:
                return SimpleNamespace(returncode=0, stdout='WM_CLASS(STRING) = "gedit", "Gedit"\n')
            return SimpleNamespace(returncode=0, stdout=b"")

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            # First call executes subprocesses
            is_term1 = self.backend._is_terminal_window()
            self.assertFalse(is_term1)
            initial_call_count = len(calls)
            self.assertGreater(initial_call_count, 0)

            # Second call within TTL returns cached result with 0 additional subprocess calls
            is_term2 = self.backend._is_terminal_window()
            self.assertFalse(is_term2)
            self.assertEqual(len(calls), initial_call_count)

    def test_keymap_reload_debounced(self) -> None:
        load_count = 0

        def fake_load():
            nonlocal load_count
            load_count += 1
            return {38: ("a", "A")}

        with patch.object(self.backend, "_load_keymap", side_effect=fake_load):
            self.backend._last_keymap_check = 0.0
            self.backend._maybe_reload_keymap()
            self.assertEqual(load_count, 1)

            # Calling again immediately should be debounced (no-op)
            self.backend._maybe_reload_keymap()
            self.backend._maybe_reload_keymap()
            self.assertEqual(load_count, 1)

    def test_terminal_cache_invalidated_on_command_modifier_or_mouse_click(self) -> None:
        win_ids = ["100", "200"]

        def fake_run(cmd, **kwargs):
            if "getwindowpid" in cmd:
                return SimpleNamespace(returncode=1, stdout="")
            if "getactivewindow" in cmd:
                return SimpleNamespace(returncode=0, stdout=f"{win_ids[0]}\n")
            if "xprop" in cmd:
                wm_class = "gnome-terminal" if win_ids[0] == "100" else "firefox"
                return SimpleNamespace(returncode=0, stdout=f'WM_CLASS(STRING) = "{wm_class}"\n')
            return SimpleNamespace(returncode=0, stdout=b"")

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.assertTrue(self.backend._is_terminal_window())
            # Simulate mouse click (EVENT type 5) switching to browser window 200
            win_ids[0] = "200"
            self.backend._process = SimpleNamespace(stdout=iter(["EVENT type 5\n"]))
            self.backend._running = True
            self.backend._read_events()
            self.assertFalse(self.backend._is_terminal_window())

    def test_background_thread_clipboard_placeholder_avoids_qt_clipboard(self) -> None:
        injected_payloads = []

        def fake_inject_via_clipboard(text, move_left=0):
            injected_payloads.append((text, move_left))
            return True

        with patch.object(self.backend, "_get_clipboard", return_value="from_xclip"):
            with patch.object(self.backend, "_inject_via_clipboard", side_effect=fake_inject_via_clipboard):
                with patch("PyQt6.QtGui.QGuiApplication.clipboard", side_effect=AssertionError("Qt clipboard called off main thread")):
                    result = []
                    t = threading.Thread(
                        target=lambda: result.append(self.backend.inject_text("clip={{clipboard}}"))
                    )
                    t.start()
                    t.join()

        self.assertEqual(result, [True])
        self.assertEqual(injected_payloads, [("clip=from_xclip", 0)])

    def test_clipboard_paste_waits_at_least_150ms_before_restore(self) -> None:
        sleeps = []
        with patch("text_expander.runtime.x11_backend.time.sleep", side_effect=sleeps.append):
            with patch("text_expander.runtime.x11_backend.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=b"old")):
                self.assertTrue(self.backend._inject_via_clipboard("new"))
        self.assertTrue(any(s >= 0.15 for s in sleeps), f"Expected sleep >= 0.15 in {sleeps}")

    def test_expand_keyword_does_not_emit_triggered_when_inject_fails(self) -> None:
        triggered = []
        self.backend.snippet_triggered.connect(triggered.append)
        snippet = Snippet(label="x", keyword=":x", expansion_text="hello")
        with patch("text_expander.runtime.x11_backend.subprocess.run", return_value=SimpleNamespace(returncode=0)):
            with patch.object(self.backend, "inject_text", return_value=False):
                self.backend._expand_keyword(snippet)
        self.assertEqual(triggered, [])

    def test_multiple_cursor_tokens_and_crlf_normalization(self) -> None:
        calls = []
        with patch.object(self.backend, "_inject_via_clipboard", side_effect=lambda txt, ml=0: calls.append((txt, ml)) or True):
            self.assertTrue(self.backend.inject_text("a\r\n{{cursor}}b\r\n{{cursor}}c"))
        self.assertEqual(calls, [("a\nb\nc", 3)])


@LINUX_ONLY
class X11KeymapAndLayoutTests(unittest.TestCase):
    def test_altgr_and_caps_lock_and_numpad_translation(self) -> None:
        xmodmap_out = "\n".join(
            [
                "keycode  16 = 7 slash 7 slash braceleft seveneighths",
                "keycode  19 = 0 parenright 0 parenright braceright degree",
                "keycode  24 = q Q q Q at Greek_OMEGA",
                "keycode  26 = e E e E EuroSign cent",
                "keycode  38 = a A a A",
                "keycode  20 = minus underscore backslash questiondown",
                "keycode  50 = Shift_L NoSymbol Shift_L",
                "keycode  66 = Caps_Lock NoSymbol Caps_Lock",
                "keycode  92 = ISO_Level3_Shift NoSymbol ISO_Level3_Shift",
                "keycode  79 = KP_7 KP_7",
                "keycode  87 = KP_1 KP_1",
                "keycode  90 = KP_0 KP_0",
                "keycode  86 = KP_Add KP_Add",
                "keycode  82 = KP_Subtract KP_Subtract",
                "keycode  63 = KP_Multiply KP_Multiply",
                "keycode 106 = KP_Divide KP_Divide",
                "keycode 129 = KP_Decimal KP_Decimal",
                "keycode 104 = KP_Enter NoSymbol KP_Enter",
                "keycode 103 = KP_Tab NoSymbol KP_Tab",
                "keycode 102 = KP_Space NoSymbol KP_Space",
            ]
        )
        with patch("text_expander.runtime.x11_backend.probe_binary", return_value=True):
            with patch(
                "text_expander.runtime.x11_backend.subprocess.run",
                return_value=SimpleNamespace(returncode=0, stdout=xmodmap_out),
            ):
                backend = X11Backend()

        # AltGr (6-column ISO_Level3_Shift and 4-column Mode_switch style)
        backend._pressed_keycodes = {92}
        self.assertEqual(backend._keycode_to_text(24), "@")
        self.assertEqual(backend._keycode_to_text(16), "{")
        self.assertEqual(backend._keycode_to_text(19), "}")
        self.assertEqual(backend._keycode_to_text(26), "€")
        self.assertEqual(backend._keycode_to_text(20), "\\")

        # Caps Lock toggles letters, not digits, and cancels with Shift
        backend._pressed_keycodes = set()
        with patch.object(backend, "_active_window_name", return_value="gedit"):
            backend._handle_press(66)  # Caps Lock ON
            backend._handle_release(66)
        self.assertTrue(backend._caps_lock_on)
        self.assertEqual(backend._keycode_to_text(38), "A")
        backend._pressed_keycodes = {50}
        self.assertEqual(backend._keycode_to_text(38), "a")
        backend._pressed_keycodes = set()
        with patch.object(backend, "_active_window_name", return_value="gedit"):
            backend._handle_press(66)  # Caps Lock OFF
            backend._handle_release(66)
        self.assertFalse(backend._caps_lock_on)

        # Numpad keys
        self.assertEqual(backend._keycode_to_text(79), "7")
        self.assertEqual(backend._keycode_to_text(87), "1")
        self.assertEqual(backend._keycode_to_text(90), "0")
        self.assertEqual(backend._keycode_to_text(86), "+")
        self.assertEqual(backend._keycode_to_text(82), "-")
        self.assertEqual(backend._keycode_to_text(63), "*")
        self.assertEqual(backend._keycode_to_text(106), "/")
        self.assertEqual(backend._keycode_to_text(129), ".")
        self.assertEqual(backend._keycode_to_text(102), " ")
        self.assertEqual(backend._keycode_to_text(104), "\n")
        self.assertEqual(backend._keycode_to_text(103), "\t")

        # KP_Enter and KP_Tab clear buffer
        backend._buffer = "abc"
        with patch.object(backend, "_active_window_name", return_value="gedit"):
            backend._handle_press(104)
        self.assertEqual(backend._buffer, "")
        backend._buffer = "xyz"
        with patch.object(backend, "_active_window_name", return_value="gedit"):
            backend._handle_press(103)
        self.assertEqual(backend._buffer, "")


if __name__ == "__main__":
    unittest.main()
