from typing import Any

from ...utils.translator_utils import MODEL_MAP
from .gpt import GPTTranslation


class DeepseekTranslation(GPTTranslation):
    """Translation engine using Deepseek models with OpenAI-compatible API."""
    
    def __init__(self):
        super().__init__()
        self.supports_images = False
        self.api_base_url = "https://api.deepseek.com/v1"
        self.thinking_enabled = True
        self.json_output = False
    
    def initialize(self, settings: Any, source_lang: str, target_lang: str, model_name: str, **kwargs) -> None:
        """
        Initialize Deepseek translation engine.
        
        Args:
            settings: Settings object with credentials
            source_lang: Source language name
            target_lang: Target language name
            model_name: Deepseek model name
        """
        # Call BaseLLMTranslation's initialize
        super(GPTTranslation, self).initialize(settings, source_lang, target_lang, **kwargs)
        
        self.model_name = model_name
        credentials = settings.get_credentials(settings.ui.tr('Deepseek'))
        self.api_key = credentials.get('api_key', '')
        self.model = MODEL_MAP.get(self.model_name)
        llm_settings = settings.get_llm_settings()
        self.thinking_enabled = llm_settings.get('thinking_enabled', True)
        self.json_output = llm_settings.get('json_output', False)

    def _make_api_request(self, payload, headers):
        payload["thinking"] = {
            "type": "enabled" if self.thinking_enabled else "disabled"
        }
        if self.json_output:
            payload["response_format"] = {"type": "json_object"}
        return super()._make_api_request(payload, headers)
