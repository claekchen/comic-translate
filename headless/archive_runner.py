from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

IMAGE_SUFFIXES = {".bmp", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
MANIFEST_VERSION = 1


class ArchiveError(RuntimeError):
    """Raised when an input archive is invalid or unsafe."""


@dataclass(frozen=True)
class PageResult:
    status: str
    bubbles: int = 0
    translated: int = 0
    detail: str = ""


@dataclass(frozen=True)
class RunSummary:
    output_path: Path
    total_pages: int
    processed_pages: int
    resumed_pages: int
    unchanged_pages: int
    failed_pages: int


PageProcessor = Callable[[Path, Path], PageResult]
ProgressCallback = Callable[[int, int, str, str], None]
ErrorRedactor = Callable[[str], str]


def natural_sort_key(value: str) -> tuple:
    return tuple(int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value))


def _safe_member_path(name: str) -> PurePosixPath:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if not normalized or path.is_absolute() or ".." in path.parts:
        raise ArchiveError(f"Unsafe archive member path: {name!r}")
    if path.parts and re.match(r"^[A-Za-z]:$", path.parts[0]):
        raise ArchiveError(f"Unsafe archive member path: {name!r}")
    return path


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _safe_work_path(root: Path, relative: PurePosixPath) -> Path:
    target = root.joinpath(*relative.parts)
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ArchiveError(f"Symbolic links are not allowed in the work directory: {current}")
    return target


def _archive_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json_atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


class ArchiveRunner:
    """Safely process every comic image in a ZIP/CBZ and repack the result."""

    def __init__(
        self,
        input_path: Path,
        output_path: Path,
        work_dir: Path,
        processor: PageProcessor,
        config_fingerprint: str,
        *,
        resume: bool = True,
        continue_on_error: bool = False,
        max_uncompressed_bytes: int = 8 * 1024 * 1024 * 1024,
        progress: ProgressCallback | None = None,
        redact_error: ErrorRedactor | None = None,
    ) -> None:
        self.input_path = input_path.resolve()
        self.output_path = output_path.resolve()
        self.work_dir = work_dir.resolve()
        self.processor = processor
        self.config_fingerprint = config_fingerprint
        self.resume = resume
        self.continue_on_error = continue_on_error
        self.max_uncompressed_bytes = max_uncompressed_bytes
        self.progress = progress or (lambda *_args: None)
        self.redact_error = redact_error or (lambda value: value)
        self.extracted_dir = self.work_dir / "extracted"
        self.rendered_dir = self.work_dir / "rendered"
        self.manifest_path = self.work_dir / "manifest.json"

    def run(self) -> RunSummary:
        if self.input_path.suffix.casefold() not in {".zip", ".cbz"}:
            raise ArchiveError("Only ZIP and CBZ inputs are supported by the first CLI version")
        if not self.input_path.is_file():
            raise ArchiveError(f"Input archive does not exist: {self.input_path}")
        if self.output_path == self.input_path:
            raise ArchiveError("Output path must differ from input path")

        input_fingerprint = _archive_fingerprint(self.input_path)
        manifest = self._load_or_initialize_manifest(input_fingerprint)
        entries = self._extract_archive(manifest)
        pages = sorted(
            (entry for entry in entries if PurePosixPath(entry.filename).suffix.casefold() in IMAGE_SUFFIXES),
            key=lambda entry: natural_sort_key(entry.filename),
        )
        if not pages:
            raise ArchiveError("The archive contains no supported images")

        processed = resumed = unchanged = failed = 0
        for index, info in enumerate(pages, start=1):
            relative = _safe_member_path(info.filename)
            page_key = relative.as_posix()
            source = _safe_work_path(self.extracted_dir, relative)
            destination = _safe_work_path(self.rendered_dir, relative)
            previous = manifest["pages"].get(page_key, {})
            if self.resume and previous.get("status") in {"done", "unchanged"} and destination.is_file():
                resumed += 1
                self.progress(index, len(pages), page_key, "resumed")
                continue

            destination.parent.mkdir(parents=True, exist_ok=True)
            self.progress(index, len(pages), page_key, "processing")
            try:
                result = self.processor(source, destination)
                if result.status not in {"done", "unchanged"}:
                    raise RuntimeError(f"Invalid processor status: {result.status}")
                if not destination.is_file():
                    raise RuntimeError("Page processor did not create an output image")
                manifest["pages"][page_key] = asdict(result)
                if result.status == "done":
                    processed += 1
                else:
                    unchanged += 1
            except Exception as exc:
                failed += 1
                manifest["pages"][page_key] = {
                    "status": "failed",
                    "bubbles": 0,
                    "translated": 0,
                    "detail": self.redact_error(f"{type(exc).__name__}: {exc}"),
                }
                _write_json_atomic(self.manifest_path, manifest)
                self.progress(index, len(pages), page_key, "failed")
                if not self.continue_on_error:
                    raise
                shutil.copy2(source, destination)
            else:
                _write_json_atomic(self.manifest_path, manifest)
                self.progress(index, len(pages), page_key, result.status)

        self._pack_archive(entries)
        manifest["output"] = str(self.output_path)
        manifest["complete"] = True
        _write_json_atomic(self.manifest_path, manifest)
        return RunSummary(self.output_path, len(pages), processed, resumed, unchanged, failed)

    def _load_or_initialize_manifest(self, input_fingerprint: str) -> dict:
        expected = {
            "version": MANIFEST_VERSION,
            "input": str(self.input_path),
            "input_sha256": input_fingerprint,
            "config_sha256": self.config_fingerprint,
        }
        if self.manifest_path.is_file():
            with self.manifest_path.open("r", encoding="utf-8") as handle:
                manifest = json.load(handle)
            mismatches = [key for key, value in expected.items() if manifest.get(key) != value]
            if mismatches:
                joined = ", ".join(mismatches)
                raise ArchiveError(f"Work directory belongs to a different run ({joined}); choose another --work-dir")
            if not self.resume:
                raise ArchiveError("Work directory already contains a run; enable resume or choose another --work-dir")
            manifest.setdefault("pages", {})
            return manifest

        if self.work_dir.exists() and any(self.work_dir.iterdir()):
            raise ArchiveError("Work directory is not empty and has no compatible manifest")
        self.work_dir.mkdir(parents=True, exist_ok=True)
        manifest = {**expected, "complete": False, "pages": {}}
        _write_json_atomic(self.manifest_path, manifest)
        return manifest

    def _extract_archive(self, manifest: dict) -> list[zipfile.ZipInfo]:
        with zipfile.ZipFile(self.input_path, "r") as archive:
            entries = archive.infolist()
            total_size = sum(entry.file_size for entry in entries)
            if total_size > self.max_uncompressed_bytes:
                raise ArchiveError(
                    f"Archive expands to {total_size} bytes, above the limit of {self.max_uncompressed_bytes}"
                )

            seen: set[str] = set()
            for info in entries:
                relative = _safe_member_path(info.filename)
                key = relative.as_posix()
                collision_key = key.casefold()
                if collision_key in seen:
                    raise ArchiveError(f"Duplicate archive member: {key}")
                seen.add(collision_key)
                if _is_symlink(info):
                    raise ArchiveError(f"Symbolic links are not allowed in archives: {key}")
                target = _safe_work_path(self.extracted_dir, relative)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if target.is_file() and manifest.get("extracted"):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info, "r") as source, target.open("wb") as destination:
                    shutil.copyfileobj(source, destination)

        manifest["extracted"] = True
        _write_json_atomic(self.manifest_path, manifest)
        return entries

    def _pack_archive(self, entries: list[zipfile.ZipInfo]) -> None:
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{self.output_path.name}.", suffix=".tmp", dir=self.output_path.parent
        )
        os.close(fd)
        try:
            with zipfile.ZipFile(temporary_name, "w") as output:
                for original in entries:
                    relative = _safe_member_path(original.filename)
                    if original.is_dir():
                        output.writestr(original, b"")
                        continue
                    rendered = _safe_work_path(self.rendered_dir, relative)
                    extracted = _safe_work_path(self.extracted_dir, relative)
                    source = rendered if rendered.is_file() else extracted
                    data = source.read_bytes()
                    copied = zipfile.ZipInfo(original.filename, date_time=original.date_time)
                    copied.comment = original.comment
                    copied.create_system = original.create_system
                    copied.external_attr = original.external_attr
                    copied.extra = original.extra
                    copied.flag_bits = original.flag_bits
                    copied.compress_type = original.compress_type
                    output.writestr(copied, data)
            os.replace(temporary_name, self.output_path)
        except Exception:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass
            raise
