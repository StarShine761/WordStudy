# -*- coding: utf-8 -*-
"""OpenAI provider using the official OpenAI-compatible endpoint."""
from .base import OpenAICompatibleClient

class OpenAIClient(OpenAICompatibleClient):
    def __init__(self, api_key, base_url="https://api.openai.com/v1", model="gpt-4.1-mini", timeout=45):
        super().__init__(api_key, base_url, model, timeout)
