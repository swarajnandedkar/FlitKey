from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from text_expander import config
from text_expander.models import Settings, Snippet


# Pins the XDG layout and POSIX file modes; config uses %APPDATA% on Windows.
XDG_ONLY = unittest.skipIf(sys.platform == "win32", "relies on XDG_CONFIG_HOME layout")


class ComplianceControlTests(unittest.TestCase):
    @XDG_ONLY
    def test_config_is_private_and_supports_export_and_deletion(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmpdir}, clear=False):
                snippet = Snippet("Private", "local text", keyword=":p")
                config.save_state([snippet], Settings())
                config_file = Path(tmpdir) / "flitkey" / "config.json"

                if os.name == "posix":
                    self.assertEqual(stat.S_IMODE(config_file.stat().st_mode), 0o600)
                    self.assertEqual(stat.S_IMODE(config_file.parent.stat().st_mode), 0o700)

                export_file = Path(tmpdir) / "export.json"
                config.export_state(export_file)
                exported = json.loads(export_file.read_text(encoding="utf-8"))
                self.assertEqual(exported["snippets"][0]["label"], "Private")
                self.assertTrue(config.delete_state())
                self.assertFalse(config_file.exists())
                self.assertFalse(config.delete_state())

    @XDG_ONLY
    def test_delete_all_data_removes_backups_and_does_not_recreate_config(self) -> None:
        from PyQt6.QtWidgets import QApplication, QMessageBox
        from text_expander.app import AppController
        from text_expander.models import CapabilityReport

        app = QApplication.instance() or QApplication(["-platform", "offscreen"])
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmpdir}, clear=False):
                snippet = Snippet("Private", "secret", keyword=":s")
                config.save_state([snippet], Settings(autostart=True))
                backup = Path(tmpdir) / "flitkey" / "config.backup-20260101-000000.json"
                backup.write_text("{}", encoding="utf-8")

                fake_backend = unittest.mock.MagicMock()
                fake_backend.capability_report = CapabilityReport("x11", "X11", True, True, True, True, "OK")

                with patch("text_expander.app.create_backend", return_value=fake_backend), patch(
                    "text_expander.app.install_launcher"
                ), patch("text_expander.app.set_autostart") as mock_autostart, patch(
                    "PyQt6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes
                ), patch("PyQt6.QtWidgets.QMessageBox.information"):
                    ctrl = AppController(app)
                    mock_autostart.reset_mock()
                    ctrl.delete_all_data()

                config_file = Path(tmpdir) / "flitkey" / "config.json"
                self.assertFalse(config_file.exists())
                self.assertFalse(backup.exists())
                self.assertEqual(ctrl.snippets, [])
                self.assertFalse(ctrl.settings.autostart)
                mock_autostart.assert_called_once_with(False)


if __name__ == "__main__":
    unittest.main()
