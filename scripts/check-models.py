from __future__ import annotations

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.providers.registry import ProviderRegistry


def main() -> None:
    statuses = ProviderRegistry().statuses()
    print(json.dumps(statuses, ensure_ascii=False, indent=2))
    if not any(item["name"] == "cosyvoice2" and item["available"] for item in statuses):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
