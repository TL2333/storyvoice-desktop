"""Isolated CosyVoice2 inference entry point.

The main API intentionally never imports torch, torchaudio, or CosyVoice. The
default JSONL server mode keeps one model resident for a chapter/book, while the
legacy ``--request`` mode remains available for diagnostics and focused tests.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import time
import wave
from pathlib import Path
from typing import Any


def _configure_offline_environment(repo: Path) -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["MODELSCOPE_OFFLINE"] = "1"
    sys.path.insert(0, str(repo / "third_party" / "Matcha-TTS"))
    sys.path.insert(0, str(repo))


def _failure(exc: BaseException) -> dict[str, object]:
    detail = f"{type(exc).__name__}: {exc}"
    lowered = detail.lower()
    if "out of memory" in lowered:
        subtype = "CUDA_OOM"
    elif "cuda" in lowered:
        subtype = "CUDA_ERROR"
    elif isinstance(exc, (ValueError, KeyError, json.JSONDecodeError)):
        subtype = "INVALID_REQUEST"
    else:
        subtype = "RUNTIME_ERROR"
    return {
        "status": "INFERENCE_FAILED",
        "subtype": subtype,
        "detail": detail[-2000:],
    }


class CosyVoiceRuntime:
    """Own the heavyweight imports and one resident CosyVoice2 model."""

    def __init__(self, repo: Path, model_path: Path) -> None:
        if not repo.is_dir() or not model_path.is_dir():
            raise ValueError("configured CosyVoice source or model path does not exist")
        _configure_offline_environment(repo)
        import torch
        import torchaudio
        from cosyvoice.cli.cosyvoice import CosyVoice2

        if not torch.cuda.is_available():
            raise RuntimeError("CUDA is unavailable; CPU fallback is disabled")
        self.torch = torch
        self.torchaudio = torchaudio
        self.model = CosyVoice2(str(model_path), load_jit=False, load_trt=False, fp16=True)
        self.sample_rate = int(self.model.sample_rate)

    def infer(self, request: dict[str, Any]) -> dict[str, object]:
        text = str(request["text"])
        reference_transcript = str(request["reference_transcript"])
        reference_audio = str(request["reference_audio"])
        output = Path(str(request["output_path"]))
        if not text.strip() or not reference_transcript.strip():
            raise ValueError("text and reference_transcript must not be blank")
        if not Path(reference_audio).is_file():
            raise ValueError("reference_audio does not exist")
        output.parent.mkdir(parents=True, exist_ok=True)

        torch = self.torch
        torch.cuda.reset_peak_memory_stats()
        started = time.monotonic()
        chunks: list[dict[str, Any]] = []
        speech = None
        try:
            with torch.inference_mode():
                chunks = list(
                    self.model.inference_zero_shot(
                        text,
                        reference_transcript,
                        reference_audio,
                        stream=False,
                        speed=float(request.get("speed", 1.0)),
                    )
                )
                if not chunks:
                    raise RuntimeError("CosyVoice2 returned no audio")
                speech = torch.cat([chunk["tts_speech"] for chunk in chunks], dim=1)
                self.torchaudio.save(str(output), speech.cpu(), self.sample_rate)
            with wave.open(str(output), "rb") as handle:
                duration_ms = round(handle.getnframes() / handle.getframerate() * 1000)
            peak = torch.cuda.max_memory_allocated() / 1024 / 1024
            return {
                "status": "READY",
                "duration_ms": duration_ms,
                "sample_rate": self.sample_rate,
                "gpu_peak_mb": peak,
                "elapsed_seconds": time.monotonic() - started,
                "model_version": "local",
            }
        finally:
            del speech, chunks
            gc.collect()
            torch.cuda.empty_cache()

    def close(self) -> None:
        model = getattr(self, "model", None)
        if model is not None:
            del self.model
        gc.collect()
        torch = getattr(self, "torch", None)
        if torch is not None and torch.cuda.is_available():
            torch.cuda.empty_cache()


def run(request: dict[str, object]) -> dict[str, object]:
    """Run one compatible request and release the model before returning."""

    runtime = CosyVoiceRuntime(
        Path(str(request["repo_path"])),
        Path(str(request["model_path"])),
    )
    try:
        return runtime.infer(request)
    finally:
        runtime.close()


def _write_message(payload: dict[str, object]) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def serve(repo: Path, model_path: Path) -> int:
    runtime: CosyVoiceRuntime | None = None
    try:
        runtime = CosyVoiceRuntime(repo, model_path)
    except Exception as exc:
        _write_message({"type": "startup", **_failure(exc)})
        return 1

    _write_message(
        {
            "type": "startup",
            "status": "READY",
            "sample_rate": runtime.sample_rate,
            "model_version": "local",
        }
    )
    try:
        for line in sys.stdin:
            request_id: object = None
            try:
                request = json.loads(line)
                if not isinstance(request, dict):
                    raise ValueError("JSONL request must be an object")
                request_id = request.get("id")
                action = request.get("action")
                if action == "close":
                    _write_message({"id": request_id, "status": "CLOSED"})
                    return 0
                if action != "infer":
                    raise ValueError(f"unsupported action: {action}")
                result = runtime.infer(request)
                _write_message({"id": request_id, **result})
            except Exception as exc:
                _write_message({"id": request_id, **_failure(exc)})
    finally:
        runtime.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--request")
    mode.add_argument("--server", action="store_true")
    parser.add_argument("--repo")
    parser.add_argument("--model")
    args = parser.parse_args()

    if args.server:
        if not args.repo or not args.model:
            parser.error("--server requires --repo and --model")
        return serve(Path(args.repo), Path(args.model))

    try:
        request = json.loads(Path(args.request).read_text(encoding="utf-8"))
        result = run(request)
    except Exception as exc:
        print(json.dumps(_failure(exc), ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
