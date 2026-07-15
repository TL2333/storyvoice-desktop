from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class BookSummary(ORMModel):
    id: str
    title: str
    author: str | None
    source_filename: str
    source_epub_sha256: str
    content_fingerprint: str
    status: str
    created_at: datetime


class ChapterResponse(ORMModel):
    id: str
    chapter_id: str
    sequence: int
    title: str
    href: str
    segment_count: int = 0


class SegmentResponse(ORMModel):
    id: str
    book_id: str
    segment_id: str
    sequence: int
    paragraph_index: int
    sentence_index: int
    text: str
    segment_type: str
    speaker_id: str | None
    emotion: str
    emotion_intensity: float
    speed: float
    pause_before_ms: int
    pause_after_ms: int
    confidence: float
    review_required: bool
    source_href: str
    source_fragment: str


class SegmentUpdate(BaseModel):
    text: str | None = None
    segment_type: Literal[
        "narration",
        "dialogue",
        "inner_monologue",
        "system_message",
        "scene_description",
        "unknown",
    ] | None = None
    speaker_id: str | None = None
    emotion: str | None = None
    emotion_intensity: float | None = Field(None, ge=0, le=1)
    speed: float | None = Field(None, ge=0.5, le=2.0)
    pause_before_ms: int | None = Field(None, ge=0, le=10_000)
    pause_after_ms: int | None = Field(None, ge=0, le=10_000)
    review_required: bool | None = None


class CharacterResponse(ORMModel):
    id: str
    character_id: str
    canonical_name: str
    description: str | None
    age_style: str | None
    gender_style: str | None
    personality: str | None
    relationships_json: dict[str, Any]
    first_appearance: str | None
    voice_profile_id: str | None


class CharacterUpdate(BaseModel):
    canonical_name: str | None = None
    description: str | None = None
    age_style: str | None = None
    gender_style: str | None = None
    personality: str | None = None
    relationships_json: dict[str, Any] | None = None
    voice_profile_id: str | None = None


class VoiceProfileCreate(BaseModel):
    character_name: str = "旁白"
    display_name: str = "默认旁白"
    language: str = "zh-CN"
    source_type: Literal["authorized_audio", "licensed_model", "synthetic_mock"]
    authorization_confirmed: bool = False
    authorization_note: str | None = None
    tts_provider: Literal["mock", "cosyvoice2"] = "cosyvoice2"
    model_version: str = "1.0"
    reference_audio: str | None = None
    reference_transcript: str | None = None
    reference_emotion: str = "neutral"

    @model_validator(mode="after")
    def validate_authorization(self) -> VoiceProfileCreate:
        if self.tts_provider == "mock" and self.source_type != "synthetic_mock":
            raise ValueError("Mock Provider 必须显式使用 synthetic_mock 声音来源")
        if self.tts_provider == "cosyvoice2" and self.source_type == "synthetic_mock":
            raise ValueError("CosyVoice2 不得使用 synthetic_mock 声音来源")
        if self.tts_provider == "cosyvoice2":
            if not self.authorization_confirmed:
                raise ValueError("CosyVoice2 Voice Profile 必须确认声音授权")
            has_audio = bool(self.reference_audio and self.reference_audio.strip())
            has_transcript = bool(
                self.reference_transcript and self.reference_transcript.strip()
            )
            if has_audio != has_transcript:
                raise ValueError("内联导入 CosyVoice2 样本时必须同时提供参考音频及准确文本")
        return self


class VoiceSampleResponse(ORMModel):
    id: str
    voice_profile_id: str
    audio_path: str
    transcript: str
    emotion: str
    duration_ms: int | None
    source_filename: str = ""
    source_sha256: str = ""
    processed_path: str = ""
    reference_transcript: str = ""
    language: str = "zh-CN"
    sample_rate: int | None = None
    authorization_confirmed: bool = False
    authorization_note: str | None = None
    qc_status: str = "PENDING"


class VoiceProfileResponse(ORMModel):
    id: str
    character_name: str
    display_name: str
    language: str
    source_type: str
    authorization_confirmed: bool
    authorization_note: str | None
    tts_provider: str
    model_version: str
    created_at: datetime
    samples: list[VoiceSampleResponse] = Field(default_factory=list)


class GenerateRequest(BaseModel):
    voice_profile_id: str
    force: bool = False


class BookGenerateRequest(BaseModel):
    voice_profile_id: str
    force: bool = False


class ExportRequest(BaseModel):
    package_type: Literal["nvaudio", "aibook"] = "aibook"
    output_path: str | None = Field(None, max_length=32_000)
    overwrite: bool = False


class JobResponse(ORMModel):
    id: str
    book_id: str | None
    job_type: str
    status: str
    payload_json: dict[str, Any]
    result_json: dict[str, Any]
    progress: float
    retry_count: int
    max_retries: int
    cancel_requested: bool
    pause_requested: bool
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class AnalyzeRequest(BaseModel):
    force: bool = False
