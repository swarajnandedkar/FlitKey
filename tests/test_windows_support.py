from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

from text_expander import config, platform
from text_expander.runtime.windows_backend import WindowsBackend


class WindowsSupportTests(unittest.TestCase):
    def test_windows_hotkey_normalization_matches_common_aliases(self) -> None:
        self.assertEqual(
            WindowsBackend.normalize_hotkey("control + alt + t"),
            "Ctrl+Alt+T",
        )
        self.assertEqual(
            WindowsBackend.normalize_hotkey("Win+Esc"),
            "Win+Escape",
        )
        # Qt's portable key-sequence spellings (what the hotkey capture widget emits).
        self.assertEqual(WindowsBackend.normalize_hotkey("Meta+A"), "Win+A")
        self.assertEqual(WindowsBackend.normalize_hotkey("Ctrl+PgUp"), "Ctrl+PageUp")
        self.assertEqual(WindowsBackend.normalize_hotkey("Alt+Del"), "Alt+Delete")

    def test_windows_session_detection(self) -> None:
        with patch.object(platform.sys, "platform", "win32"):
            self.assertEqual(platform.detect_session_type(), "windows")

    def test_windows_config_uses_appdata(self) -> None:
        with patch.object(config.sys, "platform", "win32"), patch.dict(
            os.environ,
            {"APPDATA": r"C:\Users\tester\AppData\Roaming"},
            clear=False,
        ):
            self.assertEqual(
                config._config_home(),
                config.Path(r"C:\Users\tester\AppData\Roaming"),
            )

    def test_windows_single_instance_creates_and_releases_mutex(self) -> None:
        from text_expander.single_instance import SingleInstanceLock
        from unittest.mock import MagicMock
        import tempfile
        from pathlib import Path

        import ctypes
        mock_windll = MagicMock()
        mock_kernel32 = MagicMock()
        mock_windll.kernel32 = mock_kernel32
        mock_kernel32.CreateMutexW.return_value = 12345
        mock_kernel32.CloseHandle.return_value = True

        with patch("sys.platform", "win32"), \
             patch.object(ctypes, "windll", mock_windll, create=True), \
             tempfile.TemporaryDirectory() as tmpdir:
            lock = SingleInstanceLock("flitkey_test")
            lock._path = Path(tmpdir) / "instance.lock"
            self.assertTrue(lock.acquire())
            mock_kernel32.CreateMutexW.assert_called_once_with(None, False, "FlitKey_SingleInstance_Mutex")
            self.assertEqual(lock._mutex_handle, 12345)

            lock.release()
            mock_kernel32.CloseHandle.assert_called_once_with(12345)
            self.assertIsNone(lock._mutex_handle)

    def test_windows_current_layout_updates_on_same_window_after_ttl(self) -> None:
        from unittest.mock import MagicMock
        backend = WindowsBackend()
        mock_user32 = MagicMock()
        mock_user32.GetForegroundWindow.return_value = 1001
        mock_user32.GetWindowThreadProcessId.return_value = 2002
        # First returns US layout (0x0409)
        mock_user32.GetKeyboardLayout.return_value = 0x0409
        backend._user32 = mock_user32

        # Initial lookup caches 0x0409
        layout1 = backend._current_layout()
        self.assertEqual(layout1, 0x0409)

        # Same window (hwnd 1001), but user switches layout to German (0x0407)
        mock_user32.GetKeyboardLayout.return_value = 0x0407

        # Immediate check within TTL returns cached layout
        layout_cached = backend._current_layout()
        self.assertEqual(layout_cached, 0x0409)

        # Modifier keypress resets layout_checked_at
        backend._layout_checked_at = 0.0
        layout_refreshed = backend._current_layout()
        self.assertEqual(layout_refreshed, 0x0407)

    def test_windows_backend_offloads_expansion_to_injection_queue(self) -> None:
        from unittest.mock import MagicMock
        from text_expander.models import Snippet

        backend = WindowsBackend()
        backend._running = True
        snippet = Snippet(label="test", keyword=":test", expansion_text="result")
        backend._snippets = [snippet]
        backend._buffer = ":test"

        # Expand keyword enqueues task and returns True immediately without calling SendInput
        res = backend._expand_keyword(snippet, "t")
        self.assertTrue(res)
        self.assertEqual(backend._injection_queue.qsize(), 1)

        task = backend._injection_queue.get_nowait()
        action, (snip, prior_count, visible_prefix) = task
        self.assertEqual(action, "keyword")
        self.assertEqual(snip.id, snippet.id)
        self.assertEqual(prior_count, 4)  # len(":test") - len("t")
        self.assertEqual(visible_prefix, ":tes")

        # Worker execution test
        backend._send_virtual_key = MagicMock(return_value=True)
        backend.inject_text = MagicMock(return_value=True)
        triggered = []
        backend.snippet_triggered.connect(lambda sid: triggered.append(sid))

        # Re-enqueue and put a sentinel None to stop worker
        backend._injection_queue.put(task)
        backend._injection_queue.put(None)
        backend._run_injection_worker()

        backend._send_virtual_key.assert_called_once_with(backend.VK_BACK, 4)
        backend.inject_text.assert_called_once_with("result", preserve_trailing_newline=False)
        self.assertEqual(triggered, [snippet.id])

    def test_windows_single_instance_mutex_already_exists_and_stale_pid(self) -> None:
        from text_expander.single_instance import SingleInstanceLock
        from unittest.mock import MagicMock
        import ctypes
        import tempfile
        from pathlib import Path

        mock_windll = MagicMock()
        mock_kernel32 = MagicMock()
        mock_windll.kernel32 = mock_kernel32
        mock_kernel32.CreateMutexW.return_value = 9999
        mock_kernel32.CloseHandle.return_value = True

        with patch("sys.platform", "win32"), \
             patch.object(ctypes, "windll", mock_windll, create=True), \
             tempfile.TemporaryDirectory() as tmpdir:
            lock_path = Path(tmpdir) / "instance.lock"

            # 1. ERROR_ALREADY_EXISTS (183): closes handle and returns False
            mock_kernel32.GetLastError.return_value = 183
            lock = SingleInstanceLock("flitkey_test")
            lock._path = lock_path
            self.assertFalse(lock.acquire())
            mock_kernel32.CloseHandle.assert_called_once_with(9999)
            self.assertIsNone(lock._mutex_handle)

            # 2. Mutex acquired (GetLastError == 0), stale lockfile with reused "alive" PID
            mock_kernel32.CloseHandle.reset_mock()
            mock_kernel32.GetLastError.return_value = 0
            lock_path.write_text("4242", encoding="utf-8")
            lock2 = SingleInstanceLock("flitkey_test")
            lock2._path = lock_path
            with patch.object(SingleInstanceLock, "_pid_alive_windows", return_value=True):
                self.assertTrue(lock2.acquire())
            self.assertEqual(lock_path.read_text(encoding="utf-8"), str(os.getpid()))
            lock2.release()

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions test")
    def test_posix_single_instance_fallback_chmods_0700(self) -> None:
        from text_expander.single_instance import SingleInstanceLock
        import tempfile
        from pathlib import Path

        with patch("sys.platform", "linux"), \
             patch.dict(os.environ, {}, clear=True), \
             tempfile.TemporaryDirectory() as tmpdir, \
             patch("tempfile.gettempdir", return_value=tmpdir):
            lock_path = SingleInstanceLock._lock_path("flitkey_perm_test")
            self.assertEqual(lock_path.parent.parent, Path(tmpdir))
            self.assertEqual(lock_path.parent.stat().st_mode & 0o777, 0o700)

            with patch.object(Path, "chmod", side_effect=OSError("read-only")):
                lock_path2 = SingleInstanceLock._lock_path("flitkey_perm_test")
                self.assertEqual(lock_path2, lock_path)

    def test_windows_altgr_preserves_buffer_and_syncs_generic_modifiers(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        import ctypes

        backend = WindowsBackend()
        backend._buffer = "foo"

        captured_states: list[bytes] = []

        def fake_to_unicode(vk, scan, kstate, out_buf, out_len, flags, layout):
            captured_states.append(bytes(kstate[:256]))
            out_buf[0] = "@"
            return 1

        mock_user32 = MagicMock()
        mock_user32.GetForegroundWindow.return_value = 1001
        mock_user32.GetWindowThreadProcessId.return_value = 2002
        mock_user32.GetKeyboardLayout.return_value = 0x0407
        mock_user32.GetAsyncKeyState.return_value = 0
        mock_user32.OpenInputDesktop.return_value = 1
        mock_user32.GetGUIThreadInfo.return_value = 0
        mock_user32.SendMessageTimeoutW.return_value = 0
        mock_user32.ToUnicodeEx.side_effect = fake_to_unicode
        backend._user32 = mock_user32

        # Windows AltGr emits VK_LCONTROL followed by VK_RMENU
        self.assertFalse(
            backend._handle_key_down(SimpleNamespace(vkCode=backend.VK_LCONTROL, scanCode=0x1D, time=100))
        )
        self.assertFalse(
            backend._handle_key_down(SimpleNamespace(vkCode=backend.VK_RMENU, scanCode=0x38, time=100))
        )
        self.assertEqual(backend._buffer, "foo")

        # Typing Q with AltGr held translates to '@' and appends to preserved buffer
        self.assertFalse(
            backend._handle_key_down(SimpleNamespace(vkCode=ord("Q"), scanCode=0x10, time=110))
        )
        self.assertEqual(backend._buffer, "foo@")
        self.assertTrue(captured_states)
        kstate = captured_states[0]
        self.assertTrue(kstate[backend.VK_CONTROL] & 0x80)
        self.assertTrue(kstate[backend.VK_MENU] & 0x80)

        # Also verify generic VK_SHIFT sync when VK_LSHIFT is in _pressed_vks
        backend._pressed_vks = {backend.VK_LSHIFT}
        captured_states.clear()
        backend._event_to_text(SimpleNamespace(vkCode=ord("A"), scanCode=0x1E))
        self.assertTrue(captured_states[0][backend.VK_SHIFT] & 0x80)

    def test_windows_stuck_modifier_recovery(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        backend = WindowsBackend()
        backend._pressed_vks = {backend.VK_LWIN, backend.VK_LMENU}
        backend._last_fg_hwnd = 1001

        mock_user32 = MagicMock()
        mock_user32.GetForegroundWindow.return_value = 1002
        mock_user32.OpenInputDesktop.return_value = 1
        mock_user32.GetGUIThreadInfo.return_value = 0
        mock_user32.SendMessageTimeoutW.return_value = 0
        mock_user32.GetAsyncKeyState.return_value = 0
        mock_user32.ToUnicodeEx.return_value = 0
        backend._user32 = mock_user32

        # Focus switch from 1001 -> 1002 clears stuck modifiers before handling key
        backend._handle_key_down(SimpleNamespace(vkCode=ord("A"), scanCode=0x1E, time=10))
        self.assertNotIn(backend.VK_LWIN, backend._pressed_vks)
        self.assertNotIn(backend.VK_LMENU, backend._pressed_vks)

        # Direct _reconcile_modifiers keeps physically held modifiers and discards released ones
        backend._pressed_vks = {backend.VK_LCONTROL, backend.VK_LSHIFT}
        mock_user32.GetAsyncKeyState.side_effect = lambda vk: 0x8000 if vk == backend.VK_LSHIFT else 0
        backend._reconcile_modifiers()
        self.assertEqual(backend._pressed_vks, {backend.VK_LSHIFT})

    def test_windows_hotkey_worker_releases_held_modifiers_before_inject(self) -> None:
        from unittest.mock import MagicMock
        from text_expander.models import Snippet

        backend = WindowsBackend()
        backend._running = True
        backend._pressed_vks = {backend.VK_LCONTROL, backend.VK_LMENU}
        snippet = Snippet(label="hk", trigger_type="hotkey", hotkey="Ctrl+Alt+H", expansion_text="hi\nthere{{cursor}}!")

        call_order: list[str] = []
        released_vks: list[int] = []

        def fake_send_inputs(inputs):
            call_order.append("release")
            for item in inputs:
                self.assertTrue(item.ki.dwFlags & backend.KEYEVENTF_KEYUP)
                released_vks.append(item.ki.wVk)
            return True

        def fake_inject(text, preserve_trailing_newline=True, values=None):
            call_order.append("inject")
            return True

        backend._send_inputs = MagicMock(side_effect=fake_send_inputs)
        backend.inject_text = MagicMock(side_effect=fake_inject)

        backend._injection_queue.put(("hotkey", snippet))
        backend._injection_queue.put(None)
        backend._run_injection_worker()

        self.assertEqual(call_order, ["release", "inject"])
        self.assertEqual(set(released_vks), {backend.VK_LCONTROL, backend.VK_LMENU})

    def test_windows_hotkey_names_include_oem_and_insert(self) -> None:
        backend = WindowsBackend()
        expected = {
            0x2D: "Insert",
            0xBA: ";",
            0xBB: "=",
            0xBC: ",",
            0xBD: "-",
            0xBE: ".",
            0xBF: "/",
            0xC0: "`",
            0xDB: "[",
            0xDC: "\\",
            0xDD: "]",
            0xDE: "'",
        }
        for vk, name in expected.items():
            self.assertEqual(backend._hotkey_name_for_vk(vk), name)

    def test_windows_inject_text_worker_thread_uses_win32_clipboard(self) -> None:
        import ctypes
        import threading
        from unittest.mock import MagicMock

        backend = WindowsBackend()
        backend._api_ready = True
        clip_buf = ctypes.create_unicode_buffer("Win32Clip")

        mock_user32 = MagicMock()
        mock_user32.OpenClipboard.return_value = 1
        mock_user32.IsClipboardFormatAvailable.return_value = 1
        mock_user32.GetClipboardData.return_value = 555
        mock_user32.CloseClipboard.return_value = 1

        mock_kernel32 = MagicMock()
        mock_kernel32.GlobalLock.return_value = ctypes.addressof(clip_buf)
        mock_kernel32.GlobalUnlock.return_value = 1

        backend._user32 = mock_user32
        backend._kernel32 = mock_kernel32

        sent: list[str] = []
        backend._send_text = MagicMock(side_effect=lambda text: sent.append(text) or True)

        errors: list[BaseException] = []

        def worker() -> None:
            try:
                ok = backend.inject_text("Hi {{clipboard}}!")
                self.assertTrue(ok)
            except BaseException as exc:  # pragma: no cover - assertion helper
                errors.append(exc)

        with patch(
            "PyQt6.QtGui.QGuiApplication.clipboard",
            side_effect=AssertionError("Qt clipboard must not be accessed from worker thread"),
        ):
            thread = threading.Thread(target=worker)
            thread.start()
            thread.join(timeout=2.0)

        self.assertEqual(errors, [])
        self.assertEqual(sent, ["Hi Win32Clip!"])
        mock_user32.OpenClipboard.assert_called_once_with(None)
        mock_user32.CloseClipboard.assert_called_once()
        mock_kernel32.GlobalUnlock.assert_called_once_with(555)

    def test_windows_inject_text_strips_multiple_cursors_and_counts_crlf(self) -> None:
        from unittest.mock import MagicMock

        backend = WindowsBackend()
        backend._api_ready = True
        backend._send_text = MagicMock(return_value=True)
        backend._send_virtual_key = MagicMock(return_value=True)

        ok = backend.inject_text("a{{cursor}}b\r\nc{{cursor}}d")
        self.assertTrue(ok)
        backend._send_text.assert_called_once_with("ab\r\ncd")
        backend._send_virtual_key.assert_called_once_with(backend.VK_LEFT, 4)

    def test_windows_reload_in_place_and_stop_drains_queue(self) -> None:
        from unittest.mock import MagicMock
        from text_expander.models import Snippet

        backend = WindowsBackend()
        backend._running = True
        old_snip = Snippet(label="old", keyword=":old", expansion_text="old")
        new_snip = Snippet(label="new", keyword=":new", expansion_text="new")
        backend._snippets = [old_snip]

        with patch.object(backend, "stop") as mock_stop, patch.object(backend, "start") as mock_start:
            backend.reload([new_snip], True)
            mock_stop.assert_not_called()
            mock_start.assert_not_called()
        self.assertEqual(backend._snippets, [new_snip])
        self.assertTrue(backend._case_sensitive)

        # stop() drains pending items before putting sentinel None for worker
        backend._injection_queue.put(("keyword", (new_snip, 3, ":ne")))
        backend._injection_queue.put(("keyword", (new_snip, 3, ":ne")))
        mock_worker = MagicMock()
        backend._worker_thread = mock_worker
        backend.stop()
        self.assertEqual(backend._injection_queue.get_nowait(), None)
        self.assertTrue(backend._injection_queue.empty())
        mock_worker.join.assert_called_once()


if __name__ == "__main__":
    unittest.main()
