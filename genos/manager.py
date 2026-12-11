import json
import shutil
from uuid import UUID, uuid4
from .storage import RecordStore
from .verifier import validate_spec


class ApplicationManager:
    def __init__(self, data_dir):
        self.apps_dir = data_dir / 'apps'
        self.apps_dir.mkdir(parents=True, exist_ok=True)

    def directory(self, app_id):
        try:
            if str(UUID(app_id)) != app_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise ValueError('Invalid application ID.') from None
        path = self.apps_dir / app_id
        if path.is_symlink():
            raise ValueError('Application directories cannot be symbolic links.')
        return path

    def save_new(self, spec):
        spec = validate_spec(spec.model_dump() if hasattr(spec, 'model_dump') else spec)
        app_id = str(uuid4())
        staging = self.apps_dir / ('.' + app_id)
        staging.mkdir()
        try:
            (staging / 'manifest.json').write_text(spec.model_dump_json(indent=2), encoding='utf-8')
            RecordStore(staging / 'data.db', spec)
            staging.rename(self.directory(app_id))
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return app_id

    def load(self, app_id):
        path = self.directory(app_id) / 'manifest.json'
        if path.stat().st_size > 100_000:
            raise ValueError('Saved manifest exceeds 100 KB.')
        return validate_spec(json.loads(path.read_text(encoding='utf-8')))

    def list_apps(self):
        apps, errors = [], []
        for path in sorted(self.apps_dir.iterdir()):
            if path.name.startswith('.') or not path.is_dir():
                continue
            try:
                apps.append((path.name, self.load(path.name).name))
            except (ValueError, OSError):
                errors.append(path.name)
        return apps, errors

    def store(self, app_id):
        return RecordStore(self.directory(app_id) / 'data.db', self.load(app_id))

    def delete(self, app_id):
        shutil.rmtree(self.directory(app_id))
