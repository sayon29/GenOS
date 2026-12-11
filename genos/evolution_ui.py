"""Native proposal/preview and offline revision-history dialogs."""
from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QPlainTextEdit,
    QPushButton, QLabel, QListWidget, QListWidgetItem)
from .modification import propose_modification
from .llm.errors import LLMError
from .verifier import SpecificationError
from .compatibility import CompatibilityError, modification_preview
from .versions import RevisionError


class ModificationWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, snapshot, instruction, settings, parent=None):
        super().__init__(parent)
        self.snapshot, self.instruction, self.settings = snapshot, instruction, settings

    def run(self):
        try:
            self.succeeded.emit(propose_modification(self.snapshot, self.instruction, self.settings))
        except (LLMError, SpecificationError, CompatibilityError) as exc:
            self.failed.emit(str(exc))
        except Exception:
            self.failed.emit('Modification failed. No proposed changes were applied.')


class ModificationDialog(QDialog):
    def __init__(self, manager, app_id, settings, changed, parent=None):
        super().__init__(parent)
        self.manager, self.app_id, self.settings, self.changed = manager, app_id, settings, changed
        self.snapshot = manager.snapshot(app_id)
        self.proposal = None
        self.worker = None
        self.discarded = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle('Modify with AI — GenOS')
        self.resize(700, 600)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f'Based on revision {self.snapshot.revision}. Describe presentation changes:'))
        self.instruction = QPlainTextEdit()
        layout.addWidget(self.instruction)
        self.generate_button = QPushButton('Generate modification preview')
        self.generate_button.clicked.connect(self.generate)
        layout.addWidget(self.generate_button)
        self.status = QLabel('The database will remain unchanged.')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        layout.addWidget(self.preview)
        controls = QHBoxLayout()
        self.apply_button = QPushButton('Apply Changes')
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        controls.addWidget(self.apply_button)
        self.cancel_button = QPushButton('Cancel')
        self.cancel_button.clicked.connect(self.reject)
        controls.addWidget(self.cancel_button)
        layout.addLayout(controls)

    def generate(self):
        if self.worker is not None:
            return
        instruction = self.instruction.toPlainText()
        if not instruction.strip() or len(instruction) > 10_000:
            self.status.setText('Enter a modification instruction of 1–10,000 characters.')
            return
        try:
            self.snapshot = self.manager.snapshot(self.app_id)
        except (ValueError, OSError):
            self.status.setText('Cannot read the current application revision.')
            return
        self.proposal = None
        self.apply_button.setEnabled(False)
        self.generate_button.setEnabled(False)
        self.preview.clear()
        self.status.setText('Generating and validating proposal…')
        worker = ModificationWorker(self.snapshot, instruction, self.settings, self)
        self.worker = worker
        worker.succeeded.connect(self.received)
        worker.failed.connect(self.failed)
        worker.finished.connect(self.finished_request)
        worker.start()

    def received(self, proposal):
        if self.discarded:
            return
        self.proposal = proposal
        self.preview.setPlainText(proposal.preview)
        self.apply_button.setEnabled(True)
        self.status.setText('Preview only. Review these changes, then apply or cancel.')

    def failed(self, message):
        if not self.discarded:
            self.status.setText(message)
            self.preview.setPlainText('Proposal rejected. No active manifest or records changed.')

    def finished_request(self):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.deleteLater()
        self.generate_button.setEnabled(True)
        if self.discarded:
            super().reject()

    def apply(self):
        if self.proposal is None or self.worker is not None:
            return
        try:
            self.manager.apply(self.app_id, self.proposal)
        except (RevisionError, CompatibilityError, SpecificationError) as exc:
            self.status.setText(str(exc))
            self.apply_button.setEnabled(False)
            return
        except OSError:
            self.status.setText('Could not save changes. Reopen the app to check recovery before trying again.')
            self.apply_button.setEnabled(False)
            return
        self.apply_button.setEnabled(False)
        try:
            self.changed(self.app_id)
        except Exception:
            self.status.setText('Changes were saved, but a view could not reload. Close and reopen the application.')
            return
        self.accept()

    def reject(self):
        if self.worker is not None:
            # Do not terminate a live network thread or apply its late result.
            self.discarded = True
            self.proposal = None
            self.apply_button.setEnabled(False)
            self.cancel_button.setEnabled(False)
            self.status.setText('Cancelled. Waiting for the pending request to finish safely; no changes will be applied.')
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


class HistoryDialog(QDialog):
    def __init__(self, manager, app_id, changed, parent=None):
        super().__init__(parent)
        self.manager, self.app_id, self.changed = manager, app_id, changed
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle('Version history — GenOS')
        self.resize(750, 650)
        layout = QVBoxLayout(self)
        self.status = QLabel('Rollback restores functionality and preserves all current records.')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.revisions = QListWidget()
        layout.addWidget(self.revisions)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        layout.addWidget(self.details)
        self.restore_button = QPushButton('Restore revision')
        self.restore_button.setEnabled(False)
        self.restore_button.clicked.connect(self.restore)
        layout.addWidget(self.restore_button)
        close = QPushButton('Close')
        close.clicked.connect(self.reject)
        layout.addWidget(close)
        self.revisions.currentItemChanged.connect(self.inspect)
        self.reload()

    def reload(self):
        self.snapshot = self.manager.snapshot(self.app_id)
        self.entries = {e.revision: e for e in self.manager.revisions(self.app_id).history()}
        self.revisions.clear()
        self.restore_button.setEnabled(False)
        for entry in reversed(list(self.entries.values())):
            item = QListWidgetItem(f'{entry.revision:04d} | {entry.created_at} | {entry.kind} | {entry.description}')
            item.setData(Qt.ItemDataRole.UserRole, entry.revision)
            self.revisions.addItem(item)

    def inspect(self, item, previous=None):
        self.restore_button.setEnabled(False)
        if item is None:
            return
        entry = self.entries[item.data(Qt.ItemDataRole.UserRole)]
        try:
            summary = modification_preview(self.snapshot.manifest, entry.manifest)
            self.details.setPlainText(summary + '\n\nHistorical manifest:\n' + entry.manifest.model_dump_json(indent=2))
            self.restore_button.setEnabled(True)
        except (ValueError, OSError):
            self.details.setPlainText('This historical manifest is invalid or incompatible with the current storage schema.')

    def restore(self):
        item = self.revisions.currentItem()
        if item is None:
            return
        revision = item.data(Qt.ItemDataRole.UserRole)
        try:
            self.manager.revisions(self.app_id).rollback(revision, self.snapshot)
        except (RevisionError, CompatibilityError, SpecificationError) as exc:
            self.status.setText(str(exc))
            self.restore_button.setEnabled(False)
            return
        except OSError:
            self.status.setText('Could not restore. Reopen the app to check recovery.')
            self.restore_button.setEnabled(False)
            return
        try:
            self.changed(self.app_id)
            self.reload()
            self.status.setText(f'Restored revision {revision} as a new revision. Current records were preserved.')
        except Exception:
            self.status.setText('Revision was restored, but a view could not reload. Close and reopen the application.')
            self.restore_button.setEnabled(False)
