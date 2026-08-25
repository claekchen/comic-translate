from __future__ import annotations

from dataclasses import dataclass


class IdentityUi:
    def tr(self, value: str) -> str:
        return value


@dataclass(frozen=True)
class EngineConfig:
    source_language: str = "Japanese"
    target_language: str = "Simplified Chinese"
    translator: str = "Deepseek"
    ocr: str = "Default"
    detector: str = "RT-DETR-v2"
    inpainter: str = "AOT"
    use_gpu: bool = False
    api_key: str = ""
    extra_context: str = ""
    hd_strategy: str = "Resize"
    resize_limit: int = 960


class HeadlessSettings:
    """Minimal settings interface consumed by the existing model factories."""

    def __init__(self, config: EngineConfig) -> None:
        self.config = config
        self.ui = IdentityUi()

    def get_tool_selection(self, tool_type: str) -> str:
        return {
            "translator": self.config.translator,
            "ocr": self.config.ocr,
            "detector": self.config.detector,
            "inpainter": self.config.inpainter,
        }[tool_type]

    def is_gpu_enabled(self) -> bool:
        return self.config.use_gpu

    def get_credentials(self, service: str = "") -> dict:
        if service == "Deepseek":
            return {"api_key": self.config.api_key, "save_key": False}
        return {"save_key": False}

    def get_llm_settings(self) -> dict:
        return {
            "extra_context": self.config.extra_context,
            "image_input_enabled": False,
            "thinking_enabled": False,
            "json_output": True,
        }

    def get_hd_strategy_settings(self) -> dict:
        if self.config.hd_strategy == "Resize":
            return {"strategy": "Resize", "resize_limit": self.config.resize_limit}
        return {"strategy": "Original"}
