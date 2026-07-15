from __future__ import annotations

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.config import Settings
from backend.database.models import Chapter, Segment, VoiceProfile
from backend.providers.registry import ProviderRegistry
from backend.protocol.validation import validate_aibook
from backend.schemas.api import VoiceProfileCreate
from backend.services.book_service import BookService
from backend.services.generation_service import GenerationService
from backend.services.package_service import PackageService
from backend.services.voice_service import VoiceService


def test_full_mock_mvp_flow(
    db: Session, settings: Settings, narration_epub: Path
) -> None:
    book = BookService(settings).import_epub(db, narration_epub, "风城纪事.epub")
    db.commit()
    chapters = list(
        db.scalars(select(Chapter).where(Chapter.book_id == book.id).order_by(Chapter.sequence))
    )
    segments = list(
        db.scalars(select(Segment).where(Segment.book_id == book.id).order_by(Segment.sequence))
    )
    assert len(chapters) == 2
    assert segments and all(segment.segment_id.startswith("ch") for segment in segments)

    profile = VoiceService(settings).create_profile(
        db,
        VoiceProfileCreate(
            character_name="旁白",
            display_name="测试旁白",
            source_type="synthetic_mock",
            tts_provider="mock",
        ),
    )
    db.commit()
    profile = db.scalar(
        select(VoiceProfile)
        .options(selectinload(VoiceProfile.samples))
        .where(VoiceProfile.id == profile.id)
    )
    assert profile is not None

    generation = GenerationService(settings, ProviderRegistry(settings))
    first_clip = generation.generate_segment(db, segments[0], profile)
    db.commit()
    assert Path(first_clip.path).is_file()
    assert Path(first_clip.path).stat().st_size > 44
    cached_clip = generation.generate_segment(db, segments[0], profile)
    assert cached_clip.id == first_clip.id

    chapter_result = generation.generate_chapter(db, chapters[0], profile)
    db.commit()
    assert Path(str(chapter_result["audio_path"])).is_file()
    timeline = json.loads(Path(str(chapter_result["timeline_path"])).read_text("utf-8"))
    assert timeline["duration_ms"] > 0
    assert len(timeline["segments"]) == len(chapters[0].segments)

    generation.generate_chapter(db, chapters[1], profile)
    db.commit()
    exported = PackageService(settings).export(db, book.id, "nvaudio")
    db.commit()
    package = Path(str(exported["path"]))
    assert package.suffix == ".nvaudio" and package.is_file()
    with zipfile.ZipFile(package) as archive:
        names = set(archive.namelist())
        assert {"manifest.json", "characters.json"} <= names
        assert "audio/ch001.m4a" in names
        assert "sync/ch002.json" in names
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["source_epub_sha256"] == book.source_epub_sha256
        assert manifest["content_fingerprint"] == book.content_fingerprint


def test_aibook_contains_epub_and_nvaudio(
    db: Session, settings: Settings, narration_epub: Path, tmp_path: Path
) -> None:
    book = BookService(settings).import_epub(db, narration_epub, "book.epub")
    profile = VoiceService(settings).create_profile(
        db, VoiceProfileCreate(source_type="synthetic_mock", tts_provider="mock")
    )
    db.commit()
    profile = db.scalar(
        select(VoiceProfile)
        .options(selectinload(VoiceProfile.samples))
        .where(VoiceProfile.id == profile.id)
    )
    generator = GenerationService(settings, ProviderRegistry(settings))
    for chapter in db.scalars(select(Chapter).where(Chapter.book_id == book.id)):
        generator.generate_chapter(db, chapter, profile)  # type: ignore[arg-type]
    db.commit()
    result = PackageService(settings).export(db, book.id, "aibook")
    package = Path(str(result["path"]))
    with zipfile.ZipFile(package) as archive:
        assert set(archive.namelist()) == {"manifest.json", "book.epub", "book.nvaudio"}
        outer_manifest = json.loads(archive.read("manifest.json"))
        assert outer_manifest["source_epub_sha256"] == book.source_epub_sha256
        assert outer_manifest["content_fingerprint"] == book.content_fingerprint
        assert outer_manifest["segment_count"] > 0

    report = validate_aibook(package)
    assert report.valid, report.errors
    assert report.audio_count == 2
    assert report.segment_count > 0

    detached = tmp_path / "detached" / "copied.aibook"
    detached.parent.mkdir()
    shutil.copyfile(package, detached)
    detached_report = validate_aibook(detached)
    assert detached_report.valid, detached_report.errors
    assert detached_report.package_sha256 == report.package_sha256

    proc = subprocess.run(
        [sys.executable, "-m", "backend.cli.validate_aibook", str(detached)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["valid"] is True


def test_export_requires_explicit_overwrite(
    db: Session, settings: Settings, narration_epub: Path, tmp_path: Path
) -> None:
    book = BookService(settings).import_epub(db, narration_epub, "book.epub")
    profile = VoiceService(settings).create_profile(
        db, VoiceProfileCreate(source_type="synthetic_mock", tts_provider="mock")
    )
    db.commit()
    profile = db.scalar(
        select(VoiceProfile)
        .options(selectinload(VoiceProfile.samples))
        .where(VoiceProfile.id == profile.id)
    )
    generator = GenerationService(settings, ProviderRegistry(settings))
    for chapter in db.scalars(select(Chapter).where(Chapter.book_id == book.id)):
        generator.generate_chapter(db, chapter, profile)  # type: ignore[arg-type]
    db.commit()

    destination = tmp_path / "chosen" / "Story.aibook"
    service = PackageService(settings)
    first = service.export(db, book.id, "aibook", output_path=str(destination))
    assert Path(str(first["path"])) == destination
    original_hash = str(first["sha256"])
    try:
        service.export(db, book.id, "aibook", output_path=str(destination))
    except FileExistsError:
        pass
    else:
        raise AssertionError("existing export must require explicit overwrite")
    replaced = service.export(
        db, book.id, "aibook", output_path=str(destination), overwrite=True
    )
    assert replaced["sha256"] != ""
    assert validate_aibook(destination).valid
    assert original_hash != ""
    assert not list(destination.parent.glob("*.tmp"))
