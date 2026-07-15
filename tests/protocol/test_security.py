from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, Callable

import pytest

import backend.protocol.validation as validation


ROOT = Path(__file__).resolve().parents[2]
MINIMAL = ROOT / "protocol" / "fixtures" / "valid-minimal" / "sample.aibook"
TRAVERSAL = ROOT / "protocol" / "fixtures" / "invalid-path" / "sample.aibook"
MULTICHAPTER = ROOT / "protocol" / "fixtures" / "valid-multichapter" / "sample.aibook"


def codes(errors: list[str]) -> set[str]:
    return {error.split(":", 1)[0] for error in errors}


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def rewrite_nested(
    source: Path,
    destination: Path,
    mutate: Callable[[dict[str, Any], list[Any], dict[str, dict[str, Any]]], None],
) -> None:
    with zipfile.ZipFile(source) as outer:
        outer_entries = {
            item.filename: outer.read(item) for item in outer.infolist() if not item.is_dir()
        }
    with zipfile.ZipFile(io.BytesIO(outer_entries["book.nvaudio"])) as nested:
        nested_entries = {
            item.filename: nested.read(item) for item in nested.infolist() if not item.is_dir()
        }

    nested_manifest = json.loads(nested_entries["manifest.json"])
    characters = json.loads(nested_entries["characters.json"])
    timelines = {
        chapter["timeline"]: json.loads(nested_entries[chapter["timeline"]])
        for chapter in nested_manifest["chapters"]
    }
    mutate(nested_manifest, characters, timelines)

    characters_payload = json_bytes(characters)
    nested_entries["characters.json"] = characters_payload
    nested_manifest["characters_sha256"] = hashlib.sha256(characters_payload).hexdigest()
    for chapter in nested_manifest["chapters"]:
        timeline_name = chapter["timeline"]
        timeline_payload = json_bytes(timelines[timeline_name])
        nested_entries[timeline_name] = timeline_payload
        chapter["timeline_sha256"] = hashlib.sha256(timeline_payload).hexdigest()
    nested_entries["manifest.json"] = json_bytes(nested_manifest)

    nested_buffer = io.BytesIO()
    with zipfile.ZipFile(nested_buffer, "w", compression=zipfile.ZIP_DEFLATED) as nested:
        for name, payload in nested_entries.items():
            nested.writestr(name, payload)
    nvaudio_payload = nested_buffer.getvalue()

    outer_manifest = json.loads(outer_entries["manifest.json"])
    outer_manifest["audio_package_sha256"] = hashlib.sha256(nvaudio_payload).hexdigest()
    outer_entries["manifest.json"] = json_bytes(outer_manifest)
    outer_entries["book.nvaudio"] = nvaudio_payload
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as outer:
        for name, payload in outer_entries.items():
            outer.writestr(name, payload)


def test_path_traversal_fixture_is_rejected_without_extraction(tmp_path: Path) -> None:
    received = tmp_path / "incoming" / "book.aibook"
    received.parent.mkdir()
    shutil.copyfile(TRAVERSAL, received)
    report = validation.validate_aibook(received, check_audio=False)
    assert not report.valid
    assert "INVALID_PATH" in codes(report.errors)
    assert not (tmp_path / "escape.txt").exists()
    assert {path.name for path in received.parent.iterdir()} == {"book.aibook"}


@pytest.mark.parametrize(
    ("constant", "value", "expected_code"),
    (
        ("MAX_ARCHIVE_ENTRIES", 2, "ZIP_LIMIT"),
        ("MAX_ARCHIVE_MEMBER_BYTES", 1_024, "ZIP_LIMIT"),
        ("MAX_ARCHIVE_UNCOMPRESSED_BYTES", 2_048, "ZIP_LIMIT"),
        ("MAX_COMPRESSION_RATIO", 1.01, "ZIP_BOMB"),
    ),
)
def test_zip_bomb_limits_are_enforced(
    monkeypatch: pytest.MonkeyPatch, constant: str, value: int | float, expected_code: str
) -> None:
    monkeypatch.setattr(validation, constant, value)
    report = validation.validate_aibook(MINIMAL, check_audio=False)
    assert not report.valid
    assert expected_code in codes(report.errors), report.errors


def test_cross_chapter_segment_swap_is_rejected(tmp_path: Path) -> None:
    package = tmp_path / "swapped.aibook"

    def swap_segments(
        manifest: dict[str, Any], _: list[Any], timelines: dict[str, dict[str, Any]]
    ) -> None:
        first, second = [timelines[item["timeline"]] for item in manifest["chapters"]]
        fields = (
            "segment_id",
            "text",
            "segment_type",
            "source_href",
            "paragraph_index",
            "sentence_index",
        )
        assert len(first["segments"]) == len(second["segments"])
        for left, right in zip(first["segments"], second["segments"], strict=True):
            left_values = {field: left[field] for field in fields}
            right_values = {field: right[field] for field in fields}
            left.update(right_values)
            right.update(left_values)

    rewrite_nested(MULTICHAPTER, package, swap_segments)
    report = validation.validate_aibook(package, check_audio=False)
    assert not report.valid
    assert "SEGMENT_MISMATCH" in codes(report.errors), report.errors


def test_user_edited_narration_text_keeps_stable_epub_segment_mapping(
    tmp_path: Path,
) -> None:
    package = tmp_path / "edited-text.aibook"

    def edit_text(
        manifest: dict[str, Any], _: list[Any], timelines: dict[str, dict[str, Any]]
    ) -> None:
        timelines[manifest["chapters"][0]["timeline"]]["segments"][0][
            "text"
        ] = "用户确认后的配音文本。"

    rewrite_nested(MINIMAL, package, edit_text)
    report = validation.validate_aibook(package, check_audio=False)
    assert report.valid, report.errors


def test_chapter_reorder_with_renumbered_sequence_is_rejected(tmp_path: Path) -> None:
    package = tmp_path / "reordered.aibook"

    def reorder(
        manifest: dict[str, Any], _: list[Any], __: dict[str, dict[str, Any]]
    ) -> None:
        manifest["chapters"].reverse()
        for sequence, chapter in enumerate(manifest["chapters"], start=1):
            chapter["sequence"] = sequence

    rewrite_nested(MULTICHAPTER, package, reorder)
    report = validation.validate_aibook(package, check_audio=False)
    assert not report.valid
    assert "CHAPTER_ORDER" in codes(report.errors), report.errors


def test_schema_invalid_identifier_types_never_crash_cli(tmp_path: Path) -> None:
    package = tmp_path / "unhashable-id.aibook"

    def make_unhashable(
        manifest: dict[str, Any], characters: list[Any], timelines: dict[str, dict[str, Any]]
    ) -> None:
        characters[0]["character_id"] = []
        manifest["chapters"][0]["chapter_id"] = {}
        timeline = timelines[manifest["chapters"][0]["timeline"]]
        timeline["segments"][0]["segment_id"] = []
        timeline["segments"][1]["speaker_id"] = {}

    rewrite_nested(MINIMAL, package, make_unhashable)
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "backend.cli.validate_aibook",
            str(package),
            "--skip-audio-probe",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert process.returncode == 2, process.stderr
    payload = json.loads(process.stdout)
    assert payload["valid"] is False
    assert "SCHEMA_INVALID" in codes(payload["errors"])
    assert "Traceback" not in process.stderr


@pytest.mark.parametrize("nonfinite", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_json_numbers_are_rejected(tmp_path: Path, nonfinite: float) -> None:
    package = tmp_path / "nonfinite.aibook"

    def add_nonfinite(
        manifest: dict[str, Any], _: list[Any], timelines: dict[str, dict[str, Any]]
    ) -> None:
        timelines[manifest["chapters"][0]["timeline"]]["future_number"] = nonfinite

    rewrite_nested(MINIMAL, package, add_nonfinite)
    report = validation.validate_aibook(package, check_audio=False)
    assert not report.valid
    assert "INVALID_JSON" in codes(report.errors), report.errors


@pytest.mark.parametrize(
    "source_href",
    ["/home/user/private.xhtml", "C:/Users/User/private.xhtml", "../private.xhtml", "."],
)
def test_unsafe_timeline_source_href_is_rejected(
    tmp_path: Path, source_href: str
) -> None:
    package = tmp_path / "unsafe-source.aibook"

    def change_source(
        manifest: dict[str, Any], _: list[Any], timelines: dict[str, dict[str, Any]]
    ) -> None:
        timelines[manifest["chapters"][0]["timeline"]]["segments"][0][
            "source_href"
        ] = source_href

    rewrite_nested(MINIMAL, package, change_source)
    report = validation.validate_aibook(package, check_audio=False)
    assert not report.valid
    assert "INVALID_PATH" in codes(report.errors), report.errors


def test_duplicate_json_keys_are_rejected() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", b'{"format":"one","format":"two"}')
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
        errors: list[str] = []
        assert validation._read_json(archive, "manifest.json", errors, "test") is None
    assert "INVALID_JSON" in codes(errors)


@pytest.mark.parametrize(
    ("failure_kind", "expected_code"),
    [("oserror", "FFPROBE_UNAVAILABLE"), ("timeout", "AUDIO_UNREADABLE")],
)
def test_ffprobe_process_failures_are_structured(
    monkeypatch: pytest.MonkeyPatch, failure_kind: str, expected_code: str
) -> None:
    monkeypatch.setattr(validation.shutil, "which", lambda _: "/missing/ffprobe")

    def fail(*_: Any, **__: Any) -> None:
        if failure_kind == "timeout":
            raise subprocess.TimeoutExpired("ffprobe", 30)
        raise OSError("not executable")

    monkeypatch.setattr(validation.subprocess, "run", fail)
    errors: list[str] = []
    assert validation._probe_audio(b"not audio", ".m4a", errors, "sample") is None
    assert expected_code in codes(errors)
