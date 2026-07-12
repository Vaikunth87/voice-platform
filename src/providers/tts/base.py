"""Abstract base for TTS providers."""
from abc import ABC, abstractmethod


class BaseTTSProvider(ABC):
    @abstractmethod
    def get_service(self):
        """Return a Pipecat TTS service instance."""
        ...
