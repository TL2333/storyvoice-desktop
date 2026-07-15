from __future__ import annotations

import shutil
import uuid
import wave
from pathlib import Path

from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database.models import VoiceProfile, VoiceSample
from backend.providers.audio.ffmpeg import FFmpegAudioProvider
from backend.schemas.api import VoiceProfileCreate
from backend.utils.files import sha256_file
from backend.utils.paths import safe_filename, safe_join


SUPPORTED_VOICE_SAMPLE_SUFFIXES = {".wav", ".mp3", ".flac", ".m4a", ".mp4", ".mkv"}
VOICE_SAMPLE_RATE = 24_000


class VoiceService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.audio = FFmpegAudioProvider(self.settings)

    def create_profile(
        self,
        db: Session,
        payload: VoiceProfileCreate,
        *,
        profile_id: str | None = None,
    ) -> VoiceProfile:
        profile_id = profile_id or str(uuid.uuid4())
        profile_root = safe_join(self.settings.voicebank_root, "voices", profile_id)
        (profile_root / "samples").mkdir(parents=True, exist_ok=True)
        profile = VoiceProfile(
            id=profile_id,
            character_name=payload.character_name,
            display_name=payload.display_name,
            language=payload.language,
            source_type=payload.source_type,
            authorization_confirmed=payload.authorization_confirmed,
            authorization_note=payload.authorization_note,
            tts_provider=payload.tts_provider,
            model_version=payload.model_version,
        )
        db.add(profile)
        db.flush()
        if payload.reference_audio:
            source = Path(payload.reference_audio).expanduser().resolve()
            self.import_sample(
                db,
                voice_profile_id=profile_id,
                source=source,
                original_filename=source.name,
                reference_transcript=payload.reference_transcript or "",
                language=payload.language,
                emotion=payload.reference_emotion,
                authorization_confirmed=payload.authorization_confirmed,
                authorization_note=payload.authorization_note,
            )
        db.refresh(profile)
        return profile

    def create_profile_with_sample(
        self,
        db: Session,
        *,
        payload: VoiceProfileCreate,
        source: Path,
        original_filename: str,
        reference_transcript: str,
        language: str = "zh-CN",
        emotion: str = "neutral",
        authorization_confirmed: bool = False,
        authorization_note: str | None = None,
    ) -> VoiceProfile:
        """Create a profile and its first sample as one rollback-safe local operation."""

        profile_id = str(uuid.uuid4())
        try:
            profile = self.create_profile(db, payload, profile_id=profile_id)
            self.import_sample(
                db,
                voice_profile_id=profile.id,
                source=source,
                original_filename=original_filename,
                reference_transcript=reference_transcript,
                language=language,
                emotion=emotion,
                authorization_confirmed=authorization_confirmed,
                authorization_note=authorization_note,
            )
            return profile
        except Exception:
            db.rollback()
            self.remove_profile_storage(profile_id)
            raise

    def remove_profile_storage(self, profile_id: str) -> None:
        profile_root = safe_join(self.settings.voicebank_root, "voices", profile_id)
        shutil.rmtree(profile_root, ignore_errors=True)

    def import_sample(
        self,
        db: Session,
        *,
        voice_profile_id: str,
        source: Path,
        original_filename: str,
        reference_transcript: str,
        language: str = "zh-CN",
        emotion: str = "neutral",
        authorization_confirmed: bool = False,
        authorization_note: str | None = None,
    ) -> VoiceSample:
        profile = db.get(VoiceProfile, voice_profile_id)
        if not profile:
            raise ValueError("Voice Profile 不存在")
        if not source.is_file():
            raise ValueError("声音样本文件不存在")
        if source.stat().st_size > self.settings.max_upload_mb * 1024 * 1024:
            raise ValueError("声音样本超过上传大小限制")

        filename = safe_filename(original_filename)
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED_VOICE_SAMPLE_SUFFIXES:
            supported = ", ".join(sorted(SUPPORTED_VOICE_SAMPLE_SUFFIXES))
            raise ValueError(f"不支持的声音样本格式；支持: {supported}")
        transcript = reference_transcript.strip()
        if not transcript:
            raise ValueError("声音样本必须填写准确的参考文本")
        normalized_language = language.strip()
        if not normalized_language:
            raise ValueError("声音样本必须填写语言")

        sample_id = str(uuid.uuid4())
        sample_root = safe_join(
            self.settings.voicebank_root,
            "voices",
            voice_profile_id,
            "samples",
            sample_id,
        )
        source_copy = sample_root / f"source{suffix}"
        processed = sample_root / "reference.wav"
        try:
            sample_root.mkdir(parents=True, exist_ok=False)
            shutil.copyfile(source, source_copy)
            source_sha256 = sha256_file(source_copy)
            self.audio.convert(source_copy, processed)
            duration_ms = self.audio.duration_ms(processed)
            with wave.open(str(processed), "rb") as handle:
                sample_rate = handle.getframerate()
                channels = handle.getnchannels()
                sample_width = handle.getsampwidth()
            if channels != 1 or sample_rate != VOICE_SAMPLE_RATE or sample_width != 2:
                raise ValueError("声音样本转换结果必须是单声道 24kHz PCM16 WAV")
            qc_errors = self.audio.quality_check(processed)
            sample = VoiceSample(
                id=sample_id,
                voice_profile_id=voice_profile_id,
                # Preserve the legacy fields consumed by the generation pipeline.
                audio_path=str(processed),
                transcript=transcript,
                emotion=emotion.strip() or "neutral",
                duration_ms=duration_ms,
                source_filename=filename,
                source_sha256=source_sha256,
                processed_path=str(processed),
                reference_transcript=transcript,
                language=normalized_language,
                sample_rate=sample_rate,
                authorization_confirmed=authorization_confirmed,
                authorization_note=(authorization_note or "").strip() or None,
                qc_status="FAILED" if qc_errors else "PASSED",
            )
            db.add(sample)
            db.flush()
            return sample
        except Exception:
            shutil.rmtree(sample_root, ignore_errors=True)
            raise

    @staticmethod
    def select_eligible_sample(profile: VoiceProfile) -> VoiceSample:
        """Select a locally processed sample that is safe to pass to real CosyVoice."""

        for sample in profile.samples:
            transcript = sample.reference_transcript or sample.transcript
            processed = sample.processed_path or sample.audio_path
            if (
                sample.authorization_confirmed
                and transcript.strip()
                and sample.qc_status == "PASSED"
                and Path(processed).is_file()
            ):
                return sample
        raise ValueError("CosyVoice2 需要已授权、参考文本完整且 QC 通过的声音样本")
