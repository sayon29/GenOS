import copy
import hashlib
import json
import logging
import re
import time
from importlib.metadata import version
from .base import LLMProvider
from .errors import LLMError

logger = logging.getLogger(__name__)


def gemini_schema(schema):
    """Build a small generation grammar; all constraints still apply locally.

    In particular, nested maxItems (10 collections x 30 fields x 100 options)
    can expand the server's grammar state space substantially. Send shape and
    enums only, inline local references, and leave limits/patterns to Pydantic.
    Walk schema nodes explicitly so a property named 'title' isn't discarded.
    """
    def clean(node, refs=()):
        if '$ref' in node:
            ref = node['$ref']
            if not ref.startswith('#/$defs/') or ref in refs:
                raise LLMError('Gemini generation schema has an unsupported or recursive reference.')
            target = schema
            try:
                for part in ref[2:].split('/'):
                    target = target[part.replace('~1', '/').replace('~0', '~')]
            except KeyError:
                raise LLMError('Gemini generation schema contains an unresolved reference.') from None
            return clean({**target, **{k: v for k, v in node.items() if k != '$ref'}}, (*refs, ref))
        result = {k: copy.deepcopy(node[k]) for k in ('type', 'enum') if k in node}
        if 'const' in node:
            result['enum'] = [node['const']]
        if 'properties' in node:
            result['properties'] = {name: clean(child, refs) for name, child in node['properties'].items()}
        if 'required' in node:
            result['required'] = list(node['required'])
        if 'items' in node:
            result['items'] = clean(node['items'], refs)
        if 'anyOf' in node:
            result['anyOf'] = [clean(child, refs) for child in node['anyOf']]
        return result
    return clean(schema)


def sanitized_api_error(error):
    """Extract allowlisted facts, never raw API messages, bodies or headers.

    Providers can echo prompts, credentials, URLs and project identifiers in
    errors. Redacting a few key-looking strings is insufficient. Classify the
    actual error text and report only fixed categories and schema keywords.
    Unrecognized details are deliberately withheld.
    """
    statuses = {'INVALID_ARGUMENT', 'NOT_FOUND', 'UNAUTHENTICATED', 'PERMISSION_DENIED',
                'RESOURCE_EXHAUSTED', 'INTERNAL', 'UNAVAILABLE', 'DEADLINE_EXCEEDED'}
    status = error.status if isinstance(error.status, str) and error.status in statuses else 'WITHHELD'
    messages = [error.message] if isinstance(error.message, str) else []
    details = error.details if isinstance(error.details, dict) else {}
    details = details.get('error', details)
    if isinstance(details, dict) and isinstance(details.get('details'), list):
        for detail in details['details'][:10]:
            if isinstance(detail, dict) and isinstance(detail.get('fieldViolations'), list):
                for violation in detail['fieldViolations'][:10]:
                    if isinstance(violation, dict):
                        messages.extend(violation[k] for k in ('field', 'description')
                                        if isinstance(violation.get(k), str))
    text = '\n'.join(m[:4096] for m in messages)
    lower = text.lower()
    categories = []
    if any(term in lower for term in ('too many states', 'too much branching', 'too complex', 'schema complexity', 'too deeply nested')):
        categories.append('schema_complexity')
    if any(term in lower for term in ('unknown name', 'unsupported', 'not supported', 'unrecognized')):
        categories.append('unsupported_request_feature')
    if any(term in lower for term in ('invalid schema', 'invalid json schema', 'schema is invalid')):
        categories.append('invalid_schema')
    if 'schema' in lower:
        categories.append('schema_related')
    keywords = ('response_json_schema', 'response_schema', 'responseJsonSchema', 'responseSchema',
                '$defs', '$ref', 'anyOf', 'oneOf', 'allOf', 'type', 'enum', 'required',
                'properties', 'items', 'minItems', 'maxItems', 'minLength', 'maxLength',
                'pattern', 'additionalProperties', 'minimum', 'maximum', 'nullable')
    mentioned = [k for k in keywords if re.search(r'(?<![\w$])' + re.escape(k) + r'(?!\w)', text)]
    return {'http_status': error.code if type(error.code) is int else None,
            'api_status': status, 'categories': categories or ['unclassified_details_withheld'],
            'schema_keywords': mentioned}


class GeminiProvider(LLMProvider):
    def __init__(self, settings):
        self.settings = settings

    def generate(self, prompt: str, schema: dict) -> dict:
        if not self.settings.api_key:
            raise LLMError('Set GEMINI_API_KEY in .env or your shell to generate applications, or use --mock.')
        if not self.settings.model.strip():
            raise LLMError('Set LLM_MODEL to a model supporting structured JSON output.')
        try:
            from google import genai
            from google.genai import types, errors
            import httpx
        except ImportError:
            raise LLMError('Install requirements.txt to enable Gemini generation.') from None
        request_schema = gemini_schema(schema)
        try:
            config = types.GenerateContentConfig(response_mime_type='application/json',
                                                 response_json_schema=request_schema)
        except (ValueError, TypeError):
            logger.debug('Gemini diagnostic: SDK rejected structured-output configuration; sdk_version=%s',
                         version('google-genai'))
            raise LLMError('Installed Gemini SDK rejected the request configuration. Install requirements.txt.') from None
        schema_bytes = json.dumps(request_schema, sort_keys=True).encode()
        logger.debug('Gemini request: sdk_version=%s response_mime_type=application/json '
                     'schema_parameter=response_json_schema schema_bytes=%d schema_sha256=%s',
                     version('google-genai'), len(schema_bytes), hashlib.sha256(schema_bytes).hexdigest())
        try:
            client = genai.Client(vertexai=False, api_key=self.settings.api_key, http_options=types.HttpOptions(
                timeout=int(self.settings.timeout * 1000), retry_options=types.HttpRetryOptions(attempts=1)))
        except Exception:
            raise LLMError('Could not initialize Gemini. Check provider configuration.') from None
        try:
            for attempt in range(self.settings.max_retries + 1):
                retry = False
                try:
                    response = client.models.generate_content(
                        model=self.settings.model, contents=prompt,
                        config=config)
                    candidates = response.candidates or []
                    reason = str(candidates[0].finish_reason) if candidates else ''
                    if not candidates or any(word in reason for word in ('SAFETY', 'BLOCK', 'PROHIBITED', 'RECITATION')):
                        raise LLMError('Gemini declined the request. Try rephrasing the application description.')
                    content = response.text
                    if not content or len(content.encode()) > 100_000:
                        raise LLMError('Gemini returned empty or oversized output. Try a simpler request.')
                    try:
                        result = json.loads(content)
                    except (ValueError, TypeError):
                        raise LLMError('Gemini returned malformed JSON. Try generating again.') from None
                    if not isinstance(result, dict):
                        raise LLMError('Gemini did not return an application object.')
                    return result
                except errors.APIError as exc:
                    code = exc.code
                    diagnostic = sanitized_api_error(exc)
                    logger.debug('Gemini API diagnostic: %s', json.dumps(diagnostic, sort_keys=True))
                    if code in (401, 403):
                        raise LLMError('Gemini authentication failed. Check your API key and permissions.') from None
                    if code == 400:
                        subject = 'generation schema' if 'schema_related' in diagnostic['categories'] else 'generation request'
                        raise LLMError(f'Gemini rejected the {subject} (HTTP 400). '
                                       'Run with --llm-diagnostics for sanitized error details.') from None
                    if code == 404:
                        raise LLMError('Gemini could not find the configured model (HTTP 404). Check LLM_MODEL and access.') from None
                    retry = code == 429 or (isinstance(code, int) and code >= 500)
                    message = 'Gemini rate limit reached. Try again later.' if code == 429 else 'Gemini is unavailable. Try again later.'
                except (httpx.TimeoutException, TimeoutError):
                    retry, message = True, 'Gemini request timed out. Try again later.'
                except (httpx.TransportError, ConnectionError):
                    retry, message = True, 'Cannot connect to Gemini. Check your network and try again.'
                except LLMError:
                    raise
                except Exception:
                    raise LLMError('Gemini generation failed. Check configuration or try again later.') from None
                if not retry or attempt == self.settings.max_retries:
                    raise LLMError(message) from None
                time.sleep(min(2 ** attempt, 4))
        finally:
            try:
                client.close()
            except Exception:
                # Cleanup must not replace a successful result or sanitized
                # generation error with a raw SDK exception (possibly secret).
                logger.debug('Gemini client cleanup failed; details withheld.')


if __name__ == '__main__':
    # An offline inspection command: no settings, credentials or client loaded.
    from ..schema import AppSpec
    print(json.dumps({'sdk_version': version('google-genai'), 'response_mime_type': 'application/json',
                      'response_json_schema': gemini_schema(AppSpec.model_json_schema())}, indent=2))
