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


def schema_nodes(schema):
    yield schema
    for child in schema.get('properties', {}).values():
        yield from schema_nodes(child)
    if 'items' in schema:
        yield from schema_nodes(schema['items'])
    for child in schema.get('anyOf', []):
        yield from schema_nodes(child)


def test_generation_schema_has_only_small_structural_grammar():
    canonical = AppSpec.model_json_schema()
    adapted = gemini_schema(canonical)
    allowed = {'type', 'enum', 'properties', 'required', 'items', 'anyOf'}
    assert all(set(node) <= allowed for node in schema_nodes(adapted))
    fields = adapted['properties']['collections']['items']['properties']['fields']['items']
    assert fields['properties']['type']['enum'] == canonical['$defs']['DataField']['properties']['type']['enum']
    component = adapted['properties']['components']['items']
    assert component['properties']['collection'] == {'anyOf': [{'type': 'string'}, {'type': 'null'}]}
    assert component['properties']['operation']['anyOf'][0]['enum'] == ['create', 'update', 'delete', 'sum', 'count']
    # These restrictions remain mandatory in the canonical local validator.
    assert canonical['properties']['collections']['maxItems'] == 10
    assert canonical['$defs']['DataField']['properties']['options']['maxItems'] == 100
    assert canonical['$defs']['DataField']['properties']['id']['pattern']
    assert canonical['additionalProperties'] is False


def test_schema_annotation_names_do_not_delete_properties():
    schema = {'type': 'object', 'title': 'Annotations', 'properties': {
        'title': {'type': 'string', 'maxLength': 10},
        'default': {'type': 'boolean', 'default': True},
        'additionalProperties': {'type': 'string'}},
        'required': ['title']}
    adapted = gemini_schema(schema)
    assert set(adapted['properties']) == {'title', 'default', 'additionalProperties'}
    assert adapted['properties']['title'] == {'type': 'string'}
    assert adapted['properties']['default'] == {'type': 'boolean'}


@pytest.mark.parametrize('schema', [
    {'$ref': '#/$defs/missing'},
    {'$ref': '#/$defs/self', '$defs': {'self': {'$ref': '#/$defs/self'}}},
    {'$ref': 'https://invalid.example/schema'},
])
def test_bad_schema_refs_fail_locally(schema):
    with pytest.raises(LLMError):
        gemini_schema(schema)


@pytest.mark.parametrize('change', [
    lambda r: r.update(name='x'*101),
    lambda r: r['collections'][0]['fields'][0].update(id='invalid id'),
    lambda r: r.update(collections=[]),
    lambda r: r['collections'][0]['fields'][1].update(options=[]),
    lambda r: r['components'][2].update(collection='missing'),
    lambda r: r.update(unknown='extra'),
    lambda r: r.update(components=r['components']*9),
])
def test_simpler_gemini_schema_still_uses_strict_local_validation(client, raw, change):
    from genos.generation import generate_application
    from genos.verifier import SpecificationError
    change(raw)
    client.models.generate_content.return_value = response(json.dumps(raw))
    with pytest.raises(SpecificationError):
        generate_application('Generic application', Settings(api_key='test-key'))


def test_diagnostics_are_sanitized(client, caplog):
    import logging
    details = {'error': {'status': 'INVALID_ARGUMENT', 'message':
        'The response_json_schema is too complex for serving; too many states. '
        'maxItems key=PRIVATE-KEY user=PRIVATE-PROMPT project=PRIVATE-PROJECT',
        'details': [{'@type': 'type.googleapis.com/google.rpc.BadRequest', 'fieldViolations': [{
            'field': 'generation_config.response_json_schema',
            'description': 'Unsupported pattern: PRIVATE-RESPONSE. URL https://private.example/?key=PRIVATE-KEY'}]}]}}
    client.models.generate_content.side_effect = errors.APIError(400, details)
    with caplog.at_level(logging.DEBUG, logger='genos.llm.gemini_provider'):
        with pytest.raises(LLMError, match='generation schema.*HTTP 400') as exc:
            GeminiProvider(Settings(api_key='PRIVATE-KEY')).generate('PRIVATE-PROMPT', AppSpec.model_json_schema())
    logs = caplog.text
    assert '"http_status": 400' in logs
    assert '"api_status": "INVALID_ARGUMENT"' in logs
    assert 'schema_complexity' in logs and 'unsupported_request_feature' in logs
    assert 'maxItems' in logs and 'pattern' in logs
    assert 'sdk_version=' in logs and 'schema_sha256=' in logs
    for secret in ('PRIVATE-KEY', 'PRIVATE-PROMPT', 'PRIVATE-RESPONSE', 'PRIVATE-PROJECT', 'private.example'):
        assert secret not in logs and secret not in str(exc.value)
    assert client.models.generate_content.call_count == 1


def test_diagnostics_default_to_silent(client, caplog):
    client.models.generate_content.side_effect = errors.APIError(400, {'error': {'message': 'unknown private error'}})
    with pytest.raises(LLMError, match='generation request.*HTTP 400'):
        GeminiProvider(Settings(api_key='private-key')).generate('private prompt', {})
    assert not caplog.records


def test_model_not_found_is_distinct(client):
    client.models.generate_content.side_effect = errors.APIError(404, {'error': {'message': 'private-model'}})
    with pytest.raises(LLMError, match='configured model.*HTTP 404'):
        GeminiProvider(Settings(api_key='test')).generate('prompt', {})


def test_actual_sdk_wire_request_offline(monkeypatch, raw):
    """Use real SDK serialization, but intercept HTTP before any network I/O."""
    import httpx
    from google import genai
    real_client = genai.Client
    captured = []

    def transport(request):
        captured.append(json.loads(request.content))
        assert request.url.path.endswith('/models/configured-model:generateContent')
        return httpx.Response(200, json={'candidates': [{
            'finishReason': 'STOP', 'content': {'role': 'model', 'parts': [{'text': json.dumps(raw)}]}}]})

    def offline_client(**kwargs):
        assert kwargs['vertexai'] is False
        assert kwargs['http_options'].timeout == 12000
        assert kwargs['http_options'].retry_options.attempts == 1
        kwargs['http_options'].client_args = {'transport': httpx.MockTransport(transport)}
        return real_client(**kwargs)

    monkeypatch.setattr(genai, 'Client', offline_client)
    from genos.generation import generate_application
    spec = generate_application('Expense tracker', Settings(api_key='fake-test-key', model='configured-model', timeout=12))
    assert spec.name == raw['name']
    assert len(captured) == 1
    config = captured[0]['generationConfig']
    assert config['responseMimeType'] == 'application/json'
    assert config['responseJsonSchema'] == gemini_schema(AppSpec.model_json_schema())
    assert 'responseSchema' not in config
    assert 'fake-test-key' not in json.dumps(captured[0])


def test_real_sdk_error_response_offline(monkeypatch, caplog):
    import logging
    import httpx
    from google import genai
    real_client = genai.Client
    calls = []

    def transport(request):
        calls.append(1)
        return httpx.Response(400, json={'error': {'code': 400, 'status': 'INVALID_ARGUMENT',
            'message': 'response_json_schema has too many states; maxItems. PRIVATE-SERVER-TEXT'}})

    def offline_client(**kwargs):
        kwargs['http_options'].client_args = {'transport': httpx.MockTransport(transport)}
        return real_client(**kwargs)

    monkeypatch.setattr(genai, 'Client', offline_client)
    with caplog.at_level(logging.DEBUG, logger='genos.llm.gemini_provider'):
        with pytest.raises(LLMError, match='generation schema.*HTTP 400'):
            GeminiProvider(Settings(api_key='fake-test-key')).generate('Private request', AppSpec.model_json_schema())
    assert len(calls) == 1
    assert 'schema_complexity' in caplog.text
    assert 'PRIVATE-SERVER-TEXT' not in caplog.text


def test_translated_schema_does_not_share_mutable_enum_values():
    canonical = AppSpec.model_json_schema()
    before = json.dumps(canonical)
    adapted = gemini_schema(canonical)
    component = adapted['properties']['components']['items']
    component['properties']['type']['enum'].append('unsupported')
    assert json.dumps(canonical) == before


def test_unknown_error_details_and_status_are_withheld():
    from genos.llm.gemini_provider import sanitized_api_error
    error = errors.APIError(400, {'error': {'status': 'PRIVATE-STATUS', 'message': 'PRIVATE-MESSAGE'}})
    details = sanitized_api_error(error)
    assert details == {'http_status': 400, 'api_status': 'WITHHELD',
                       'categories': ['unclassified_details_withheld'], 'schema_keywords': []}


def test_schema_inspection_is_offline_and_does_not_load_configuration():
    import subprocess
    import sys
    code = '''
import builtins
import runpy
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name == 'google' or name.startswith('google.') or name == 'dotenv':
        raise AssertionError('SDK or settings imported during schema inspection')
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
runpy.run_module('genos.llm.gemini_provider', run_name='__main__')
'''
    result = subprocess.run([sys.executable, '-c', code], check=True, capture_output=True, text=True)
    assert json.loads(result.stdout)['response_json_schema'] == gemini_schema(AppSpec.model_json_schema())


def test_client_cleanup_failure_cannot_replace_success_or_safe_error(client, raw, caplog):
    import logging
    client.close.side_effect = ValueError('PRIVATE-SDK-CLEANUP-DETAILS')
    client.models.generate_content.return_value = response(json.dumps(raw))
    with caplog.at_level(logging.DEBUG, logger='genos.llm.gemini_provider'):
        assert GeminiProvider(Settings(api_key='private-key')).generate('prompt', {}) == raw
        client.models.generate_content.side_effect = errors.APIError(401, {'error': {'message': 'PRIVATE-AUTH'}})
        with pytest.raises(LLMError, match='authentication failed') as error:
            GeminiProvider(Settings(api_key='private-key')).generate('prompt', {})
    assert 'PRIVATE' not in str(error.value) and 'PRIVATE' not in caplog.text


def test_modification_chart_schema_actual_sdk_serialization_offline(monkeypatch, raw, tmp_path, caplog):
    import httpx
    import logging
    from google import genai
    from genos.modification import propose_modification
    from genos.manager import ApplicationManager
    from genos.versions import digest
    real_client = genai.Client
    manager = ApplicationManager(tmp_path)
    app_id = manager.save_new(raw)
    store = manager.store(app_id)
    store.create('expenses', dict(amount=99, category='Food', description='PRIVATE-RECORD', date='2026-12-11'))
    candidate = manager.load(app_id).model_dump()
    candidate['components'].append(dict(id='chart', type='chart', label='Grouped spending', collection='expenses',
        chart_type='pie',group_by='category',operation='sum',value_field='amount'))
    captured=[]
    def transport(request):
        body=json.loads(request.content)
        captured.append(body)
        assert 'PRIVATE-KEY' not in json.dumps(body) and 'PRIVATE-RECORD' not in json.dumps(body)
        schema=body['generationConfig']['responseJsonSchema']
        component=schema['properties']['components']['items']
        assert 'chart' in component['properties']['type']['enum']
        assert component['properties']['chart_type']['anyOf'][0]['enum']==['pie','bar']
        assert 'maxItems' not in json.dumps(schema) and '$ref' not in json.dumps(schema)
        return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'role':'model','parts':[{'text':json.dumps(candidate)}]}}]})
    def offline(**kwargs):
        kwargs['http_options'].client_args={'transport':httpx.MockTransport(transport)}
        return real_client(**kwargs)
    monkeypatch.setattr(genai,'Client',offline)
    with caplog.at_level(logging.DEBUG,logger='genos.llm.gemini_provider'):
        proposal=propose_modification(manager.snapshot(app_id),'Add a pie chart',Settings(api_key='PRIVATE-KEY'),None)
    assert proposal.candidate.components[-1].chart_type=='pie'
    assert len(captured)==1
    assert 'PRIVATE' not in caplog.text
