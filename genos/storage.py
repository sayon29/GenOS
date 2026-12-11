import json
import math
import sqlite3
from datetime import date
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
from .schema import Collection


def validate_record(collection: Collection, payload: dict) -> dict:
    fields = {f.id: f for f in collection.fields}
    if not isinstance(payload, dict) or payload.keys() - fields.keys():
        raise ValueError('Record contains unknown fields.')
    result = {}
    for key, f in fields.items():
        value = payload.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            if f.required:
                raise ValueError(f'{f.label} is required.')
            result[key] = None
            continue
        valid = False
        if f.type in ('text', 'multiline_text'):
            valid = isinstance(value, str) and len(value) <= 10000
        elif f.type == 'enum':
            valid = isinstance(value, str) and value in f.options
        elif f.type == 'boolean':
            valid = type(value) is bool
        elif f.type == 'integer':
            valid = type(value) is int and -(2**63) <= value < 2**63
        elif f.type == 'number':
            valid = type(value) in (int, float) and abs(value) <= 1e100 and math.isfinite(value)
        elif f.type == 'date':
            try:
                valid = isinstance(value, str) and date.fromisoformat(value).isoformat() == value
            except ValueError:
                pass
        if not valid:
            raise ValueError(f'{f.label} must be a valid {f.type} value.')
        result[key] = value
    return result


class RecordStore:
    def __init__(self, path, spec, *, initialize=True):
        self.path = Path(path)
        self.collections = {c.id: c for c in spec.collections}
        with self.connect(create=initialize) as db:
            if not initialize:
                db.execute('SELECT id, collection_id, payload, created_at, updated_at FROM records LIMIT 0')
                return
            db.execute('''CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY, collection_id TEXT NOT NULL, payload TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')))''')

    @contextmanager
    def connect(self, *, create=False):
        # Transactions commit/rollback, then always release the connection.
        if self.path.is_symlink():
            raise ValueError('Application databases cannot be symbolic links.')
        mode = 'rwc' if create else 'rw'
        db = sqlite3.connect(self.path.absolute().as_uri() + '?mode=' + mode, uri=True)
        try:
            with db:
                yield db
        finally:
            db.close()

    def _collection(self, collection):
        if collection not in self.collections:
            raise ValueError('Unknown collection.')
        return self.collections[collection]

    def list(self, collection):
        self._collection(collection)
        with self.connect() as db:
            return [dict(id=r[0], payload=json.loads(r[1])) for r in db.execute(
                'SELECT id,payload FROM records WHERE collection_id=? ORDER BY created_at,id', (collection,))]

    def create(self, collection, payload):
        payload = validate_record(self._collection(collection), payload)
        record_id = str(uuid4())
        with self.connect() as db:
            db.execute('INSERT INTO records(id,collection_id,payload) VALUES(?,?,?)',
                       (record_id, collection, json.dumps(payload, allow_nan=False)))
        return record_id

    def update(self, collection, record_id, payload):
        payload = validate_record(self._collection(collection), payload)
        with self.connect() as db:
            changed = db.execute("UPDATE records SET payload=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND collection_id=?",
                                (json.dumps(payload, allow_nan=False), record_id, collection)).rowcount
            if not changed:
                raise ValueError('Record no longer exists.')

    def delete(self, collection, record_id):
        self._collection(collection)
        with self.connect() as db:
            if not db.execute('DELETE FROM records WHERE id=? AND collection_id=?', (record_id, collection)).rowcount:
                raise ValueError('Record no longer exists.')

    def aggregate(self, collection, operation, field=None):
        schema = self._collection(collection)
        if operation == 'count':
            return len(self.list(collection))
        if operation != 'sum' or not any(f.id == field and f.type in ('number', 'integer') for f in schema.fields):
            raise ValueError('Invalid aggregation.')
        return sum(row['payload'].get(field) or 0 for row in self.list(collection))
