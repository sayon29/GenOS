import copy
import json
from pathlib import Path
import pytest
from genos.config import Settings, PROJECT_ROOT
from genos.generation import generate_application
from genos.manager import ApplicationManager
from genos.storage import RecordStore, validate_record
from genos.verifier import validate_spec, SpecificationError
from genos.llm.base import LLMProvider
from genos.llm.factory import create_provider
from genos.llm.mock_provider import MockProvider
from genos.llm.errors import LLMError


def test_valid(spec):
    assert spec.schema_version == '1.0'


@pytest.mark.parametrize('mutation', [
    lambda r: r.update(unknown='bad'),
    lambda r: r.update(schema_version='2'),
    lambda r: r['components'][0].update(type='script'),
    lambda r: r['components'][2].update(operation='execute'),
    lambda r: r['components'][2].update(collection='missing'),
    lambda r: r['components'][2].update(fields=['missing']),
    lambda r: r['components'].append(copy.deepcopy(r['components'][0])),
    lambda r: r['collections'].append(copy.deepcopy(r['collections'][0])),
    lambda r: r['collections'][0]['fields'].append(copy.deepcopy(r['collections'][0]['fields'][0])),
    lambda r: r['components'][-1].update(fields=['description']),
    lambda r: r['collections'][0]['fields'][1].update(options=[]),
    lambda r: r['collections'][0]['fields'][1].update(options=['a','a']),
    lambda r: r['components'][2].update(fields=['amount']),
    lambda r: r['components'][0].update(operation='sum'),
    lambda r: r['components'][3].update(operation='delete'),
    lambda r: r['components'][-1].update(operation='count', fields=['amount']),
    lambda r: r['components'][3].update(actions=['delete','delete']),
    lambda r: r['collections'][0]['fields'][0].update(options=['a']),
    lambda r: r.update(description='x'*100001),
])
def test_rejects(raw, mutation):
    mutation(raw)
    with pytest.raises(SpecificationError):
        validate_spec(raw)


def expense(amount=12.5):
    return dict(amount=amount, category='Food', description='Lunch', date='2026-12-11')


def test_crud_restart_and_manifest(tmp_path, spec):
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    store = manager.store(app_id)
    record = store.create('expenses', expense())
    assert store.aggregate('expenses', 'sum', 'amount') == 12.5
    store.update('expenses', record, expense(20))
    restarted = ApplicationManager(tmp_path)
    assert restarted.load(app_id) == spec
    assert restarted.store(app_id).list('expenses')[0]['payload']['amount'] == 20
    assert restarted.store(app_id).aggregate('expenses', 'count') == 1
    restarted.store(app_id).delete('expenses', record)
    assert store.list('expenses') == []
    second = manager.save_new(spec)
    assert second != app_id
    manager.delete(app_id)
    assert manager.list_apps()[0] == [(second, spec.name)]


@pytest.mark.parametrize('payload', [expense(True), expense(float('nan')), expense(float('inf')),
    dict(expense(), unknown='x'), dict(expense(), category='invalid'),
    dict(expense(), date='2026-02-30'), dict(expense(), description='')])
def test_invalid_records(spec, payload):
    with pytest.raises(ValueError):
        validate_record(spec.collections[0], payload)


def test_all_field_types(tmp_path):
    from genos.schema import Collection
    c = Collection(id='items', label='Items', fields=[
        dict(id='i',label='Integer',type='integer'),
        dict(id='b',label='Boolean',type='boolean'),
        dict(id='text',label='Text',type='multiline_text',required=False)])
    assert validate_record(c, dict(i=1,b=False)) == dict(i=1,b=False,text=None)
    for values in [dict(i=1.5,b=False),dict(i=True,b=True),dict(i=1,b=1)]:
        with pytest.raises(ValueError):
            validate_record(c, values)


def test_mock_generation():
    assert generate_application('expense tracker', Settings(mode='mock')).name == 'Expense Tracker'
    assert generate_application('notes', Settings(mode='mock')).name == 'Notes'
    assert isinstance(create_provider(Settings(mode='mock', provider='unsupported')), MockProvider)
    with pytest.raises(LLMError):
        create_provider(Settings(provider='unsupported'))


def test_bad_provider_does_not_touch_app(tmp_path, spec):
    class Bad(LLMProvider):
        def generate(self, prompt, schema):
            return {'bad': 'response'}
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    manager.store(app_id).create('expenses', expense())
    before = (manager.directory(app_id) / 'manifest.json').read_bytes()
    with pytest.raises(SpecificationError):
        generate_application('anything', Settings(), Bad())
    assert (manager.directory(app_id) / 'manifest.json').read_bytes() == before
    assert manager.store(app_id).aggregate('expenses', 'count') == 1


def test_config_shell_and_relative_path(monkeypatch, tmp_path):
    import genos.config as config
    monkeypatch.setattr(config, 'PROJECT_ROOT', tmp_path)
    (tmp_path / '.env').write_text('GENOS_MODE=live\nLLM_MODEL=from-file\nGENOS_DATA_DIR=relative\n')
    monkeypatch.setenv('GENOS_MODE', 'mock')
    monkeypatch.setenv('LLM_MODEL', 'shell-model')
    monkeypatch.delenv('GENOS_DATA_DIR', raising=False)
    before = (tmp_path / '.env').read_bytes()
    monkeypatch.chdir(tmp_path.parent)
    settings = Settings.load()
    assert settings.mode == 'mock' and settings.model == 'shell-model'
    assert settings.data_dir == tmp_path / 'relative'
    assert (tmp_path / '.env').read_bytes() == before
    assert 'secret-key' not in repr(Settings(api_key='secret-key'))


def test_path_rejected(tmp_path):
    with pytest.raises(ValueError):
        ApplicationManager(tmp_path).load('../../escape')


def test_offline_no_sdk_imports(tmp_path):
    import subprocess, sys
    code = '''
import builtins
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name == 'google' or name.startswith('google.'):
        raise AssertionError('cloud SDK imported during offline use')
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
from genos.config import Settings
from genos.manager import ApplicationManager
from genos.generation import generate_application
from pathlib import Path
manager = ApplicationManager(Path(DATA))
spec = generate_application('notes', Settings(mode='mock'))
app_id = manager.save_new(spec)
assert manager.load(app_id).name == 'Notes'
assert manager.store(app_id).list('notes') == []
'''.replace('DATA', repr(str(tmp_path)))
    subprocess.run([sys.executable, '-c', code], check=True)
