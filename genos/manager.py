import json
import shutil
from uuid import UUID, uuid4
from .storage import RecordStore
from .verifier import validate_spec, SpecificationError
from .versions import RevisionStore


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
            # Pretty printing can more than double the size and produce a
            # manifest the 100 KB loader refuses, despite valid input.
            (staging / 'manifest.json').write_text(spec.model_dump_json(), encoding='utf-8')
            RecordStore(staging / 'data.db', spec)
            RevisionStore(staging).snapshot()
            staging.rename(self.directory(app_id))
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return app_id

    def load(self, app_id):
        directory = self.directory(app_id)
        if (directory / 'versions').exists() or (directory / '.pending-revision.json').exists():
            return RevisionStore(directory).recover_active()
        path = directory / 'manifest.json'
        if path.is_symlink():
            raise ValueError('Application manifests cannot be symbolic links.')
        if path.stat().st_size > 100_000:
            raise ValueError('Saved manifest exceeds 100 KB.')
        try:
            return validate_spec(json.loads(path.read_text(encoding='utf-8')))
        except (UnicodeError, RecursionError):
            raise SpecificationError('Saved manifest has invalid encoding or excessive nesting.') from None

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
        # Opening an existing app must never silently replace a missing DB.
        return RecordStore(self.directory(app_id) / 'data.db', self.load(app_id), initialize=False)

    def delete(self, app_id):
        shutil.rmtree(self.directory(app_id))

    def revisions(self, app_id):
        return RevisionStore(self.directory(app_id))

    def snapshot(self, app_id):
        return self.revisions(app_id).snapshot()

    def apply(self, app_id, proposal):
        return self.revisions(app_id).apply(proposal.candidate, proposal.base, proposal.description)
