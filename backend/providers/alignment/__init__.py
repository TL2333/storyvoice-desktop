from __future__ import annotations

from typing import Any

from backend.providers.base import BaseProvider, ProviderStatus


class DurationAlignmentProvider(BaseProvider):
    name = "duration_timeline"
    version = "1.0"

    def health_check(self) -> ProviderStatus:
        return ProviderStatus(self.name, True, False, self.version, self.device)

    def infer(self, **kwargs: Any) -> dict[str, Any]:
        return kwargs

