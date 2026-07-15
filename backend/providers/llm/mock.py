from __future__ import annotations

from typing import Any

from backend.providers.base import BaseProvider, ProviderStatus
from backend.providers.epub.builtin import classify_segment


class MockLLMProvider(BaseProvider):
    """Rule-based development provider; it never claims semantic model accuracy."""

    name = "mock_rule_based"
    version = "1.0"

    def health_check(self) -> ProviderStatus:
        return ProviderStatus(
            self.name, True, self.loaded, self.version, self.device, "规则引擎，仅用于 MVP"
        )

    def infer(self, **kwargs: Any) -> dict[str, Any]:
        text = str(kwargs["text"])
        segment_type = classify_segment(text)
        return {
            "segment_type": segment_type,
            "speaker_id": "narrator" if segment_type != "dialogue" else None,
            "emotion": "neutral",
            "emotion_intensity": 0.5,
            "speed": 1.0,
            "pause_before_ms": 0,
            "pause_after_ms": 250,
            "confidence": 0.55 if segment_type == "dialogue" else 0.9,
        }

