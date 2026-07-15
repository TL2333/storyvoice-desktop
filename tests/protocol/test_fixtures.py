from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

import pytest

from backend.protocol.validation import validate_aibook


ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = ROOT / "protocol" / "fixtures"
FIXTURE_NAMES = (
    "valid-minimal",
    "valid-multichapter",
    "invalid-version",
    "invalid-overlap",
    "invalid-path",
    "invalid-hash",
    "invalid-missing-audio",
    "invalid-segment",
)
VALID_FIXTURES = ("valid-minimal", "valid-multichapter")


def load_expected(name: str) -> dict[str, Any]:
    return json.loads((FIXTURE_ROOT / name / "expected.json").read_text(encoding="utf-8"))


def error_codes(errors: list[str]) -> set[str]:
    return {error.split(":", 1)[0] for error in errors}


def iter_strings(value: Any) -> Iterator[tuple[str | None, str]]:
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str):
                yield key, item
            else:
                yield from iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                yield None, item
            else:
                yield from iter_strings(item)


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_all_committed_fixtures_match_expected_contract(name: str) -> None:
    package = FIXTURE_ROOT / name / "sample.aibook"
    expected = load_expected(name)
    assert package.stat().st_size == expected["file_size"]
    assert hashlib.sha256(package.read_bytes()).hexdigest() == expected["package_sha256"]

    report = validate_aibook(package, check_audio=True)
    assert report.valid is expected["valid"], report.errors
    codes = error_codes(report.errors)
    assert set(expected["required_error_codes"]) <= codes
    if expected["valid"]:
        assert report.errors == []
        assert report.format_version == expected["format_version"]
        assert report.book_title == expected["book_title"]
        assert report.chapter_count == expected["chapter_count"]
        assert report.segment_count == expected["segment_count"]
        assert report.audio_count == expected["audio_count"]
        assert report.duration_ms == expected["total_duration_ms"]
        assert report.source_epub_sha256 == expected["source_epub_sha256"]
        assert report.content_fingerprint == expected["content_fingerprint"]
        assert report.package_sha256 == expected["package_sha256"]


def test_minimal_unpacked_tree_is_byte_exact() -> None:
    fixture = FIXTURE_ROOT / "valid-minimal"
    expected = load_expected("valid-minimal")
    unpacked = fixture / "unpacked"
    with zipfile.ZipFile(fixture / "sample.aibook") as outer:
        assert outer.namelist() == expected["archive_members"]
        for name in expected["archive_members"]:
            assert outer.read(name) == (unpacked / name).read_bytes()
        with zipfile.ZipFile(unpacked / "book.nvaudio") as nested:
            assert nested.namelist() == expected["nvaudio_members"]
            nested_root = unpacked / "book.nvaudio.unpacked"
            for name in expected["nvaudio_members"]:
                assert nested.read(name) == (nested_root / name).read_bytes()

    timeline = json.loads(
        (unpacked / "book.nvaudio.unpacked" / "sync" / "ch001.json").read_text(
            encoding="utf-8"
        )
    )
    expected_timeline = {
        key: value
        for key, value in expected["timeline_expectations"][0].items()
        if key not in {"path", "sha256"}
    }
    expected_timeline.update(
        {
            "format": "novel-voice-timeline",
            "format_version": "1.0",
            "media_overlay": None,
        }
    )
    assert timeline == expected_timeline


@pytest.mark.parametrize("name", VALID_FIXTURES)
def test_valid_package_survives_copy_to_unrelated_directory(tmp_path: Path, name: str) -> None:
    destination = tmp_path / "received-on-another-device" / f"{name}.aibook"
    destination.parent.mkdir()
    shutil.copyfile(FIXTURE_ROOT / name / "sample.aibook", destination)
    report = validate_aibook(destination, check_audio=True)
    assert report.valid, report.errors
    assert report.package_sha256 == load_expected(name)["package_sha256"]


@pytest.mark.parametrize("name", VALID_FIXTURES)
def test_valid_packages_contain_no_absolute_workspace_paths(name: str) -> None:
    package = FIXTURE_ROOT / name / "sample.aibook"
    forbidden_raw = (str(ROOT).encode(), b"/home/", b"C:\\")
    path_keys = {
        "audio",
        "audio_package",
        "epub",
        "href",
        "source_href",
        "timeline",
    }
    with zipfile.ZipFile(package) as outer:
        for member in outer.namelist():
            path = PurePosixPath(member)
            assert not path.is_absolute() and ".." not in path.parts and "\\" not in member
        outer_manifest = outer.read("manifest.json")
        assert not any(marker in outer_manifest for marker in forbidden_raw)
        with zipfile.ZipFile(outer.open("book.epub")) as epub:
            for member in epub.namelist():
                if member == "mimetype" or member.endswith((".xml", ".opf", ".xhtml")):
                    assert not any(marker in epub.read(member) for marker in forbidden_raw)
        with zipfile.ZipFile(outer.open("book.nvaudio")) as nested:
            for member in nested.namelist():
                path = PurePosixPath(member)
                assert not path.is_absolute() and ".." not in path.parts and "\\" not in member
                payload = nested.read(member)
                if member.endswith(".json"):
                    assert not any(marker in payload for marker in forbidden_raw)
                    value = json.loads(payload)
                    for key, text in iter_strings(value):
                        if key not in path_keys:
                            continue
                        assert not text.startswith(("/", "\\"))
                        assert not (len(text) >= 3 and text[1:3] in {":/", ":\\"})
                        assert "\\" not in text and ".." not in PurePosixPath(text).parts


def test_fixture_generator_is_byte_deterministic(tmp_path: Path) -> None:
    generated = tmp_path / "protocol"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "generate-protocol-fixtures.py"),
            "--output-root",
            str(generated),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    committed_files = {
        path.relative_to(ROOT / "protocol")
        for parent in (FIXTURE_ROOT, ROOT / "protocol" / "test-vectors")
        for path in parent.rglob("*")
        if path.is_file()
    }
    generated_files = {
        path.relative_to(generated) for path in generated.rglob("*") if path.is_file()
    }
    assert generated_files == committed_files
    for relative in committed_files:
        assert (generated / relative).read_bytes() == (ROOT / "protocol" / relative).read_bytes()


@pytest.mark.parametrize(
    ("name", "expected_exit"), (("valid-minimal", 0), ("invalid-hash", 2))
)
def test_validation_cli_exit_code_and_json(name: str, expected_exit: int) -> None:
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "backend.cli.validate_aibook",
            str(FIXTURE_ROOT / name / "sample.aibook"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert process.returncode == expected_exit, process.stderr
    assert json.loads(process.stdout)["valid"] is (expected_exit == 0)
