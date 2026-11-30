from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from text_expander import ipc
from text_expander.runtime.factory import create_backend
from text_expander.runtime.wayland_backend import WaylandBackend

app = QApplication.instance() or QApplication(["-platform", "offscreen"])


class WaylandBackendTests(unittest.TestCase):
    def test_no_tools_means_clipboard_fallback(self) -> None:
        with patch("text_expander.runtime.wayland_backend.probe_binary", return_value=False):
            backend = WaylandBackend()
        self.assertFalse(backend.can_inject_text())
        self.assertFalse(backend.inject_text("x"))
        self.assertIn("clipboard", backend.capability_report.backend_name)

    def test_wtype_types_text_and_moves_cursor_back(self) -> None:
        with patch("text_expander.runtime.wayland_backend.probe_binary", side_effect=lambda n: n == "wtype"):
            backend = WaylandBackend()
        self.assertTrue(backend.can_inject_text())
        with patch("text_expander.runtime.wayland_backend.subprocess.run") as run:
            ok = backend.inject_text(
                "Hi {{field:Name}}!{{cursor}}?\n", preserve_trailing_newline=False, values={"Name": "Ada"}
            )
        self.assertTrue(ok)
        type_call, left_call = run.call_args_list
        self.assertEqual(type_call.args[0], ["wtype", "-"])
        self.assertEqual(type_call.kwargs["input"], "Hi Ada!?")
        self.assertEqual(left_call.args[0], ["wtype", "-k", "Left"])

    def test_ydotool_uses_evdev_left_key(self) -> None:
        with patch("text_expander.runtime.wayland_backend.probe_binary", side_effect=lambda n: n == "ydotool"):
            backend = WaylandBackend()
        with patch("text_expander.runtime.wayland_backend.subprocess.run") as run:
            backend.inject_text("ab{{cursor}}cd")
        self.assertEqual(run.call_args_list[0].args[0], ["ydotool", "type", "--file", "-"])
        self.assertEqual(run.call_args_list[0].kwargs["input"], "abcd")
        self.assertEqual(run.call_args_list[1].args[0], ["ydotool", "key", "105:1", "105:0", "105:1", "105:0"])

    def test_wayland_normalizes_crlf_strips_extra_cursors_and_silences_output(self) -> None:
        import subprocess

        with patch("text_expander.runtime.wayland_backend.probe_binary", side_effect=lambda n: n == "ydotool"):
            backend = WaylandBackend()
        with patch("text_expander.runtime.wayland_backend.subprocess.run") as run:
            ok = backend.inject_text("a\r\n{{cursor}}b\r\n{{cursor}}c")
        self.assertTrue(ok)
        self.assertEqual(run.call_args_list[0].kwargs["input"], "a\nb\nc")
        self.assertEqual(run.call_args_list[0].kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(run.call_args_list[0].kwargs["stderr"], subprocess.DEVNULL)
        # after first cursor: "b\nc" -> len 3 -> 6 key events (press+release * 3)
        self.assertEqual(len(run.call_args_list[1].args[0]), 2 + 6)

    def test_factory_reports_non_wayland_unknown_session_cleanly(self) -> None:
        with patch("text_expander.runtime.factory.detect_session_type", return_value="tty"):
            with patch("text_expander.runtime.wayland_backend.probe_binary", return_value=False):
                backend = create_backend()
        self.assertIsInstance(backend, WaylandBackend)
        self.assertEqual(backend.capability_report.session_type, "tty")
        self.assertIn("tty", backend.capability_report.status_message)


class IpcTests(unittest.TestCase):
    def test_second_invocation_reaches_running_instance(self) -> None:
        received: list[str] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            name = f"flitkey-ipc-test-{os.getpid()}" if sys.platform == "win32" else os.path.join(tmpdir, "ipc.sock")
            server = ipc.serve(name, received.append)
            self.assertIsNotNone(server)
            try:
                self.assertTrue(ipc.send(name, "picker"))
                self.assertTrue(ipc.send(name, "rm -rf /"))  # unknown commands are dropped
                for _ in range(50):
                    app.processEvents()
                    if len(received) == 1:
                        break
                    time.sleep(0.01)
            finally:
                server.close()
        self.assertEqual(received, ["picker"])
        self.assertFalse(ipc.send(name, "show"))


if __name__ == "__main__":
    unittest.main()
