"""Lightweight CosyVoice2 dependency and CUDA probe.

This script runs only with the dedicated CosyVoice Python interpreter. It does
not construct a model, read weights, download files, or run inference.
"""

from __future__ import annotations

import argparse
import importlib
import io
import json
import os
import platform
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any


DEPENDENCIES = {
    "hyperpyyaml": "hyperpyyaml",
    "onnxruntime": "onnxruntime",
    "torch": "torch",
    "torchaudio": "torchaudio",
    "numpy": "numpy",
    "openai-whisper": "whisper",
    "inflect": "inflect",
    "transformers": "transformers",
    "omegaconf": "omegaconf",
    "einops": "einops",
    "scipy": "scipy",
    "tqdm": "tqdm",
    "modelscope": "modelscope",
    "matcha": "matcha",
    "soundfile": "soundfile",
    "diffusers": "diffusers",
    "x-transformers": "x_transformers",
    "regex": "regex",
    "tiktoken": "tiktoken",
    "pyyaml": "yaml",
}


def _import(module_name: str) -> tuple[Any | None, dict[str, Any]]:
    captured = io.StringIO()
    try:
        with redirect_stdout(captured), redirect_stderr(captured):
            module = importlib.import_module(module_name)
        return module, {
            "ok": True,
            "version": getattr(module, "__version__", None),
            "path": getattr(module, "__file__", None),
        }
    except Exception as exc:  # a binary extension may fail with more than ImportError
        return None, {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["MODELSCOPE_OFFLINE"] = "1"
    sys.path.insert(0, str(repo / "third_party" / "Matcha-TTS"))
    sys.path.insert(0, str(repo))

    items: dict[str, dict[str, Any]] = {}
    modules: dict[str, Any] = {}
    missing: list[str] = []
    for dependency, module_name in DEPENDENCIES.items():
        module, result = _import(module_name)
        items[dependency] = result
        if module is None:
            missing.append(dependency)
        else:
            modules[dependency] = module

    ttsfrd, ttsfrd_result = _import("ttsfrd")
    wetext, wetext_result = _import("wetext")
    ttsfrd_resource = repo / "pretrained_models" / "CosyVoice-ttsfrd" / "resource"
    ttsfrd_result["required"] = False
    ttsfrd_result["resource_path"] = str(ttsfrd_resource)
    ttsfrd_result["resource_ok"] = ttsfrd_resource.is_dir() and any(
        ttsfrd_resource.iterdir()
    )
    wetext_result["required"] = False
    items["ttsfrd"] = ttsfrd_result
    items["wetext"] = wetext_result
    text_frontend_ok = (
        bool(ttsfrd is not None and ttsfrd_result["resource_ok"]) or wetext is not None
    )
    if not text_frontend_ok:
        missing.append("ttsfrd-or-wetext")

    cosyvoice_module, cosyvoice_import = _import("cosyvoice.cli.cosyvoice")
    items["cosyvoice-import"] = cosyvoice_import
    if cosyvoice_module is None:
        missing.append("cosyvoice-import")

    torch = modules.get("torch")
    onnxruntime = modules.get("onnxruntime")
    cuda: dict[str, Any] = {
        "checked": torch is not None,
        "ok": False,
        "available": False,
        "device_count": 0,
        "devices": [],
        "onnx_providers": [],
    }
    if torch is not None:
        try:
            cuda_available = bool(torch.cuda.is_available())
            device_count = int(torch.cuda.device_count())
            devices = [torch.cuda.get_device_name(index) for index in range(device_count)]
            onnx_providers = (
                list(onnxruntime.get_available_providers()) if onnxruntime is not None else []
            )
            onnx_cuda = "CUDAExecutionProvider" in onnx_providers
            cuda.update(
                {
                    "available": cuda_available,
                    "device_count": device_count,
                    "devices": devices,
                    "torch_cuda_version": getattr(torch.version, "cuda", None),
                    "cudnn_version": torch.backends.cudnn.version(),
                    "onnx_providers": onnx_providers,
                    "onnx_cuda_available": onnx_cuda,
                    "ok": cuda_available and device_count > 0 and onnx_cuda,
                }
            )
            if not cuda["ok"]:
                cuda["error"] = "Torch CUDA 或 ONNX Runtime CUDAExecutionProvider 不可用"
        except Exception as exc:
            cuda["error"] = f"{type(exc).__name__}: {exc}"

    warnings: list[str] = []
    if ttsfrd is None and wetext is not None:
        warnings.append("ttsfrd 不可用，CosyVoice 将使用 wetext 文本前端")
    result = {
        "python": {
            "version": platform.python_version(),
            "executable": sys.executable,
        },
        "dependencies": {
            "checked": True,
            "ok": not missing,
            "missing": sorted(set(missing)),
            "items": items,
            "text_frontend": {
                "ok": text_frontend_ok,
                "active": "ttsfrd" if ttsfrd is not None and ttsfrd_result["resource_ok"] else (
                    "wetext" if wetext is not None else None
                ),
            },
        },
        "cuda": cuda,
        "warnings": warnings,
    }
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
