#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from dataclasses import asdict
from pathlib import Path

from headless.archive_runner import ArchiveError, ArchiveRunner
from headless.settings import EngineConfig

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Translate speech bubbles in a ZIP/CBZ comic and create a translated archive."
    )
    parser.add_argument("input", type=Path, help="Input .zip or .cbz archive")
    parser.add_argument("-o", "--output", type=Path, help="Output archive path")
    parser.add_argument("--work-dir", type=Path, help="Persistent work directory used for resume")
    parser.add_argument("--source", default="Japanese", help="Source language")
    parser.add_argument("--target", default="Simplified Chinese", help="Target language")
    parser.add_argument("--font-family", default="", help="Font family used for translated text")
    parser.add_argument("--inpainter", choices=("AOT", "LaMa", "MI-GAN"), default="AOT")
    parser.add_argument("--gpu", action="store_true", help="Use GPU backends when available")
    parser.add_argument("--extra-context", default="", help="Additional translation context")
    parser.add_argument("--no-resume", action="store_true", help="Reject an existing work directory")
    parser.add_argument("--continue-on-error", action="store_true", help="Keep original pages that fail")
    parser.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO")
    return parser


def _default_output(input_path: Path) -> Path:
    return input_path.with_name(f"{input_path.stem}.translated{input_path.suffix}")


def _config_fingerprint(config: EngineConfig, font_family: str) -> str:
    public = asdict(config)
    public.pop("api_key", None)
    public["font_family"] = font_family
    encoded = json.dumps(public, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level), format="%(levelname)s %(message)s")

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        print("error: DEEPSEEK_API_KEY is not set", file=sys.stderr)
        return 2

    input_path = args.input.expanduser().resolve()
    output_path = (args.output or _default_output(input_path)).expanduser().resolve()
    work_dir = (
        args.work_dir.expanduser().resolve()
        if args.work_dir
        else output_path.parent / ".comic-translate-work" / output_path.stem
    )
    config = EngineConfig(
        source_language=args.source,
        target_language=args.target,
        inpainter=args.inpainter,
        use_gpu=args.gpu,
        api_key=api_key,
        extra_context=args.extra_context,
    )

    def redact_error(value: str) -> str:
        return value.replace(api_key, "[REDACTED]")

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from headless.page_processor import ComicPageProcessor

    app = QApplication.instance() or QApplication([sys.argv[0]])
    processor = ComicPageProcessor(config, font_family=args.font_family)

    def progress(index: int, total: int, page: str, status: str) -> None:
        print(f"[{index}/{total}] {status}: {page}", file=sys.stderr, flush=True)

    runner = ArchiveRunner(
        input_path,
        output_path,
        work_dir,
        processor,
        _config_fingerprint(config, args.font_family),
        resume=not args.no_resume,
        continue_on_error=args.continue_on_error,
        progress=progress,
        redact_error=redact_error,
    )
    try:
        summary = runner.run()
    except (ArchiveError, OSError, RuntimeError, ValueError) as exc:
        logger.error("%s", redact_error(str(exc)))
        return 1
    finally:
        app.processEvents()

    print(
        f"Created {summary.output_path} "
        f"({summary.processed_pages} translated, {summary.unchanged_pages} unchanged, "
        f"{summary.resumed_pages} resumed, {summary.failed_pages} failed)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
