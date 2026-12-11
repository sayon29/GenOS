import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox
from genos.config import Settings
from genos.generation import generate_application
from genos.launcher import Launcher
from genos.manager import ApplicationManager
from genos.runtime import RuntimeWindow, RecordForm


def test_render_create_edit_delete(qtbot, tmp_path, spec, monkeypatch):
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    window = RuntimeWindow(spec, manager.store(app_id))
    qtbot.addWidget(window)
    window.show()
    form = window.forms['entry']
    form.inputs['amount'].setText('12.50')
    form.inputs['description'].setText('Lunch')
    window.create(spec.components[2], form)
    c, table, fields = window.tables['records']
    assert table.rowCount() == 1
    assert window.metrics['total'][1].text() == '12.5'
    table.selectRow(0)
    def edit_dialog(dialog):
        editor = dialog.findChild(RecordForm)
        editor.inputs['amount'].setText('25')
        dialog.findChild(QDialogButtonBox).accepted.emit()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(QDialog, 'exec', edit_dialog)
    window.record_action(c, table, 'update')
    assert window.metrics['total'][1].text() == '25.0'
    table.selectRow(0)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Yes)
    window.record_action(c, table, 'delete')
    assert table.rowCount() == 0
    assert window.metrics['total'][1].text() == '0'


def test_launcher_mock_thread(qtbot, tmp_path):
    manager = ApplicationManager(tmp_path)
    launcher = Launcher(Settings(mode='mock', data_dir=tmp_path), manager)
    qtbot.addWidget(launcher)
    launcher.prompt.setPlainText('notes')
    launcher.generate()
    qtbot.waitUntil(lambda: launcher.generate_button.isEnabled(), timeout=10000)
    assert launcher.apps.count() == 1
    assert launcher.windows[0].spec.name == 'Notes'
    assert launcher.windows[0].forms['entry'].inputs['done'].isChecked() is False
    launcher.close()


def test_offline_launcher_and_saved_render(qtbot, tmp_path, spec, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('Provider initialized offline')
    monkeypatch.setattr('genos.generation.create_provider', forbidden)
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    launcher = Launcher(Settings(api_key='', provider='unknown'), manager)
    qtbot.addWidget(launcher)
    launcher.open_app(app_id)
    window = launcher.windows[0]
    window.forms['entry'].inputs['amount'].setText('5')
    window.forms['entry'].inputs['description'].setText('Offline')
    window.create(spec.components[2], window.forms['entry'])
    assert window.metrics['total'][1].text() == '5.0'
    launcher.close()


def test_invalid_response_keeps_launcher_apps(qtbot, tmp_path, spec, monkeypatch):
    from genos.verifier import SpecificationError
    manager = ApplicationManager(tmp_path)
    manager.save_new(spec)
    launcher = Launcher(Settings(mode='mock'), manager)
    qtbot.addWidget(launcher)
    def fail(*args):
        raise SpecificationError('Invalid specification')
    monkeypatch.setattr('genos.launcher.generate_application', fail)
    launcher.prompt.setPlainText('notes')
    launcher.generate()
    qtbot.waitUntil(lambda: launcher.generate_button.isEnabled(), timeout=10000)
    assert launcher.status.text() == 'Invalid specification'
    assert launcher.apps.count() == 1
    launcher.close()
