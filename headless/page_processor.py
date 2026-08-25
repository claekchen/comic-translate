from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

from .archive_runner import PageResult
from .settings import EngineConfig, HeadlessSettings


class ComicPageProcessor:
    """Run the upstream model stack for one page without creating a window."""

    def __init__(
        self,
        config: EngineConfig,
        *,
        font_family: str = "",
        min_font_size: int = 10,
        max_font_size: int = 48,
        outline_width: float = 1.0,
    ) -> None:
        self.config = config
        self.settings = HeadlessSettings(config)
        self.font_family = font_family
        self.min_font_size = min_font_size
        self.max_font_size = max_font_size
        self.outline_width = outline_width
        self._detector = None
        self._ocr = None
        self._translator = None
        self._inpainter = None
        self._main_page = SimpleNamespace(
            settings_page=self.settings,
            lang_mapping={},
            blk_list=[],
            webtoon_mode=False,
        )

    def __call__(self, source: Path, destination: Path) -> PageResult:
        import imkit as imk
        from app.ui.canvas.save_renderer import ImageSaveRenderer
        from modules.rendering.render import (
            get_best_render_area,
            is_vertical_block,
            pyside_word_wrap,
        )
        from modules.utils.image_utils import generate_mask, get_smart_text_color
        from modules.utils.language_utils import (
            get_language_code,
            get_layout_direction,
            is_no_space_lang,
        )
        from modules.utils.pipeline_config import get_config
        from modules.utils.textblock import sort_blk_list
        from modules.utils.translator_utils import (
            format_translations,
            is_renderable_translation,
        )
        from pipeline.inpainting import call_inpaint_image

        image = imk.read_image(str(source))
        blocks = [block for block in self._get_detector().detect(image) if block.text_class == "text_bubble"]
        if not blocks:
            shutil.copy2(source, destination)
            return PageResult("unchanged", detail="no speech bubbles")
        detected_bubbles = len(blocks)

        self._main_page.blk_list = blocks
        ocr = self._get_ocr()
        ocr.initialize(self._main_page, self.config.source_language)
        ocr.process(image, blocks)
        blocks = sort_blk_list(blocks, right_to_left=self.config.source_language == "Japanese")
        blocks = [block for block in blocks if getattr(block, "text", "").strip()]
        if not blocks:
            shutil.copy2(source, destination)
            return PageResult("unchanged", bubbles=detected_bubbles, detail="OCR returned no text")

        translator = self._get_translator()
        translator.translate(blocks, image, self.config.extra_context)
        renderable = [
            block for block in blocks if is_renderable_translation(getattr(block, "translation", ""))
        ]
        if not renderable:
            shutil.copy2(source, destination)
            return PageResult("unchanged", bubbles=detected_bubbles, detail="translator returned no text")

        mask = generate_mask(image, renderable)
        cleaned = call_inpaint_image(
            self._get_inpainter(), image, mask, get_config(self.settings), blk_list=renderable
        )
        cleaned = imk.convert_scale_abs(cleaned)

        target_code = get_language_code(self.config.target_language)
        format_translations(renderable, target_code, upper_case=False)
        get_best_render_area(renderable, image, cleaned)
        state = self._build_render_state(
            renderable,
            image,
            target_code,
            pyside_word_wrap,
            is_vertical_block,
            is_no_space_lang,
            get_layout_direction,
            get_smart_text_color,
        )
        renderer = ImageSaveRenderer(cleaned)
        renderer.add_state_to_image({"text_items_state": state})
        renderer.save_image(str(destination))
        return PageResult("done", bubbles=detected_bubbles, translated=len(renderable))

    def _get_detector(self):
        if self._detector is None:
            from modules.detection.processor import TextBlockDetector

            self._detector = TextBlockDetector(self.settings)
        return self._detector

    def _get_ocr(self):
        if self._ocr is None:
            from modules.ocr.processor import OCRProcessor

            self._ocr = OCRProcessor()
        return self._ocr

    def _get_translator(self):
        if self._translator is None:
            from modules.translation.processor import Translator

            self._translator = Translator(
                self._main_page, self.config.source_language, self.config.target_language
            )
        return self._translator

    def _get_inpainter(self):
        if self._inpainter is None:
            from pipeline.inpainting import InpaintingHandler

            self._inpainter = InpaintingHandler(self._main_page)
        return self._inpainter

    def _resolve_font_family(self) -> str:
        if self.font_family:
            return self.font_family
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QApplication

        available = set(QFontDatabase.families())
        for candidate in ("Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", "Arial Unicode MS"):
            if candidate in available:
                return candidate
        return QApplication.font().family()

    def _build_render_state(
        self,
        blocks,
        image,
        target_code,
        word_wrap,
        is_vertical,
        is_no_space,
        layout_direction,
        smart_color,
    ) -> list[dict]:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor

        font = self._resolve_font_family()
        alignment = Qt.AlignmentFlag.AlignCenter
        direction = layout_direction(self.config.target_language)
        state = []
        for block in blocks:
            x, y, width, height = block.xywh
            vertical = is_vertical(block, target_code)
            text, font_size, rendered_width, rendered_height = word_wrap(
                block.translation,
                font,
                width,
                height,
                1.0,
                self.outline_width,
                False,
                False,
                False,
                alignment,
                direction,
                self.max_font_size,
                self.min_font_size,
                vertical,
                is_no_space(target_code),
                return_metrics=True,
            )
            text_color = smart_color(block.font_color, QColor("#000000"))
            state.append(
                {
                    "text": text,
                    "font_family": font,
                    "font_size": font_size,
                    "text_color": text_color,
                    "alignment": alignment,
                    "line_spacing": 1.0,
                    "outline_color": QColor("#ffffff"),
                    "outline_width": self.outline_width,
                    "outline": True,
                    "bold": False,
                    "italic": False,
                    "underline": False,
                    "position": (int(x), int(y)),
                    "rotation": block.angle,
                    "scale": 1.0,
                    "transform_origin": tuple(block.tr_origin_point) if block.tr_origin_point else None,
                    "width": rendered_width,
                    "height": rendered_height,
                    "direction": direction,
                    "vertical": vertical,
                    "selection_outlines": [],
                }
            )
        return state
