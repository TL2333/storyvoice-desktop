from __future__ import annotations

from pathlib import Path
from typing import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.config import Settings, get_settings
from backend.database.models import (
    Alignment,
    AudioClip,
    Book,
    BookState,
    Chapter,
    PronunciationEntry,
    Segment,
    VoiceProfile,
)
from backend.providers.audio.ffmpeg import FFmpegAudioProvider
from backend.providers.base import AudioResult, ProviderError
from backend.providers.package.nvaudio import validate_timeline
from backend.providers.registry import ProviderRegistry
from backend.services.cache import generation_cache_key
from backend.utils.files import write_json
from backend.utils.paths import safe_join


class GenerationService:
    def __init__(
        self,
        settings: Settings | None = None,
        providers: ProviderRegistry | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.providers = providers or ProviderRegistry(self.settings)
        self.audio = FFmpegAudioProvider(self.settings)

    def generate_segment(
        self,
        db: Session,
        segment: Segment,
        profile: VoiceProfile,
        *,
        force: bool = False,
    ) -> AudioClip:
        provider = self.providers.get(profile.tts_provider)
        health = provider.health_check()
        if not health.available:
            raise ProviderError(health.detail, code="PROVIDER_UNAVAILABLE")
        pronunciation_entries = list(
            db.scalars(
                select(PronunciationEntry).where(
                    PronunciationEntry.enabled.is_(True),
                    (PronunciationEntry.book_id == segment.book_id)
                    | (PronunciationEntry.book_id.is_(None)),
                )
            )
        )
        text = segment.text
        pronunciation_version = 0
        for entry in pronunciation_entries:
            text = text.replace(entry.source, entry.replacement)
            pronunciation_version = max(pronunciation_version, entry.version)
        model_name = "CosyVoice2-0.5B" if profile.tts_provider == "cosyvoice2" else "deterministic-sine"
        cache_key = generation_cache_key(
            text=text,
            voice_profile_id=profile.id,
            emotion=segment.emotion,
            emotion_intensity=segment.emotion_intensity,
            speed=segment.speed,
            pronunciation_version=pronunciation_version,
            model_name=model_name,
            model_version=profile.model_version,
        )
        cached = db.scalar(
            select(AudioClip)
            .where(AudioClip.segment_db_id == segment.id, AudioClip.cache_key == cache_key)
            .order_by(AudioClip.created_at.desc())
        )
        if not force and cached and Path(cached.path).is_file():
            return cached
        book_root = safe_join(self.settings.workspace_root, "books", segment.book_id)
        chapter = db.get(Chapter, segment.chapter_db_id)
        if not chapter:
            raise ValueError("章节不存在")
        output = book_root / "generated_audio" / chapter.chapter_id / f"{segment.segment_id}.wav"
        reference = profile.samples[0] if profile.samples else None
        result: AudioResult = provider.infer(
            text=text,
            voice_profile_id=profile.id,
            emotion=segment.emotion,
            emotion_intensity=segment.emotion_intensity,
            speed=segment.speed,
            language=profile.language,
            output_path=output,
            reference_audio=reference.audio_path if reference else None,
            reference_transcript=reference.transcript if reference else None,
            authorization_confirmed=profile.authorization_confirmed,
        )
        clip = AudioClip(
            segment_db_id=segment.id,
            voice_profile_id=profile.id,
            path=str(result.output_path),
            cache_key=cache_key,
            duration_ms=result.duration_ms,
            provider=result.provider,
            model_version=result.model_version,
            gpu_peak_mb=result.gpu_peak_mb,
        )
        db.add(clip)
        db.flush()
        return clip

    def generate_chapter(
        self,
        db: Session,
        chapter: Chapter,
        profile: VoiceProfile,
        *,
        force: bool = False,
        progress: Callable[[float], None] | None = None,
    ) -> dict[str, object]:
        segments = list(
            db.scalars(
                select(Segment)
                .where(Segment.chapter_db_id == chapter.id)
                .order_by(Segment.sequence)
            )
        )
        if not segments:
            raise ValueError("章节没有句子")
        clips: list[tuple[Path, int, int]] = []
        audio_clips: list[AudioClip] = []
        for index, segment in enumerate(segments):
            clip = self.generate_segment(db, segment, profile, force=force)
            audio_clips.append(clip)
            clips.append((Path(clip.path), segment.pause_before_ms, segment.pause_after_ms))
            if progress:
                progress((index + 1) / len(segments) * 0.8)
        book_root = safe_join(self.settings.workspace_root, "books", chapter.book_id)
        raw_wav = book_root / "mastered_audio" / f"{chapter.chapter_id}.wav"
        m4a = book_root / "mastered_audio" / f"{chapter.chapter_id}.m4a"
        duration_ms, ranges = self.audio.concatenate_wav(clips, raw_wav)
        self.audio.encode_m4a(raw_wav, m4a, duration_ms)
        actual_duration = self.audio.duration_ms(m4a)
        timeline = {
            "chapter_id": chapter.chapter_id,
            "audio": f"audio/{chapter.chapter_id}.m4a",
            "duration_ms": actual_duration,
            "media_overlay": None,
            "segments": [
                {
                    "segment_id": segment.segment_id,
                    "start_ms": start,
                    "end_ms": min(end, actual_duration),
                    "speaker_id": segment.speaker_id or "narrator",
                    "emotion": segment.emotion,
                }
                for segment, (start, end) in zip(segments, ranges, strict=True)
            ],
        }
        errors = validate_timeline(timeline)
        if errors:
            raise ProviderError("; ".join(errors), code="INVALID_TIMELINE")
        timeline_path = book_root / "sync" / f"{chapter.chapter_id}.json"
        write_json(timeline_path, timeline)
        alignment = db.scalar(
            select(Alignment)
            .where(Alignment.chapter_db_id == chapter.id)
            .order_by(Alignment.created_at.desc())
        )
        if alignment:
            alignment.timeline_path = str(timeline_path)
            alignment.audio_path = str(m4a)
            alignment.duration_ms = actual_duration
        else:
            db.add(
                Alignment(
                    chapter_db_id=chapter.id,
                    timeline_path=str(timeline_path),
                    audio_path=str(m4a),
                    duration_ms=actual_duration,
                )
            )
        if progress:
            progress(1.0)
        return {
            "chapter_id": chapter.chapter_id,
            "audio_path": str(m4a),
            "timeline_path": str(timeline_path),
            "duration_ms": actual_duration,
            "segments": len(segments),
            "gpu_peak_mb": max(
                (clip.gpu_peak_mb for clip in audio_clips if clip.gpu_peak_mb is not None),
                default=None,
            ),
        }

    def generate_book(
        self,
        db: Session,
        book_id: str,
        voice_profile_id: str,
        *,
        force: bool = False,
        progress: Callable[[float], None] | None = None,
    ) -> dict[str, object]:
        book = db.get(Book, book_id)
        profile = db.scalar(
            select(VoiceProfile)
            .options(selectinload(VoiceProfile.samples))
            .where(VoiceProfile.id == voice_profile_id)
        )
        if not book or not profile:
            raise ValueError("书籍或 Voice Profile 不存在")
        review_count = db.scalar(
            select(func.count()).select_from(Segment).where(
                Segment.book_id == book_id, Segment.review_required.is_(True)
            )
        )
        if review_count:
            raise ProviderError(
                f"仍有 {review_count} 个低置信度句子待人工复核", code="MANUAL_REVIEW_REQUIRED"
            )
        book.status = BookState.TTS_GENERATION.value
        chapters = list(
            db.scalars(select(Chapter).where(Chapter.book_id == book_id).order_by(Chapter.sequence))
        )
        results: list[dict[str, object]] = []
        for index, chapter in enumerate(chapters):
            chapter_progress = None
            if progress:
                chapter_progress = lambda value, current=index: progress(
                    (current + value) / len(chapters)
                )
            result = self.generate_chapter(
                db, chapter, profile, force=force, progress=chapter_progress
            )
            results.append(result)
        book.status = BookState.QUALITY_CHECK.value
        return {"book_id": book_id, "chapters": results}
