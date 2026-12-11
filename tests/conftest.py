import os
import json
from pathlib import Path
import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


@pytest.fixture
def raw():
    return json.loads((Path(__file__).parents[1] / 'genos/fixtures/expense.json').read_text())


@pytest.fixture
def spec(raw):
    from genos.verifier import validate_spec
    return validate_spec(raw)
