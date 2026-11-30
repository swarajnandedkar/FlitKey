from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from text_expander import platform

POSIX_ONLY = unittest.skipIf(sys.platform == "win32", "desktop entries are POSIX-only")


class PlatformSecurityTests(unittest.TestCase):
    def test_desktop_exec_arg_quotes_spaces_and_quotes(self) -> None:
        value = Path('/tmp/path with spaces/"quoted"/run.py')
        escaped = platform._desktop_exec_arg(value)
        self.assertTrue(escaped.startswith('"'))
        self.assertTrue(escaped.endswith('"'))
        self.assertIn('path with spaces', escaped)
        self.assertIn('\\"quoted\\"', escaped)

    @POSIX_ONLY
    def test_launcher_command_quotes_workspace_paths(self) -> None:
        with patch.object(platform, "app_root", return_value=Path("/tmp/has spaces/app")):
            command = platform.launcher_command()
        self.assertIn('"/tmp/has spaces/app/run.py"', command)
        self.assertTrue(command.startswith('"'))

    @POSIX_ONLY
    def test_desktop_entry_uses_quoted_exec_line(self) -> None:
        with patch.object(platform, "app_root", return_value=Path("/tmp/demo path")):
            content = platform.desktop_entry_content()
        self.assertIn("Name=FlitKey", content)
        exec_line = next(line for line in content.splitlines() if line.startswith("Exec="))
        self.assertIn('"/tmp/demo path/run.py"', exec_line)
        self.assertNotIn("X-GNOME-Autostart-enabled=true", content)

    @POSIX_ONLY
    def test_desktop_entry_autostart_flag_only_when_minimized(self) -> None:
        with patch.object(platform, "app_root", return_value=Path("/tmp/demo path")):
            autostart = platform.desktop_entry_content(start_minimized=True)
        self.assertIn("X-GNOME-Autostart-enabled=true", autostart)
        self.assertIn("--minimized", autostart)

    @POSIX_ONLY
    def test_install_launcher_skips_when_system_deb_entry_exists(self) -> None:
        with patch.object(platform, "is_linux", return_value=True):
            with patch.object(platform, "app_root", return_value=Path("/opt/flitkey")):
                with patch.object(Path, "exists", return_value=True):
                    self.assertIsNone(platform.install_launcher())

    def test_deb_and_flatpak_packaging_filters_and_dependencies(self) -> None:
        import json
        import tempfile
        import build_deb

        for name in (
            "FOUNDER_X_STRATEGY.md",
            "DISTRIBUTION.md",
            "error_to_improve.md",
            "handover.md",
            "product_plan.md",
            "skills-lock.json",
            "brag-output-2026-09-17",
        ):
            self.assertFalse(build_deb.should_copy(Path(name)), f"Should exclude {name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            deb_dir = Path(tmpdir)
            with patch.object(build_deb, "DEBIAN_DIR", deb_dir):
                build_deb.write_control()
            control = (deb_dir / "control").read_text(encoding="utf-8")
        self.assertIn("x11-utils", control)

        manifest_path = Path(__file__).resolve().parent.parent / "installer" / "xyz.flitkey.FlitKey.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        flitkey_mod = next(m for m in manifest["modules"] if m["name"] == "flitkey")
        joined = "\n".join(flitkey_mod["build-commands"])
        self.assertNotIn("cp -r *", joined)
        self.assertIn("run.py text_expander assets LICENSE README.md", joined)


if __name__ == "__main__":
    unittest.main()
