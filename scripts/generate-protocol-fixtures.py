#!/usr/bin/env python3
"""Generate deterministic, copyright-safe StoryVoice protocol fixtures.

The generated books use short text written for this repository and mono PCM sine
waves.  ZIP metadata, JSON formatting, file order, and timestamps are fixed so
the byte-level SHA-256 values can be shared with the Android importer.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import html
import io
import json
import math
import shutil
import struct
import sys
import tempfile
import wave
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.providers.epub.builtin import (  # noqa: E402
    BuiltinEpubProvider,
    ParsedBook,
    content_fingerprint,
)


FIXED_ZIP_TIME = (2020, 1, 1, 0, 0, 0)
FIXED_CREATED_AT = "2020-01-01T00:00:00Z"
SAMPLE_RATE = 16_000
FORMAT_VERSION = "1.0"


@dataclass(slots=True)
class PackageParts:
    package: bytes
    outer_manifest: dict[str, Any]
    epub: bytes
    nvaudio: bytes
    nvaudio_manifest: dict[str, Any]
    characters: list[dict[str, Any]]
    timelines: dict[str, dict[str, Any]]
    audio: dict[str, bytes]
    parsed: ParsedBook


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _zip_info(name: str, compression: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, FIXED_ZIP_TIME)
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    info.compress_type = compression
    return info


def make_zip(
    entries: Iterable[tuple[str, bytes]], *, stored_names: set[str] | None = None
) -> bytes:
    stored = stored_names or set()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", allowZip64=True) as archive:
        for name, payload in entries:
            compression = zipfile.ZIP_STORED if name in stored else zipfile.ZIP_DEFLATED
            info = _zip_info(name, compression)
            if compression == zipfile.ZIP_DEFLATED:
                archive.writestr(info, payload, compress_type=compression, compresslevel=9)
            else:
                archive.writestr(info, payload, compress_type=compression)
    return buffer.getvalue()


def make_epub(title: str, chapters: list[tuple[str, list[str]]]) -> bytes:
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
""".encode("utf-8")
    manifest_items = "\n".join(
        f'    <item id="ch{index}" href="Text/chapter{index}.xhtml" '
        'media-type="application/xhtml+xml"/>'
        for index in range(1, len(chapters) + 1)
    )
    spine_items = "".join(
        f'<itemref idref="ch{index}"/>' for index in range(1, len(chapters) + 1)
    )
    opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="book-id">storyvoice-protocol-fixture</dc:identifier>
    <dc:title>{html.escape(title)}</dc:title>
    <dc:creator>StoryVoice 测试团队</dc:creator>
    <dc:language>zh-CN</dc:language>
  </metadata>
  <manifest>
{manifest_items}
  </manifest>
  <spine>{spine_items}</spine>
</package>
""".encode("utf-8")
    entries: list[tuple[str, bytes]] = [
        ("mimetype", b"application/epub+zip"),
        ("META-INF/container.xml", container),
        ("OEBPS/content.opf", opf),
    ]
    for index, (chapter_title, paragraphs) in enumerate(chapters, start=1):
        body = "".join(f"<p>{html.escape(text)}</p>" for text in paragraphs)
        xhtml = f"""<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <head><title>{html.escape(chapter_title)}</title></head>
  <body><h1>{html.escape(chapter_title)}</h1>{body}</body>
</html>
""".encode("utf-8")
        entries.append((f"OEBPS/Text/chapter{index}.xhtml", xhtml))
    return make_zip(entries, stored_names={"mimetype"})


def parse_epub(payload: bytes) -> ParsedBook:
    with tempfile.TemporaryDirectory(prefix="storyvoice-fixture-epub-") as directory:
        path = Path(directory) / "book.epub"
        path.write_bytes(payload)
        return BuiltinEpubProvider().parse(path)


def sine_wav(duration_ms: int, frequency_hz: int) -> bytes:
    frame_count = SAMPLE_RATE * duration_ms // 1000
    amplitude = 6_000
    frames = bytearray()
    for index in range(frame_count):
        sample = round(amplitude * math.sin(2 * math.pi * frequency_hz * index / SAMPLE_RATE))
        frames.extend(struct.pack("<h", sample))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(frames)
    return buffer.getvalue()


def make_timeline(chapter: Any, duration_ms: int) -> dict[str, Any]:
    segments: list[dict[str, Any]] = []
    count = len(chapter.segments)
    for index, segment in enumerate(chapter.segments):
        start_ms = round(index * duration_ms / count)
        end_ms = round((index + 1) * duration_ms / count)
        segments.append(
            {
                "emotion": "neutral",
                "end_ms": end_ms,
                "paragraph_index": segment.paragraph_index,
                "segment_id": segment.segment_id,
                "segment_type": segment.segment_type,
                "sentence_index": segment.sentence_index,
                "source_href": segment.source_href,
                "speaker_id": "narrator",
                "start_ms": start_ms,
                "text": segment.text,
            }
        )
    return {
        "audio": f"audio/{chapter.chapter_id}.wav",
        "chapter_id": chapter.chapter_id,
        "duration_ms": duration_ms,
        "format": "novel-voice-timeline",
        "format_version": FORMAT_VERSION,
        "media_overlay": None,
        "segments": segments,
    }


def assemble_nvaudio(
    manifest: dict[str, Any],
    characters: list[dict[str, Any]],
    timelines: dict[str, dict[str, Any]],
    audio: dict[str, bytes],
) -> bytes:
    entries: list[tuple[str, bytes]] = [
        ("manifest.json", json_bytes(manifest)),
        ("characters.json", json_bytes(characters)),
    ]
    for chapter in manifest["chapters"]:
        audio_name = chapter["audio"]
        timeline_name = chapter["timeline"]
        if audio_name in audio:
            entries.append((audio_name, audio[audio_name]))
        if timeline_name in timelines:
            entries.append((timeline_name, json_bytes(timelines[timeline_name])))
    return make_zip(entries, stored_names=set(audio))


def assemble_outer(
    manifest: dict[str, Any],
    epub: bytes,
    nvaudio: bytes,
    *,
    extra_entries: list[tuple[str, bytes]] | None = None,
) -> bytes:
    entries = [
        ("manifest.json", json_bytes(manifest)),
        ("book.epub", epub),
        ("book.nvaudio", nvaudio),
    ]
    entries.extend(extra_entries or [])
    return make_zip(entries, stored_names={"book.epub", "book.nvaudio"})


def make_package(
    *, title: str, book_id: str, chapters: list[tuple[str, list[str]]]
) -> PackageParts:
    epub = make_epub(title, chapters)
    parsed = parse_epub(epub)
    characters = [
        {
            "aliases": [],
            "canonical_name": "旁白",
            "character_id": "narrator",
            "description": "无真人身份的合成测试旁白",
            "voice_profile_id": None,
        }
    ]
    timelines: dict[str, dict[str, Any]] = {}
    audio: dict[str, bytes] = {}
    manifest_chapters: list[dict[str, Any]] = []
    total_duration = 0
    total_segments = 0
    for index, chapter in enumerate(parsed.chapters, start=1):
        duration_ms = 1_200 + (index - 1) * 200
        audio_name = f"audio/{chapter.chapter_id}.wav"
        timeline_name = f"sync/{chapter.chapter_id}.json"
        audio_payload = sine_wav(duration_ms, 440 + (index - 1) * 110)
        timeline = make_timeline(chapter, duration_ms)
        audio[audio_name] = audio_payload
        timelines[timeline_name] = timeline
        manifest_chapters.append(
            {
                "audio": audio_name,
                "audio_sha256": sha256(audio_payload),
                "chapter_id": chapter.chapter_id,
                "duration_ms": duration_ms,
                "href": chapter.href,
                "media_overlay": None,
                "segment_count": len(chapter.segments),
                "sequence": index,
                "timeline": timeline_name,
                "timeline_sha256": sha256(json_bytes(timeline)),
                "title": chapter.title,
            }
        )
        total_duration += duration_ms
        total_segments += len(chapter.segments)
    nvaudio_manifest = {
        "audio_channels": 1,
        "audio_codec": "pcm_s16le",
        "audio_sample_rate": SAMPLE_RATE,
        "book_id": book_id,
        "book_title": title,
        "chapters": manifest_chapters,
        "characters": "characters.json",
        "characters_sha256": sha256(json_bytes(characters)),
        "content_fingerprint": parsed.content_fingerprint,
        "content_fingerprint_algorithm": "storyvoice-spine-segments-sha256-v1",
        "format": "novel-voice-package",
        "format_version": FORMAT_VERSION,
        "media_overlays_version": None,
        "segment_count": total_segments,
        "source_epub_sha256": sha256(epub),
    }
    nvaudio = assemble_nvaudio(nvaudio_manifest, characters, timelines, audio)
    outer_manifest = {
        "audio_count": len(parsed.chapters),
        "audio_package": "book.nvaudio",
        "audio_package_sha256": sha256(nvaudio),
        "book_id": book_id,
        "book_title": title,
        "chapter_count": len(parsed.chapters),
        "content_fingerprint": parsed.content_fingerprint,
        "content_fingerprint_algorithm": "storyvoice-spine-segments-sha256-v1",
        "created_at": FIXED_CREATED_AT,
        "duration_ms": total_duration,
        "epub": "book.epub",
        "format": "ai-book-package",
        "format_version": FORMAT_VERSION,
        "segment_count": total_segments,
        "source_epub_sha256": sha256(epub),
    }
    package = assemble_outer(outer_manifest, epub, nvaudio)
    return PackageParts(
        package=package,
        outer_manifest=outer_manifest,
        epub=epub,
        nvaudio=nvaudio,
        nvaudio_manifest=nvaudio_manifest,
        characters=characters,
        timelines=timelines,
        audio=audio,
        parsed=parsed,
    )


def with_rebuilt_nvaudio(
    base: PackageParts,
    *,
    manifest: dict[str, Any] | None = None,
    timelines: dict[str, dict[str, Any]] | None = None,
    audio: dict[str, bytes] | None = None,
) -> PackageParts:
    nested_manifest = copy.deepcopy(manifest or base.nvaudio_manifest)
    nested_timelines = copy.deepcopy(timelines or base.timelines)
    nested_audio = copy.deepcopy(audio if audio is not None else base.audio)
    for chapter in nested_manifest["chapters"]:
        timeline_name = chapter["timeline"]
        audio_name = chapter["audio"]
        if timeline_name in nested_timelines:
            chapter["timeline_sha256"] = sha256(json_bytes(nested_timelines[timeline_name]))
        if audio_name in nested_audio:
            chapter["audio_sha256"] = sha256(nested_audio[audio_name])
    nvaudio = assemble_nvaudio(
        nested_manifest, base.characters, nested_timelines, nested_audio
    )
    outer_manifest = copy.deepcopy(base.outer_manifest)
    outer_manifest["audio_package_sha256"] = sha256(nvaudio)
    package = assemble_outer(outer_manifest, base.epub, nvaudio)
    return PackageParts(
        package=package,
        outer_manifest=outer_manifest,
        epub=base.epub,
        nvaudio=nvaudio,
        nvaudio_manifest=nested_manifest,
        characters=base.characters,
        timelines=nested_timelines,
        audio=nested_audio,
        parsed=base.parsed,
    )


def fixture_expected(
    name: str,
    parts: PackageParts,
    *,
    valid: bool,
    required_error_codes: list[str],
) -> dict[str, Any]:
    timeline_expectations = [
        {
            "audio": timeline["audio"],
            "chapter_id": timeline["chapter_id"],
            "duration_ms": timeline["duration_ms"],
            "path": path,
            "segments": timeline["segments"],
            "sha256": sha256(json_bytes(timeline)),
        }
        for path, timeline in sorted(parts.timelines.items())
    ]
    return {
        "archive_members": ["manifest.json", "book.epub", "book.nvaudio"],
        "audio_count": parts.outer_manifest["audio_count"],
        "book_title": parts.outer_manifest["book_title"],
        "chapter_count": parts.outer_manifest["chapter_count"],
        "content_fingerprint": parts.outer_manifest["content_fingerprint"],
        "file_size": len(parts.package),
        "fixture": name,
        "format_version": parts.outer_manifest["format_version"],
        "nvaudio_members": [
            "manifest.json",
            "characters.json",
            *[
                member
                for chapter in parts.nvaudio_manifest["chapters"]
                for member in (chapter["audio"], chapter["timeline"])
                if member in parts.audio or member in parts.timelines
            ],
        ],
        "nvaudio_sha256": sha256(parts.nvaudio),
        "package_sha256": sha256(parts.package),
        "required_error_codes": required_error_codes,
        "segment_count": parts.outer_manifest["segment_count"],
        "source_epub_sha256": parts.outer_manifest["source_epub_sha256"],
        "timeline_expectations": timeline_expectations,
        "total_duration_ms": parts.outer_manifest["duration_ms"],
        "valid": valid,
    }


def write_unpacked_minimal(directory: Path, parts: PackageParts) -> None:
    unpacked = directory / "unpacked"
    nested = unpacked / "book.nvaudio.unpacked"
    (nested / "audio").mkdir(parents=True, exist_ok=True)
    (nested / "sync").mkdir(parents=True, exist_ok=True)
    (unpacked / "manifest.json").write_bytes(json_bytes(parts.outer_manifest))
    (unpacked / "book.epub").write_bytes(parts.epub)
    (unpacked / "book.nvaudio").write_bytes(parts.nvaudio)
    (nested / "manifest.json").write_bytes(json_bytes(parts.nvaudio_manifest))
    (nested / "characters.json").write_bytes(json_bytes(parts.characters))
    for name, payload in parts.audio.items():
        (nested / name).write_bytes(payload)
    for name, timeline in parts.timelines.items():
        (nested / name).write_bytes(json_bytes(timeline))


def write_fixture(
    fixture_root: Path,
    name: str,
    parts: PackageParts,
    *,
    valid: bool,
    required_error_codes: list[str],
    unpack: bool = False,
) -> None:
    destination = fixture_root / name
    shutil.rmtree(destination, ignore_errors=True)
    destination.mkdir(parents=True)
    (destination / "sample.aibook").write_bytes(parts.package)
    expected = fixture_expected(
        name, parts, valid=valid, required_error_codes=required_error_codes
    )
    (destination / "expected.json").write_bytes(json_bytes(expected))
    if unpack:
        write_unpacked_minimal(destination, parts)


def make_invalid_fixtures(base: PackageParts) -> dict[str, tuple[PackageParts, list[str]]]:
    version_manifest = copy.deepcopy(base.outer_manifest)
    version_manifest["format_version"] = "2.0"
    invalid_version = copy.copy(base)
    invalid_version.outer_manifest = version_manifest
    invalid_version.package = assemble_outer(version_manifest, base.epub, base.nvaudio)

    overlap_timelines = copy.deepcopy(base.timelines)
    first_timeline = overlap_timelines[sorted(overlap_timelines)[0]]
    if len(first_timeline["segments"]) < 2:
        raise RuntimeError("overlap fixture requires at least two segments")
    first_timeline["segments"][1]["start_ms"] = (
        first_timeline["segments"][0]["end_ms"] - 100
    )
    invalid_overlap = with_rebuilt_nvaudio(base, timelines=overlap_timelines)

    path_package = assemble_outer(
        base.outer_manifest,
        base.epub,
        base.nvaudio,
        extra_entries=[("../escape.txt", b"must never be extracted")],
    )
    invalid_path = copy.copy(base)
    invalid_path.package = path_package

    hash_manifest = copy.deepcopy(base.outer_manifest)
    hash_manifest["source_epub_sha256"] = "0" * 64
    invalid_hash = copy.copy(base)
    invalid_hash.outer_manifest = hash_manifest
    invalid_hash.package = assemble_outer(hash_manifest, base.epub, base.nvaudio)

    missing_audio = copy.deepcopy(base.audio)
    del missing_audio[sorted(missing_audio)[0]]
    invalid_missing_audio = with_rebuilt_nvaudio(base, audio=missing_audio)

    segment_timelines = copy.deepcopy(base.timelines)
    segment_timeline = segment_timelines[sorted(segment_timelines)[0]]
    segment_timeline["segments"][0]["segment_id"] = "unknown-segment"
    invalid_segment = with_rebuilt_nvaudio(base, timelines=segment_timelines)

    return {
        "invalid-version": (invalid_version, ["UNSUPPORTED_VERSION"]),
        "invalid-overlap": (invalid_overlap, ["INVALID_TIMELINE"]),
        "invalid-path": (invalid_path, ["INVALID_PATH"]),
        "invalid-hash": (invalid_hash, ["HASH_MISMATCH"]),
        "invalid-missing-audio": (invalid_missing_audio, ["MISSING_FILE"]),
        "invalid-segment": (invalid_segment, ["SEGMENT_MISMATCH"]),
    }


def write_test_vectors(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    sha_vectors = {
        "algorithm": "SHA-256",
        "digest_encoding": "lowercase hexadecimal",
        "input_encoding": "hexadecimal raw bytes",
        "vectors": [
            {
                "input_hex": "",
                "name": "empty",
                "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            },
            {
                "input_hex": "616263",
                "name": "ascii-abc",
                "sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            },
            {
                "input_hex": "e4bda0e5a5bd0a",
                "name": "utf8-nihao-lf",
                "sha256": "4e0826721642ed8e3a27e7147538ac7b7013a08fe5ae343a8ef09749b7e5790f",
            },
        ],
    }
    (root / "sha256.json").write_bytes(json_bytes(sha_vectors))

    fingerprint_inputs = [
        (
            "ordered-chinese-segments",
            [
                "第一章 风起",
                "风从城外吹来。",
                "夜色很深。",
                "“你终于回来了。”",
                "第二章 灯火",
                "清晨到来！",
                "人们推开窗。",
            ],
            "第一章 风起\n风从城外吹来。\n夜色很深。\n“你终于回来了。”\n第二章 灯火\n清晨到来！\n人们推开窗。",
        ),
        (
            "unicode-whitespace-collapse",
            ["  风\u3000从   城外\t吹来。  ", "\n灯亮了！\r\n"],
            "风 从 城外 吹来。\n灯亮了！",
        ),
        ("empty-segments-are-omitted", ["", " \t\n", "你好。"], "你好。"),
    ]
    vectors = []
    for name, input_segments, canonical in fingerprint_inputs:
        digest = content_fingerprint(input_segments)
        if digest != sha256(canonical.encode("utf-8")):
            raise RuntimeError(f"content vector {name} does not match protocol implementation")
        vectors.append(
            {
                "canonical_text": canonical,
                "canonical_utf8_hex": canonical.encode("utf-8").hex(),
                "input_segments": input_segments,
                "name": name,
                "sha256": digest,
            }
        )
    content_vectors = {
        "algorithm": "storyvoice-spine-segments-sha256-v1",
        "canonical_encoding": (
            "UTF-8 without BOM; LF between non-empty normalized segments; no trailing LF"
        ),
        "vectors": vectors,
    }
    (root / "content-fingerprint.json").write_bytes(json_bytes(content_vectors))


def generate(output_root: Path) -> None:
    fixture_root = output_root / "fixtures"
    vector_root = output_root / "test-vectors"
    fixture_root.mkdir(parents=True, exist_ok=True)

    minimal = make_package(
        title="星窗测试故事",
        book_id="fixture-minimal",
        chapters=[("第一章 星光", ["星光落在窗前。晚风轻轻吹过。"])],
    )
    multichapter = make_package(
        title="离线旅行测试故事",
        book_id="fixture-multichapter",
        chapters=[
            ("第一章 出发", ["纸船离开小桥。水面泛起微光。"]),
            ("第二章 回家", ["清晨的钟声响起。纸船回到了岸边。"]),
        ],
    )
    write_fixture(
        fixture_root,
        "valid-minimal",
        minimal,
        valid=True,
        required_error_codes=[],
        unpack=True,
    )
    write_fixture(
        fixture_root,
        "valid-multichapter",
        multichapter,
        valid=True,
        required_error_codes=[],
    )
    for name, (parts, error_codes) in make_invalid_fixtures(minimal).items():
        write_fixture(
            fixture_root,
            name,
            parts,
            valid=False,
            required_error_codes=error_codes,
        )
    write_test_vectors(vector_root)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-root",
        type=Path,
        default=PROJECT_ROOT / "protocol",
        help="Protocol directory to populate (default: repository protocol/)",
    )
    args = parser.parse_args()
    generate(args.output_root.resolve())


if __name__ == "__main__":
    main()
