from .errors import LLMError


def create_provider(settings):
    if settings.mode == 'mock':
        from .mock_provider import MockProvider
        return MockProvider()
    if settings.provider == 'gemini':
        from .gemini_provider import GeminiProvider
        return GeminiProvider(settings)
    raise LLMError('Unsupported LLM_PROVIDER. Configure an implemented provider or use mock mode.')
