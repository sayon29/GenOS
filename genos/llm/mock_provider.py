import copy
import json
from pathlib import Path
from .base import LLMProvider


class MockProvider(LLMProvider):
    def generate(self, prompt: str, schema: dict) -> dict:
        fixtures = Path(__file__).parent.parent / 'fixtures'
        modifications = json.loads((fixtures / 'modifications.json').read_text(encoding='utf-8'))
        marker = modifications['marker']
        if marker in prompt:
            task = json.loads(prompt.split(marker, 1)[1])
            return self.modify(task['manifest'], task['instruction'], modifications)
        catalog = json.loads((fixtures / 'catalog.json').read_text(encoding='utf-8'))
        name = next((route['fixture'] for route in catalog['routes']
                     if any(keyword in prompt.lower() for keyword in route['keywords'])), catalog['default'])
        return json.loads((fixtures / name).read_text(encoding='utf-8'))

    def modify(self, manifest, instruction, config):
        candidate = copy.deepcopy(manifest)
        words = instruction.lower()
        action = next((rule['action'] for rule in config['rules']
                       if any(keyword in words for keyword in rule['keywords'])), config['default'])
        if action == 'invalid':
            return {'invalid': 'Deterministic invalid mock response'}
        if action == 'incompatible':
            field = candidate['collections'][0]['fields'][0]
            field['type'] = 'integer' if field['type'] != 'integer' else 'number'
            return candidate
        if action == 'remove':
            removal = words.split('keep', 1)[0].split('preserve', 1)[0]
            def remove(component):
                if component['type'] == 'chart' and 'chart' in removal:
                    selected = [kind for kind in ('pie', 'bar') if kind in removal]
                    return not selected or component.get('chart_type') in selected
                return component['type'] == 'metric' and ('metric' in removal or 'count' in removal) and component.get('operation') == 'count'
            candidate['components'] = [c for c in candidate['components'] if not remove(c)]
        elif action == 'reorder':
            candidate['components'].sort(key=lambda c: c['type'] != 'chart')
        elif action == 'rename':
            heading = next((c for c in candidate['components'] if c['type'] == 'heading'), None)
            if heading:
                heading['label'] = 'Updated heading'
        else:
            collection = candidate['collections'][0]
            fields = collection['fields']
            group = next((f for f in fields if f['type'] in ('enum', 'boolean')), None)
            group = group or next((f for f in fields if f['type'] in ('text', 'date', 'integer')), None)
            numeric = next((f for f in fields if f['type'] in ('integer', 'number')), None)
            if group is None:
                return {'invalid': 'No supported grouping field in this mock application'}
            operation = 'count' if numeric is None or any(w in words for w in ('number of', 'grouped count')) else 'sum'
            kinds = [kind for kind in ('pie', 'bar') if kind in words] or ['bar']
            used = {c['id'] for c in candidate['components']}
            for kind in kinds:
                index = 1
                while f'chart_{kind}_{index}' in used:
                    index += 1
                identifier = f'chart_{kind}_{index}'
                used.add(identifier)
                candidate['components'].append(dict(id=identifier, type='chart', label=f'{operation.title()} by {group["label"]}',
                    collection=collection['id'], chart_type=kind, group_by=group['id'], operation=operation,
                    value_field=numeric['id'] if operation == 'sum' else None))
        return candidate
