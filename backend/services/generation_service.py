from __future__ import annotations

import uuid
import threading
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
from backend.providers.base import AudioResult, BaseProvider, ProviderError
from backend.providers.package.nvaudio import validate_timeline
from backend.protocol.constants import FORMAT_VERSION, TIMELINE_FORMAT
from backend.providers.registry import ProviderRegistry
from backend.services.cache import generation_cache_key
from backend.services.voice_service import VoiceService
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
        self._cancel_event = threading.Event()
        self._provider_lock = threading.Lock()
        self._active_provider: BaseProvider | None = None

    def _ensure_provider_available(self, provider: BaseProvider) -> None:
        if self._cancel_event.is_set():
            raise ProviderError("生成任务已取消", code="GENERATION_CANCELLED")
        health = provider.health_check()
        if self._cancel_event.is_set():
            raise ProviderError("生成任务已取消", code="GENERATION_CANCELLED")
        if not health.available:
            raise ProviderError(
                health.detail or "生成 Provider 不可用",
                code=health.status or "PROVIDER_UNAVAILABLE",
            )

    def _activate_provider(self, provider: BaseProvider) -> None:
        with self._provider_lock:
            self._active_provider = provider
            cancelled = self._cancel_event.is_set()
        if cancelled:
            provider.cancel()

    def _deactivate_provider(self, provider: BaseProvider) -> None:
        with self._provider_lock:
            if self._active_provider is provider:
                self._active_provider = None

    def cancel(self) -> None:
        self._cancel_event.set()
        with self._provider_lock:
            provider = self._active_provider
        if provider is not None:
            provider.cancel()

    def generate_segment(
        self,
        db: Session,
        segment: Segment,
        profile: VoiceProfile,
        *,
        force: bool = False,
    ) -> AudioClip:
        provider = self.providers.get(profile.tts_provider)
        self._activate_provider(provider)
        try:
            self._ensure_provider_available(provider)
            return self._generate_segment(
                db,
                segment,
                profile,
                provider=provider,
                force=force,
            )
        finally:
            try:
                provider.unload()
            finally:
                self._deactivate_provider(provider)

    def _generate_segment(
        self,
        db: Session,
        segment: Segment,
        profile: VoiceProfile,
        *,
        provider: BaseProvider,
        force: bool = False,
    ) -> AudioClip:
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
        model_name = (
            "CosyVoice2-0.5B"
            if profile.tts_provider == "cosyvoice2"
            else "deterministic-sine"
        )
        reference = profile.samples[0] if profile.samples else None
        voice_sample_sha256: str | None = None
        if profile.tts_provider == "cosyvoice2":
            try:
                reference = VoiceService.select_eligible_sample(profile)
            except ValueError as exc:
                raise ProviderError(str(exc), code="REFERENCE_AUDIO_INVALID") from exc
            voice_sample_sha256 = reference.source_sha256
        reference_audio = None
        reference_transcript = None
        reference_authorized = profile.authorization_confirmed
        if reference:
            reference_audio = reference.processed_path or reference.audio_path
            reference_transcript = reference.reference_transcript or reference.transcript
            if profile.tts_provider == "cosyvoice2":
                reference_authorized = (
                    profile.authorization_confirmed and reference.authorization_confirmed
                )
        cache_key = generation_cache_key(
            text=text,
            voice_profile_id=profile.id,
            emotion=segment.emotion,
            emotion_intensity=segment.emotion_intensity,
            speed=segment.speed,
            pronunciation_version=pronunciation_version,
            model_name=model_name,
            model_version=profile.model_version,
            voice_sample_sha256=voice_sample_sha256,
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
        # The cache identity is also the physical artifact identity. A unique
        # temporary path prevents a failed force-regeneration from truncating a
        # previously valid WAV before the replacement can be published.
        output = book_root / "generated_audio" / chapter.chapter_id / f"{cache_key}.wav"
        temporary = output.with_name(f".{cache_key}.{uuid.uuid4().hex}.tmp.wav")
        try:
            result: AudioResult = provider.infer(
                text=text,
                voice_profile_id=profile.id,
                emotion=segment.emotion,
                emotion_intensity=segment.emotion_intensity,
                speed=segment.speed,
                language=profile.language,
                output_path=temporary,
                reference_audio=reference_audio,
                reference_transcript=reference_transcript,
                authorization_confirmed=reference_authorized,
            )
            if Path(result.output_path).resolve() != temporary.resolve():
                raise ProviderError(
                    "Provider 返回了非请求路径的音频文件",
                    code="INVALID_PROVIDER_OUTPUT",
                )
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise ProviderError(
                    "Provider 未生成有效音频文件",
                    code="INVALID_PROVIDER_OUTPUT",
                )
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)
        result.output_path = output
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
        provider = self.providers.get(profile.tts_provider)
        self._activate_provider(provider)
        try:
            self._ensure_provider_available(provider)
            return self._generate_chapter(
                db,
                chapter,
                profile,
                provider=provider,
                force=force,
                progress=progress,
            )
        finally:
            try:
                provider.unload()
            finally:
                self._deactivate_provider(provider)

    def _generate_chapter(
        self,
        db: Session,
        chapter: Chapter,
        profile: VoiceProfile,
        *,
        provider: BaseProvider,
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
            clip = self._generate_segment(
                db,
                segment,
                profile,
                provider=provider,
                force=force,
            )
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
            "format": TIMELINE_FORMAT,
            "format_version": FORMAT_VERSION,
            "chapter_id": chapter.chapter_id,
            "audio": f"audio/{chapter.chapter_id}.m4a",
            "duration_ms": actual_duration,
            "media_overlay": None,
            "segments": [
                {
                    "segment_id": segment.segment_id,
                    "start_ms": start,
                    "end_ms": min(end, actual_duration),
                    "text": segment.text,
                    "segment_type": segment.segment_type,
                    "speaker_id": segment.speaker_id or "narrator",
                    "emotion": segment.emotion,
                    "source_href": segment.source_href,
                    "paragraph_index": segment.paragraph_index,
                    "sentence_index": segment.sentence_index,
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
        provider = self.providers.get(profile.tts_provider)
        self._activate_provider(provider)
        try:
            self._ensure_provider_available(provider)
            book.status = BookState.TTS_GENERATION.value
            chapters = list(
                db.scalars(
                    select(Chapter).where(Chapter.book_id == book_id).order_by(Chapter.sequence)
                )
            )
            results: list[dict[str, object]] = []
            for index, chapter in enumerate(chapters):
                chapter_progress = None
                if progress:
                    chapter_progress = lambda value, current=index: progress(
                        (current + value) / len(chapters)
                    )
                result = self._generate_chapter(
                    db,
                    chapter,
                    profile,
                    provider=provider,
                    force=force,
                    progress=chapter_progress,
                )
                results.append(result)
            book.status = BookState.QUALITY_CHECK.value
            return {"book_id": book_id, "chapters": results}
        finally:
            try:
                provider.unload()
            finally:
                self._deactivate_provider(provider)
