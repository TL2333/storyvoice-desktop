from __future__ import annotations

import threading

from backend.providers.base import BaseProvider


class ModelManager:
    """Serializes heavyweight model residency and ensures stage-boundary unloading."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded: BaseProvider | None = None

    def activate(self, provider: BaseProvider) -> None:
        with self._lock:
            if self._loaded is not None and self._loaded is not provider:
                self._loaded.unload()
            provider.load()
            self._loaded = provider

    def release(self) -> None:
        with self._lock:
            if self._loaded is not None:
                self._loaded.unload()
                self._loaded = None

    @property
    def loaded_provider(self) -> str | None:
        return self._loaded.name if self._loaded else None

