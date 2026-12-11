import copy
import json
import time
from .base import LLMProvider
from .errors import LLMError


def gemini_schema(schema):
    """Drop unsupported annotations locally; canonical validation stays unchanged."""
    def clean(value):
        if isinstance(value, list):
            return [clean(v) for v in value]
        if not isinstance(value, dict):
            return value
        result = {k: clean(v) for k, v in value.items() if k not in ('default', 'title', 'additionalProperties')}
        if 'const' in result:
            result['enum'] = [result.pop('const')]
        return result
    return clean(copy.deepcopy(schema))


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
                        config=types.GenerateContentConfig(response_mime_type='application/json',
                            response_json_schema=gemini_schema(schema)))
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
                    if code in (401, 403):
                        raise LLMError('Gemini authentication failed. Check your API key and permissions.') from None
                    if code in (400, 404):
                        raise LLMError('Gemini model or configuration is unavailable. Check LLM_MODEL and structured output support.') from None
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
            client.close()
