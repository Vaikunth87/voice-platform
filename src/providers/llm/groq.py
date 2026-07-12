"""
Groq LLM provider — uses OpenAI-compatible API.
Free tier: 14,400 req/day with Llama 3.3 70B (fast, multilingual).
"""
import os
from .base import BaseLLMProvider
from pipecat.services.openai.llm import OpenAILLMService


class GroqLLMProvider(BaseLLMProvider):
    """
    Groq exposes an OpenAI-compatible API endpoint.
    We use Pipecat's OpenAILLMService pointed at Groq's base URL.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "llama-3.3-70b-versatile",  # free on Groq, excellent multilingual
    ):
        self.api_key = api_key or os.environ["GROQ_API_KEY"]
        self.model = model

    def get_service(self) -> OpenAILLMService:
        return OpenAILLMService(
            api_key=self.api_key,
            model=self.model,
            base_url="https://api.groq.com/openai/v1",
        )
