from __future__ import annotations

import copy
import json
from pathlib import Path

from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = ROOT / "protocol" / "schemas"
UNPACKED = ROOT / "protocol" / "fixtures" / "valid-minimal" / "unpacked"
NESTED = UNPACKED / "book.nvaudio.unpacked"


def load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def schema(name: str) -> dict:
    return load_json(SCHEMA_ROOT / name)  # type: ignore[return-value]


def assert_valid(instance: object, schema_name: str) -> None:
    validator = Draft202012Validator(schema(schema_name))
    assert list(validator.iter_errors(instance)) == []


def test_protocol_schemas_are_valid_draft_2020_12() -> None:
    names = {
        "aibook-manifest-1.0.schema.json",
        "nvaudio-manifest-1.0.schema.json",
        "nvaudio-timeline-1.0.schema.json",
        "nvaudio-characters-1.0.schema.json",
    }
    assert {path.name for path in SCHEMA_ROOT.glob("*.json")} == names
    for name in names:
        Draft202012Validator.check_schema(schema(name))


def test_minimal_unpacked_json_matches_all_schemas() -> None:
    assert_valid(load_json(UNPACKED / "manifest.json"), "aibook-manifest-1.0.schema.json")
    assert_valid(load_json(NESTED / "manifest.json"), "nvaudio-manifest-1.0.schema.json")
    assert_valid(load_json(NESTED / "characters.json"), "nvaudio-characters-1.0.schema.json")
    assert_valid(
        load_json(NESTED / "sync" / "ch001.json"),
        "nvaudio-timeline-1.0.schema.json",
    )


def test_unknown_fields_are_ignored_but_required_fields_remain_strict() -> None:
    manifest = load_json(UNPACKED / "manifest.json")
    assert isinstance(manifest, dict)
    manifest["android_future_hint"] = {"safe_to_ignore": True}
    assert_valid(manifest, "aibook-manifest-1.0.schema.json")

    missing_hash = copy.deepcopy(manifest)
    del missing_hash["source_epub_sha256"]
    issues = list(
        Draft202012Validator(schema("aibook-manifest-1.0.schema.json")).iter_errors(
            missing_hash
        )
    )
    assert any("source_epub_sha256" in issue.message for issue in issues)


def test_schema_rejects_absolute_and_backslash_asset_paths() -> None:
    manifest = load_json(NESTED / "manifest.json")
    assert isinstance(manifest, dict)
    validator = Draft202012Validator(schema("nvaudio-manifest-1.0.schema.json"))
    for unsafe in (
        "/tmp/ch001.wav",
        "C:/temp/ch001.wav",
        r"audio\ch001.wav",
        "../ch001.wav",
        ".",
        "./ch001.wav",
        "audio//ch001.wav",
    ):
        candidate = copy.deepcopy(manifest)
        candidate["chapters"][0]["audio"] = unsafe
        assert list(validator.iter_errors(candidate)), unsafe


def test_schema_rejects_unsafe_timeline_source_href() -> None:
    timeline = load_json(NESTED / "sync" / "ch001.json")
    assert isinstance(timeline, dict)
    validator = Draft202012Validator(schema("nvaudio-timeline-1.0.schema.json"))
    for unsafe in ("/tmp/ch001.xhtml", "C:/temp/ch001.xhtml", "../ch001.xhtml", "."):
        candidate = copy.deepcopy(timeline)
        candidate["segments"][0]["source_href"] = unsafe
        assert list(validator.iter_errors(candidate)), unsafe


def test_timeline_schema_requires_text_and_integer_milliseconds() -> None:
    timeline = load_json(NESTED / "sync" / "ch001.json")
    assert isinstance(timeline, dict)
    validator = Draft202012Validator(schema("nvaudio-timeline-1.0.schema.json"))

    missing_text = copy.deepcopy(timeline)
    del missing_text["segments"][0]["text"]
    assert list(validator.iter_errors(missing_text))

    fractional_time = copy.deepcopy(timeline)
    fractional_time["segments"][0]["start_ms"] = 0.5
    assert list(validator.iter_errors(fractional_time))
