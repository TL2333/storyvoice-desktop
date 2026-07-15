from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database.models import VoiceProfile, VoiceSample
from backend.schemas.api import VoiceProfileCreate
from backend.utils.paths import safe_join


class VoiceService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def create_profile(self, db: Session, payload: VoiceProfileCreate) -> VoiceProfile:
        profile_id = str(uuid.uuid4())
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
        if payload.reference_audio:
            source = Path(payload.reference_audio).expanduser().resolve()
            if not source.is_file():
                raise ValueError("参考音频不存在")
            suffix = source.suffix.lower() if source.suffix else ".wav"
            destination = profile_root / "samples" / f"reference{suffix}"
            shutil.copyfile(source, destination)
            db.add(
                VoiceSample(
                    voice_profile_id=profile_id,
                    audio_path=str(destination),
                    transcript=payload.reference_transcript or "",
                    emotion=payload.reference_emotion,
                )
            )
        db.flush()
        db.refresh(profile)
        return profile

