from __future__ import annotations

import shutil
import uuid
from dataclasses import asdict
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from backend.config import Settings, get_settings
from backend.database.models import Book, BookState, Chapter, Character, Segment
from backend.providers.epub.builtin import BuiltinEpubProvider, ParsedBook
from backend.utils.files import sha256_file, write_json
from backend.utils.paths import safe_filename, safe_join


BOOK_SUBDIRECTORIES = (
    "source",
    "parsed",
    "analysis",
    "voice_samples",
    "generated_audio",
    "mastered_audio",
    "sync",
    "export",
    "logs",
)


class BookService:
    def __init__(
        self,
        settings: Settings | None = None,
        epub_provider: BuiltinEpubProvider | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.epub_provider = epub_provider or BuiltinEpubProvider(
            epubcheck_path=self.settings.epubcheck_path
        )

    def import_epub(self, db: Session, source: Path, original_filename: str) -> Book:
        filename = safe_filename(original_filename)
        if source.stat().st_size > self.settings.max_upload_mb * 1024 * 1024:
            raise ValueError("EPUB 超过上传大小限制")
        parsed = self.epub_provider.parse(source)
        book_id = str(uuid.uuid4())
        book_root = safe_join(self.settings.workspace_root, "books", book_id)
        for directory in BOOK_SUBDIRECTORIES:
            (book_root / directory).mkdir(parents=True, exist_ok=True)
        stored_source = book_root / "source" / "book.epub"
        shutil.copyfile(source, stored_source)
        book = Book(
            id=book_id,
            title=parsed.title,
            author=parsed.author,
            source_filename=filename,
            source_epub_path=str(stored_source),
            source_epub_sha256=sha256_file(stored_source),
            content_fingerprint=parsed.content_fingerprint,
            status=BookState.VOICE_MAPPING.value,
        )
        db.add(book)
        self._store_parsed(db, book, parsed)
        db.flush()
        write_json(book_root / "parsed" / "book.json", asdict(parsed))
        return book

    def _store_parsed(self, db: Session, book: Book, parsed: ParsedBook) -> None:
        for parsed_chapter in parsed.chapters:
            chapter = Chapter(
                book_id=book.id,
                chapter_id=parsed_chapter.chapter_id,
                sequence=parsed_chapter.sequence,
                title=parsed_chapter.title,
                href=parsed_chapter.href,
            )
            db.add(chapter)
            db.flush()
            for item in parsed_chapter.segments:
                db.add(
                    Segment(
                        book_id=book.id,
                        chapter_db_id=chapter.id,
                        segment_id=item.segment_id,
                        sequence=item.sequence,
                        paragraph_index=item.paragraph_index,
                        sentence_index=item.sentence_index,
                        text=item.text,
                        segment_type=item.segment_type,
                        speaker_id="narrator" if item.segment_type != "dialogue" else None,
                        confidence=1.0 if item.segment_type != "dialogue" else 0.55,
                        review_required=item.segment_type == "dialogue",
                        source_href=item.source_href,
                        source_fragment=item.source_fragment,
                    )
                )
        db.add(
            Character(
                book_id=book.id,
                character_id="narrator",
                canonical_name="旁白",
                description="全书默认旁白",
                first_appearance=parsed.chapters[0].segments[0].segment_id,
            )
        )

    def get_book(self, db: Session, book_id: str) -> Book | None:
        return db.scalar(select(Book).where(Book.id == book_id))

    def get_book_with_chapters(self, db: Session, book_id: str) -> Book | None:
        return db.scalar(
            select(Book).options(selectinload(Book.chapters)).where(Book.id == book_id)
        )

    def delete_book(self, db: Session, book_id: str) -> None:
        book = self.get_book(db, book_id)
        if not book:
            return
        db.execute(delete(Book).where(Book.id == book_id))
