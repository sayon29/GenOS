"""Architecture and data-integrity regressions; never use real user data or APIs."""
import ast
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from genos.config import Settings
from genos.generation import INSTRUCTIONS, generate_application
from genos.manager import ApplicationManager
from genos.verifier import SpecificationError, validate_spec


def tree_bytes(path):
    return {str(p.relative_to(path)): p.read_bytes() for p in path.rglob('*') if p.is_file()}


def test_large_valid_manifest_remains_reopenable(tmp_path):
    raw = {'schema_version': '1.0', 'name': 'Large generic application', 'description': '',
           'collections': [{'id': f'c{i}', 'label': 'Collection', 'fields': [
               {'id': f'f{j}', 'label': 'Field', 'type': 'enum',
                'options': [f'choice{k}' for k in range(20)]} for j in range(30)]} for i in range(6)],
           'components': [{'id': 'h', 'type': 'heading', 'label': 'Heading'}]}
    spec = validate_spec(raw)
    validate_spec(spec.model_dump())
    assert len(spec.model_dump_json(indent=2).encode()) > 100_000
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    assert (manager.directory(app_id) / 'manifest.json').stat().st_size <= 100_000
    assert ApplicationManager(tmp_path).load(app_id) == spec


@pytest.mark.parametrize('failure', ['manifest', 'database', 'publish'])
def test_failed_creation_cleans_staging_and_preserves_apps(tmp_path, spec, monkeypatch, failure):
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    store = manager.store(app_id)
    store.create('expenses', dict(amount=8, category='Food', description='Private record', date='2026-12-11'))
    before = tree_bytes(tmp_path)
    def fail(*args, **kwargs):
        raise OSError('Simulated filesystem failure')
    if failure == 'manifest':
        monkeypatch.setattr(Path, 'write_text', fail)
    elif failure == 'database':
        original = sqlite3.connect
        def fail_connect(database, *args, **kwargs):
            db = original(database, *args, **kwargs)
            db.close()
            raise OSError('Failure after database file creation')
        monkeypatch.setattr(sqlite3, 'connect', fail_connect)
    else:
        monkeypatch.setattr(Path, 'rename', fail)
    with pytest.raises(OSError):
        manager.save_new(spec)
    assert tree_bytes(tmp_path) == before
    assert [p.name for p in manager.apps_dir.iterdir()] == [app_id]


def test_invalid_spec_never_creates_directory(tmp_path, raw):
    manager = ApplicationManager(tmp_path)
    raw['components'][2]['collection'] = 'missing'
    with pytest.raises(SpecificationError):
        manager.save_new(raw)
    assert list(manager.apps_dir.iterdir()) == []


def test_missing_database_is_not_recreated(tmp_path, spec):
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    store = manager.store(app_id)
    path = manager.directory(app_id) / 'data.db'
    path.unlink()
    with pytest.raises(sqlite3.OperationalError):
        manager.store(app_id)
    assert not path.exists()
    with pytest.raises(sqlite3.OperationalError):
        store.list('expenses')
    assert not path.exists()


def test_opening_empty_database_does_not_repair_it_silently(tmp_path, spec):
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    path = manager.directory(app_id) / 'data.db'
    path.write_bytes(b'')
    with pytest.raises(sqlite3.OperationalError):
        manager.store(app_id)
    assert path.read_bytes() == b''


@pytest.mark.parametrize('name', ['manifest.json', 'data.db'])
def test_application_files_cannot_alias_other_apps(tmp_path, spec, name):
    manager = ApplicationManager(tmp_path)
    app_a, app_b = manager.save_new(spec), manager.save_new(spec)
    target = manager.directory(app_b) / name
    before = target.read_bytes()
    link = manager.directory(app_a) / name
    link.unlink()
    link.symlink_to(target)
    with pytest.raises(ValueError, match='symbolic links'):
        manager.store(app_a)
    assert target.read_bytes() == before


@pytest.mark.parametrize('bad', [b'\xffinvalid utf8', b'[' * 1500 + b']' * 1500, b'{bad json}'])
def test_bad_manifest_does_not_prevent_listing_healthy_apps(tmp_path, spec, bad):
    manager = ApplicationManager(tmp_path)
    healthy, broken = manager.save_new(spec), manager.save_new(spec)
    (manager.directory(broken) / 'manifest.json').write_bytes(bad)
    apps, errors = manager.list_apps()
    assert apps == [(healthy, spec.name)]
    assert errors == [broken]


def test_apps_and_collections_are_isolated_and_sql_is_parameterized(tmp_path, raw):
    raw['collections'].append({'id': 'other', 'label': 'Other', 'fields': [
        {'id': 'body', 'label': 'Body', 'type': 'text'}]})
    manager = ApplicationManager(tmp_path)
    a, b = manager.save_new(raw), manager.save_new(raw)
    first, second = manager.store(a), manager.store(b)
    injection = "'); DROP TABLE records; --"
    rid = first.create('other', {'body': injection})
    assert first.list('expenses') == [] and second.list('other') == []
    assert first.list('other')[0]['payload']['body'] == injection
    for collection in ('expenses', "other' OR 1=1 --"):
        with pytest.raises(ValueError):
            first.delete(collection, rid)
    with pytest.raises(ValueError):
        first.update('other', "' OR 1=1 --", {'body': 'replacement'})
    with pytest.raises(ValueError):
        second.delete('other', rid)
    assert first.list('other')[0]['payload']['body'] == injection
    manager.delete(b)
    assert first.list('other')[0]['id'] == rid


def test_generation_request_cannot_include_local_records_or_configured_secrets(tmp_path, spec, caplog):
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    manager.store(app_id).create('expenses', dict(amount=3, category='Other',
        description='PRIVATE-LOCAL-RECORD', date='2026-12-11'))
    captured = []
    class Provider:
        def generate(self, prompt, schema):
            captured.append((prompt, schema))
            return spec.model_dump()
    settings = Settings(api_key='PRIVATE-CREDENTIAL', data_dir=tmp_path)
    assert generate_application('A generic tracker', settings, Provider()) == spec
    assert captured[0][0] == INSTRUCTIONS + 'A generic tracker'
    request = json.dumps(captured)
    for secret in ('PRIVATE-LOCAL-RECORD', 'PRIVATE-CREDENTIAL', str(tmp_path)):
        assert secret not in request and secret not in caplog.text


def test_process_restart_and_offline_ui_crud(tmp_path):
    # Two independent Python processes, not just two manager objects.
    first = '''
import json
from pathlib import Path
from genos.manager import ApplicationManager
raw = {'schema_version': '1.0', 'name': 'Generic tracker', 'description': '',
       'collections': [{'id': 'items', 'label': 'Items', 'fields': [
           {'id': 'body', 'label': 'Body', 'type': 'text'}]}],
       'components': [{'id': 'entry', 'type': 'form', 'label': 'Entry', 'collection': 'items', 'operation': 'create'},
                      {'id': 'rows', 'type': 'table', 'label': 'Rows', 'collection': 'items', 'actions': ['update','delete']}]}
manager = ApplicationManager(Path(ROOT))
app_id = manager.save_new(raw)
manager.store(app_id).create('items', {'body': 'Saved in previous process'})
print(app_id)
'''.replace('ROOT', repr(str(tmp_path)))
    app_id = subprocess.run([sys.executable, '-c', first], check=True, capture_output=True, text=True).stdout.strip()
    second = '''
import builtins
import socket
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name == 'google' or name.startswith('google.'):
        raise AssertionError('Cloud SDK imported offline')
    return original(name, *args, **kwargs)
def no_network(*args, **kwargs):
    raise AssertionError('Network access attempted')
builtins.__import__ = guarded
socket.socket.connect = no_network
from pathlib import Path
from PySide6.QtWidgets import QApplication
from genos.config import Settings
from genos.manager import ApplicationManager
from genos.launcher import Launcher
app = QApplication([])
manager = ApplicationManager(Path(ROOT))
launcher = Launcher(Settings(provider='unimplemented', api_key=''), manager)
launcher.open_app(APP_ID)
window = launcher.windows[0]
store = window.store
assert store.list('items')[0]['payload']['body'] == 'Saved in previous process'
record_id = store.list('items')[0]['id']
store.update('items', record_id, {'body': 'Edited offline'})
window.refresh()
assert window.tables['rows'][1].item(0,0).text() == 'Edited offline'
store.delete('items', record_id)
assert store.list('items') == []
launcher.close()
'''.replace('ROOT', repr(str(tmp_path))).replace('APP_ID', repr(app_id))
    subprocess.run([sys.executable, '-c', second], check=True, capture_output=True, text=True)


def test_provider_sdk_and_executable_code_boundaries():
    root = Path(__file__).parents[1] / 'genos'
    for path in root.rglob('*.py'):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or '']
            else:
                modules = []
            if any(module.split('.')[0] in ('google', 'openai', 'groq', 'ollama') for module in modules):
                assert path.parent.name == 'llm' and path.name.endswith('_provider.py')
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in ('eval', 'exec', 'compile')


def test_record_transaction_rolls_back_on_failure(tmp_path, spec):
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(spec)
    store = manager.store(app_id)
    with pytest.raises(RuntimeError, match='Interrupted transaction'):
        with store.connect() as db:
            db.execute('INSERT INTO records(id,collection_id,payload) VALUES(?,?,?)',
                       ('test-record', 'expenses', json.dumps({'amount': 1})))
            raise RuntimeError('Interrupted transaction')
    assert store.list('expenses') == []
