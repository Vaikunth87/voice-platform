"""Abstract base for LLM providers."""
from abc import ABC, abstractmethod


class BaseLLMProvider(ABC):
    @abstractmethod
    def get_service(self):
        """Return a Pipecat LLM service instance."""
        ...
