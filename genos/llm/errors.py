class LLMError(Exception):
    """Safe user-facing error, containing no raw SDK message or credentials."""
