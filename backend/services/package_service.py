from __future__ import annotations

import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.config import Settings, get_settings
from backend.database.models import (
    Alignment,
    Book,
    BookState,
    Chapter,
    Character,
    ExportPackage,
    Segment,
)
from backend.protocol.constants import (
    AIBOOK_FORMAT,
    CONTENT_FINGERPRINT_ALGORITHM,
    FORMAT_VERSION,
    NVAUDIO_FORMAT,
)
from backend.protocol.validation import validate_aibook, validate_timeline
from backend.providers.audio.ffmpeg import FFmpegAudioProvider
from backend.providers.base import ProviderError
from backend.providers.epub.builtin import BuiltinEpubProvider
from backend.providers.package.nvaudio import NvaudioProvider
from backend.utils.files import sha256_bytes, sha256_file, write_json
from backend.utils.paths import safe_join, safe_output_name


IS_WINDOWS = os.name == "nt"


class PackageService:
    """Build self-contained packages without relying on workspace paths at playback time."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.provider = NvaudioProvider()
        self.audio = FFmpegAudioProvider(self.settings)

    def _chapters(self, db: Session, book_id: str) -> list[Chapter]:
        return list(
            db.scalars(
                select(Chapter)
                .options(selectinload(Chapter.segments))
                .where(Chapter.book_id == book_id)
                .order_by(Chapter.sequence)
            )
        )

    def _latest_alignment(self, db: Session, chapter: Chapter) -> Alignment | None:
        return db.scalar(
            select(Alignment)
            .where(Alignment.chapter_db_id == chapter.id)
            .order_by(Alignment.created_at.desc())
        )

    def preflight(self, db: Session, book_id: str) -> dict[str, Any]:
        book = db.get(Book, book_id)
        if not book:
            raise ValueError("书籍不存在")
        chapters = self._chapters(db, book_id)
        errors: list[str] = []
        warnings: list[str] = []
        missing_audio: list[str] = []
        qc_failures: list[dict[str, Any]] = []
        duration_ms = 0
        estimated_size = 0
        source_path = Path(book.source_epub_path)
        if not source_path.is_file():
            errors.append("原始 EPUB 不存在")
        else:
            estimated_size += source_path.stat().st_size
            if sha256_file(source_path) != book.source_epub_sha256:
                errors.append("原始 EPUB SHA256 与数据库记录不一致")
            try:
                parsed = BuiltinEpubProvider().parse(source_path)
                if parsed.content_fingerprint != book.content_fingerprint:
                    errors.append("EPUB 正文 content_fingerprint 与数据库记录不一致")
            except Exception as exc:
                errors.append(f"EPUB 无法重新解析: {exc}")
        if not chapters:
            errors.append("书籍没有可导出的章节")
        for chapter in chapters:
            if not chapter.segments:
                errors.append(f"章节 {chapter.chapter_id} 没有句子")
            alignment = self._latest_alignment(db, chapter)
            if not alignment:
                missing_audio.append(chapter.chapter_id)
                continue
            audio_path = Path(alignment.audio_path)
            timeline_path = Path(alignment.timeline_path)
            if not audio_path.is_file():
                missing_audio.append(chapter.chapter_id)
                continue
            if not timeline_path.is_file():
                errors.append(f"章节 {chapter.chapter_id} 缺少时间轴")
                continue
            estimated_size += audio_path.stat().st_size + timeline_path.stat().st_size
            try:
                timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                errors.append(f"章节 {chapter.chapter_id} 时间轴无法读取: {exc}")
                continue
            timeline_errors = validate_timeline(timeline)
            expected_ids = [segment.segment_id for segment in chapter.segments]
            actual_ids = [
                item.get("segment_id")
                for item in timeline.get("segments", [])
                if isinstance(item, dict)
            ]
            if actual_ids != expected_ids:
                timeline_errors.append("segment_id 顺序或集合与数据库不一致")
            if timeline_errors:
                qc_failures.append(
                    {"chapter_id": chapter.chapter_id, "errors": timeline_errors}
                )
            audio_errors = self.audio.quality_check(audio_path)
            if audio_errors:
                qc_failures.append(
                    {"chapter_id": chapter.chapter_id, "errors": audio_errors}
                )
            duration_ms += alignment.duration_ms
        if missing_audio:
            errors.append(f"{len(missing_audio)} 个章节缺失音频")
        if qc_failures:
            errors.append(f"{len(qc_failures)} 项音频或时间轴 QC 失败")
        review_count = int(
            db.scalar(
                select(func.count())
                .select_from(Segment)
                .where(Segment.book_id == book_id, Segment.review_required.is_(True))
            )
            or 0
        )
        if review_count:
            errors.append(f"仍有 {review_count} 个句子待人工审核")
        segment_count = sum(len(chapter.segments) for chapter in chapters)
        return {
            "book_id": book.id,
            "book_title": book.title,
            "chapter_count": len(chapters),
            "segment_count": segment_count,
            "audio_count": len(chapters) - len(missing_audio),
            "duration_ms": duration_ms,
            "estimated_size": round(estimated_size * 1.03),
            "missing_audio": missing_audio,
            "missing_audio_count": len(missing_audio),
            "qc_failures": qc_failures,
            "qc_failed_count": len(qc_failures),
            "review_required_count": review_count,
            "source_epub_sha256": book.source_epub_sha256,
            "content_fingerprint": book.content_fingerprint,
            "content_fingerprint_algorithm": CONTENT_FINGERPRINT_ALGORITHM,
            "allow_export": not errors,
            "errors": errors,
            "warnings": warnings,
        }

    def _normalized_timeline(self, chapter: Chapter, alignment: Alignment) -> dict[str, Any]:
        timeline = json.loads(Path(alignment.timeline_path).read_text(encoding="utf-8"))
        timeline["format"] = "novel-voice-timeline"
        timeline["format_version"] = FORMAT_VERSION
        timeline["chapter_id"] = chapter.chapter_id
        timeline["audio"] = f"audio/{chapter.chapter_id}.m4a"
        by_id = {segment.segment_id: segment for segment in chapter.segments}
        for item in timeline.get("segments", []):
            segment = by_id.get(item.get("segment_id")) if isinstance(item, dict) else None
            if not segment:
                continue
            item["text"] = segment.text
            item["segment_type"] = segment.segment_type
            item["speaker_id"] = item.get("speaker_id") or segment.speaker_id or "narrator"
            item["emotion"] = item.get("emotion") or segment.emotion
            item["source_href"] = segment.source_href
            item["paragraph_index"] = segment.paragraph_index
            item["sentence_index"] = segment.sentence_index
        return timeline

    def _build_nvaudio(
        self,
        db: Session,
        book: Book,
        chapters: list[Chapter],
        staging: Path,
    ) -> tuple[Path, dict[str, Any], int, int]:
        manifest_chapters: list[dict[str, Any]] = []
        assets: list[tuple[Path, str]] = []
        duration_ms = 0
        segment_count = 0
        timeline_root = staging / "timelines"
        for chapter in chapters:
            alignment = self._latest_alignment(db, chapter)
            if not alignment:
                raise ProviderError(
                    f"章节 {chapter.title} 尚未生成音频", code="MISSING_AUDIO"
                )
            audio_source = Path(alignment.audio_path)
            audio_name = f"audio/{chapter.chapter_id}.m4a"
            timeline_name = f"sync/{chapter.chapter_id}.json"
            timeline_path = timeline_root / f"{chapter.chapter_id}.json"
            timeline = self._normalized_timeline(chapter, alignment)
            write_json(timeline_path, timeline)
            chapter_segments = len(chapter.segments)
            duration_ms += int(timeline["duration_ms"])
            segment_count += chapter_segments
            manifest_chapters.append(
                {
                    "chapter_id": chapter.chapter_id,
                    "sequence": chapter.sequence,
                    "title": chapter.title,
                    "href": chapter.href,
                    "audio": audio_name,
                    "timeline": timeline_name,
                    "duration_ms": int(timeline["duration_ms"]),
                    "segment_count": chapter_segments,
                    "audio_sha256": sha256_file(audio_source),
                    "timeline_sha256": sha256_file(timeline_path),
                    "media_overlay": None,
                }
            )
            assets.extend([(audio_source, audio_name), (timeline_path, timeline_name)])
        characters = [
            {
                "character_id": character.character_id,
                "canonical_name": character.canonical_name,
                "description": character.description,
                "voice_profile_id": character.voice_profile_id,
                "aliases": [alias.alias for alias in character.aliases],
            }
            for character in db.scalars(
                select(Character)
                .options(selectinload(Character.aliases))
                .where(Character.book_id == book.id)
                .order_by(Character.character_id)
            )
        ]
        characters_payload = json.dumps(
            characters, ensure_ascii=False, indent=2
        ).encode("utf-8")
        manifest = {
            "format": NVAUDIO_FORMAT,
            "format_version": FORMAT_VERSION,
            "book_id": book.id,
            "book_title": book.title,
            "source_epub_sha256": book.source_epub_sha256,
            "content_fingerprint": book.content_fingerprint,
            "content_fingerprint_algorithm": CONTENT_FINGERPRINT_ALGORITHM,
            "audio_codec": "aac",
            "audio_sample_rate": 48000,
            "audio_channels": 1,
            "characters": "characters.json",
            "characters_sha256": sha256_bytes(characters_payload),
            "segment_count": segment_count,
            "media_overlays_version": None,
            "chapters": manifest_chapters,
        }
        nvaudio = staging / "book.nvaudio"
        self.provider.create(
            output_path=nvaudio, manifest=manifest, characters=characters, assets=assets
        )
        return nvaudio, manifest, segment_count, duration_ms

    @staticmethod
    def _destination(
        *,
        book: Book,
        package_type: str,
        export_dir: Path,
        output_path: str | None,
    ) -> Path:
        suffix = ".aibook" if package_type == "aibook" else ".nvaudio"
        destination = (
            Path(output_path).expanduser().resolve()
            if output_path
            else export_dir / safe_output_name(book.title, suffix)
        )
        if destination.suffix.lower() != suffix:
            destination = destination.with_suffix(suffix)
        lowered_parts = {part.lower() for part in destination.parts}
        if os.name == "nt" and ({"program files", "program files (x86)"} & lowered_parts):
            raise ValueError("导出文件不得写入 Program Files，请选择 Documents 等用户目录")
        destination.parent.mkdir(parents=True, exist_ok=True)
        return destination

    @staticmethod
    def _publish(temporary: Path, destination: Path, overwrite: bool) -> None:
        if destination.exists() and not overwrite:
            raise FileExistsError(f"目标文件已存在，需明确确认覆盖: {destination}")
        if overwrite:
            os.replace(temporary, destination)
        elif IS_WINDOWS:
            try:
                # Windows rename is atomic on the same volume and refuses to
                # replace an existing destination, including on FAT/exFAT.
                os.rename(temporary, destination)
            except FileExistsError as exc:
                raise FileExistsError(
                    f"目标文件已存在，需明确确认覆盖: {destination}"
                ) from exc
        else:
            try:
                # An atomic hard-link publish cannot replace a concurrently created file.
                os.link(temporary, destination)
            except FileExistsError as exc:
                raise FileExistsError(
                    f"目标文件已存在，需明确确认覆盖: {destination}"
                ) from exc
            except OSError as exc:
                raise OSError(
                    "目标文件系统不支持安全的原子发布，请选择本地 NTFS 等目录"
                ) from exc
            temporary.unlink()

    def export(
        self,
        db: Session,
        book_id: str,
        package_type: str = "aibook",
        *,
        output_path: str | None = None,
        overwrite: bool = False,
    ) -> dict[str, object]:
        if package_type not in {"nvaudio", "aibook"}:
            raise ValueError("只支持 nvaudio 或 aibook 导出")
        book = db.get(Book, book_id)
        if not book:
            raise ValueError("书籍不存在")
        preflight = self.preflight(db, book_id)
        if not preflight["allow_export"]:
            raise ProviderError(
                "; ".join(preflight["errors"]), code="EXPORT_PREFLIGHT_FAILED"
            )
        chapters = self._chapters(db, book_id)
        export_dir = safe_join(self.settings.workspace_root, "books", book_id, "export")
        export_dir.mkdir(parents=True, exist_ok=True)
        destination = self._destination(
            book=book,
            package_type=package_type,
            export_dir=export_dir,
            output_path=output_path,
        )
        if destination.exists() and not overwrite:
            raise FileExistsError(f"目标文件已存在，需明确确认覆盖: {destination}")

        outer_manifest: dict[str, Any] | None = None
        temporary_output: Path | None = None
        try:
            with tempfile.TemporaryDirectory(
                prefix="storyvoice-export-", dir=export_dir
            ) as directory:
                staging = Path(directory)
                nvaudio, nvaudio_manifest, segment_count, duration_ms = self._build_nvaudio(
                    db, book, chapters, staging
                )
                if package_type == "nvaudio":
                    with tempfile.NamedTemporaryFile(
                        prefix=f".{destination.name}.",
                        suffix=".tmp",
                        dir=destination.parent,
                        delete=False,
                    ) as handle:
                        temporary_output = Path(handle.name)
                    shutil.copyfile(nvaudio, temporary_output)
                    package_manifest = nvaudio_manifest
                else:
                    outer_manifest = {
                        "format": AIBOOK_FORMAT,
                        "format_version": FORMAT_VERSION,
                        "book_id": book.id,
                        "book_title": book.title,
                        "epub": "book.epub",
                        "audio_package": "book.nvaudio",
                        "source_epub_sha256": book.source_epub_sha256,
                        "content_fingerprint": book.content_fingerprint,
                        "content_fingerprint_algorithm": CONTENT_FINGERPRINT_ALGORITHM,
                        "audio_package_sha256": sha256_file(nvaudio),
                        "chapter_count": len(chapters),
                        "segment_count": segment_count,
                        "audio_count": len(chapters),
                        "duration_ms": duration_ms,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                    with tempfile.NamedTemporaryFile(
                        prefix=f".{destination.name}.",
                        suffix=".tmp",
                        dir=destination.parent,
                        delete=False,
                    ) as handle:
                        temporary_output = Path(handle.name)
                    with zipfile.ZipFile(
                        temporary_output, "w", compression=zipfile.ZIP_DEFLATED
                    ) as archive:
                        archive.writestr(
                            "manifest.json",
                            json.dumps(
                                outer_manifest, ensure_ascii=False, indent=2
                            ).encode("utf-8"),
                        )
                        archive.write(book.source_epub_path, "book.epub")
                        archive.write(nvaudio, "book.nvaudio")
                    report = validate_aibook(temporary_output, check_audio=True)
                    if not report.valid:
                        raise ProviderError(
                            "; ".join(report.errors), code="AIBOOK_VALIDATION_FAILED"
                        )
                    package_manifest = outer_manifest
                self._publish(temporary_output, destination, overwrite)
                temporary_output = None
        finally:
            if temporary_output is not None:
                temporary_output.unlink(missing_ok=True)

        package_sha256 = sha256_file(destination)
        record = ExportPackage(
            book_id=book_id,
            package_type=package_type,
            path=str(destination),
            sha256=package_sha256,
            manifest_json=package_manifest,
        )
        db.add(record)
        book.status = BookState.READY.value
        db.flush()
        return {
            "export_id": record.id,
            "path": str(destination),
            "sha256": package_sha256,
            "size_bytes": destination.stat().st_size,
            "manifest": package_manifest,
            "preflight": preflight,
        }
