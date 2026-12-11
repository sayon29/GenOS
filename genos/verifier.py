import json
from pydantic import ValidationError
from .schema import AppSpec


class SpecificationError(ValueError):
    pass


def unique(values, what):
    if len(values) != len(set(values)):
        raise SpecificationError(f'Duplicate {what} identifiers.')


def validate_spec(raw: dict) -> AppSpec:
    try:
        if len(json.dumps(raw, allow_nan=False).encode()) > 100_000:
            raise SpecificationError('Specification exceeds 100 KB.')
        spec = AppSpec.model_validate(raw)
    except (ValidationError, TypeError, ValueError) as exc:
        if isinstance(exc, SpecificationError):
            raise
        # Do not echo arbitrary provider output or input values.
        raise SpecificationError('Invalid specification structure, types or unexpected fields.') from None
    unique([c.id for c in spec.collections], 'collection')
    unique([c.id for c in spec.components], 'component')
    collections = {c.id: c for c in spec.collections}
    for collection in spec.collections:
        unique([f.id for f in collection.fields], 'field')
        for f in collection.fields:
            if f.type == 'enum':
                if not f.options or any(not o.strip() or len(o) > 200 for o in f.options) or len(set(f.options)) != len(f.options):
                    raise SpecificationError('Enums need unique, nonempty options of at most 200 characters.')
            elif f.options:
                raise SpecificationError('Only enum fields may define options.')
    for c in spec.components:
        unique(c.fields, 'component field')
        unique(c.actions, 'action')
        if c.type != 'chart' and any(v is not None for v in (c.chart_type, c.group_by, c.value_field)):
            raise SpecificationError('Only charts may define chart_type, group_by or value_field.')
        if c.type in ('heading', 'paragraph'):
            if c.collection is not None or c.fields or c.operation is not None or c.actions:
                raise SpecificationError('Text components cannot reference data or actions.')
            continue
        if c.collection not in collections:
            raise SpecificationError('Invalid collection reference.')
        fields = {f.id: f for f in collections[c.collection].fields}
        if any(f not in fields for f in c.fields):
            raise SpecificationError('Invalid field reference.')
        if c.type == 'chart':
            if c.chart_type is None or c.group_by not in fields or c.fields or c.actions:
                raise SpecificationError('Charts need a chart type and valid group-by field, without fields/actions.')
            if fields[c.group_by].type not in ('text', 'enum', 'boolean', 'date', 'integer'):
                raise SpecificationError('Charts can group text, enum, boolean, date or integer fields.')
            if c.operation not in ('sum', 'count'):
                raise SpecificationError('Charts support grouped sum or count only.')
            if c.operation == 'sum' and (c.value_field not in fields or fields[c.value_field].type not in ('integer', 'number')):
                raise SpecificationError('Chart sum needs a numeric value_field.')
            if c.operation == 'count' and c.value_field is not None:
                raise SpecificationError('Chart count does not use a value_field.')
        elif c.type == 'form':
            if c.operation != 'create' or c.actions:
                raise SpecificationError('Forms support the create operation only.')
            if c.fields and any(f.required and f.id not in c.fields for f in fields.values()):
                raise SpecificationError('Forms must include every required field.')
        elif c.type == 'table':
            if c.operation is not None:
                raise SpecificationError('Tables use update/delete actions, not an operation.')
        elif c.type == 'metric':
            if c.actions or c.operation not in ('sum', 'count'):
                raise SpecificationError('Metrics support sum or count only.')
            if c.operation == 'sum' and (len(c.fields) != 1 or fields[c.fields[0]].type not in ('integer', 'number')):
                raise SpecificationError('Sum needs exactly one numeric field.')
            if c.operation == 'count' and c.fields:
                raise SpecificationError('Count aggregates the collection, without fields.')
    return spec
