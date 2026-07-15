from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings
from backend.providers.tts.cosyvoice2 import CosyVoice2Provider, CosyVoiceStatus


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the local CosyVoice2 environment")
    parser.add_argument("--reference-audio", type=Path)
    parser.add_argument("--reference-transcript")
    args = parser.parse_args()
    result = CosyVoice2Provider(Settings()).preflight(
        reference_audio=args.reference_audio,
        reference_transcript=args.reference_transcript,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == CosyVoiceStatus.READY.value else 2


if __name__ == "__main__":
    raise SystemExit(main())
