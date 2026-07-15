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
    / "StoryVoice"
    if getattr(sys, "frozen", False)
    else SOURCE_ROOT
)


def bundled_tool(name: str) -> str:
    suffix = ".exe" if os.name == "nt" else ""
    bundled = SOURCE_ROOT / f"{name}{suffix}"
    return str(bundled) if getattr(sys, "frozen", False) and bundled.is_file() else name


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_prefix="NVS_", extra="ignore"
    )

    app_name: str = "StoryVoice Desktop"
    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = 8765
    database_url: str = f"sqlite:///{PROJECT_ROOT / 'storyvoice.db'}"
    workspace_root: Path = PROJECT_ROOT / "workspace"
    voicebank_root: Path = PROJECT_ROOT / "voicebank"
    ffmpeg_path: str = bundled_tool("ffmpeg")
    ffprobe_path: str = bundled_tool("ffprobe")
    epubcheck_path: str | None = None
    # Mock is a test provider and must be selected explicitly via configuration/profile.
    tts_provider: str = "cosyvoice2"
    cosyvoice_python: Path = (
        PROJECT_ROOT
        / "runtime"
        / "cosyvoice"
        / ("python.exe" if os.name == "nt" else "bin/python")
    )
    cosyvoice_repo: Path = PROJECT_ROOT / "runtime" / "CosyVoice"
    cosyvoice_model: Path = PROJECT_ROOT / "models" / "CosyVoice2-0.5B"
    low_confidence_threshold: float = 0.70
    max_upload_mb: int = 500
    gpu_worker_concurrency: int = 1
    cors_origins: list[str] | str = [
        "http://127.0.0.1:1420",
        "http://tauri.localhost",
    ]

    @field_validator("host")
    @classmethod
    def loopback_only(cls, value: str) -> str:
        if value != "127.0.0.1":
            raise ValueError("本地 sidecar 只能绑定 127.0.0.1")
        return value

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
