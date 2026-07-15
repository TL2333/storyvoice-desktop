from __future__ import annotations

import hashlib
import math
import struct
import wave
from pathlib import Path
from typing import Any

from backend.providers.base import AudioResult, BaseProvider, ProviderError, ProviderStatus


class MockTTSProvider(BaseProvider):
    """Writes deterministic test tones. This is intentionally not speech synthesis."""

    name = "mock"
    version = "1.0"
    sample_rate = 24_000

    def health_check(self) -> ProviderStatus:
        return ProviderStatus(
            self.name,
            True,
            self.loaded,
            self.version,
            self.device,
            "测试音 Provider，不产生真实语音",
        )

    def infer(self, **kwargs: Any) -> AudioResult:
        return self.synthesize(**kwargs)

    def synthesize(
        self,
        *,
        text: str,
        voice_profile_id: str,
        emotion: str,
        emotion_intensity: float,
        speed: float,
        language: str,
        output_path: str | Path,
        **_: Any,
    ) -> AudioResult:
        if self._cancel_event.is_set():
            raise ProviderError("生成已取消", code="CANCELLED")
        if not text.strip():
            raise ProviderError("不能为文本空句生成音频", code="EMPTY_TEXT")
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        duration_seconds = min(8.0, max(0.45, len(text.strip()) * 0.115 / max(speed, 0.25)))
        frames_count = int(duration_seconds * self.sample_rate)
        digest = hashlib.sha256((voice_profile_id + text).encode()).digest()
        frequency = 180 + int.from_bytes(digest[:2], "big") % 260
        amplitude = int(32767 * (0.10 + min(max(emotion_intensity, 0), 1) * 0.08))
        with wave.open(str(output), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.sample_rate)
            chunk = bytearray()
            for index in range(frames_count):
                envelope = min(1.0, index / 240.0, (frames_count - index) / 240.0)
                sample = int(amplitude * envelope * math.sin(2 * math.pi * frequency * index / self.sample_rate))
                chunk.extend(struct.pack("<h", sample))
                if len(chunk) >= 65_536:
                    wav.writeframesraw(chunk)
                    chunk.clear()
            if chunk:
                wav.writeframesraw(chunk)
        return AudioResult(
            output_path=output,
            duration_ms=round(duration_seconds * 1000),
            sample_rate=self.sample_rate,
            provider=self.name,
            model_name="deterministic-sine",
            model_version=self.version,
        )

