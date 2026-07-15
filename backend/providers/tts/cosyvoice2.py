from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from backend.config import Settings
from backend.providers.base import AudioResult, BaseProvider, ProviderError, ProviderStatus


class CosyVoice2Provider(BaseProvider):
    name = "cosyvoice2"
    version = "local"
    device = "cuda:0"
    required_files = (
        "cosyvoice2.yaml",
        "llm.pt",
        "flow.pt",
        "hift.pt",
        "speech_tokenizer_v2.onnx",
        "campplus.onnx",
    )

    def __init__(self, settings: Settings) -> None:
        super().__init__(timeout_seconds=600, retries=1)
        self.settings = settings

    def health_check(self) -> ProviderStatus:
        missing = [name for name in self.required_files if not (self.settings.cosyvoice_model / name).is_file()]
        problems: list[str] = []
        if not self.settings.cosyvoice_python.is_file():
            problems.append("独立 Python 不存在")
        if not (self.settings.cosyvoice_repo / "cosyvoice").is_dir():
            problems.append("CosyVoice 源码目录不存在")
        if missing:
            problems.append("缺少模型文件: " + ", ".join(missing))
        available = not problems
        return ProviderStatus(
            self.name, available, self.loaded, self.version, self.device, "; ".join(problems)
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
        reference_audio: str | Path | None = None,
        reference_transcript: str | None = None,
        authorization_confirmed: bool = False,
        **_: Any,
    ) -> AudioResult:
        health = self.health_check()
        if not health.available:
            raise ProviderError(health.detail, code="MODEL_INCOMPLETE")
        if not authorization_confirmed:
            raise ProviderError("声音授权尚未确认，CosyVoice2 已拒绝生成", code="VOICE_UNAUTHORIZED")
        if not reference_audio or not Path(reference_audio).is_file() or not reference_transcript:
            raise ProviderError("零样本生成需要已确认的参考音频及准确文本", code="REFERENCE_REQUIRED")
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        request = {
            "text": text,
            "output_path": str(output),
            "reference_audio": str(reference_audio),
            "reference_transcript": reference_transcript,
            "speed": speed,
            "model_path": str(self.settings.cosyvoice_model),
            "repo_path": str(self.settings.cosyvoice_repo),
        }
        script = Path(__file__).resolve().parents[3] / "ai_services" / "cosyvoice2" / "infer.py"
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as handle:
            json.dump(request, handle, ensure_ascii=False)
            request_path = Path(handle.name)
        try:
            proc = subprocess.run(
                [str(self.settings.cosyvoice_python), str(script), "--request", str(request_path)],
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip()[-2000:]
                code = "CUDA_OOM" if "out of memory" in detail.lower() else "COSYVOICE_FAILED"
                raise ProviderError(detail or "CosyVoice2 子进程失败", code=code, retryable=code != "CUDA_OOM")
            result = json.loads(proc.stdout.strip().splitlines()[-1])
            return AudioResult(
                output_path=output,
                duration_ms=int(result["duration_ms"]),
                sample_rate=int(result["sample_rate"]),
                provider=self.name,
                model_name="CosyVoice2-0.5B",
                model_version=result.get("model_version", self.version),
                gpu_peak_mb=result.get("gpu_peak_mb"),
            )
        except subprocess.TimeoutExpired as exc:
            raise ProviderError("CosyVoice2 推理超时", code="TIMEOUT", retryable=True) from exc
        finally:
            request_path.unlink(missing_ok=True)

