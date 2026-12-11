from abc import ABC, abstractmethod


class LLMProvider(ABC):
    @abstractmethod
    def generate(self, prompt: str, schema: dict) -> dict:
        """Return plain JSON data; never return SDK objects or executable code."""
