"""
Sarvam STT provider — wraps pipecat's SarvamSTTService.
Supports 22 Indian languages including code-mixed variants (Hinglish, Tanglish).
"""
import os
from .base import BaseSTTProvider
from pipecat.services.sarvam.stt import SarvamSTTService


class SarvamSTTProvider(BaseSTTProvider):
    def __init__(self, api_key: str | None = None, model: str = "saarika:v3"):
        self.api_key = api_key or os.environ["SARVAM_API_KEY"]
        self.model = model

    def get_service(self) -> SarvamSTTService:
        return SarvamSTTService(
            api_key=self.api_key,
            # model param if supported by the pipecat service version
        )
