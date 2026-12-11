"""Immutable manifest revisions with an explicit roll-forward recovery journal.

Linux advisory flock serializes history operations, including across launchers.
The active manifest is atomically replaced, but the whole transaction is NOT
one filesystem operation. Once the pending journal is durable, recovery completes
that approved update. data.db is never opened by this module.
"""
import fcntl
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import Field
from .compatibility import verify_compatibility
from .schema import AppSpec, StrictModel
from .verifier import validate_spec


class RevisionError(ValueError):
    pass


class StaleRevisionError(RevisionError):
    pass


class RevisionEntry(StrictModel):
    revision: int = Field(ge=1)
    created_at: str = Field(max_length=100)
    description: str = Field(max_length=2000)
    kind: Literal['initial', 'modification', 'rollback']
    restored_from: int | None = None
    manifest: AppSpec


@dataclass(frozen=True)
class Snapshot:
    revision: int
    digest: str
    manifest: AppSpec
    application_id: str


def digest(spec):
    return hashlib.sha256(json.dumps(spec.model_dump(), sort_keys=True).encode()).hexdigest()


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_file(path, content, *, immutable=False):
    """Fsync a temporary file, then publish it; never replace immutable files."""
    path = Path(path)
    if path.is_symlink():
        raise RevisionError('Revision paths cannot be symbolic links.')
    fd, name = tempfile.mkstemp(prefix='.revision-', dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if immutable:
            os.link(temp, path)  # atomic no-clobber publication
        else:
            os.replace(temp, path)
        sync_directory(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def read_json(path, limit=120_000):
    if path.is_symlink():
        raise RevisionError('Revision paths cannot be symbolic links.')
    if path.stat().st_size > limit:
        raise RevisionError('Revision file is too large.')
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, UnicodeError, RecursionError):
        raise RevisionError('Revision file is malformed.') from None


class RevisionStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.versions = self.directory / 'versions'
        self.pending = self.directory / '.pending-revision.json'
        self.active = self.directory / 'manifest.json'

    @contextmanager
    def locked(self):
        if self.directory.is_symlink() or self.versions.is_symlink():
            raise RevisionError('Application/revision directories cannot be symbolic links.')
        lock_path = self.directory / '.revision.lock'
        if lock_path.is_symlink():
            raise RevisionError('Revision locks cannot be symbolic links.')
        # Opening must not recreate deleted application directories.
        with lock_path.open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _active(self):
        return validate_spec(read_json(self.active, 100_000))

    def _path(self, revision):
        if type(revision) is not int or revision < 1:
            raise RevisionError('Invalid revision number.')
        return self.versions / f'{revision:04d}.json'

    def _entries(self):
        numbers = sorted(int(p.stem) for p in self.versions.iterdir()
                         if re.fullmatch(r'[0-9]{4,}\.json', p.name)) if self.versions.exists() else []
        if numbers != list(range(1, len(numbers) + 1)):
            raise RevisionError('Revision history has a gap or duplicate. Restore a consistent backup.')
        entries = []
        for number in numbers:
            try:
                entry = RevisionEntry.model_validate(read_json(self._path(number)))
                validate_spec(entry.manifest.model_dump())
            except ValueError:
                raise RevisionError('Revision history contains an invalid snapshot.') from None
            if entry.revision != number:
                raise RevisionError('Revision number does not match its snapshot filename.')
            entries.append(entry)
        return entries

    def _new_entry(self, number, manifest, description, kind, restored_from=None):
        return RevisionEntry(revision=number, created_at=datetime.now(timezone.utc).isoformat(),
                             description=description[:2000], kind=kind, restored_from=restored_from, manifest=manifest)

    def _recover(self):
        if not self.pending.exists() and not self.pending.is_symlink():
            return
        try:
            raw = read_json(self.pending)
            if not isinstance(raw, dict) or set(raw) != {'base_revision', 'base_digest', 'entry'}:
                raise RevisionError('Invalid pending revision journal.')
            entry = RevisionEntry.model_validate(raw['entry'])
            candidate = validate_spec(entry.manifest.model_dump())
            base_number = raw['base_revision']
            if type(base_number) is not int or entry.revision != base_number + 1:
                raise RevisionError('Invalid pending revision sequence.')
            entries = self._entries()
            if len(entries) not in (base_number, base_number + 1) or base_number < 1:
                raise RevisionError('Pending revision does not match history.')
            base = entries[base_number - 1]
            if digest(base.manifest) != raw['base_digest']:
                raise RevisionError('Pending revision base does not match history.')
            verify_compatibility(base.manifest, candidate)
            active = self._active()
            if digest(active) not in (digest(base.manifest), digest(candidate)):
                raise RevisionError('Active manifest conflicts with pending history. Restore a consistent backup.')
            if len(entries) == base_number:
                write_file(self._path(entry.revision), entry.model_dump_json(), immutable=True)
            elif entries[-1] != entry:
                raise RevisionError('Pending snapshot conflicts with immutable history.')
            if digest(active) != digest(candidate):
                write_file(self.active, candidate.model_dump_json())
            self.pending.unlink()
            sync_directory(self.directory)
        except (ValueError, KeyError, TypeError):
            raise RevisionError('Cannot safely recover revision history. Preserve this app directory and restore a consistent backup.') from None

    def _ensure(self):
        self._recover()
        active = self._active()
        self.versions.mkdir(exist_ok=True)
        entries = self._entries()
        if not entries:
            first = self._new_entry(1, active, 'Initial application', 'initial')
            write_file(self._path(1), first.model_dump_json(), immutable=True)
            sync_directory(self.directory)
            entries = [first]
        if digest(entries[-1].manifest) != digest(active):
            raise RevisionError('Active manifest differs from revision history. Restore a consistent backup.')
        return active, entries

    def snapshot(self):
        with self.locked():
            manifest, entries = self._ensure()
            return Snapshot(entries[-1].revision, digest(manifest), manifest, self.directory.name)

    def history(self):
        with self.locked():
            _, entries = self._ensure()
            return entries

    def recover_active(self):
        with self.locked():
            manifest, _ = self._ensure()
            return manifest

    def apply(self, candidate, expected, description, *, restored_from=None):
        # Revalidate the candidate even if a UI/provider already validated it.
        candidate = validate_spec(candidate.model_dump())
        with self.locked():
            current, entries = self._ensure()
            if expected.application_id != self.directory.name:
                raise StaleRevisionError('This preview belongs to a different application.')
            if expected.revision != entries[-1].revision or expected.digest != digest(current):
                raise StaleRevisionError('Application changed since this request began. Generate a new preview.')
            verify_compatibility(current, candidate)
            if digest(current) == digest(candidate) and restored_from is None:
                raise RevisionError('There are no changes to apply.')
            if restored_from is not None:
                if restored_from > len(entries) or restored_from < 1 or digest(entries[restored_from - 1].manifest) != digest(candidate):
                    raise RevisionError('Rollback target does not match the selected historical snapshot.')
            entry = self._new_entry(len(entries) + 1, candidate, description,
                                    'rollback' if restored_from is not None else 'modification', restored_from)
            pending = {'base_revision': entries[-1].revision, 'base_digest': digest(current), 'entry': entry.model_dump()}
            # Durable intent is the commit point. All later failures are recovered
            # forward; callers must not blindly retry the same approved request.
            try:
                write_file(self.pending, json.dumps(pending))
                self._recover()
            except OSError:
                message = ('Approved update was interrupted. Reopen the app to finish recovery; do not reapply this preview.'
                           if self.pending.exists() else 'Could not complete the revision write. Reopen the app to check its current revision.')
                raise RevisionError(message) from None
            return entry

    def rollback(self, revision, expected):
        with self.locked():
            _, entries = self._ensure()
            if type(revision) is not int or not 1 <= revision <= len(entries):
                raise RevisionError('Unknown historical revision.')
            target = entries[revision - 1].manifest
        return self.apply(target, expected, f'Restore revision {revision}', restored_from=revision)
