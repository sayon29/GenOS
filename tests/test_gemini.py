import json
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from google.genai import errors
from genos.config import Settings
from genos.llm.gemini_provider import GeminiProvider, gemini_schema
from genos.llm.errors import LLMError
from genos.schema import AppSpec


@pytest.fixture
def client(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr('google.genai.Client', lambda **kwargs: client)
    monkeypatch.setattr('genos.llm.gemini_provider.time.sleep', lambda _: None)
    return client


def response(value):
    return SimpleNamespace(candidates=[SimpleNamespace(finish_reason='STOP')], text=value)


def test_generate(client, raw):
    client.models.generate_content.return_value = response(json.dumps(raw))
    provider = GeminiProvider(Settings(api_key='secret', model='configured-model'))
    assert provider.generate('prompt', AppSpec.model_json_schema()) == raw
    assert client.models.generate_content.call_args.kwargs['model'] == 'configured-model'
    client.close.assert_called_once()


@pytest.mark.parametrize('code, attempts', [(401,1),(403,1),(400,1),(404,1),(429,3),(503,3)])
def test_retries(client, code, attempts):
    client.models.generate_content.side_effect = errors.APIError(code, {'error': {'message':'secret-do-not-expose'}})
    with pytest.raises(LLMError) as exc:
        GeminiProvider(Settings(api_key='secret', max_retries=2)).generate('prompt', {})
    assert 'secret' not in str(exc.value)
    assert client.models.generate_content.call_count == attempts
    client.close.assert_called_once()


@pytest.mark.parametrize('value', ['bad json','[]','', 'x'*100001])
def test_malformed(client, value):
    client.models.generate_content.return_value = response(value)
    with pytest.raises(LLMError):
        GeminiProvider(Settings(api_key='secret')).generate('prompt', {})
    assert client.models.generate_content.call_count == 1


def test_refusal(client):
    client.models.generate_content.return_value = SimpleNamespace(candidates=[], text=None)
    with pytest.raises(LLMError, match='declined'):
        GeminiProvider(Settings(api_key='secret')).generate('prompt', {})


def test_missing_key(client):
    with pytest.raises(LLMError, match='GEMINI_API_KEY'):
        GeminiProvider(Settings()).generate('prompt', {})
    client.models.generate_content.assert_not_called()


@pytest.mark.parametrize('error', [TimeoutError(), ConnectionError()])
def test_network(client, error):
    client.models.generate_content.side_effect = error
    with pytest.raises(LLMError):
        GeminiProvider(Settings(api_key='secret', max_retries=1)).generate('prompt', {})
    assert client.models.generate_content.call_count == 2


def test_schema_translation_is_local():
    schema = AppSpec.model_json_schema()
    before = json.dumps(schema)
    adapted = gemini_schema(schema)
    assert json.dumps(schema) == before
    assert 'additionalProperties' not in json.dumps(adapted)
    assert 'const' not in json.dumps(adapted)
