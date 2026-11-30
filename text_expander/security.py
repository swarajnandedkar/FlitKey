from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any


def _restrict_windows_path(path: Path, is_dir: bool = False) -> None:
    """Explicitly apply a user-only Windows DACL using icacls."""
    if os.name != "nt":
        return
    username = os.environ.get("USERNAME")
    if not username:
        return
    try:
        perm = f"{username}:(OI)(CI)F" if is_dir else f"{username}:F"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", perm],
            capture_output=True,
            check=False,
            creationflags=creationflags,
        )
    except Exception:
        pass


def ensure_private_directory(path: Path) -> Path:
    """Create a user data directory and restrict it on POSIX and Windows systems."""
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            path.chmod(0o700)
        except OSError:
            pass
    elif os.name == "nt":
        _restrict_windows_path(path, is_dir=True)
    return path


def _restrict_file(path: Path) -> None:
    if os.name == "posix":
        try:
            path.chmod(0o600)
        except OSError:
            pass
    elif os.name == "nt":
        _restrict_windows_path(path, is_dir=False)


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write JSON without exposing a partial file after a crash."""
    ensure_private_directory(path.parent)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        _restrict_file(temporary_path)
        os.replace(temporary_path, path)
        _restrict_file(path)
    finally:
        if temporary_path and temporary_path.exists():
            try:
                temporary_path.unlink()
            except OSError:
                pass
