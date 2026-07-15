from __future__ import annotations

import hashlib
import math
import struct
import wave
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.config import Settings
from backend.database.models import VoiceProfile
from backend.providers.base import ProviderError
from backend.schemas.api import VoiceProfileCreate
from backend.services.voice_service import SUPPORTED_VOICE_SAMPLE_SUFFIXES, VoiceService


def write_tone(path: Path, *, sample_rate: int = 44_100, channels: int = 2) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        frames = bytearray()
        for index in range(sample_rate):
            sample = int(6_000 * math.sin(2 * math.pi * 220 * index / sample_rate))
            frames.extend(struct.pack("<h", sample) * channels)
        handle.writeframes(frames)


def write_silence(path: Path) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24_000)
        handle.writeframes(b"\0\0" * 24_000)


def create_mock_profile(db: Session, settings: Settings) -> VoiceProfile:
    return VoiceService(settings).create_profile(
        db,
        VoiceProfileCreate(source_type="synthetic_mock", tts_provider="mock"),
    )


def test_supported_offline_voice_sample_formats_are_explicit() -> None:
    assert SUPPORTED_VOICE_SAMPLE_SUFFIXES == {
        ".wav",
        ".mp3",
        ".flac",
        ".m4a",
        ".mp4",
        ".mkv",
    }


def test_cosy_profile_can_be_created_before_sample_upload() -> None:
    profile = VoiceProfileCreate(
        source_type="authorized_audio",
        tts_provider="cosyvoice2",
        authorization_confirmed=True,
    )
    assert profile.reference_audio is None
    assert profile.reference_transcript is None

    with pytest.raises(ValidationError, match="同时提供"):
        VoiceProfileCreate(
            source_type="authorized_audio",
            tts_provider="cosyvoice2",
            authorization_confirmed=True,
            reference_audio="reference.wav",
        )


def test_import_sample_copies_hashes_converts_and_records_qc(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    profile = create_mock_profile(db, settings)
    source = tmp_path / "source.WAV"
    write_tone(source)
    expected_sha256 = hashlib.sha256(source.read_bytes()).hexdigest()

    sample = VoiceService(settings).import_sample(
        db,
        voice_profile_id=profile.id,
        source=source,
        original_filename="../我的声音.WAV",
        reference_transcript="  这是准确的参考文本。  ",
        language="zh-CN",
        emotion="calm",
        authorization_confirmed=True,
        authorization_note="本人声音，仅用于本地测试",
    )

    processed = Path(sample.processed_path)
    copied_source = processed.parent / "source.wav"
    assert copied_source.is_file()
    assert processed.is_file()
    assert sample.source_filename == "我的声音.WAV"
    assert sample.source_sha256 == expected_sha256
    assert sample.audio_path == sample.processed_path
    assert sample.transcript == sample.reference_transcript == "这是准确的参考文本。"
    assert sample.language == "zh-CN"
    assert sample.emotion == "calm"
    assert sample.duration_ms and sample.duration_ms > 0
    assert sample.sample_rate == 24_000
    assert sample.authorization_confirmed
    assert sample.authorization_note == "本人声音，仅用于本地测试"
    assert sample.qc_status == "PASSED"
    with wave.open(str(processed), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getframerate() == 24_000
        assert handle.getsampwidth() == 2


def test_atomic_profile_and_sample_creation_succeeds(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    source = tmp_path / "atomic-source.wav"
    write_tone(source, sample_rate=24_000, channels=1)
    payload = VoiceProfileCreate(
        character_name="原子声音",
        display_name="原子声音",
        source_type="authorized_audio",
        authorization_confirmed=True,
        tts_provider="cosyvoice2",
        model_version="local",
    )

    profile = VoiceService(settings).create_profile_with_sample(
        db,
        payload=payload,
        source=source,
        original_filename=source.name,
        reference_transcript="这是原子导入的参考文本。",
        authorization_confirmed=True,
    )
    loaded = db.scalar(
        select(VoiceProfile)
        .options(selectinload(VoiceProfile.samples))
        .where(VoiceProfile.id == profile.id)
    )

    assert loaded is not None
    assert len(loaded.samples) == 1
    assert loaded.samples[0].authorization_confirmed
    assert Path(loaded.samples[0].processed_path).is_file()


def test_atomic_profile_and_sample_creation_rolls_back_database_and_files(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    invalid = tmp_path / "invalid.wav"
    invalid.write_bytes(b"not a wave file")
    payload = VoiceProfileCreate(
        character_name="不会残留",
        display_name="不会残留",
        source_type="authorized_audio",
        authorization_confirmed=True,
        tts_provider="cosyvoice2",
        model_version="local",
    )

    with pytest.raises(ProviderError, match="Invalid data"):
        VoiceService(settings).create_profile_with_sample(
            db,
            payload=payload,
            source=invalid,
            original_filename=invalid.name,
            reference_transcript="失败也不能留下档案。",
            authorization_confirmed=True,
        )

    assert list(db.scalars(select(VoiceProfile))) == []
    voices_root = settings.voicebank_root / "voices"
    assert not voices_root.exists() or not any(voices_root.iterdir())


def test_real_sample_selection_requires_sample_authorization_and_passed_qc(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    profile = create_mock_profile(db, settings)
    unauthorized_source = tmp_path / "unauthorized.wav"
    write_tone(unauthorized_source, sample_rate=24_000, channels=1)
    VoiceService(settings).import_sample(
        db,
        voice_profile_id=profile.id,
        source=unauthorized_source,
        original_filename=unauthorized_source.name,
        reference_transcript="未确认授权的参考文本",
        authorization_confirmed=False,
    )
    silent_source = tmp_path / "silent.wav"
    write_silence(silent_source)
    failed = VoiceService(settings).import_sample(
        db,
        voice_profile_id=profile.id,
        source=silent_source,
        original_filename=silent_source.name,
        reference_transcript="已授权但静音的参考文本",
        authorization_confirmed=True,
    )
    assert failed.qc_status == "FAILED"

    loaded = db.scalar(
        select(VoiceProfile)
        .options(selectinload(VoiceProfile.samples))
        .where(VoiceProfile.id == profile.id)
    )
    assert loaded is not None
    with pytest.raises(ValueError, match="已授权"):
        VoiceService.select_eligible_sample(loaded)

    eligible_source = tmp_path / "eligible.wav"
    write_tone(eligible_source, sample_rate=24_000, channels=1)
    eligible = VoiceService(settings).import_sample(
        db,
        voice_profile_id=profile.id,
        source=eligible_source,
        original_filename=eligible_source.name,
        reference_transcript="已授权且通过质量检查的参考文本",
        authorization_confirmed=True,
    )
    db.expire(loaded, ["samples"])
    assert VoiceService.select_eligible_sample(loaded).id == eligible.id


def test_import_sample_rejects_unsupported_files_and_blank_transcript(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    profile = create_mock_profile(db, settings)
    unsupported = tmp_path / "voice.txt"
    unsupported.write_text("not audio", encoding="utf-8")
    service = VoiceService(settings)
    with pytest.raises(ValueError, match="不支持"):
        service.import_sample(
            db,
            voice_profile_id=profile.id,
            source=unsupported,
            original_filename=unsupported.name,
            reference_transcript="有文本",
        )

    source = tmp_path / "voice.wav"
    write_tone(source, sample_rate=24_000, channels=1)
    with pytest.raises(ValueError, match="参考文本"):
        service.import_sample(
            db,
            voice_profile_id=profile.id,
            source=source,
            original_filename=source.name,
            reference_transcript="   ",
        )
