from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, pyqtSignal

from ..models import CapabilityReport, Snippet


class RuntimeBackend(QObject):
    status_changed = pyqtSignal(str)
    snippet_triggered = pyqtSignal(str)  # snippet id
    # (snippet id, preserve_trailing_newline). Emitted instead of injecting when a
    # snippet has {{field}}/{{choice}} placeholders: the controller prompts on the
    # main thread and then calls inject_text(values=...) itself.
    fill_requested = pyqtSignal(str, bool)
    pause_toggled = pyqtSignal(bool)

    def __init__(self, capability_report: CapabilityReport):
        super().__init__()
        self.capability_report = capability_report
        # Guards all mutable state shared between the Qt main thread
        # (start/stop/reload/set_paused/inject from the picker) and the
        # backend's keyboard-listener thread. Reentrant because trigger
        # handling nests calls (e.g. _expand_keyword -> inject_text).
        self._state_lock = threading.RLock()
        self._paused = False
        self._pause_hotkey = "Ctrl+Alt+P"
        self._excluded_apps: list[str] = []

    def set_pause_hotkey(self, hotkey: str) -> None:
        with self._state_lock:
            self._pause_hotkey = hotkey.strip()

    def toggle_pause(self) -> bool:
        with self._state_lock:
            self._paused = not self._paused
            current_state = self._paused
        state = "Paused (Credential mode)" if current_state else "Running"
        self.status_changed.emit(state)
        self.pause_toggled.emit(current_state)
        return current_state

    def set_excluded_apps(self, apps: list[str]) -> None:
        with self._state_lock:
            self._excluded_apps = [a.lower().strip() for a in apps if a.strip()]

    def is_app_excluded(self, app_name: str) -> bool:
        if not app_name:
            return False
        with self._state_lock:
            if not self._excluded_apps:
                return False
            app_lower = app_name.lower()
            return any(excluded in app_lower for excluded in self._excluded_apps)

    def start(self, snippets: list[Snippet], case_sensitive: bool) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError

    def reload(self, snippets: list[Snippet], case_sensitive: bool) -> None:
        self.stop()
        self.start(snippets, case_sensitive)

    def set_paused(self, paused: bool) -> None:
        with self._state_lock:
            self._paused = paused
        state = "Paused" if paused else "Running"
        self.status_changed.emit(state)

    def can_inject_text(self) -> bool:
        return False

    def inject_text(
        self, text: str, preserve_trailing_newline: bool = True, values: dict[str, str] | None = None
    ) -> bool:
        return False
