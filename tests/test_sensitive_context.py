from __future__ import annotations

import ctypes
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PyQt6.QtWidgets import QApplication

from text_expander.models import DEFAULT_EXCLUDED_APPS, Settings
from text_expander.gui.excluded_apps_dialog import ExcludedAppsDialog
from text_expander.runtime.x11_backend import X11Backend
from text_expander.runtime.windows_backend import WindowsBackend
from text_expander.security import _restrict_windows_path

# Ensure QApplication exists for Qt widget tests
_app = QApplication.instance() or QApplication([])


class SensitiveContextTests(unittest.TestCase):
    def test_default_excluded_apps(self):
        # Must include common password managers, auth prompts, and terminals
        expected_apps = ["1password", "bitwarden", "keepassxc", "pinentry", "polkit", "wt.exe", "cmd.exe"]
        for app in expected_apps:
            self.assertTrue(
                any(app in excluded.lower() for excluded in DEFAULT_EXCLUDED_APPS),
                f"Expected {app} to be in DEFAULT_EXCLUDED_APPS",
            )

    def test_settings_defaults(self):
        settings = Settings()
        self.assertEqual(settings.excluded_apps, DEFAULT_EXCLUDED_APPS)
        self.assertEqual(settings.pause_hotkey, "Ctrl+Alt+P")

    def test_excluded_apps_dialog_reset_to_defaults(self):
        dialog = ExcludedAppsDialog(["custom_app", "my_editor"])
        self.assertEqual(dialog.get_excluded_apps(), ["custom_app", "my_editor"])
        dialog._reset_to_defaults()
        self.assertEqual(dialog.get_excluded_apps(), DEFAULT_EXCLUDED_APPS)

    def test_x11_sensitive_window_detection(self):
        backend = X11Backend()
        with patch.object(backend, "_active_window_name", return_value="KeePassXC - Passwords"):
            self.assertTrue(backend._is_sensitive_window())

        with patch.object(backend, "_active_window_name", return_value="pinentry-gtk-2"):
            self.assertTrue(backend._is_sensitive_window())

        with patch.object(backend, "_active_window_name", return_value="Visual Studio Code"):
            self.assertFalse(backend._is_sensitive_window())

    def test_x11_pause_hotkey_matching(self):
        backend = X11Backend()
        backend.set_pause_hotkey("Ctrl+Alt+P")

        # Set up modifier keycodes and pressed states
        backend._modifier_keycodes["ctrl"] = {100}
        backend._modifier_keycodes["alt"] = {101}
        backend._pressed_keycodes = {100, 101}

        # Mock hotkey name resolution: keycode 33 -> 'P', keycode 34 -> 'A'
        with patch.object(backend, "_hotkey_name_for_keycode", side_effect=lambda kc: "P" if kc == 33 else "A"):
            # Ctrl+Alt+P -> match
            self.assertTrue(backend._is_pause_hotkey_match(33))
            # Ctrl+Alt+A -> mismatch
            self.assertFalse(backend._is_pause_hotkey_match(34))

        # Release Alt
        backend._pressed_keycodes = {100}
        with patch.object(backend, "_hotkey_name_for_keycode", return_value="P"):
            self.assertFalse(backend._is_pause_hotkey_match(33))

    def test_windows_pause_hotkey_matching(self):
        backend = WindowsBackend()
        backend.set_pause_hotkey("Ctrl+Alt+P")

        # Simulate Ctrl and Alt pressed
        backend._pressed_vks.add(WindowsBackend.VK_CONTROL)
        backend._pressed_vks.add(WindowsBackend.VK_MENU)

        # VK for 'P' is ord("P") = 0x50
        self.assertTrue(backend._is_pause_hotkey_match(ord("P")))

        # VK for 'A' is ord("A") = 0x41 -> False
        self.assertFalse(backend._is_pause_hotkey_match(ord("A")))

        # Release Alt -> False
        backend._pressed_vks.remove(WindowsBackend.VK_MENU)
        self.assertFalse(backend._is_pause_hotkey_match(ord("P")))

    def test_windows_sensitive_context_uses_send_message_timeout_and_caches(self):
        backend = WindowsBackend()
        mock_user32 = MagicMock()
        mock_user32.OpenInputDesktop.return_value = 99
        mock_user32.GetForegroundWindow.return_value = 1001
        mock_user32.GetWindowLongW.return_value = 0
        mock_user32.GetClassNameW.return_value = 0

        focus_hwnd = 2002

        def fake_get_tid(hwnd, pid_ptr):
            return 42

        def fake_gui_info(tid, gui_ptr):
            self.assertEqual(tid, 42)
            gui_ptr._obj.hwndFocus = focus_hwnd
            return 1

        pw_char = ord("*")
        title_text = ""

        def fake_send_msg_timeout(hwnd, msg, wparam, lparam, flags, timeout, result_ptr):
            self.assertEqual(flags, WindowsBackend.SMTO_ABORTIFHUNG)
            self.assertEqual(timeout, WindowsBackend.SEND_MESSAGE_TIMEOUT_MS)
            if msg == WindowsBackend.EM_GETPASSWORDCHAR:
                result_ptr._obj.value = pw_char
                return 1
            if msg == WindowsBackend.WM_GETTEXT:
                if title_text:
                    buf = (ctypes.c_wchar * len(title_text)).from_address(lparam)
                    for i, ch in enumerate(title_text):
                        buf[i] = ch
                return 1
            return 0

        mock_user32.GetWindowThreadProcessId.side_effect = fake_get_tid
        mock_user32.GetGUIThreadInfo.side_effect = fake_gui_info
        mock_user32.SendMessageTimeoutW.side_effect = fake_send_msg_timeout
        backend._user32 = mock_user32

        # 1. Password edit control detected via SendMessageTimeoutW (never SendMessageW / GetWindowTextW)
        self.assertTrue(backend._is_sensitive_context())
        mock_user32.SendMessageW.assert_not_called()
        mock_user32.GetWindowTextW.assert_not_called()
        calls_after_first = mock_user32.SendMessageTimeoutW.call_count

        # 2. Second call within TTL for same (1001, 2002) hits cache
        self.assertTrue(backend._is_sensitive_context())
        self.assertEqual(mock_user32.SendMessageTimeoutW.call_count, calls_after_first)

        # 3. Changing focus hwnd invalidates cache and checks WM_GETTEXT non-blockingly
        focus_hwnd = 2003
        pw_char = 0
        title_text = "Bitwarden"
        self.assertTrue(backend._is_sensitive_context())
        mock_user32.GetWindowTextW.assert_not_called()

        # 4. Hung window (SendMessageTimeoutW returns 0) fails open cleanly without blocking
        focus_hwnd = 2004
        mock_user32.SendMessageTimeoutW.side_effect = None
        mock_user32.SendMessageTimeoutW.return_value = 0
        self.assertFalse(backend._is_sensitive_context())
        mock_user32.SendMessageW.assert_not_called()
        mock_user32.GetWindowTextW.assert_not_called()

    def test_windows_sensitive_context_secure_desktop_clears_modifiers(self):
        backend = WindowsBackend()
        backend._pressed_vks = {WindowsBackend.VK_LCONTROL, WindowsBackend.VK_LMENU}
        mock_user32 = SimpleNamespace(OpenInputDesktop=MagicMock(return_value=0))
        backend._user32 = mock_user32

        with patch("text_expander.runtime.windows_backend.ctypes.get_last_error", return_value=5, create=True):
            self.assertTrue(backend._is_sensitive_context())

        self.assertEqual(backend._pressed_vks, set())

    def test_restrict_windows_path(self):
        with patch("os.name", "nt"), patch.dict(os.environ, {"USERNAME": "testuser"}), patch("subprocess.run") as mock_run:
            test_path = Path("/dummy/path/flitkey")
            _restrict_windows_path(test_path, is_dir=True)
            mock_run.assert_called_once()
            args = mock_run.call_args[0][0]
            self.assertEqual(args[0], "icacls")
            self.assertIn("/inheritance:r", args)
            self.assertIn("testuser:(OI)(CI)F", args)


if __name__ == "__main__":
    unittest.main()
