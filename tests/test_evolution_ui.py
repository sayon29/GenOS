import copy
import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox
from genos.config import Settings
from genos.launcher import Launcher
from genos.manager import ApplicationManager
from genos.runtime import RuntimeWindow, RecordForm
from genos.verifier import validate_spec


def spec_with_charts(spec, kind='pie'):
    raw=spec.model_dump()
    raw['components'].append(dict(id='chart',type='chart',label='Grouped amounts',collection='expenses',
        chart_type=kind,group_by='category',operation='sum',value_field='amount'))
    return validate_spec(raw)


@pytest.mark.parametrize('kind,amount,message', [
    ('pie',None,'No records'), ('pie',0,'No positive'), ('pie',-1,'negative'),
    ('bar',None,'No records'), ('bar',0,''), ('bar',-1,''), ('pie',1e100,''),
])
def test_chart_empty_zero_negative_and_large_values(qtbot,tmp_path,spec,kind,amount,message):
    spec=spec_with_charts(spec,kind)
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    store=manager.store(app_id)
    if amount is not None:
        store.create('expenses',dict(amount=amount,category='Food',description='Record',date='2026-12-11'))
    window=RuntimeWindow(spec,store)
    qtbot.addWidget(window)
    canvas=window.charts['chart'][1]
    assert message in canvas.state
    canvas.draw()  # Exercise the actual Matplotlib backend, not only calculations.


def test_chart_refresh_through_form_table_edit_and_delete(qtbot,tmp_path,spec,monkeypatch):
    spec=spec_with_charts(spec,'bar')
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    window=RuntimeWindow(spec,manager.store(app_id))
    qtbot.addWidget(window)
    form=window.forms['entry']
    form.inputs['amount'].setText('10')
    form.inputs['description'].setText('Record')
    window.create(next(c for c in spec.components if c.type=='form'),form)
    canvas=window.charts['chart'][1]
    assert canvas.values==[('Food',10)]
    c,table,_=window.tables['records']
    table.selectRow(0)
    def edit(dialog):
        dialog.findChild(RecordForm).inputs['amount'].setText('25')
        dialog.findChild(QDialogButtonBox).accepted.emit()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(QDialog,'exec',edit)
    window.record_action(c,table,'update')
    assert canvas.values==[('Food',25)]
    table.selectRow(0)
    monkeypatch.setattr(QMessageBox,'question',lambda *a: QMessageBox.StandardButton.Yes)
    window.record_action(c,table,'delete')
    assert canvas.values==[] and 'No records' in canvas.state


def test_modify_preview_apply_shared_views_and_history_restore(qtbot,tmp_path,spec):
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    launcher=Launcher(Settings(mode='mock'),manager)
    qtbot.addWidget(launcher)
    launcher.open_app(app_id)
    launcher.open_app(app_id)
    first,second=launcher.windows
    launcher.modify_app(app_id)
    dialog=launcher.modification_dialogs[app_id]
    assert not first.modify_button.isEnabled() and not second.modify_button.isEnabled()
    launcher.modify_app(app_id)
    assert len(launcher.modification_dialogs)==1
    dialog.instruction.setPlainText('Add a pie chart and a bar chart')
    before=(manager.directory(app_id)/'manifest.json').read_bytes()
    dialog.generate()
    dialog.generate()  # duplicate submission is ignored
    qtbot.waitUntil(lambda: dialog.worker is None,timeout=10000)
    assert dialog.apply_button.isEnabled()
    assert 'Added component' in dialog.preview.toPlainText()
    assert (manager.directory(app_id)/'manifest.json').read_bytes()==before
    dialog.apply()
    qtbot.waitUntil(lambda: app_id not in launcher.modification_dialogs)
    assert len(first.charts)==len(second.charts)==2
    assert first.modify_button.isEnabled() and second.modify_button.isEnabled()
    form=first.forms['entry']
    form.inputs['amount'].setText('12')
    form.inputs['description'].setText('Added after revision 1')
    first.create(next(c for c in first.spec.components if c.type=='form'),form)
    assert list(second.charts.values())[0][1].values==[('Food',12)]
    launcher.show_history(app_id)
    history=launcher.history_dialogs[-1]
    history.revisions.setCurrentRow(history.revisions.count()-1)
    assert history.restore_button.isEnabled()
    assert 'Historical manifest' in history.details.toPlainText()
    history.restore()
    assert not first.charts and not second.charts
    assert first.tables['records'][1].rowCount()==second.tables['records'][1].rowCount()==1
    assert manager.snapshot(app_id).revision==3
    launcher.close()


def test_preview_cancel_leaves_manifest_database_and_history_unchanged(qtbot,tmp_path,spec):
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    launcher=Launcher(Settings(mode='mock'),manager)
    qtbot.addWidget(launcher)
    before={name:(manager.directory(app_id)/name).read_bytes() for name in ('manifest.json','data.db')}
    launcher.modify_app(app_id)
    dialog=launcher.modification_dialogs[app_id]
    dialog.instruction.setPlainText('Add a bar chart')
    dialog.generate()
    qtbot.waitUntil(lambda: dialog.worker is None,timeout=10000)
    dialog.reject()
    qtbot.waitUntil(lambda: app_id not in launcher.modification_dialogs)
    assert manager.snapshot(app_id).revision==1
    for name,contents in before.items():
        assert (manager.directory(app_id)/name).read_bytes()==contents
    launcher.close()


@pytest.mark.parametrize('instruction',['invalid response','incompatible schema'])
def test_rejected_preview_cannot_apply(qtbot,tmp_path,spec,instruction):
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    launcher=Launcher(Settings(mode='mock'),manager)
    qtbot.addWidget(launcher)
    launcher.modify_app(app_id)
    dialog=launcher.modification_dialogs[app_id]
    dialog.instruction.setPlainText(instruction)
    dialog.generate()
    qtbot.waitUntil(lambda: dialog.worker is None,timeout=10000)
    assert not dialog.apply_button.isEnabled()
    assert 'rejected' in dialog.preview.toPlainText().lower()
    assert manager.snapshot(app_id).revision==1
    launcher.close()


def test_cancel_active_request_discards_late_result_and_guards_thread_lifetime(qtbot,tmp_path,spec,monkeypatch):
    from threading import Event
    import genos.evolution_ui as ui
    real=ui.propose_modification
    entered,release=Event(),Event()
    def delayed(*args):
        entered.set()
        release.wait(5)
        return real(*args)
    monkeypatch.setattr(ui,'propose_modification',delayed)
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    launcher=Launcher(Settings(mode='mock'),manager)
    qtbot.addWidget(launcher)
    launcher.modify_app(app_id)
    dialog=launcher.modification_dialogs[app_id]
    dialog.instruction.setPlainText('Add a pie chart')
    dialog.generate()
    qtbot.waitUntil(entered.is_set)
    dialog.reject()
    assert dialog.discarded and dialog.worker is not None
    assert not launcher.close()
    release.set()
    qtbot.waitUntil(lambda: app_id not in launcher.modification_dialogs,timeout=10000)
    assert manager.snapshot(app_id).revision==1
    launcher.close()


def test_stale_preview_ui_rejects_newer_rollback_revision(qtbot,tmp_path,spec):
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    launcher=Launcher(Settings(mode='mock'),manager)
    qtbot.addWidget(launcher)
    launcher.modify_app(app_id)
    dialog=launcher.modification_dialogs[app_id]
    dialog.instruction.setPlainText('Add a bar chart')
    dialog.generate()
    qtbot.waitUntil(lambda: dialog.worker is None)
    manager.revisions(app_id).rollback(1,manager.snapshot(app_id))
    dialog.apply()
    assert 'changed since' in dialog.status.text()
    assert not dialog.apply_button.isEnabled()
    assert manager.snapshot(app_id).revision==2
    launcher.close()


def test_modification_network_error_is_safe_and_does_not_apply(qtbot,tmp_path,spec,monkeypatch):
    from genos.llm.errors import LLMError
    import genos.modification as modification
    class Offline:
        def generate(self,*args):
            raise LLMError('Cannot connect to Gemini. Check your network and try again.')
    monkeypatch.setattr(modification,'create_provider',lambda _: Offline())
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    launcher=Launcher(Settings(mode='live'),manager)
    qtbot.addWidget(launcher)
    launcher.modify_app(app_id)
    dialog=launcher.modification_dialogs[app_id]
    dialog.instruction.setPlainText('Add a chart')
    dialog.generate()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert 'Cannot connect' in dialog.status.text()
    assert not dialog.apply_button.isEnabled() and manager.snapshot(app_id).revision==1
    launcher.close()


def test_saved_change_is_reported_accurately_when_view_reload_fails(qtbot,tmp_path,spec):
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    launcher=Launcher(Settings(mode='mock'),manager)
    qtbot.addWidget(launcher)
    launcher.modify_app(app_id)
    dialog=launcher.modification_dialogs[app_id]
    dialog.instruction.setPlainText('Add a bar chart')
    dialog.generate()
    qtbot.waitUntil(lambda: dialog.worker is None)
    def fail(*args):
        raise RuntimeError('PRIVATE-RELOAD-DETAIL')
    dialog.changed=fail
    dialog.apply()
    assert manager.snapshot(app_id).revision==2
    assert 'Changes were saved' in dialog.status.text()
    assert 'PRIVATE' not in dialog.status.text() and not dialog.apply_button.isEnabled()
    launcher.close()
