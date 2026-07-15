from __future__ import annotations

import abc
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, code: str = "PROVIDER_ERROR", retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(slots=True)
class ProviderStatus:
    name: str
    available: bool
    loaded: bool
    version: str
    device: str
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AudioResult:
    output_path: Path
    duration_ms: int
    sample_rate: int
    provider: str
    model_name: str
    model_version: str
    gpu_peak_mb: float | None = None
    cached: bool = False


class BaseProvider(abc.ABC):
    name = "base"
    version = "0"
    device = "cpu"

    def __init__(self, *, timeout_seconds: int = 300, retries: int = 1) -> None:
        self.timeout_seconds = timeout_seconds
        self.retries = retries
        self.loaded = False
        self._cancel_event = threading.Event()

    @abc.abstractmethod
    def health_check(self) -> ProviderStatus:
        raise NotImplementedError

    def load(self) -> None:
        self.loaded = True

    @abc.abstractmethod
    def infer(self, **kwargs: Any) -> Any:
        raise NotImplementedError

    def unload(self) -> None:
        self.loaded = False
        try:
            import gc

            gc.collect()
            try:
                import torch

                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except ImportError:
                pass
        finally:
            self._cancel_event.clear()

    def cancel(self) -> None:
        self._cancel_event.set()

    def version_info(self) -> dict[str, str]:
        return {"provider": self.name, "version": self.version, "device": self.device}


class UnavailableProvider(BaseProvider):
    def __init__(self, name: str, detail: str) -> None:
        super().__init__()
        self.name = name
        self.detail = detail

    def health_check(self) -> ProviderStatus:
        return ProviderStatus(self.name, False, False, "not-installed", "none", self.detail)

    def infer(self, **kwargs: Any) -> Any:
        raise ProviderError(self.detail, code="PROVIDER_UNAVAILABLE")

