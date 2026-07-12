"""
Sarvam TTS provider — wraps pipecat's SarvamTTSService.
Bulbul-v2 supports 11 Indian languages with natural, high-quality voices.
"""
import os
from .base import BaseTTSProvider
from pipecat.services.sarvam.tts import SarvamTTSService


class SarvamTTSProvider(BaseTTSProvider):
    def __init__(self, api_key: str | None = None, model: str = "bulbul:v2"):
        self.api_key = api_key or os.environ["SARVAM_API_KEY"]
        self.model = model

    def get_service(self) -> SarvamTTSService:
        return SarvamTTSService(
            api_key=self.api_key,
        )
