from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
import sys

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


SOURCE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
PROJECT_ROOT = (
    Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share"))
    / "NovelVoiceStudio"
    if getattr(sys, "frozen", False)
    else SOURCE_ROOT
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_prefix="NVS_", extra="ignore"
    )

    app_name: str = "Novel Voice Studio"
    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = 8765
    database_url: str = f"sqlite:///{PROJECT_ROOT / 'novel_voice_studio.db'}"
    workspace_root: Path = PROJECT_ROOT / "workspace"
    voicebank_root: Path = PROJECT_ROOT / "voicebank"
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    epubcheck_path: str | None = None
    tts_provider: str = "mock"
    cosyvoice_python: Path = Path(
        "/home/litianze2001/ai-video-models/envs/cosyvoice/bin/python"
    )
    cosyvoice_repo: Path = Path("/home/litianze2001/ai-video-models/repos/CosyVoice")
    cosyvoice_model: Path = Path(
        "/home/litianze2001/ai-video-models/models/cosyvoice2/CosyVoice2-0.5B"
    )
    low_confidence_threshold: float = 0.70
    max_upload_mb: int = 500
    gpu_worker_concurrency: int = 1
    cors_origins: list[str] | str = ["http://localhost:1420", "http://127.0.0.1:1420"]

    @field_validator("workspace_root", "voicebank_root", mode="after")
    @classmethod
    def absolute_project_path(cls, value: Path) -> Path:
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_origins(cls, value: object) -> object:
        if isinstance(value, str) and not value.lstrip().startswith("["):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
