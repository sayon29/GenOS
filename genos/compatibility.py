"""Presentation-only changes; no data migrations are permitted in Phase 2."""
from .verifier import validate_spec


class CompatibilityError(ValueError):
    pass


def storage_signature(spec):
    # Ignore only display labels/order. All storage constraints remain exact.
    return {c.id: {f.id: f.model_dump(exclude={'label'}) for f in c.fields} for c in spec.collections}


def verify_compatibility(old, candidate):
    old = validate_spec(old.model_dump())
    candidate = validate_spec(candidate.model_dump())
    if old.schema_version != candidate.schema_version:
        raise CompatibilityError('Changing the application schema version is not supported.')
    if set(c.id for c in old.collections) != set(c.id for c in candidate.collections):
        raise CompatibilityError('Collections and their stable IDs must remain unchanged.')
    for collection in old.collections:
        other = next(c for c in candidate.collections if c.id == collection.id)
        if set(f.id for f in collection.fields) != set(f.id for f in other.fields):
            raise CompatibilityError(f'Stored fields and stable IDs in {collection.id} must remain unchanged.')
        if storage_signature(old)[collection.id] != storage_signature(candidate)[collection.id]:
            raise CompatibilityError(f'Field types, enum options and required constraints in {collection.id} must remain unchanged.')


def modification_preview(old, candidate):
    """Deterministic summary; never use an LLM-written description of the diff."""
    verify_compatibility(old, candidate)
    before, after = {c.id: c for c in old.components}, {c.id: c for c in candidate.components}
    lines = ['Data schema: compatible (no stored data changes).']
    for key in ('name', 'description'):
        if getattr(old, key) != getattr(candidate, key):
            lines.append(f'Changed application {key}: {getattr(old, key)!r} → {getattr(candidate, key)!r}')
    for c in candidate.collections:
        previous = next(p for p in old.collections if p.id == c.id)
        if c.label != previous.label:
            lines.append(f'Changed collection label: {c.id}')
        for f in c.fields:
            if f.label != next(p.label for p in previous.fields if p.id == f.id):
                lines.append(f'Changed field label: {c.id}.{f.id}')
    if [c.id for c in old.collections] != [c.id for c in candidate.collections] or any(
        [f.id for f in c.fields] != [f.id for f in next(p for p in old.collections if p.id == c.id).fields]
        for c in candidate.collections):
        lines.append('Changed collection/field display order.')
    for c in candidate.components:
        if c.id not in before:
            lines.append(f'Added component: {c.id} ({c.type}) — {c.label}')
            if c.collection is not None:
                lines.append(f'  Data collection: {c.collection}; fields: {c.fields or "all"}')
            if c.type == 'chart':
                lines.append(f'  {c.chart_type} chart; group by {c.group_by}; {c.operation}' +
                             (f' of {c.value_field}' if c.value_field else ' of records'))
            elif c.operation is not None:
                lines.append(f'  Operation: {c.operation}')
        elif c != before[c.id]:
            changed = [key for key, value in c.model_dump().items() if before[c.id].model_dump()[key] != value]
            lines.append(f'Changed component: {c.id} ({", ".join(changed)})')
            for key in changed:
                lines.append(f'  {key}: {getattr(before[c.id], key)!r} → {getattr(c, key)!r}')
    for c in old.components:
        if c.id not in after:
            lines.append(f'Removed component: {c.id} ({c.type}) — {c.label}')
    if [c.id for c in old.components if c.id in after] != [c.id for c in candidate.components if c.id in before]:
        lines.append('Reordered components: ' + ' → '.join(c.id for c in candidate.components))
    elif list(before) != list(after):
        lines.append('Component order: ' + ' → '.join(c.id for c in candidate.components))
    if len(lines) == 1:
        lines.append('No presentation changes.')
    return '\n'.join(lines)
