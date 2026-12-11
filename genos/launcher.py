from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QListWidget, QListWidgetItem, QMessageBox)
from .generation import generate_application
from .llm.errors import LLMError
from .verifier import SpecificationError
from .runtime import RuntimeWindow


class GenerationWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, prompt, settings, parent=None):
        super().__init__(parent)
        self.prompt, self.settings = prompt, settings

    def run(self):
        try:
            self.succeeded.emit(generate_application(self.prompt, self.settings))
        except (LLMError, SpecificationError, ValueError) as exc:
            self.failed.emit(str(exc))
        except Exception:
            self.failed.emit('Application generation failed. Please try again.')


class Launcher(QMainWindow):
    def __init__(self, settings, manager):
        super().__init__()
        self.settings, self.manager = settings, manager
        self.worker = None
        self.windows = []
        self.modification_dialogs = {}
        self.history_dialogs = []
        self.setWindowTitle('GenOS')
        self.resize(650, 650)
        content = QWidget()
        layout = QVBoxLayout(content)
        self.setCentralWidget(content)
        title = QLabel('GenOS')
        title.setStyleSheet('font-size: 28px; font-weight: bold')
        layout.addWidget(title)
        layout.addWidget(QLabel('Describe the application you need'))
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText('Create a personal expense tracker with amount, category, description and date, a transaction table and total spending.')
        layout.addWidget(self.prompt)
        self.generate_button = QPushButton('Generate Application')
        self.generate_button.clicked.connect(self.generate)
        layout.addWidget(self.generate_button)
        self.status = QLabel(f'Ready — {settings.mode} mode')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addWidget(QLabel('Previously generated applications'))
        self.apps = QListWidget()
        self.apps.itemDoubleClicked.connect(lambda _: self.open_selected())
        layout.addWidget(self.apps)
        for label, callback in [('Open Application', self.open_selected), ('Delete Application', self.delete_selected)]:
            button = QPushButton(label)
            button.clicked.connect(callback)
            layout.addWidget(button)
        self.reload()

    def reload(self):
        self.apps.clear()
        apps, errors = self.manager.list_apps()
        for app_id, name in apps:
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, app_id)
            item.setToolTip(app_id)
            self.apps.addItem(item)
        if errors:
            self.status.setText(f'{len(errors)} saved application(s) could not be read. Check their manifests.')

    def generate(self):
        if self.worker is not None and self.worker.isRunning():
            return
        prompt = self.prompt.toPlainText()
        if not prompt.strip() or len(prompt) > 10000:
            self.status.setText('Enter an application description of 1–10,000 characters.')
            return
        self.generate_button.setEnabled(False)
        self.status.setText('Generating and validating application…')
        self.worker = GenerationWorker(prompt, self.settings, self)
        self.worker.succeeded.connect(self.generated)
        self.worker.failed.connect(self.status.setText)
        self.worker.finished.connect(lambda: self.generate_button.setEnabled(True))
        self.worker.start()

    def generated(self, spec):
        try:
            app_id = self.manager.save_new(spec)
            self.reload()
            self.open_app(app_id)
            self.status.setText('Application saved and opened.')
        except Exception:
            self.status.setText('Could not save or open the application. Check the data directory.')

    def open_app(self, app_id):
        window = RuntimeWindow(self.manager.load(app_id), self.manager.store(app_id), managed=True)
        window.modify_requested.connect(lambda: self.modify_app(app_id))
        window.history_requested.connect(lambda: self.show_history(app_id))
        window.records_changed.connect(lambda: self.refresh_records(app_id, window))
        window.modify_button.setEnabled(app_id not in self.modification_dialogs)
        self.windows.append(window)
        window.destroyed.connect(lambda: self.windows.remove(window) if window in self.windows else None)
        window.show()

    def refresh_records(self, app_id, origin):
        for window in list(self.windows):
            if window is not origin and window.store.path.parent.name == app_id:
                try:
                    window.refresh()
                except Exception:
                    self.status.setText('Could not refresh an application view. Reopen it to check local storage.')

    def definition_changed(self, app_id):
        self.reload()
        spec = self.manager.load(app_id)
        for window in list(self.windows):
            if window.store.path.parent.name == app_id:
                window.reload_definition(spec, self.manager.store(app_id))
                window.modify_button.setEnabled(app_id not in self.modification_dialogs)

    def modify_app(self, app_id):
        if app_id in self.modification_dialogs:
            self.modification_dialogs[app_id].raise_()
            return
        from .evolution_ui import ModificationDialog
        try:
            dialog = ModificationDialog(self.manager, app_id, self.settings, self.definition_changed, self)
            self.modification_dialogs[app_id] = dialog
            def released():
                self.modification_dialogs.pop(app_id, None)
                for window in list(self.windows):
                    if window.store.path.parent.name == app_id:
                        window.modify_button.setEnabled(True)
            dialog.destroyed.connect(released)
            for window in self.windows:
                if window.store.path.parent.name == app_id:
                    window.modify_button.setEnabled(False)
            dialog.show()
        except Exception:
            self.status.setText('Could not open modification. Check the application revision history.')

    def show_history(self, app_id):
        from .evolution_ui import HistoryDialog
        try:
            dialog = HistoryDialog(self.manager, app_id, self.definition_changed, self)
            self.history_dialogs.append(dialog)
            dialog.destroyed.connect(lambda: self.history_dialogs.remove(dialog) if dialog in self.history_dialogs else None)
            dialog.show()
        except Exception:
            self.status.setText('Could not read version history. Preserve the application directory and check recovery.')

    def open_selected(self):
        if self.apps.currentItem():
            try:
                self.open_app(self.apps.currentItem().data(Qt.ItemDataRole.UserRole))
            except Exception:
                self.status.setText('Could not open the saved application. Check its manifest and database.')

    def delete_selected(self):
        item = self.apps.currentItem()
        if item and QMessageBox.question(self, 'Delete application', 'Permanently delete this application and all its records?') == QMessageBox.StandardButton.Yes:
            app_id = item.data(Qt.ItemDataRole.UserRole)
            if app_id in self.modification_dialogs:
                self.status.setText('Close or cancel the modification dialog before deleting this application.')
                return
            for dialog in list(self.history_dialogs):
                if dialog.app_id == app_id:
                    dialog.close()
            # Close open views before removing their database.
            for window in list(self.windows):
                if window.store.path.parent.name == app_id:
                    window.close()
            try:
                self.manager.delete(app_id)
                self.reload()
            except OSError:
                self.status.setText('Could not delete the application. Check directory permissions.')

    def closeEvent(self, event):
        if (self.worker is not None and self.worker.isRunning()) or any(
            dialog.worker is not None for dialog in self.modification_dialogs.values()):
            self.status.setText('Generation is still running. Wait for completion before closing GenOS.')
            event.ignore()
            return
        for dialog in list(self.modification_dialogs.values()) + list(self.history_dialogs):
            dialog.close()
        for window in list(self.windows):
            window.close()
        event.accept()
