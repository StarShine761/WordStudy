# -*- coding: utf-8 -*-
"""DeepSeek provider; reuses existing WordStudy configuration keys."""
from .base import OpenAICompatibleClient

class DeepSeekClient(OpenAICompatibleClient):
    def __init__(self, api_key, base_url="https://api.deepseek.com", model="deepseek-flash", timeout=45):
        super().__init__(api_key, base_url, model, timeout)
