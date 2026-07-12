"""
Abstract base for STT providers.
Swap Sarvam → Deepgram → AI4Bharat by changing one line in voice_agent.py.
"""
from abc import ABC, abstractmethod


class BaseSTTProvider(ABC):
    """All STT providers must return a Pipecat-compatible service instance."""

    @abstractmethod
    def get_service(self):
        """Return a Pipecat STT service instance."""
        ...
