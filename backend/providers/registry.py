from __future__ import annotations

from backend.config import Settings, get_settings
from backend.providers.alignment import DurationAlignmentProvider
from backend.providers.audio.ffmpeg import FFmpegAudioProvider
from backend.providers.base import BaseProvider, UnavailableProvider
from backend.providers.epub.builtin import BuiltinEpubProvider
from backend.providers.llm.mock import MockLLMProvider
from backend.providers.package.nvaudio import NvaudioProvider
from backend.providers.tts.cosyvoice2 import CosyVoice2Provider
from backend.providers.tts.mock import MockTTSProvider


class ProviderRegistry:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._providers: dict[str, BaseProvider] = {
            "epub": BuiltinEpubProvider(epubcheck_path=self.settings.epubcheck_path),
            "llm": MockLLMProvider(),
            "mock": MockTTSProvider(),
            "cosyvoice2": CosyVoice2Provider(self.settings),
            "alignment": DurationAlignmentProvider(),
            "audio": FFmpegAudioProvider(self.settings),
            "package": NvaudioProvider(),
            "transcription": UnavailableProvider("transcription", "WhisperX not configured"),
            "speaker_diarization": UnavailableProvider(
                "speaker_diarization", "pyannote.audio not configured"
            ),
            "voice_training": UnavailableProvider(
                "voice_training", "Training providers are planned after the MVP"
            ),
        }

    def get(self, name: str) -> BaseProvider:
        try:
            return self._providers[name]
        except KeyError as exc:
            raise KeyError(f"Unknown provider: {name}") from exc

    def active_tts(self) -> BaseProvider:
        return self.get(self.settings.tts_provider)

    def statuses(self) -> list[dict[str, object]]:
        return [provider.health_check().as_dict() for provider in self._providers.values()]


registry = ProviderRegistry()
