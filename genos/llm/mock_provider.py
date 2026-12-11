import json
from pathlib import Path
from .base import LLMProvider


class MockProvider(LLMProvider):
    def generate(self, prompt: str, schema: dict) -> dict:
        name = 'expense' if any(w in prompt.lower() for w in ('expense', 'spending', 'transaction')) else 'notes'
        return json.loads((Path(__file__).parent.parent / 'fixtures' / f'{name}.json').read_text())
