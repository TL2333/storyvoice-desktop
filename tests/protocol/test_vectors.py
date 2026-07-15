from __future__ import annotations

import hashlib
import json
from pathlib import Path

from backend.providers.epub.builtin import content_fingerprint


ROOT = Path(__file__).resolve().parents[2]
VECTOR_ROOT = ROOT / "protocol" / "test-vectors"


def load_vector(name: str) -> dict:
    return json.loads((VECTOR_ROOT / name).read_text(encoding="utf-8"))


def test_sha256_vectors_are_reproducible_from_raw_bytes() -> None:
    payload = load_vector("sha256.json")
    assert payload["algorithm"] == "SHA-256"
    for vector in payload["vectors"]:
        raw = bytes.fromhex(vector["input_hex"])
        assert hashlib.sha256(raw).hexdigest() == vector["sha256"], vector["name"]


def test_content_fingerprint_vectors_are_android_reproducible() -> None:
    payload = load_vector("content-fingerprint.json")
    assert payload["algorithm"] == "storyvoice-spine-segments-sha256-v1"
    for vector in payload["vectors"]:
        canonical = vector["canonical_text"].encode("utf-8")
        assert canonical.hex() == vector["canonical_utf8_hex"], vector["name"]
        assert hashlib.sha256(canonical).hexdigest() == vector["sha256"], vector["name"]
        assert content_fingerprint(vector["input_segments"]) == vector["sha256"], vector["name"]
