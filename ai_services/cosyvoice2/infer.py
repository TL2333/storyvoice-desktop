"""Isolated CosyVoice2 subprocess entry point.

The main API intentionally does not import torch or CosyVoice dependencies.
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
import time
import wave
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    args = parser.parse_args()
    request = json.loads(Path(args.request).read_text(encoding="utf-8"))
    repo = Path(request["repo_path"])
    sys.path.insert(0, str(repo))
    import torch
    import torchaudio
    from cosyvoice.cli.cosyvoice import CosyVoice2

    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    started = time.monotonic()
    model = CosyVoice2(request["model_path"], load_jit=False, load_trt=False, fp16=True)
    sample_rate = model.sample_rate
    chunks = list(
        model.inference_zero_shot(
            request["text"],
            request["reference_transcript"],
            request["reference_audio"],
            stream=False,
            speed=float(request.get("speed", 1.0)),
        )
    )
    if not chunks:
        raise RuntimeError("CosyVoice2 returned no audio")
    speech = torch.cat([chunk["tts_speech"] for chunk in chunks], dim=1)
    output = Path(request["output_path"])
    torchaudio.save(str(output), speech.cpu(), sample_rate)
    with wave.open(str(output), "rb") as handle:
        duration_ms = round(handle.getnframes() / handle.getframerate() * 1000)
    peak = (
        torch.cuda.max_memory_allocated() / 1024 / 1024 if torch.cuda.is_available() else None
    )
    del model, speech, chunks
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    print(
        json.dumps(
            {
                "duration_ms": duration_ms,
                "sample_rate": sample_rate,
                "gpu_peak_mb": peak,
                "elapsed_seconds": time.monotonic() - started,
                "model_version": "local",
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
