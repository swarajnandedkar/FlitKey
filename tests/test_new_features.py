from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QCloseEvent, QKeyEvent
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox
from text_expander.models import CapabilityReport, Settings, Snippet, normalize_hotkey
from text_expander.placeholders import collect_fields, render_placeholders
from text_expander.gui.excluded_apps_dialog import ExcludedAppsDialog
from text_expander.gui.fill_dialog import FillDialog
from datetime import datetime, timedelta
from text_expander.runtime.windows_backend import WindowsBackend
from text_expander.runtime.x11_backend import X11Backend
from text_expander.gui.main_window import MainWindow
from text_expander.gui.snippet_dialog import SnippetDialog
from text_expander.gui.picker_dialog import SnippetPickerDialog
from text_expander.models import usage_stats

# Initialize headless QApplication for QWidget testing
app = QApplication.instance() or QApplication(["-platform", "offscreen"])

LINUX_ONLY = unittest.skipIf(sys.platform == "win32", "X11 backend is Linux-only")


class NewFeaturesTests(unittest.TestCase):
    def setUp(self) -> None:
        if sys.platform != "win32":
            keymap = {
                38: ("a", "A"),
                39: ("s", "S"),
            }
            self.enterContext(patch.object(X11Backend, "_load_keymap", return_value=keymap))
            self.enterContext(patch("text_expander.runtime.x11_backend.probe_binary", return_value=True))
            self.backend = X11Backend()

    def test_snippet_dialog_hotkey_round_trips_through_capture_widget(self) -> None:
        stored = Snippet(label="x", trigger_type="hotkey", hotkey="super+shift+return", expansion_text="y")
        dialog = SnippetDialog(None, stored)
        self.assertFalse(dialog.hotkey_edit.keySequence().isEmpty())
        self.assertEqual(dialog.snippet().hotkey, "Shift+Win+Enter")

    def test_snippet_dialog_preserves_pack_id_and_use_count(self) -> None:
        original = Snippet(
            label="Original",
            expansion_text="Hello",
            keyword=":hi",
            pack_id="developer",
            use_count=42,
        )
        dialog = SnippetDialog(None, original)
        dialog.expansion_edit.setPlainText("Hello World")
        updated = dialog.snippet()
        self.assertEqual(updated.expansion_text, "Hello World")
        self.assertEqual(updated.pack_id, "developer")
        self.assertEqual(updated.use_count, 42)
        self.assertEqual(updated.id, original.id)

    def test_render_date_offsets_and_formats(self) -> None:
        week = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
        self.assertEqual(render_placeholders("{{date:+7d}}"), week)
        self.assertEqual(render_placeholders("{{date:%Y}}"), datetime.now().strftime("%Y"))
        self.assertEqual(render_placeholders("{{date:-1w %Y}}"), (datetime.now() - timedelta(weeks=1)).strftime("%Y"))
        self.assertEqual(render_placeholders("a {{cursor}} {{nope}}"), "a {{cursor}} {{nope}}")

    def test_fill_in_fields_collect_render_and_dialog(self) -> None:
        text = "Hi {{field:Name}}, {{choice:Tone=Formal|Casual}} — bye {{field:Name}} {{field:Sign=Me}}"
        fields = collect_fields(text)
        self.assertEqual([(f.name, f.kind) for f in fields], [("Name", "field"), ("Tone", "choice"), ("Sign", "field")])
        self.assertEqual(fields[1].options, ["Formal", "Casual"])

        self.assertEqual(render_placeholders(text, {"Name": "Ada"}), "Hi Ada, Formal — bye Ada Me")

        dialog = FillDialog("t", fields)
        dialog._inputs["Name"].setText("Bob")
        dialog._inputs["Tone"].setCurrentIndex(1)
        self.assertEqual(dialog.values(), {"Name": "Bob", "Tone": "Casual", "Sign": "Me"})

    @LINUX_ONLY
    def test_x11_defers_to_fill_request_for_field_snippets(self) -> None:
        snippet = Snippet(label="f", keyword=";f", expansion_text="Hi {{field:Name}}")
        self.backend._snippets = [snippet]
        requests: list[tuple[str, bool]] = []
        self.backend.fill_requested.connect(lambda sid, keep: requests.append((sid, keep)))
        with patch("text_expander.runtime.x11_backend.subprocess.run"), patch.object(
            self.backend, "inject_text"
        ) as inject:
            self.backend._expand_keyword(snippet)
        inject.assert_not_called()
        self.assertEqual(requests, [(snippet.id, False)])

    def test_render_placeholders_clipboard(self) -> None:
        # Mock the QGuiApplication clipboard
        mock_clipboard = MagicMock()
        mock_clipboard.text.return_value = "hello_clip"

        with patch("PyQt6.QtGui.QGuiApplication.clipboard", return_value=mock_clipboard):
            result = render_placeholders("copied: {{clipboard}}")
            self.assertEqual(result, "copied: hello_clip")

    @LINUX_ONLY
    def test_inject_text_via_clipboard_with_cursor_sends_repeat_left(self) -> None:
        calls = []
        clipboard_contents = []

        def fake_run(cmd, input=None, **kwargs):
            calls.append((cmd, input))
            if input is not None:
                clipboard_contents.append(input.decode("utf-8"))
            return SimpleNamespace(returncode=0, stdout=b"old_clip\n")

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            # Expands print({{cursor}}) and moves left 1 character (for the closing parenthesis)
            self.assertTrue(self.backend.inject_text("print({{cursor}})"))

        # Injected clipboard should have had {{cursor}} removed
        self.assertIn("print()", clipboard_contents)
        # Original clipboard contents should be restored
        self.assertIn("old_clip\n", clipboard_contents)

        # Check paste key call
        paste_calls = [cmd for cmd, _ in calls if cmd[:3] == ["xdotool", "key", "--clearmodifiers"] and "ctrl+v" in cmd]
        self.assertEqual(len(paste_calls), 1)

        # Check cursor movement call (moves left 1 keypress)
        cursor_calls = [cmd for cmd, _ in calls if cmd == ["xdotool", "key", "--clearmodifiers", "--repeat", "1", "Left"]]
        self.assertEqual(len(cursor_calls), 1)

    @LINUX_ONLY
    def test_inject_text_fallback_typing_with_cursor(self) -> None:
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return SimpleNamespace(returncode=0)

        with patch("text_expander.runtime.x11_backend.probe_binary", side_effect=lambda name: name == "xdotool"):
            with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
                self.assertTrue(self.backend.inject_text("print({{cursor}})"))

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][:4], ["xdotool", "type", "--clearmodifiers", "--delay"])
        self.assertEqual(calls[0][-1], "print()")
        self.assertEqual(calls[1], ["xdotool", "key", "--clearmodifiers", "--repeat", "1", "Left"])

    @LINUX_ONLY
    def test_inject_text_via_clipboard_without_cursor(self) -> None:
        calls = []
        clipboard_contents = []

        def fake_run(cmd, input=None, **kwargs):
            calls.append((cmd, input))
            if input is not None:
                clipboard_contents.append(input.decode("utf-8"))
            return SimpleNamespace(returncode=0, stdout=b"")

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.assertTrue(self.backend.inject_text("simple text"))

        self.assertIn("simple text", clipboard_contents)
        paste_calls = [cmd for cmd, _ in calls if cmd[:3] == ["xdotool", "key", "--clearmodifiers"] and "ctrl+v" in cmd]
        self.assertEqual(len(paste_calls), 1)

    @LINUX_ONLY
    def test_inject_text_fallback_typing_without_cursor(self) -> None:
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return SimpleNamespace(returncode=0)

        with patch("text_expander.runtime.x11_backend.probe_binary", side_effect=lambda name: name == "xdotool"):
            with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
                self.assertTrue(self.backend.inject_text("simple text"))

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-1], "simple text")

    @LINUX_ONLY
    def test_inject_text_strips_single_trailing_newline_for_keyword_expansion(self) -> None:
        clipboard_contents = []

        def fake_run(cmd, input=None, **kwargs):
            if input is not None:
                clipboard_contents.append(input.decode("utf-8"))
            return SimpleNamespace(returncode=0, stdout=b"")

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.assertTrue(self.backend.inject_text("line one\n", preserve_trailing_newline=False))

        self.assertIn("line one", clipboard_contents)

    @LINUX_ONLY
    def test_inject_text_multi_paragraph_expansion(self) -> None:
        multi_para = "Paragraph 1\n\nParagraph 2 with details\n\nParagraph 3 end."
        clipboard_contents = []

        def fake_run(cmd, input=None, **kwargs):
            if input is not None:
                clipboard_contents.append(input.decode("utf-8"))
            return SimpleNamespace(returncode=0, stdout=b"")

        with patch("text_expander.runtime.x11_backend.subprocess.run", side_effect=fake_run):
            self.assertTrue(self.backend.inject_text(multi_para, preserve_trailing_newline=False))

        # Full multi-paragraph text is placed in clipboard atomically without early newline submission
        self.assertIn(multi_para, clipboard_contents)

    def test_search_filtering_in_main_window(self) -> None:
        window = MainWindow()
        snippets = [
            Snippet(
                label="Email Signature",
                trigger_type="keyword",
                keyword=";sig",
                expansion_text="Best regards,\nSwaraj"
            ),
            Snippet(label="Greeting", trigger_type="keyword", keyword=";hi", expansion_text="Hello there!"),
            Snippet(label="Command", trigger_type="hotkey", hotkey="Ctrl+Alt+C", expansion_text="clear"),
        ]
        window.update_snippets(snippets)

        # Initially all rows are visible
        for row in range(3):
            self.assertFalse(window.snippet_table.isRowHidden(row))

        # Filter for "sig" - only row 0 should match
        window.search_input.setText("sig")
        self.assertFalse(window.snippet_table.isRowHidden(0))
        self.assertTrue(window.snippet_table.isRowHidden(1))
        self.assertTrue(window.snippet_table.isRowHidden(2))

        # Filter for "hotkey" - only row 2 should match
        window.search_input.setText("hotkey")
        self.assertTrue(window.snippet_table.isRowHidden(0))
        self.assertTrue(window.snippet_table.isRowHidden(1))
        self.assertFalse(window.snippet_table.isRowHidden(2))

        # Clear search filter - all rows visible again
        window.search_input.setText("")
        for row in range(3):
            self.assertFalse(window.snippet_table.isRowHidden(row))

    def test_usage_stats_and_picker_ordering(self) -> None:
        rare = Snippet(label="Rare", keyword=";r", expansion_text="ab", use_count=1)
        common = Snippet(label="Common", keyword=";c", expansion_text="abcdefgh", use_count=5)
        self.assertEqual(Snippet.from_dict(common.to_dict()).use_count, 5)
        self.assertEqual(usage_stats([rare, common]), (6, 1 * 0 + 5 * 6))

        picker = SnippetPickerDialog([rare, common])
        self.assertEqual(picker.list_widget.item(0).text(), "Common [;c]")

        window = MainWindow()
        window.update_snippets([rare, common])
        self.assertIn("6 uses", window.count_label.text())
        self.assertIn("30 keystrokes saved", window.count_label.text())

    def test_pack_filter_in_main_window(self) -> None:
        window = MainWindow()
        window.update_snippets(
            [
                Snippet(label="Mine", keyword=";a", expansion_text="x"),
                Snippet(label="Dev", keyword=";b", expansion_text="y", pack_id="developer"),
                Snippet(label="Support", keyword=";c", expansion_text="z", pack_id="support"),
            ]
        )
        self.assertFalse(window.remove_pack_button.isVisibleTo(window))

        window.pack_filter.setCurrentIndex(window.pack_filter.findData("developer"))
        self.assertEqual([window.snippet_table.isRowHidden(r) for r in range(3)], [True, False, True])
        self.assertTrue(window.remove_pack_button.isVisibleTo(window))

        window.pack_filter.setCurrentIndex(window.pack_filter.findData(""))
        self.assertEqual([window.snippet_table.isRowHidden(r) for r in range(3)], [False, True, True])
        self.assertFalse(window.remove_pack_button.isVisibleTo(window))

    @LINUX_ONLY
    def test_word_boundary_expansion_linux(self) -> None:
        wb_snippet = Snippet(label="WB", trigger_type="keyword", keyword=":wb", expansion_text="word boundary", word_boundary=True)
        norm_snippet = Snippet(label="Norm", trigger_type="keyword", keyword=":norm", expansion_text="normal", word_boundary=False)
        self.backend._snippets = [wb_snippet, norm_snippet]

        expanded = []
        self.backend._expand_keyword = lambda s: expanded.append(s.keyword)

        # 1. Matches at start of buffer
        self.backend._buffer = ":wb"
        self.backend._check_keyword_match()
        self.assertEqual(expanded, [":wb"])
        expanded.clear()

        # 2. Matches after space or punctuation
        self.backend._buffer = "hello :wb"
        self.backend._check_keyword_match()
        self.assertEqual(expanded, [":wb"])
        expanded.clear()

        self.backend._buffer = "hello.:wb"
        self.backend._check_keyword_match()
        self.assertEqual(expanded, [":wb"])
        expanded.clear()

        # 3. Rejects inside word (preceded by alphanumeric or underscore)
        self.backend._buffer = "abc:wb"
        self.backend._check_keyword_match()
        self.assertEqual(expanded, [])

        self.backend._buffer = "123:wb"
        self.backend._check_keyword_match()
        self.assertEqual(expanded, [])

        self.backend._buffer = "abc_:wb"
        self.backend._check_keyword_match()
        self.assertEqual(expanded, [])

        # 4. Non-word-boundary snippet expands even when preceded by alphanumeric
        self.backend._buffer = "abc:norm"
        self.backend._check_keyword_match()
        self.assertEqual(expanded, [":norm"])

    def test_word_boundary_expansion_windows(self) -> None:
        wb_snippet = Snippet(label="WB", trigger_type="keyword", keyword="btw", expansion_text="by the way", word_boundary=True)
        norm_snippet = Snippet(label="Norm", trigger_type="keyword", keyword="fyi", expansion_text="for your info", word_boundary=False)

        backend = WindowsBackend()
        backend._snippets = [wb_snippet, norm_snippet]

        # 1. Start of buffer
        backend._buffer = "btw"
        self.assertEqual(backend._matching_keyword(), wb_snippet)

        # 2. After space / punctuation
        backend._buffer = "hey btw"
        self.assertEqual(backend._matching_keyword(), wb_snippet)

        backend._buffer = "hey,btw"
        self.assertEqual(backend._matching_keyword(), wb_snippet)

        # 3. Inside word / alphanumeric
        backend._buffer = "doubtw"
        self.assertIsNone(backend._matching_keyword())

        backend._buffer = "dou1btw"
        self.assertIsNone(backend._matching_keyword())

        backend._buffer = "dou_btw"
        self.assertIsNone(backend._matching_keyword())

        # 4. Non-boundary keyword
        backend._buffer = "doufyi"
        self.assertEqual(backend._matching_keyword(), norm_snippet)

    def test_app_exclusion_backend_matching(self) -> None:
        backend = WindowsBackend()
        backend.set_excluded_apps(["keepass", "1password", "code"])

        self.assertTrue(backend.is_app_excluded("keepassxc"))
        self.assertTrue(backend.is_app_excluded("KeePassXC.exe"))
        self.assertTrue(backend.is_app_excluded("1Password"))
        self.assertTrue(backend.is_app_excluded("Code - OSS"))
        self.assertFalse(backend.is_app_excluded("google-chrome"))
        self.assertFalse(backend.is_app_excluded(""))

    @LINUX_ONLY
    def test_x11_backend_app_exclusion_clears_buffer_and_ignores_key(self) -> None:
        self.backend.set_excluded_apps(["keepass"])
        with patch.object(self.backend, "_active_window_name", return_value="KeePassXC"):
            self.backend._buffer = "test"
            self.backend._handle_press(38)
            # Buffer was cleared, key ignored
            self.assertEqual(self.backend._buffer, "")

    def test_windows_backend_app_exclusion_clears_buffer_and_ignores_key(self) -> None:
        backend = WindowsBackend()
        backend.set_excluded_apps(["keepass"])
        event = SimpleNamespace(vkCode=ord("A"))
        with patch.object(backend, "_active_window_name", return_value="keepassxc.exe"):
            backend._buffer = "test"
            handled = backend._handle_key_down(event)
            self.assertFalse(handled)
            self.assertEqual(backend._buffer, "")

    def test_snippet_picker_dialog_keyboard_navigation(self) -> None:
        s1 = Snippet(label="First", keyword=";1", expansion_text="one", use_count=10)
        s2 = Snippet(label="Second", keyword=";2", expansion_text="two", use_count=5)
        s3 = Snippet(label="Third", keyword=";3", expansion_text="three", use_count=1)

        picker = SnippetPickerDialog([s1, s2, s3])
        # Initially first item is selected
        self.assertEqual(picker.list_widget.currentRow(), 0)

        # Down arrow moves to second
        down_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(picker.search, down_event)
        self.assertEqual(picker.list_widget.currentRow(), 1)

        # Up arrow moves back to first
        up_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(picker.search, up_event)
        self.assertEqual(picker.list_widget.currentRow(), 0)

        # Return selects current item and accepts dialog
        return_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(picker.search, return_event)
        self.assertEqual(picker.selected_snippet, s1)

    def test_main_window_update_snippet_usage_preserves_selection(self) -> None:
        s1 = Snippet(label="One", keyword=";1", expansion_text="first", use_count=1)
        s2 = Snippet(label="Two", keyword=";2", expansion_text="second", use_count=2)

        window = MainWindow()
        window.update_snippets([s1, s2])
        window.snippet_table.selectRow(1)
        self.assertEqual(window.current_snippet_id(), s2.id)

        # Updating usage stats does not rebuild table or lose row selection
        s1.use_count = 5
        window.update_snippet_usage(s1.id, 5, [s1, s2])
        self.assertEqual(window.current_snippet_id(), s2.id)
        self.assertIn("7 uses", window.count_label.text())

    def test_snippet_dialog_word_boundary_checkbox(self) -> None:
        # 1. New snippet default
        dialog = SnippetDialog()
        self.assertFalse(dialog.word_boundary_checkbox.isHidden())
        self.assertFalse(dialog.word_boundary_checkbox.isChecked())

        dialog.word_boundary_checkbox.setChecked(True)
        dialog.label_edit.setText("Test")
        dialog.keyword_edit.setText(";test")
        dialog.expansion_edit.setPlainText("expansion")
        snippet = dialog.snippet()
        self.assertTrue(snippet.word_boundary)

        # 2. Existing snippet with word_boundary=True
        existing = Snippet(label="Ex", keyword=";ex", expansion_text="txt", word_boundary=True)
        dialog2 = SnippetDialog(None, existing)
        self.assertTrue(dialog2.word_boundary_checkbox.isChecked())

        # 3. Switching to hotkey hides word boundary checkbox and snippet().word_boundary is False
        dialog2.trigger_type_combo.setCurrentText("hotkey")
        self.assertTrue(dialog2.word_boundary_checkbox.isHidden())
        self.assertFalse(dialog2.snippet().word_boundary)

    def test_excluded_apps_dialog(self) -> None:
        dialog = ExcludedAppsDialog(["keepass", "1password"])
        self.assertEqual(dialog.get_excluded_apps(), ["keepass", "1password"])

        # Add app
        dialog.add_input.setText("vlc")
        dialog._add_app()
        self.assertIn("vlc", dialog.get_excluded_apps())

        # Duplicate check (case-insensitive)
        dialog.add_input.setText("VLC")
        with patch("PyQt6.QtWidgets.QMessageBox.information"):
            dialog._add_app()
        self.assertEqual(dialog.get_excluded_apps().count("vlc"), 1)

        # Remove selected
        dialog.list_widget.setCurrentRow(0)
        dialog._remove_selected()
        self.assertNotIn("keepass", dialog.get_excluded_apps())

    def test_render_placeholders_explicit_clipboard_and_datetime_errors(self) -> None:
        with patch("PyQt6.QtGui.QGuiApplication.clipboard") as mock_clip:
            self.assertEqual(render_placeholders("clip: {{clipboard}}", clipboard_text="native"), "clip: native")
            self.assertEqual(render_placeholders("clip: {{clipboard}}", clipboard_text=""), "clip: ")
            mock_clip.assert_not_called()

        huge_offset = render_placeholders("{{date:+9999999999d}}")
        self.assertIsInstance(huge_offset, str)
        self.assertTrue(len(huge_offset) > 0)

        bad_fmt = render_placeholders("{{date:%}}")
        self.assertIsInstance(bad_fmt, str)
        self.assertTrue(len(bad_fmt) > 0)

    def test_normalize_hotkey_plus_key_handling(self) -> None:
        self.assertEqual(normalize_hotkey("Ctrl++"), "Ctrl++")
        self.assertEqual(normalize_hotkey("Control + Shift + +"), "Ctrl+Shift++")
        self.assertEqual(normalize_hotkey("+"), "+")
        self.assertEqual(normalize_hotkey("Ctrl+"), "")

    def test_ipc_socket_name_fallback_and_serve_nested_dir(self) -> None:
        import time
        from text_expander import ipc

        with patch.dict(os.environ, {}, clear=True), patch("getpass.getuser", return_value="winuser"):
            if hasattr(os, "getuid"):
                orig_getuid = os.getuid
                delattr(os, "getuid")
                try:
                    self.assertEqual(ipc.socket_name(), "flitkey-winuser")
                finally:
                    os.getuid = orig_getuid
            else:
                self.assertEqual(ipc.socket_name(), "flitkey-winuser")

        with tempfile.TemporaryDirectory() as tmpdir:
            nested = Path(tmpdir) / "sub" / "dir" / "ipc.sock"
            pipe_name = f"flitkey-test-ipc-{os.getpid()}" if sys.platform == "win32" else str(nested)
            received: list[str] = []
            server = ipc.serve(pipe_name, received.append)
            self.assertIsNotNone(server)
            try:
                if sys.platform != "win32":
                    self.assertTrue(nested.parent.exists())
                self.assertTrue(ipc.send(pipe_name, "show"))
                for _ in range(50):
                    app.processEvents()
                    if received:
                        break
                    time.sleep(0.01)
            finally:
                server.close()
            self.assertEqual(received, ["show"])

    def test_main_ipc_send_retries_when_lock_held(self) -> None:
        from text_expander import main as entry

        fake_lock = MagicMock()
        fake_lock.acquire.return_value = False
        with patch.object(entry, "SingleInstanceLock", return_value=fake_lock), patch.object(
            entry.ipc, "socket_name", return_value="flitkey-test"
        ), patch.object(entry.ipc, "send", side_effect=[False, False, True]) as mock_send, patch.object(
            entry.time, "sleep"
        ) as mock_sleep, patch.object(sys, "argv", ["flitkey", "--picker"]):
            rc = entry.main()
        self.assertEqual(rc, 0)
        self.assertEqual(mock_send.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)

    def test_main_window_menu_and_close_behavior(self) -> None:
        window = MainWindow()
        action_texts = [a.text() for menu in window.menuBar().actions() for a in menu.menu().actions() if not a.isSeparator()]
        for expected in ("Quick Insert", "Excluded Apps…", "Quit", "Export Data…", "Import Backup…", "Delete All Data…"):
            self.assertIn(expected, action_texts)

        quit_hits: list[bool] = []
        window.quit_requested.connect(lambda: quit_hits.append(True))

        # Tray available -> minimize on close
        window.set_minimize_on_close(True)
        window.show()
        ev1 = QCloseEvent()
        window.closeEvent(ev1)
        self.assertFalse(ev1.isAccepted())
        self.assertFalse(window.isVisible())
        self.assertEqual(quit_hits, [])

        # Tray unavailable -> accept close and emit quit_requested
        window.set_minimize_on_close(False)
        window.show()
        ev2 = QCloseEvent()
        window.closeEvent(ev2)
        self.assertTrue(ev2.isAccepted())
        self.assertEqual(quit_hits, [True])

    def test_snippet_dialog_keyword_max_length_and_picker_topmost(self) -> None:
        dialog = SnippetDialog()
        self.assertEqual(dialog.keyword_edit.maxLength(), 100)

        picker = SnippetPickerDialog([Snippet(label="A", keyword=";a", expansion_text="alpha")])
        self.assertTrue(bool(picker.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))

    def _make_controller(self, snippets=None, settings=None, tray_available=True):
        from text_expander.app import AppController

        fake_backend = MagicMock()
        fake_backend.capability_report = CapabilityReport(
            session_type="x11",
            backend_name="X11",
            typed_expansion_supported=True,
            global_hotkeys_supported=True,
            tray_supported=True,
            autostart_supported=True,
            status_message="Ready",
        )
        fake_backend.can_inject_text.return_value = True
        fake_backend.inject_text.return_value = True

        snippets = snippets if snippets is not None else []
        settings = settings if settings is not None else Settings()

        with patch("text_expander.app.load_state", return_value=(snippets, settings)), patch(
            "text_expander.app.save_state"
        ), patch("text_expander.app.create_backend", return_value=fake_backend), patch(
            "text_expander.app.install_launcher"
        ), patch("text_expander.app.set_autostart"), patch(
            "PyQt6.QtWidgets.QSystemTrayIcon.isSystemTrayAvailable", return_value=tray_available
        ):
            controller = AppController(app)
        return controller, fake_backend

    def test_app_controller_startup_minimization_and_tray_capability(self) -> None:
        ctrl_tray, _ = self._make_controller(settings=Settings(start_minimized=True), tray_available=True)
        self.assertTrue(ctrl_tray.backend.capability_report.tray_supported)
        with patch.object(ctrl_tray, "show_window") as show_mock:
            ctrl_tray.show_initial_window(start_minimized=False)
            show_mock.assert_not_called()

        ctrl_no_tray, _ = self._make_controller(settings=Settings(start_minimized=True), tray_available=False)
        self.assertFalse(ctrl_no_tray.backend.capability_report.tray_supported)
        with patch.object(ctrl_no_tray, "show_window") as show_mock:
            ctrl_no_tray.show_initial_window(start_minimized=False)
            show_mock.assert_called_once()
            show_mock.reset_mock()
            ctrl_no_tray.show_initial_window(start_minimized=True)
            show_mock.assert_not_called()

    def test_app_controller_notify_checkbox_no_backend_reload(self) -> None:
        ctrl, backend = self._make_controller(settings=Settings(notify_on_expansion=True))
        backend.reload.reset_mock()
        with patch("text_expander.app.save_state"):
            ctrl.window.notify_checkbox.setChecked(False)
        self.assertFalse(ctrl.settings.notify_on_expansion)
        backend.reload.assert_not_called()

    def test_app_controller_picker_reentrancy_and_hidden_parent(self) -> None:
        s1 = Snippet(label="Fill", keyword=";f", expansion_text="Hi {{field:Name}}")
        ctrl, backend = self._make_controller(snippets=[s1])
        ctrl.window.hide()

        captured_parents = []

        class FakePicker:
            def __init__(self, snippets, parent=None):
                captured_parents.append(parent)
                self.selected_snippet = s1
                # Simulate re-entrant call while picker is open
                ctrl.open_picker()

            def raise_(self):
                pass

            def activateWindow(self):
                pass

            def exec(self):
                return QDialog.DialogCode.Accepted

        class FakeFill:
            def __init__(self, title, fields, parent=None):
                captured_parents.append(parent)

            def raise_(self):
                pass

            def activateWindow(self):
                pass

            def exec(self):
                return QDialog.DialogCode.Accepted

            def values(self):
                return {"Name": "Ada"}

        with patch("text_expander.app.SnippetPickerDialog", FakePicker), patch(
            "text_expander.app.FillDialog", FakeFill
        ), patch("text_expander.app.save_state"), patch("text_expander.app.time.sleep"):
            ctrl.open_picker()

        self.assertEqual(captured_parents, [None, None])
        self.assertFalse(ctrl._active_modal_open)
        backend.inject_text.assert_called_once_with("Hi {{field:Name}}", values={"Name": "Ada"})

    def test_app_controller_validation_and_import_dedup(self) -> None:
        existing_kw = Snippet(label="Existing", keyword=";dup", expansion_text="one")
        ctrl, _ = self._make_controller(
            snippets=[existing_kw], settings=Settings(pause_hotkey="Ctrl+Alt+P")
        )

        # Reject hotkey matching pause_hotkey
        reserved = Snippet(label="Bad", trigger_type="hotkey", hotkey="ctrl+alt+p", expansion_text="x")
        with patch("PyQt6.QtWidgets.QMessageBox.warning") as warn_mock:
            self.assertFalse(ctrl._validate_snippet(reserved))
            warn_mock.assert_called_once()

        # Warn & cancel on duplicate enabled keyword
        dup_kw = Snippet(label="Dup", trigger_type="keyword", keyword=";DUP", expansion_text="two")
        with patch("PyQt6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as q_mock:
            self.assertFalse(ctrl._validate_snippet(dup_kw))
            q_mock.assert_called_once()

        # Import deduplicates against existing snippets and reports skipped count
        imported = [
            Snippet(label="Dup", keyword=";dup", expansion_text="ignored"),
            Snippet(label="New", keyword=";new", expansion_text="added"),
        ]
        with patch("PyQt6.QtWidgets.QFileDialog.getOpenFileName", return_value=("/tmp/fake.json", "")), patch(
            "text_expander.app.import_snippets_from_file", return_value=imported
        ), patch("text_expander.app.save_state"), patch("PyQt6.QtWidgets.QMessageBox.information") as info_mock:
            ctrl.import_snippets()

        self.assertEqual(len(ctrl.snippets), 2)
        self.assertIn("skipped 1 duplicate", info_mock.call_args.args[2])


if __name__ == "__main__":
    unittest.main()
