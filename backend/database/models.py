from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def uuid_str() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class BookState(str, enum.Enum):
    IMPORTED = "IMPORTED"
    VALIDATING = "VALIDATING"
    PARSING = "PARSING"
    TEXT_SEGMENTATION = "TEXT_SEGMENTATION"
    CHARACTER_ANALYSIS = "CHARACTER_ANALYSIS"
    SPEAKER_ATTRIBUTION = "SPEAKER_ATTRIBUTION"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    VOICE_MAPPING = "VOICE_MAPPING"
    VOICE_PREPARATION = "VOICE_PREPARATION"
    VOICE_TRAINING = "VOICE_TRAINING"
    TTS_GENERATION = "TTS_GENERATION"
    AUDIO_POSTPROCESSING = "AUDIO_POSTPROCESSING"
    ALIGNMENT = "ALIGNMENT"
    PACKAGING = "PACKAGING"
    QUALITY_CHECK = "QUALITY_CHECK"
    READY = "READY"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    PARTIALLY_READY = "PARTIALLY_READY"


class JobState(str, enum.Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class Book(Base):
    __tablename__ = "books"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    title: Mapped[str] = mapped_column(String(500))
    author: Mapped[str | None] = mapped_column(String(300))
    source_filename: Mapped[str] = mapped_column(String(500))
    source_epub_path: Mapped[str] = mapped_column(Text)
    source_epub_sha256: Mapped[str] = mapped_column(String(64), index=True)
    content_fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(40), default=BookState.IMPORTED.value)
    cover_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    chapters: Mapped[list[Chapter]] = relationship(
        back_populates="book", cascade="all, delete-orphan", order_by="Chapter.sequence"
    )
    characters: Mapped[list[Character]] = relationship(
        back_populates="book", cascade="all, delete-orphan"
    )


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (UniqueConstraint("book_id", "chapter_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    book_id: Mapped[str] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"), index=True)
    chapter_id: Mapped[str] = mapped_column(String(32))
    sequence: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    href: Mapped[str] = mapped_column(Text)

    book: Mapped[Book] = relationship(back_populates="chapters")
    segments: Mapped[list[Segment]] = relationship(
        back_populates="chapter", cascade="all, delete-orphan", order_by="Segment.sequence"
    )


class Segment(Base):
    __tablename__ = "segments"
    __table_args__ = (UniqueConstraint("book_id", "segment_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    book_id: Mapped[str] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"), index=True)
    chapter_db_id: Mapped[str] = mapped_column(
        ForeignKey("chapters.id", ondelete="CASCADE"), index=True
    )
    segment_id: Mapped[str] = mapped_column(String(64), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    paragraph_index: Mapped[int] = mapped_column(Integer)
    sentence_index: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    segment_type: Mapped[str] = mapped_column(String(40), default="unknown")
    speaker_id: Mapped[str | None] = mapped_column(String(64))
    emotion: Mapped[str] = mapped_column(String(80), default="neutral")
    emotion_intensity: Mapped[float] = mapped_column(Float, default=0.5)
    speed: Mapped[float] = mapped_column(Float, default=1.0)
    pause_before_ms: Mapped[int] = mapped_column(Integer, default=0)
    pause_after_ms: Mapped[int] = mapped_column(Integer, default=250)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    review_required: Mapped[bool] = mapped_column(Boolean, default=False)
    source_href: Mapped[str] = mapped_column(Text)
    source_fragment: Mapped[str] = mapped_column(String(128))

    chapter: Mapped[Chapter] = relationship(back_populates="segments")


class Character(Base):
    __tablename__ = "characters"
    __table_args__ = (UniqueConstraint("book_id", "character_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    book_id: Mapped[str] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"), index=True)
    character_id: Mapped[str] = mapped_column(String(64))
    canonical_name: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    age_style: Mapped[str | None] = mapped_column(String(80))
    gender_style: Mapped[str | None] = mapped_column(String(80))
    personality: Mapped[str | None] = mapped_column(Text)
    relationships_json: Mapped[dict] = mapped_column(JSON, default=dict)
    first_appearance: Mapped[str | None] = mapped_column(String(64))
    voice_profile_id: Mapped[str | None] = mapped_column(String(36))

    book: Mapped[Book] = relationship(back_populates="characters")
    aliases: Mapped[list[CharacterAlias]] = relationship(
        back_populates="character", cascade="all, delete-orphan"
    )


class CharacterAlias(Base):
    __tablename__ = "character_aliases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    character_db_id: Mapped[str] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), index=True
    )
    alias: Mapped[str] = mapped_column(String(300))
    character: Mapped[Character] = relationship(back_populates="aliases")


class VoiceProfile(Base):
    __tablename__ = "voice_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    character_name: Mapped[str] = mapped_column(String(300))
    display_name: Mapped[str] = mapped_column(String(300))
    language: Mapped[str] = mapped_column(String(30), default="zh-CN")
    source_type: Mapped[str] = mapped_column(String(80))
    authorization_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    authorization_note: Mapped[str | None] = mapped_column(Text)
    tts_provider: Mapped[str] = mapped_column(String(80))
    model_version: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    samples: Mapped[list[VoiceSample]] = relationship(
        back_populates="profile", cascade="all, delete-orphan"
    )


class VoiceSample(Base):
    __tablename__ = "voice_samples"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    voice_profile_id: Mapped[str] = mapped_column(
        ForeignKey("voice_profiles.id", ondelete="CASCADE"), index=True
    )
    audio_path: Mapped[str] = mapped_column(Text)
    transcript: Mapped[str] = mapped_column(Text)
    emotion: Mapped[str] = mapped_column(String(80), default="neutral")
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    source_filename: Mapped[str] = mapped_column(String(500), default="")
    source_sha256: Mapped[str] = mapped_column(String(64), default="")
    processed_path: Mapped[str] = mapped_column(Text, default="")
    reference_transcript: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(30), default="zh-CN")
    sample_rate: Mapped[int | None] = mapped_column(Integer)
    authorization_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    authorization_note: Mapped[str | None] = mapped_column(Text)
    qc_status: Mapped[str] = mapped_column(String(30), default="PENDING")
    profile: Mapped[VoiceProfile] = relationship(back_populates="samples")


class VoiceModel(Base):
    __tablename__ = "voice_models"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    voice_profile_id: Mapped[str] = mapped_column(ForeignKey("voice_profiles.id"), index=True)
    provider: Mapped[str] = mapped_column(String(80))
    model_version: Mapped[str] = mapped_column(String(120))
    model_path: Mapped[str] = mapped_column(Text)
    parameters_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SegmentAnalysis(Base):
    __tablename__ = "segment_analysis"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    segment_db_id: Mapped[str] = mapped_column(ForeignKey("segments.id"), unique=True)
    provider: Mapped[str] = mapped_column(String(80))
    model_name: Mapped[str] = mapped_column(String(120))
    model_version: Mapped[str] = mapped_column(String(120))
    raw_result: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AudioClip(Base):
    __tablename__ = "audio_clips"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    segment_db_id: Mapped[str] = mapped_column(ForeignKey("segments.id"), index=True)
    voice_profile_id: Mapped[str] = mapped_column(ForeignKey("voice_profiles.id"), index=True)
    path: Mapped[str] = mapped_column(Text)
    cache_key: Mapped[str] = mapped_column(String(64), index=True)
    duration_ms: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(80))
    model_version: Mapped[str] = mapped_column(String(120))
    gpu_peak_mb: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Alignment(Base):
    __tablename__ = "alignments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    chapter_db_id: Mapped[str] = mapped_column(ForeignKey("chapters.id"), index=True)
    timeline_path: Mapped[str] = mapped_column(Text)
    audio_path: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GenerationJob(Base):
    __tablename__ = "generation_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    book_id: Mapped[str | None] = mapped_column(ForeignKey("books.id"), index=True)
    job_type: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(30), default=JobState.QUEUED.value, index=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    pause_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    steps: Mapped[list[JobStep]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobStep(Base):
    __tablename__ = "job_steps"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    job_id: Mapped[str] = mapped_column(ForeignKey("generation_jobs.id", ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(30))
    input_json: Mapped[dict] = mapped_column(JSON, default=dict)
    output_json: Mapped[dict] = mapped_column(JSON, default=dict)
    provider: Mapped[str | None] = mapped_column(String(80))
    model_name: Mapped[str | None] = mapped_column(String(120))
    model_version: Mapped[str | None] = mapped_column(String(120))
    parameters_json: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    gpu_peak_mb: Mapped[float | None] = mapped_column(Float)
    error_message: Mapped[str | None] = mapped_column(Text)
    log_path: Mapped[str | None] = mapped_column(Text)
    job: Mapped[GenerationJob] = relationship(back_populates="steps")


class PronunciationEntry(Base):
    __tablename__ = "pronunciation_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    book_id: Mapped[str | None] = mapped_column(ForeignKey("books.id"), index=True)
    source: Mapped[str] = mapped_column(String(300))
    replacement: Mapped[str] = mapped_column(String(500))
    language: Mapped[str] = mapped_column(String(30), default="zh-CN")
    version: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class ExportPackage(Base):
    __tablename__ = "export_packages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid_str)
    book_id: Mapped[str] = mapped_column(ForeignKey("books.id"), index=True)
    package_type: Mapped[str] = mapped_column(String(30))
    path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    manifest_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    value_json: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
