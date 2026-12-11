"""Local, renderer-independent grouped calculations."""
import math


def grouped_values(store, component):
    collection = store.collections[component.collection]
    fields = {f.id: f for f in collection.fields}
    if component.group_by not in fields or component.operation not in ('sum', 'count'):
        raise ValueError('Invalid grouped aggregation.')
    if component.operation == 'sum' and (component.value_field not in fields or fields[component.value_field].type not in ('integer', 'number')):
        raise ValueError('Grouped sum requires a numeric field.')
    groups = {}
    for row in store.list(component.collection):
        payload = row['payload']
        key = payload.get(component.group_by)
        # Typed keys keep missing values distinct from text labels and booleans.
        typed = (type(key).__name__, key)
        groups.setdefault(typed, []).append(1 if component.operation == 'count' else payload.get(component.value_field) or 0)
    result = []
    existing_labels = {str(key) for _, key in groups if key is not None}
    missing_label = '(Missing)'
    while missing_label in existing_labels:
        missing_label += ' (empty)'
    for (kind, key), values in groups.items():
        label = missing_label if key is None else str(key)
        result.append((label, math.fsum(values)))
    return sorted(result, key=lambda item: item[0])
