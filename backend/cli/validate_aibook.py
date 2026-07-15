from __future__ import annotations

import argparse
import json

from backend.protocol.validation import ValidationReport, validate_aibook


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate a self-contained StoryVoice .aibook")
    parser.add_argument("path", help="Path to the .aibook file")
    parser.add_argument(
        "--skip-audio-probe",
        action="store_true",
        help="Skip ffprobe checks (intended only for constrained diagnostics)",
    )
    args = parser.parse_args()
    try:
        report = validate_aibook(args.path, check_audio=not args.skip_audio_probe)
    except Exception as exc:  # malformed/untrusted packages must still yield the JSON contract
        report = ValidationReport(
            errors=[f"VALIDATION_FAILED: {type(exc).__name__}: {exc}"]
        )
    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    raise SystemExit(0 if report.valid else 2)


if __name__ == "__main__":
    main()
