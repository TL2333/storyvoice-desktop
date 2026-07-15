from __future__ import annotations

import hashlib
import json
import unicodedata


def normalize_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def generation_cache_key(
    *,
    text: str,
    voice_profile_id: str,
    emotion: str,
    emotion_intensity: float,
    speed: float,
    pronunciation_version: int,
    model_name: str,
    model_version: str,
    voice_sample_sha256: str | None = None,
) -> str:
    payload = {
        "normalized_text": normalize_text(text),
        "voice_profile_id": voice_profile_id,
        "emotion": emotion,
        "emotion_intensity": round(emotion_intensity, 4),
        "speed": round(speed, 4),
        "pronunciation_version": pronunciation_version,
        "model_name": model_name,
        "model_version": model_version,
    }
    # Mock generation has no reference sample. Keep its existing payload (and
    # therefore its existing cache keys) byte-for-byte stable while making a
    # real cloned voice part of the CosyVoice2 generation identity.
    if voice_sample_sha256 is not None:
        payload["voice_sample_sha256"] = voice_sample_sha256
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()
