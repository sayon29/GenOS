import copy
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from genos.aggregation import grouped_values
from genos.compatibility import CompatibilityError, modification_preview, verify_compatibility
from genos.config import Settings
from genos.generation import generate_application
from genos.manager import ApplicationManager
from genos.modification import propose_modification
from genos.verifier import SpecificationError, validate_spec
from genos.versions import RevisionError, StaleRevisionError


@pytest.fixture
def state(tmp_path, spec):
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    return manager, app_id


def chart(kind='pie', operation='sum', **overrides):
    return dict(id='spending_chart', type='chart', label='Grouped values', collection='expenses',
                chart_type=kind, group_by='category', operation=operation,
                value_field='amount' if operation == 'sum' else None, **overrides)


def with_chart(raw, **kwargs):
    raw = copy.deepcopy(raw)
    raw['components'].append(chart(**kwargs))
    return validate_spec(raw)


@pytest.mark.parametrize('kind', ['pie', 'bar'])
@pytest.mark.parametrize('operation', ['sum', 'count'])
def test_chart_definitions(raw, kind, operation):
    assert with_chart(raw, kind=kind, operation=operation).components[-1].type == 'chart'


@pytest.mark.parametrize('change', [
    {'collection': 'missing'}, {'group_by': 'missing'}, {'value_field': 'description'},
    {'value_field': None}, {'operation': 'create'}, {'chart_type': 'line'},
    {'group_by': 'amount'}, {'group_by': 'description', 'fields': ['amount']},
    {'actions': ['delete']}, {'chart_type': None},
])
def test_invalid_charts(raw, change):
    component = chart()
    component.update(change)
    raw['components'].append(component)
    with pytest.raises(SpecificationError):
        validate_spec(raw)


def test_count_rejects_value_field_and_nonchart_rejects_chart_properties(raw):
    raw['components'].append(chart(operation='count'))
    raw['components'][-1]['value_field'] = 'amount'
    with pytest.raises(SpecificationError):
        validate_spec(raw)
    raw['components'].pop()
    raw['components'][0]['group_by'] = 'category'
    with pytest.raises(SpecificationError):
        validate_spec(raw)


def seed(manager, app_id):
    store = manager.store(app_id)
    for description, category, amount in [('Lunch','Food',150), ('Coffee','Food',100),
            ('Auto fare','Travel',80), ('Bus ticket','Travel',200), ('Textbook','Education',500)]:
        store.create('expenses', dict(description=description, category=category, amount=amount, date='2026-12-11'))
    return store


def test_grouped_values_and_optional_missing(tmp_path, raw):
    raw['collections'][0]['fields'][0]['required'] = False
    raw['collections'][0]['fields'][1]['required'] = False
    spec = with_chart(raw)
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    store = seed(manager, app_id)
    assert dict(grouped_values(store, spec.components[-1])) == {'Food':250, 'Travel':280, 'Education':500}
    store.create('expenses', dict(description='Missing', amount=None, category=None, date='2026-12-11'))
    assert dict(grouped_values(store, spec.components[-1]))['(Missing)'] == 0
    count = spec.components[-1].model_copy(update={'operation':'count','value_field':None})
    assert dict(grouped_values(store, count)) == {'Food':2,'Travel':2,'Education':1,'(Missing)':1}


@pytest.mark.parametrize('mutation', [
    lambda r: r['collections'].pop(),
    lambda r: r['collections'][0].update(id='different'),
    lambda r: r['collections'][0]['fields'].pop(),
    lambda r: r['collections'][0]['fields'][0].update(id='renamed'),
    lambda r: r['collections'][0]['fields'][0].update(type='integer'),
    lambda r: r['collections'][0]['fields'][0].update(required=False),
    lambda r: r['collections'][0]['fields'][1].update(options=['Food','Travel','Other']),
    lambda r: r['collections'][0]['fields'].append(dict(id='extra',label='Extra',type='text')),
])
def test_storage_changes_rejected(spec, mutation):
    raw = spec.model_dump()
    mutation(raw)
    # Structurally/semantically invalid candidates are rejected even earlier.
    with pytest.raises((CompatibilityError, SpecificationError)):
        verify_compatibility(spec, validate_spec(raw))


def test_display_metadata_and_order_are_compatible(spec):
    raw = spec.model_dump()
    raw.update(name='Renamed', description='Changed description')
    raw['collections'][0]['label'] = 'New collection label'
    raw['collections'][0]['fields'][0]['label'] = 'New field label'
    raw['components'].reverse()
    candidate = validate_spec(raw)
    verify_compatibility(spec, candidate)
    preview = modification_preview(spec, candidate)
    assert preview == modification_preview(spec, candidate)
    assert 'Reordered components' in preview and 'Changed field label' in preview
    assert 'Changed application name' in preview and 'compatible' in preview


def test_mandatory_expense_evolution_and_rollback(state):
    manager, app_id = state
    store = seed(manager, app_id)
    before = store.list('expenses')
    db_before = store.path.read_bytes()
    initial_manifest = (manager.directory(app_id)/'manifest.json').read_bytes()
    settings = Settings(mode='mock')
    assert store.aggregate('expenses','sum','amount') == 1030
    assert store.aggregate('expenses','count') == 5
    proposal = propose_modification(manager.snapshot(app_id),
        'Add a pie chart and a bar chart showing total spending grouped by category. Preserve all existing fields, records and functionality.', settings)
    assert store.path.read_bytes() == db_before
    assert (manager.directory(app_id)/'manifest.json').read_bytes() == initial_manifest
    assert 'Added component' in proposal.preview
    manager.apply(app_id, proposal)
    spec = manager.load(app_id)
    charts = [c for c in spec.components if c.type == 'chart']
    assert len(charts) == 2
    assert dict(grouped_values(store, charts[0])) == {'Food':250,'Travel':280,'Education':500}
    assert store.list('expenses') == before and store.path.read_bytes() == db_before
    proposal = propose_modification(manager.snapshot(app_id),
        'Remove the bar chart and transaction count metric. Keep the pie chart, expense form, transaction table and total spending.', settings)
    assert 'Removed component' in proposal.preview
    manager.apply(app_id, proposal)
    spec = manager.load(app_id)
    assert [c.chart_type for c in spec.components if c.type == 'chart'] == ['pie']
    assert not any(c.type == 'metric' and c.operation == 'count' for c in spec.components)
    store.create('expenses',dict(description='Dinner',category='Food',amount=200,date='2026-12-11'))
    db_with_dinner = store.path.read_bytes()
    original_versions = {p.name:p.read_bytes() for p in (manager.directory(app_id)/'versions').glob('*.json')}
    manager.revisions(app_id).rollback(1, manager.snapshot(app_id))
    assert manager.load(app_id).model_dump_json().encode() == initial_manifest
    assert store.path.read_bytes() == db_with_dinner
    assert store.aggregate('expenses','sum','amount') == 1230
    assert store.aggregate('expenses','count') == 6
    history = manager.revisions(app_id).history()
    assert [e.revision for e in history] == [1,2,3,4]
    assert history[-1].kind == 'rollback' and history[-1].restored_from == 1
    for name, contents in original_versions.items():
        assert (manager.directory(app_id)/'versions'/name).read_bytes() == contents


def test_legacy_initialization_is_lazy_and_leaves_manifest_and_db_unchanged(state):
    manager, app_id = state
    directory = manager.directory(app_id)
    shutil.rmtree(directory/'versions')
    (directory/'.revision.lock').unlink()
    before = {p.name:p.read_bytes() for p in directory.iterdir() if p.is_file()}
    manager.load(app_id)
    assert not (directory/'versions').exists()
    assert manager.snapshot(app_id).revision == 1
    assert manager.snapshot(app_id).revision == 1
    for name, contents in before.items():
        assert (directory/name).read_bytes() == contents
    assert len(manager.revisions(app_id).history()) == 1


def test_cancelled_and_stale_proposals(state):
    manager, app_id = state
    snapshot = manager.snapshot(app_id)
    before = (manager.directory(app_id)/'manifest.json').read_bytes()
    cancelled = propose_modification(snapshot,'Add a pie chart',Settings(mode='mock'))
    assert (manager.directory(app_id)/'manifest.json').read_bytes() == before
    assert len(manager.revisions(app_id).history()) == 1
    manager.apply(app_id, cancelled)
    another = propose_modification(snapshot,'Rename heading',Settings(mode='mock'))
    with pytest.raises(StaleRevisionError):
        manager.apply(app_id, another)
    assert len(manager.revisions(app_id).history()) == 2


@pytest.mark.parametrize('instruction,error', [('invalid response',SpecificationError),('incompatible schema',CompatibilityError)])
def test_mock_rejected_proposals_leave_app_unchanged(state,instruction,error):
    manager, app_id = state
    before = (manager.directory(app_id)/'manifest.json').read_bytes()
    with pytest.raises(error):
        propose_modification(manager.snapshot(app_id),instruction,Settings(mode='mock'))
    assert (manager.directory(app_id)/'manifest.json').read_bytes() == before
    assert len(manager.revisions(app_id).history()) == 1


def test_only_one_competing_update_can_commit(state):
    manager, app_id = state
    proposal = propose_modification(manager.snapshot(app_id),'Add a bar chart',Settings(mode='mock'))
    def apply(_):
        try:
            manager.apply(app_id, proposal)
            return 'committed'
        except StaleRevisionError:
            return 'stale'
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(apply, range(2))) == ['committed','stale']
    assert len(manager.revisions(app_id).history()) == 2


@pytest.mark.parametrize('stage', ['journal_before','journal_after','version_before','version_after','manifest_before','manifest_after'])
def test_interrupted_update_recovery(state,monkeypatch,stage):
    import genos.versions as versions
    manager, app_id = state
    store = seed(manager,app_id)
    db_before = store.path.read_bytes()
    proposal = propose_modification(manager.snapshot(app_id),'Add a bar chart',Settings(mode='mock'))
    original = versions.write_file
    fired = []
    def failing(path, content, **kwargs):
        kind = 'journal' if path.name == '.pending-revision.json' else 'version' if path.parent.name == 'versions' else 'manifest'
        if stage == kind+'_before' and not fired:
            fired.append(True)
            raise OSError('Simulated interruption')
        original(path,content,**kwargs)
        if stage == kind+'_after' and not fired:
            fired.append(True)
            raise OSError('Simulated interruption')
    with monkeypatch.context() as patch:
        patch.setattr(versions,'write_file',failing)
        with pytest.raises((RevisionError,OSError)):
            manager.apply(app_id,proposal)
    restarted = ApplicationManager(manager.apps_dir.parent)
    active = restarted.load(app_id)
    history = restarted.revisions(app_id).history()
    if stage == 'journal_before':
        assert len(history) == 1 and active == proposal.base.manifest
    else:
        assert len(history) == 2 and active == proposal.candidate
    assert not (manager.directory(app_id)/'.pending-revision.json').exists()
    assert store.path.read_bytes() == db_before


def test_journal_cleanup_failure_recovers_without_duplicate_revision(state,monkeypatch):
    manager,app_id=state
    proposal=propose_modification(manager.snapshot(app_id),'Add a pie chart',Settings(mode='mock'))
    original=Path.unlink
    def failing(path,*args,**kwargs):
        if path.name=='.pending-revision.json':
            raise OSError('Cleanup interrupted')
        return original(path,*args,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path,'unlink',failing)
        with pytest.raises(RevisionError):
            manager.apply(app_id,proposal)
    assert manager.load(app_id)==proposal.candidate
    assert len(manager.revisions(app_id).history())==2
    with pytest.raises(StaleRevisionError):
        manager.apply(app_id,proposal)


def test_atomic_manifest_replacement_and_immutable_versions(state,monkeypatch):
    import genos.versions as versions
    manager,app_id=state
    proposal=propose_modification(manager.snapshot(app_id),'Add a pie chart',Settings(mode='mock'))
    old=(manager.directory(app_id)/'manifest.json').read_bytes()
    original=versions.os.replace
    seen=[]
    def inspect(source,target):
        if Path(target).name=='manifest.json':
            assert Path(target).read_bytes()==old
            assert validate_spec(json.loads(Path(source).read_text()))==proposal.candidate
            seen.append(True)
        return original(source,target)
    monkeypatch.setattr(versions.os,'replace',inspect)
    manager.apply(app_id,proposal)
    assert seen==[True]
    first=manager.directory(app_id)/'versions'/'0001.json'
    before=first.read_bytes()
    with pytest.raises(FileExistsError):
        versions.write_file(first,'{}',immutable=True)
    assert first.read_bytes()==before


def test_incompatible_rollback_is_rejected(state):
    manager,app_id=state
    proposal=propose_modification(manager.snapshot(app_id),'Add a pie chart',Settings(mode='mock'))
    manager.apply(app_id,proposal)
    path=manager.directory(app_id)/'versions'/'0001.json'
    raw=json.loads(path.read_text())
    raw['manifest']['collections'][0]['fields'][0]['required']=False
    path.write_text(json.dumps(raw))  # simulate an externally corrupted historical snapshot
    db=(manager.directory(app_id)/'data.db').read_bytes()
    with pytest.raises(CompatibilityError):
        manager.revisions(app_id).rollback(1,manager.snapshot(app_id))
    assert (manager.directory(app_id)/'data.db').read_bytes()==db
    assert len(manager.revisions(app_id).history())==2


def test_assignment_generality(tmp_path):
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(generate_application('University assignment manager',Settings(mode='mock')))
    store=manager.store(app_id)
    for priority in ('High','High','Low'):
        store.create('assignments',dict(course='Math',title='Work',deadline='2026-12-11',priority=priority,completed=False))
    proposal=propose_modification(manager.snapshot(app_id),'Add a bar chart showing the number of assignments grouped by priority.',Settings(mode='mock'))
    manager.apply(app_id,proposal)
    c=manager.load(app_id).components[-1]
    assert c.operation=='count'
    assert dict(grouped_values(store,c))=={'High':2,'Low':1}


def test_modification_prompt_privacy_and_provider_independence(state,caplog):
    from genos.llm.errors import LLMError
    manager,app_id=state
    store=seed(manager,app_id)
    store.create('expenses',dict(description='PRIVATE-RECORD',category='Food',amount=3,date='2026-12-11'))
    class Provider:
        def generate(self,prompt,schema):
            assert 'PRIVATE-RECORD' not in prompt and 'PRIVATE-KEY' not in prompt
            assert 'GEMINI_API_KEY' not in prompt and 'data.db' not in prompt
            task=json.loads(prompt.split('\nGENOS_MODIFICATION_JSON\n')[1])
            assert set(task)=={'manifest','instruction'}
            candidate=task['manifest']
            candidate['name']='Renamed'
            return candidate
    proposal=propose_modification(manager.snapshot(app_id),'Rename app',Settings(api_key='PRIVATE-KEY'),Provider())
    assert proposal.candidate.name=='Renamed'
    assert 'PRIVATE' not in caplog.text
    class Unavailable:
        def generate(self,*args):
            raise LLMError('Cannot connect to provider.')
    with pytest.raises(LLMError):
        propose_modification(manager.snapshot(app_id),'Add a chart',Settings(),Unavailable())
    assert len(manager.revisions(app_id).history())==1


def test_missing_group_label_does_not_merge_literal_text(tmp_path, raw):
    raw['collections'][0]['fields'][2]['required']=False
    raw['components'].append(dict(id='chart',type='chart',label='By text',collection='expenses',
        chart_type='bar',group_by='description',operation='count'))
    spec=validate_spec(raw)
    manager=ApplicationManager(tmp_path)
    app_id=manager.save_new(spec)
    store=manager.store(app_id)
    for description in (None,'(Missing)'):
        store.create('expenses',dict(amount=1,category='Food',description=description,date='2026-12-11'))
    assert dict(grouped_values(store,spec.components[-1]))=={'(Missing)':1,'(Missing) (empty)':1}


def test_unrecoverable_journal_conflicts_are_explicit_and_do_not_rewrite_app(state,monkeypatch):
    import genos.versions as versions
    manager,app_id=state
    proposal=propose_modification(manager.snapshot(app_id),'Add a bar chart',Settings(mode='mock'))
    original=versions.write_file
    def fail(path,content,**kwargs):
        if path.parent.name=='versions':
            raise OSError('Interrupted')
        return original(path,content,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(versions,'write_file',fail)
        with pytest.raises(RevisionError):
            manager.apply(app_id,proposal)
    journal=manager.directory(app_id)/'.pending-revision.json'
    raw=json.loads(journal.read_text())
    raw['base_digest']='incorrect'
    journal.write_text(json.dumps(raw))
    active=manager.directory(app_id)/'manifest.json'
    before=active.read_bytes()
    with pytest.raises(RevisionError,match='recover'):
        manager.load(app_id)
    assert active.read_bytes()==before and journal.exists()


def test_modified_app_charts_history_and_rollback_after_offline_process_restart(state):
    import subprocess,sys
    manager,app_id=state
    seed(manager,app_id)
    proposal=propose_modification(manager.snapshot(app_id),'Add a pie chart and a bar chart',Settings(mode='mock'))
    manager.apply(app_id,proposal)
    code='''
import builtins,socket
original=builtins.__import__
def guarded(name,*args,**kwargs):
    if name=='google' or name.startswith('google.'):
        raise AssertionError('Cloud SDK imported offline')
    return original(name,*args,**kwargs)
def forbidden(*args,**kwargs):
    raise AssertionError('Network used offline')
builtins.__import__=guarded
socket.socket.connect=forbidden
from pathlib import Path
from PySide6.QtWidgets import QApplication
from genos.manager import ApplicationManager
from genos.launcher import Launcher
from genos.config import Settings
app=QApplication([])
manager=ApplicationManager(Path(ROOT))
launcher=Launcher(Settings(provider='unimplemented',api_key=''),manager)
launcher.open_app(APP_ID)
window=launcher.windows[0]
assert len(window.charts)==2
assert dict(next(iter(window.charts.values()))[1].values)=={'Food':250,'Travel':280,'Education':500}
store=window.store
record=store.list('expenses')[0]
payload=dict(record['payload']); payload['amount']+=1
store.update('expenses',record['id'],payload)
window.refresh()
assert sum(v for _,v in next(iter(window.charts.values()))[1].values)==1031
assert len(manager.revisions(APP_ID).history())==2
manager.revisions(APP_ID).rollback(1,manager.snapshot(APP_ID))
launcher.definition_changed(APP_ID)
assert not window.charts
assert store.aggregate('expenses','sum','amount')==1031
assert len(manager.revisions(APP_ID).history())==3
launcher.close()
'''.replace('ROOT',repr(str(manager.apps_dir.parent))).replace('APP_ID',repr(app_id))
    subprocess.run([sys.executable,'-c',code],check=True,capture_output=True,text=True)


def test_preview_is_bound_to_application_identity_even_with_identical_manifests(state,spec):
    manager,app_id=state
    second=manager.save_new(spec)
    proposal=propose_modification(manager.snapshot(app_id),'Add a pie chart',Settings(mode='mock'))
    with pytest.raises(StaleRevisionError,match='different application'):
        manager.apply(second,proposal)
    assert manager.snapshot(second).revision==1


@pytest.mark.parametrize('mutation', [
    lambda raw: raw['components'][0].update(type='python'),
    lambda raw: raw['components'].append(dict(id='bad',type='chart',label='Bad reference',collection='expenses',
        chart_type='bar',group_by='missing',operation='count')),
])
def test_invalid_provider_candidates_are_rejected_before_preview_or_save(state,mutation):
    manager,app_id=state
    class Provider:
        def generate(self,*args):
            raw=manager.load(app_id).model_dump()
            mutation(raw)
            return raw
    with pytest.raises(SpecificationError):
        propose_modification(manager.snapshot(app_id),'Change interface',Settings(),Provider())
    assert manager.snapshot(app_id).revision==1


def test_apply_rechecks_compatibility_after_preview(state):
    manager,app_id=state
    proposal=propose_modification(manager.snapshot(app_id),'Add a pie chart',Settings(mode='mock'))
    proposal.candidate.collections[0].fields[0].required=False
    with pytest.raises(CompatibilityError):
        manager.apply(app_id,proposal)
    assert manager.snapshot(app_id).revision==1


def test_live_modification_never_falls_back_to_mock(state,monkeypatch):
    from genos.llm.errors import LLMError
    from genos.llm.mock_provider import MockProvider
    def forbidden(*args):
        raise AssertionError('Unexpected mock fallback')
    monkeypatch.setattr(MockProvider,'generate',forbidden)
    manager,app_id=state
    with pytest.raises(LLMError,match='Unsupported LLM_PROVIDER'):
        propose_modification(manager.snapshot(app_id),'Add a chart',Settings(mode='live',provider='unknown'))


def test_preview_exposes_changed_values_and_chart_placement(spec):
    raw=spec.model_dump()
    raw['components'][0]['label']='Changed heading'
    raw['components'].insert(1,chart())
    preview=modification_preview(spec,validate_spec(raw))
    assert 'Changed heading' in preview
    assert 'pie chart; group by category; sum of amount' in preview
    assert 'Component order: heading → spending_chart' in preview
