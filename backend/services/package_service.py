from __future__ import annotations

import json
import zipfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database.models import (
    Alignment,
    Book,
    BookState,
    Chapter,
    Character,
    ExportPackage,
)
from backend.providers.package.nvaudio import NVAUDIO_FORMAT, NVAUDIO_VERSION, NvaudioProvider
from backend.utils.files import sha256_file
from backend.utils.paths import safe_join, safe_output_name


class PackageService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.provider = NvaudioProvider()

    def export(self, db: Session, book_id: str, package_type: str = "nvaudio") -> dict[str, object]:
        book = db.get(Book, book_id)
        if not book:
            raise ValueError("书籍不存在")
        chapters = list(
            db.scalars(select(Chapter).where(Chapter.book_id == book_id).order_by(Chapter.sequence))
        )
        manifest_chapters: list[dict[str, object]] = []
        assets: list[tuple[Path, str]] = []
        for chapter in chapters:
            alignment = db.scalar(
                select(Alignment)
                .where(Alignment.chapter_db_id == chapter.id)
                .order_by(Alignment.created_at.desc())
            )
            if not alignment:
                raise ValueError(f"章节 {chapter.title} 尚未生成音频")
            audio_name = f"audio/{chapter.chapter_id}.m4a"
            timeline_name = f"sync/{chapter.chapter_id}.json"
            manifest_chapters.append(
                {
                    "chapter_id": chapter.chapter_id,
                    "title": chapter.title,
                    "href": chapter.href,
                    "audio": audio_name,
                    "timeline": timeline_name,
                    "media_overlay": None,
                }
            )
            assets.extend(
                [
                    (Path(alignment.audio_path), audio_name),
                    (Path(alignment.timeline_path), timeline_name),
                ]
            )
        manifest = {
            "format": NVAUDIO_FORMAT,
            "format_version": NVAUDIO_VERSION,
            "book_id": book.id,
            "book_title": book.title,
            "source_epub_sha256": book.source_epub_sha256,
            "content_fingerprint": book.content_fingerprint,
            "audio_codec": "aac",
            "audio_sample_rate": 48000,
            "media_overlays_version": None,
            "chapters": manifest_chapters,
        }
        characters = [
            {
                "character_id": character.character_id,
                "canonical_name": character.canonical_name,
                "voice_profile_id": character.voice_profile_id,
            }
            for character in db.scalars(
                select(Character).where(Character.book_id == book_id).order_by(Character.character_id)
            )
        ]
        export_dir = safe_join(self.settings.workspace_root, "books", book_id, "export")
        nvaudio = export_dir / safe_output_name(book.title, ".nvaudio")
        result = self.provider.create(
            output_path=nvaudio, manifest=manifest, characters=characters, assets=assets
        )
        final_path = nvaudio
        if package_type == "aibook":
            final_path = export_dir / safe_output_name(book.title, ".aibook")
            temporary = final_path.with_suffix(".aibook.tmp")
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(
                    "manifest.json",
                    json.dumps(
                        {
                            "format": "ai-book-package",
                            "format_version": "1.0",
                            "book_id": book.id,
                            "epub": "book.epub",
                            "audio_package": "book.nvaudio",
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                )
                archive.write(book.source_epub_path, "book.epub")
                archive.write(nvaudio, "book.nvaudio")
            temporary.replace(final_path)
            result = {"path": str(final_path), "sha256": sha256_file(final_path), "manifest": manifest}
        record = ExportPackage(
            book_id=book_id,
            package_type=package_type,
            path=str(final_path),
            sha256=str(result["sha256"]),
            manifest_json=manifest,
        )
        db.add(record)
        book.status = BookState.READY.value
        db.flush()
        return {"export_id": record.id, **result}
