from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from headless.archive_runner import ArchiveError, ArchiveRunner, PageResult


class RecordingProcessor:
    def __init__(self, fail_once: str | None = None) -> None:
        self.calls: list[str] = []
        self.fail_once = fail_once

    def __call__(self, source: Path, destination: Path) -> PageResult:
        self.calls.append(source.name)
        if self.fail_once == source.name:
            self.fail_once = None
            raise RuntimeError("synthetic failure")
        destination.write_bytes(b"translated:" + source.read_bytes())
        return PageResult("done", bubbles=1, translated=1)


class FailingProcessor:
    def __init__(self, message: str) -> None:
        self.message = message

    def __call__(self, source: Path, destination: Path) -> PageResult:
        raise RuntimeError(self.message)


def make_archive(path: Path, entries: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)


class ArchiveRunnerTests(unittest.TestCase):
    def test_processes_images_in_natural_order_and_preserves_other_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "book.cbz"
            output_path = root / "translated.cbz"
            make_archive(
                input_path,
                {
                    "chapter/page10.png": b"10",
                    "chapter/page2.png": b"2",
                    "ComicInfo.xml": b"metadata",
                },
            )
            processor = RecordingProcessor()
            runner = ArchiveRunner(input_path, output_path, root / "work", processor, "config")

            summary = runner.run()

            self.assertEqual(processor.calls, ["page2.png", "page10.png"])
            self.assertEqual(summary.processed_pages, 2)
            with zipfile.ZipFile(output_path) as archive:
                self.assertEqual(archive.read("chapter/page2.png"), b"translated:2")
                self.assertEqual(archive.read("chapter/page10.png"), b"translated:10")
                self.assertEqual(archive.read("ComicInfo.xml"), b"metadata")

    def test_resume_skips_completed_pages_after_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "book.zip"
            output_path = root / "translated.zip"
            work_dir = root / "work"
            make_archive(input_path, {"1.png": b"1", "2.png": b"2", "3.png": b"3"})
            first = RecordingProcessor(fail_once="2.png")

            with self.assertRaises(RuntimeError):
                ArchiveRunner(input_path, output_path, work_dir, first, "config").run()
            self.assertEqual(first.calls, ["1.png", "2.png"])

            second = RecordingProcessor()
            summary = ArchiveRunner(input_path, output_path, work_dir, second, "config").run()

            self.assertEqual(second.calls, ["2.png", "3.png"])
            self.assertEqual(summary.resumed_pages, 1)
            self.assertEqual(summary.processed_pages, 2)
            manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(manifest["complete"])

    def test_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "unsafe.zip"
            make_archive(input_path, {"../outside.png": b"bad"})

            with self.assertRaises(ArchiveError):
                ArchiveRunner(input_path, root / "out.zip", root / "work", RecordingProcessor(), "config").run()
            self.assertFalse((root / "outside.png").exists())

    def test_rejects_case_insensitive_duplicate_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "duplicate.zip"
            make_archive(input_path, {"Page.png": b"one", "page.PNG": b"two"})

            with self.assertRaises(ArchiveError):
                ArchiveRunner(input_path, root / "out.zip", root / "work", RecordingProcessor(), "config").run()

    def test_rejects_config_mismatch_in_existing_work_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "book.zip"
            make_archive(input_path, {"1.png": b"1"})
            ArchiveRunner(input_path, root / "first.zip", root / "work", RecordingProcessor(), "one").run()

            with self.assertRaises(ArchiveError):
                ArchiveRunner(input_path, root / "second.zip", root / "work", RecordingProcessor(), "two").run()

    def test_redacts_secrets_from_manifest_errors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "book.zip"
            work_dir = root / "work"
            secret = "private-token"
            make_archive(input_path, {"1.png": b"1"})

            ArchiveRunner(
                input_path,
                root / "translated.zip",
                work_dir,
                FailingProcessor(f"request failed with {secret}"),
                "config",
                continue_on_error=True,
                redact_error=lambda value: value.replace(secret, "[REDACTED]"),
            ).run()

            manifest_text = (work_dir / "manifest.json").read_text(encoding="utf-8")
            self.assertNotIn(secret, manifest_text)
            self.assertIn("[REDACTED]", manifest_text)


if __name__ == "__main__":
    unittest.main()
