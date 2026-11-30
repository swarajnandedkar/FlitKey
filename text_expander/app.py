from __future__ import annotations

import time
from pathlib import Path

from PyQt6.QtCore import QObject
from PyQt6.QtGui import QAction, QGuiApplication, QIcon
from PyQt6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QSystemTrayIcon

from .branding import APP_NAME, ICON_FILE
from .config import delete_state, export_state, import_state, load_state, save_state
from .gui.excluded_apps_dialog import ExcludedAppsDialog
from .gui.fill_dialog import FillDialog
from .gui.main_window import MainWindow
from .gui.packs_dialog import PacksDialog
from .gui.picker_dialog import SnippetPickerDialog
from .gui.snippet_dialog import SnippetDialog
from .importers import import_snippets_from_file
from .models import Settings, Snippet, normalize_hotkey
from .packs import load_pack_snippets, merge_pack_snippets
from .platform import install_launcher, set_autostart
from .placeholders import collect_fields, render_placeholders
from .runtime.factory import create_backend


class AppController(QObject):
    def __init__(self, app: QApplication):
        super().__init__()
        self.app = app
        self.snippets, self.settings = load_state()
        self.window = MainWindow()
        self.window.setWindowIcon(self._load_icon())
        self.window.update_snippets(self.snippets)
        self.window.update_settings(self.settings)

        self.backend = create_backend()
        self._tray_available = QSystemTrayIcon.isSystemTrayAvailable()
        self._active_modal_open = False
        self.backend.capability_report.tray_supported = self._tray_available
        self.window.update_capabilities(self.backend.capability_report)

        self.tray = QSystemTrayIcon(self._load_icon(), self.app)
        self.tray.setToolTip(APP_NAME)
        self.tray.setContextMenu(self._build_tray_menu())
        self.tray.activated.connect(self._tray_activated)

        self.window.add_requested.connect(self.add_snippet)
        self.window.edit_requested.connect(self.edit_snippet)
        self.window.delete_requested.connect(self.delete_snippet)
        self.window.toggle_requested.connect(self.toggle_snippet)
        self.window.import_requested.connect(self.import_snippets)
        self.window.packs_requested.connect(self.open_expansion_packs)
        self.window.pause_toggled.connect(self.set_paused)
        self.window.autostart_toggled.connect(self.set_autostart_enabled)
        self.window.notify_toggled.connect(self.set_notify_on_expansion)
        self.window.picker_requested.connect(self.open_picker)
        self.window.remove_pack_requested.connect(self.remove_pack)
        self.window.excluded_apps_requested.connect(self.open_excluded_apps)
        self.window.export_data_requested.connect(self.export_data)
        self.window.import_backup_requested.connect(self.import_data)
        self.window.delete_all_data_requested.connect(self.delete_all_data)
        self.window.quit_requested.connect(self.quit)

        self.window.start_minimized_checkbox.toggled.connect(self._settings_checkbox_changed)
        self.window.case_sensitive_checkbox.toggled.connect(self._settings_checkbox_changed)
        self.backend.status_changed.connect(self._update_status)
        self.backend.snippet_triggered.connect(self._notify_snippet_triggered)
        self.backend.fill_requested.connect(self._fill_and_inject)
        self.backend.pause_toggled.connect(self.set_paused)

        install_launcher()
        if self.settings.autostart:
            set_autostart(True)

        self._start_backend()
        if self._tray_available:
            self.tray.show()
        self._update_status(self.backend.capability_report.status_message)

    def _load_icon(self) -> QIcon:
        assets_dir = Path(__file__).resolve().parent.parent / "assets"
        for name in ("new-flitkey-logo.png", "flitkey.png", "icon.png", "flitkey.svg"):
            candidate = assets_dir / name
            if candidate.exists():
                icon = QIcon(str(candidate))
                if not icon.isNull():
                    return icon
        icon = QIcon.fromTheme("preferences-desktop-keyboard-shortcuts")
        if not icon.isNull():
            return icon
        return QIcon(str(assets_dir / ICON_FILE))


    def _build_tray_menu(self) -> QMenu:
        menu = QMenu()
        show_action = QAction(f"Open {APP_NAME}", menu)
        picker_action = QAction("Quick insert", menu)
        self.pause_action = QAction("Pause", menu)
        quit_action = QAction("Quit", menu)

        show_action.triggered.connect(self.show_window)
        picker_action.triggered.connect(self.open_picker)
        self.pause_action.triggered.connect(lambda: self.set_paused(not self.settings.paused))
        quit_action.triggered.connect(self.quit)

        menu.addAction(show_action)
        menu.addAction(picker_action)
        menu.addAction(self.pause_action)
        menu.addSeparator()
        excluded_action = QAction("Excluded apps…", menu)
        excluded_action.triggered.connect(self.open_excluded_apps)
        menu.addAction(excluded_action)
        export_action = QAction("Export data…", menu)
        import_backup_action = QAction("Import backup…", menu)
        delete_data_action = QAction("Delete all data…", menu)
        export_action.triggered.connect(self.export_data)
        import_backup_action.triggered.connect(self.import_data)
        delete_data_action.triggered.connect(self.delete_all_data)
        menu.addAction(export_action)
        menu.addAction(import_backup_action)
        menu.addAction(delete_data_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        return menu

    def _start_backend(self) -> None:
        self.backend.set_pause_hotkey(self.settings.pause_hotkey)
        self.backend.set_excluded_apps(self.settings.excluded_apps)
        self.backend.start(self.snippets, self.settings.case_sensitive)
        self.backend.set_paused(self.settings.paused)
        self._sync_pause_action()

    def show_initial_window(self, start_minimized: bool = False) -> None:
        if start_minimized or (self._tray_available and self.settings.start_minimized):
            return
        self.show_window()

    def show_window(self) -> None:
        self.window.update_snippets(self.snippets)
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def open_excluded_apps(self) -> None:
        dialog = ExcludedAppsDialog(self.settings.excluded_apps, self.window)
        if dialog.exec():
            self.settings.excluded_apps = dialog.get_excluded_apps()
            self._persist()
            self.backend.set_excluded_apps(self.settings.excluded_apps)

    def handle_remote_command(self, command: str) -> None:
        if command == "picker":
            self.open_picker()
        elif command == "show":
            self.show_window()

    def add_snippet(self) -> None:
        dialog = SnippetDialog(self.window)
        if dialog.exec():
            snippet = dialog.snippet()
            if not self._validate_snippet(snippet):
                return
            self.snippets.append(snippet)
            self._persist_and_reload()

    def edit_snippet(self, snippet_id: str) -> None:
        snippet = self._find_snippet(snippet_id)
        if not snippet:
            return
        dialog = SnippetDialog(self.window, snippet)
        if dialog.exec():
            replacement = dialog.snippet()
            if not self._validate_snippet(replacement, exclude_id=snippet_id):
                return
            index = self.snippets.index(snippet)
            self.snippets[index] = replacement
            self._persist_and_reload()

    def delete_snippet(self, snippet_id: str) -> None:
        snippet = self._find_snippet(snippet_id)
        if not snippet or not self.window.confirm_delete(snippet):
            return
        self.snippets = [item for item in self.snippets if item.id != snippet_id]
        self._persist_and_reload()

    def toggle_snippet(self, snippet_id: str) -> None:
        snippet = self._find_snippet(snippet_id)
        if not snippet:
            return
        snippet.enabled = not snippet.enabled
        self._persist_and_reload()

    def import_snippets(self) -> None:
        file_path_str, _ = QFileDialog.getOpenFileName(
            self.window,
            "Import Snippets",
            "",
            "Supported Files (*.yml *.yaml *.ahk *.csv *.tsv *.json *.txt);;Espanso YAML (*.yml *.yaml);;AutoHotkey (*.ahk);;CSV / TSV (*.csv *.tsv);;JSON (*.json);;All Files (*.*)",
        )
        if not file_path_str:
            return

        try:
            imported = import_snippets_from_file(Path(file_path_str))
            if not imported:
                QMessageBox.information(
                    self.window,
                    "Import Snippets",
                    "No valid snippets found in the selected file.",
                )
                return

            updated_snippets, added_count = merge_pack_snippets(self.snippets, imported)
            skipped_count = len(imported) - added_count
            self.snippets = updated_snippets
            self._persist_and_reload()
            if skipped_count:
                message = f"Imported {added_count} new snippet(s); skipped {skipped_count} duplicate(s)."
            else:
                message = f"Successfully imported {added_count} snippet(s)."
            QMessageBox.information(
                self.window,
                "Import Successful",
                message,
            )
        except Exception as error:
            QMessageBox.warning(
                self.window,
                "Import Error",
                f"Could not import snippets from file:\n{error}",
            )

    def open_expansion_packs(self) -> None:
        dialog = PacksDialog(self.window)
        if dialog.exec():
            selected_packs, filter_os = dialog.get_selected_packs()
            if not selected_packs:
                return
            target_platform = None if filter_os else "all"
            new_snippets: list[Snippet] = []
            for pack in selected_packs:
                new_snippets.extend(load_pack_snippets(pack.file_path, target_platform=target_platform))

            updated_snippets, added_count = merge_pack_snippets(self.snippets, new_snippets)
            self.snippets = updated_snippets
            self._persist_and_reload()
            QMessageBox.information(
                self.window,
                "Expansion Packs Installed",
                f"Successfully installed expansion packs!\nAdded {added_count} new snippet(s).",
            )


    def remove_pack(self, pack_id: str) -> None:
        count = sum(1 for s in self.snippets if s.pack_id == pack_id)
        confirm = QMessageBox.question(
            self.window,
            "Remove Pack",
            f"Remove all {count} snippet(s) from pack '{pack_id}'?\nSnippets you edited will be removed too.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.snippets = [s for s in self.snippets if s.pack_id != pack_id]
        self._persist_and_reload()

    def set_paused(self, paused: bool) -> None:
        self.settings.paused = paused
        self.backend.set_paused(paused)
        self._persist()
        self.window.update_settings(self.settings)
        self._sync_pause_action()

    def set_autostart_enabled(self, enabled: bool) -> None:
        self.settings.autostart = enabled
        set_autostart(enabled)
        self._persist()

    def set_notify_on_expansion(self, enabled: bool) -> None:
        self.settings.notify_on_expansion = enabled
        self._persist()

    def export_data(self) -> None:
        destination_str, _ = QFileDialog.getSaveFileName(
            self.window,
            "Export Data",
            "flitkey-export.json",
            "JSON (*.json);;All Files (*)",
        )
        if not destination_str:
            return
        try:
            export_state(Path(destination_str))
            QMessageBox.information(
                self.window,
                "Export Data",
                f"Data exported to:\n{destination_str}",
            )
        except (OSError, ValueError) as error:
            QMessageBox.warning(self.window, "Export Data", f"Export failed:\n{error}")

    def import_data(self) -> None:
        source_str, _ = QFileDialog.getOpenFileName(
            self.window,
            "Import Backup",
            "",
            "JSON (*.json);;All Files (*)",
        )
        if not source_str:
            return
        confirm = QMessageBox.question(
            self.window,
            "Import Backup",
            "Importing replaces ALL current snippets and settings.\n"
            "A backup of the current data is saved first.\n\nContinue?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            import_state(Path(source_str))
        except (OSError, ValueError, TypeError, AttributeError) as error:
            QMessageBox.warning(self.window, "Import Backup", f"Import failed:\n{error}")
            return
        self.snippets, self.settings = load_state()
        self._persist_and_reload()
        QMessageBox.information(
            self.window,
            "Import Backup",
            f"Imported {len(self.snippets)} snippet(s).",
        )

    def delete_all_data(self) -> None:
        confirm = QMessageBox.question(
            self.window,
            "Delete All Data",
            "This permanently deletes all snippets and settings from this device.\n\nContinue?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        delete_state()
        set_autostart(False)
        self.snippets, self.settings = [], Settings()
        self._reload_ui_and_backend()
        QMessageBox.information(
            self.window,
            "Delete All Data",
            "All local data has been deleted.",
        )

    def _wait_for_focus_restore(self) -> None:
        self.app.processEvents()
        time.sleep(0.08)

    def open_picker(self) -> None:
        if self._active_modal_open:
            return
        self._active_modal_open = True
        try:
            parent = self.window if self.window.isVisible() else None
            dialog = SnippetPickerDialog(self.snippets, parent)
            dialog.raise_()
            dialog.activateWindow()
            if not dialog.exec() or not dialog.selected_snippet:
                return
            self._inject_or_copy(dialog.selected_snippet)
        finally:
            self._active_modal_open = False

    def _prompt_fields(self, snippet: Snippet) -> dict[str, str] | None:
        """Return field values for the snippet, or None if it needs none / the user cancelled."""
        fields = collect_fields(snippet.expansion_text)
        if not fields:
            return {}
        parent = self.window if self.window.isVisible() else None
        dialog = FillDialog(snippet.label, fields, parent)
        dialog.raise_()
        dialog.activateWindow()
        return dialog.values() if dialog.exec() else None

    def _fill_and_inject(self, snippet_id: str, preserve_trailing_newline: bool) -> None:
        if self._active_modal_open:
            return
        snippet = self._find_snippet(snippet_id)
        if not snippet:
            return
        self._active_modal_open = True
        try:
            values = self._prompt_fields(snippet)
        finally:
            self._active_modal_open = False
        if values is None:
            return
        if self.backend.can_inject_text():
            self._wait_for_focus_restore()
        if self.backend.inject_text(snippet.expansion_text, preserve_trailing_newline, values):
            self._notify_snippet_triggered(snippet.id)

    def _inject_or_copy(self, snippet: Snippet) -> None:
        values = self._prompt_fields(snippet)
        if values is None:
            return
        if self.backend.can_inject_text():
            self._wait_for_focus_restore()
            if self.backend.inject_text(snippet.expansion_text, values=values):
                self._notify_snippet_triggered(snippet.id)
                return

        rendered_text = render_placeholders(snippet.expansion_text, values).replace("{{cursor}}", "")
        clipboard = QGuiApplication.clipboard()
        clipboard.setText(rendered_text)
        self._record_use(snippet)
        if self.settings.notify_on_expansion and self._tray_available:
            self.tray.showMessage(f"{APP_NAME} copied text", f"{snippet.label} copied to clipboard.")

    def _settings_checkbox_changed(self) -> None:
        self.settings.start_minimized = self.window.start_minimized_checkbox.isChecked()
        self.settings.case_sensitive = self.window.case_sensitive_checkbox.isChecked()
        self.settings.notify_on_expansion = self.window.notify_checkbox.isChecked()
        self._persist()
        self.backend.reload(self.snippets, self.settings.case_sensitive)

    def _persist(self) -> None:
        save_state(self.snippets, self.settings)

    def _reload_ui_and_backend(self) -> None:
        self.window.update_snippets(self.snippets)
        self.window.update_settings(self.settings)
        self.backend.set_pause_hotkey(self.settings.pause_hotkey)
        self.backend.set_excluded_apps(self.settings.excluded_apps)
        self.backend.reload(self.snippets, self.settings.case_sensitive)
        self.backend.set_paused(self.settings.paused)
        self._sync_pause_action()

    def _persist_and_reload(self) -> None:
        self._persist()
        self._reload_ui_and_backend()

    def _find_snippet(self, snippet_id: str) -> Snippet | None:
        return next((snippet for snippet in self.snippets if snippet.id == snippet_id), None)

    def _conflicts_with_pause_hotkey(self, candidate: Snippet) -> bool:
        if candidate.trigger_type != "hotkey" or not candidate.hotkey:
            return False
        pause_hotkey = normalize_hotkey(self.settings.pause_hotkey)
        return bool(pause_hotkey and normalize_hotkey(candidate.hotkey) == pause_hotkey)

    def _duplicate_enabled_keyword(self, candidate: Snippet, exclude_id: str | None = None) -> Snippet | None:
        if candidate.trigger_type != "keyword" or not candidate.enabled or not candidate.keyword:
            return None
        target = candidate.keyword if self.settings.case_sensitive else candidate.keyword.lower()
        for snippet in self.snippets:
            if snippet.id == exclude_id or not snippet.enabled or snippet.trigger_type != "keyword":
                continue
            existing = snippet.keyword if self.settings.case_sensitive else snippet.keyword.lower()
            if existing == target:
                return snippet
        return None

    def _validate_snippet(self, candidate: Snippet, exclude_id: str | None = None) -> bool:
        if self._conflicts_with_pause_hotkey(candidate):
            QMessageBox.warning(
                self.window,
                "Reserved hotkey",
                f"That hotkey is reserved for Pause/Resume ({self.settings.pause_hotkey}).",
            )
            return False
        if self._duplicate_hotkey(candidate, exclude_id=exclude_id):
            QMessageBox.warning(self.window, "Duplicate hotkey", "Another snippet already uses that hotkey.")
            return False
        duplicate = self._duplicate_enabled_keyword(candidate, exclude_id=exclude_id)
        if duplicate is not None:
            confirm = QMessageBox.question(
                self.window,
                "Duplicate keyword",
                f"Another enabled snippet ('{duplicate.label}') already uses keyword '{candidate.keyword}'.\n\nSave anyway?",
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return False
        return True

    def _find_snippet(self, snippet_id: str) -> Snippet | None:
        return next((snippet for snippet in self.snippets if snippet.id == snippet_id), None)

    def _duplicate_hotkey(self, candidate: Snippet, exclude_id: str | None = None) -> bool:
        if candidate.trigger_type != "hotkey" or not candidate.hotkey:
            return False
        normalized = normalize_hotkey(candidate.hotkey)
        for snippet in self.snippets:
            if snippet.id == exclude_id:
                continue
            if snippet.trigger_type == "hotkey" and normalize_hotkey(snippet.hotkey) == normalized:
                return True
        return False

    def _update_status(self, message: str) -> None:
        self.window.status_label.setText(message)
        if self.settings.paused:
            self.tray.setToolTip(f"{APP_NAME} (Paused)")
        else:
            self.tray.setToolTip(APP_NAME)

    def _record_use(self, snippet: Snippet) -> None:
        snippet.use_count += 1
        self._persist()
        # Counts don't affect trigger matching or table row structure,
        # so update stats in-place to avoid table stutter and lost selection.
        if self.window.isVisible():
            self.window.update_snippet_usage(snippet.id, snippet.use_count, self.snippets)

    def _notify_snippet_triggered(self, snippet_id: str) -> None:
        snippet = self._find_snippet(snippet_id)
        if not snippet:
            return
        self._record_use(snippet)
        if self.settings.notify_on_expansion and self._tray_available:
            self.tray.showMessage(f"{APP_NAME} expanded a snippet", snippet.label)

    def _sync_pause_action(self) -> None:
        hotkey_hint = f" ({self.settings.pause_hotkey})" if self.settings.pause_hotkey else ""
        self.pause_action.setText(f"Resume{hotkey_hint}" if self.settings.paused else f"Pause{hotkey_hint}")

    def _tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in {QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick}:
            self.show_window()

    def quit(self) -> None:
        self.backend.stop()
        self.tray.hide()
        self.app.quit()
