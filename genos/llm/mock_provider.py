import json
from pathlib import Path
from .base import LLMProvider


class MockProvider(LLMProvider):
    def generate(self, prompt: str, schema: dict) -> dict:
        fixtures = Path(__file__).parent.parent / 'fixtures'
        catalog = json.loads((fixtures / 'catalog.json').read_text(encoding='utf-8'))
        name = next((route['fixture'] for route in catalog['routes']
                     if any(keyword in prompt.lower() for keyword in route['keywords'])), catalog['default'])
        return json.loads((fixtures / name).read_text(encoding='utf-8'))
