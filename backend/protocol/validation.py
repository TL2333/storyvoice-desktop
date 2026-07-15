from __future__ import annotations

import io
import json
import re
import shutil
import stat
import subprocess
import tempfile
import wave
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator

from backend.protocol.constants import (
    AIBOOK_FORMAT,
    AUDIO_DURATION_TOLERANCE_MS,
    FORMAT_VERSION,
    MAX_ARCHIVE_ENTRIES,
    MAX_ARCHIVE_MEMBER_BYTES,
    MAX_ARCHIVE_UNCOMPRESSED_BYTES,
    MAX_COMPRESSION_RATIO,
    MAX_JSON_BYTES,
    NVAUDIO_FORMAT,
    SUPPORTED_MAJOR,
    SUPPORTED_MINOR,
)
from backend.providers.epub.builtin import BuiltinEpubProvider, ParsedBook
from backend.utils.files import sha256_bytes, sha256_file
from backend.utils.paths import ensure_safe_archive_member


SCHEMA_ROOT = Path(__file__).resolve().parents[2] / "protocol" / "schemas"


@dataclass(slots=True)
class ValidationReport:
    valid: bool = False
    format_version: str | None = None
    book_title: str | None = None
    chapter_count: int = 0
    segment_count: int = 0
    audio_count: int = 0
    duration_ms: int = 0
    source_epub_sha256: str | None = None
    content_fingerprint: str | None = None
    package_sha256: str | None = None
    file_size: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _error(errors: list[str], code: str, detail: str) -> None:
    errors.append(f"{code}: {detail}")


def _safe_member_name(name: str) -> bool:
    if (
        "\\" in name
        or not name.strip()
        or name.startswith(("/", "//"))
        or re.match(r"^[A-Za-z]:", name)
        or any(ord(character) < 32 for character in name)
    ):
        return False
    try:
        normalized = ensure_safe_archive_member(name)
    except ValueError:
        return False
    return str(normalized) == name.rstrip("/") or name.endswith("/")


def _safe_file_reference(name: str) -> bool:
    return _safe_member_name(name) and not name.endswith("/")


def _inspect_zip(archive: zipfile.ZipFile, errors: list[str], scope: str) -> None:
    infos = archive.infolist()
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        _error(errors, "ZIP_LIMIT", f"{scope} 条目数超过 {MAX_ARCHIVE_ENTRIES}")
    total = 0
    seen: set[str] = set()
    for info in infos:
        name = info.filename
        if not _safe_member_name(name):
            _error(errors, "INVALID_PATH", f"{scope} 包含不安全路径 {name!r}")
            continue
        normalized = str(PurePosixPath(name))
        if normalized in seen:
            _error(errors, "DUPLICATE_PATH", f"{scope} 包含重复路径 {normalized}")
        seen.add(normalized)
        mode = (info.external_attr >> 16) & 0o170000
        if mode == stat.S_IFLNK:
            _error(errors, "INVALID_PATH", f"{scope} 不允许符号链接 {name}")
        total += info.file_size
        if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
            _error(errors, "ZIP_LIMIT", f"{scope} 条目 {name} 过大")
        if info.compress_size == 0 and info.file_size:
            _error(errors, "ZIP_BOMB", f"{scope} 条目 {name} 压缩大小异常")
        elif info.compress_size and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
            _error(errors, "ZIP_BOMB", f"{scope} 条目 {name} 压缩比超过限制")
    if total > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
        _error(errors, "ZIP_LIMIT", f"{scope} 解压总大小超过安全限制")


def _read_member(
    archive: zipfile.ZipFile, name: str, errors: list[str], scope: str
) -> bytes | None:
    try:
        info = archive.getinfo(name)
    except KeyError:
        _error(errors, "MISSING_FILE", f"{scope} 缺少 {name}")
        return None
    if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
        _error(errors, "ZIP_LIMIT", f"{scope}/{name} 超过读取限制")
        return None
    try:
        return archive.read(info)
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        _error(errors, "ZIP_READ_FAILED", f"无法读取 {scope}/{name}: {exc}")
        return None


def _read_json(
    archive: zipfile.ZipFile, name: str, errors: list[str], scope: str
) -> dict[str, Any] | list[Any] | None:
    payload = _read_member(archive, name, errors, scope)
    if payload is None:
        return None
    if len(payload) > MAX_JSON_BYTES:
        _error(errors, "JSON_LIMIT", f"{scope}/{name} 超过 JSON 大小限制")
        return None
    try:
        decoded = payload.decode("utf-8")
    except UnicodeDecodeError:
        _error(errors, "INVALID_UTF8", f"{scope}/{name} 必须使用 UTF-8")
        return None
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                raise ValueError(f"重复 JSON 字段 {key!r}")
            result[key] = item
        return result

    def reject_nonfinite(token: str) -> None:
        raise ValueError(f"非标准 JSON 数值 {token!r}")

    try:
        value = json.loads(
            decoded,
            object_pairs_hook=unique_object,
            parse_constant=reject_nonfinite,
        )
    except (json.JSONDecodeError, ValueError) as exc:
        _error(errors, "INVALID_JSON", f"{scope}/{name}: {exc}")
        return None
    if not isinstance(value, (dict, list)):
        _error(errors, "INVALID_JSON", f"{scope}/{name} 顶层必须是对象或数组")
        return None
    return value


def _load_schema(filename: str) -> dict[str, Any]:
    return json.loads((SCHEMA_ROOT / filename).read_text(encoding="utf-8"))


def _validate_schema(
    value: Any, filename: str, errors: list[str], scope: str
) -> None:
    try:
        validator = Draft202012Validator(_load_schema(filename))
    except (OSError, json.JSONDecodeError) as exc:
        _error(errors, "SCHEMA_UNAVAILABLE", f"{filename}: {exc}")
        return
    for issue in sorted(validator.iter_errors(value), key=lambda item: list(item.absolute_path)):
        path = "/".join(str(part) for part in issue.absolute_path) or "$"
        _error(errors, "SCHEMA_INVALID", f"{scope} {path}: {issue.message}")


def _check_version(value: Any, errors: list[str], scope: str) -> None:
    try:
        major_text, minor_text = str(value).split(".", 1)
        major, minor = int(major_text), int(minor_text)
    except (TypeError, ValueError):
        _error(errors, "UNSUPPORTED_VERSION", f"{scope} 版本格式无效")
        return
    if major != SUPPORTED_MAJOR or minor > SUPPORTED_MINOR:
        _error(errors, "UNSUPPORTED_VERSION", f"{scope} 不支持版本 {value}")


def validate_timeline(payload: dict[str, Any], *, tolerance_ms: int = 0) -> list[str]:
    errors: list[str] = []
    duration = payload.get("duration_ms")
    if not isinstance(duration, int) or isinstance(duration, bool) or duration < 0:
        errors.append("duration_ms 必须是非负整数")
        duration = 0
    segments = payload.get("segments")
    if not isinstance(segments, list):
        return errors + ["segments 必须是数组"]
    previous_end = 0
    seen: set[str] = set()
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            errors.append(f"segments[{index}] 必须是对象")
            continue
        segment_id = segment.get("segment_id")
        start = segment.get("start_ms")
        end = segment.get("end_ms")
        if not isinstance(segment_id, str) or not segment_id or segment_id in seen:
            errors.append(f"segments[{index}] 的 segment_id 缺失或重复")
        elif segment_id:
            seen.add(segment_id)
        if (
            not isinstance(start, int)
            or isinstance(start, bool)
            or not isinstance(end, int)
            or isinstance(end, bool)
            or start < 0
            or end <= start
        ):
            errors.append(f"segments[{index}] 时间范围无效")
            continue
        if start < previous_end:
            errors.append(f"segments[{index}] 与上一片段重叠")
        if end > duration + tolerance_ms:
            errors.append(f"segments[{index}] 超出章节总时长")
        previous_end = end
    return errors


def _parse_epub(payload: bytes, errors: list[str]) -> ParsedBook | None:
    with tempfile.TemporaryDirectory(prefix="storyvoice-epub-") as directory:
        path = Path(directory) / "book.epub"
        path.write_bytes(payload)
        try:
            return BuiltinEpubProvider().parse(path)
        except Exception as exc:
            _error(errors, "INVALID_EPUB", str(exc))
            return None


def _probe_audio(
    payload: bytes, suffix: str, errors: list[str], label: str
) -> dict[str, Any] | None:
    with tempfile.TemporaryDirectory(prefix="storyvoice-audio-") as directory:
        path = Path(directory) / ("audio" + suffix)
        path.write_bytes(payload)
        ffprobe = shutil.which("ffprobe")
        if ffprobe:
            try:
                proc = subprocess.run(
                    [
                        ffprobe,
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration:stream=codec_type,codec_name,sample_rate,channels",
                        "-of",
                        "json",
                        str(path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                _error(errors, "AUDIO_UNREADABLE", f"{label} 的 ffprobe 校验超时")
                return None
            except OSError as exc:
                _error(errors, "FFPROBE_UNAVAILABLE", f"ffprobe 无法运行: {exc}")
                return None
            if proc.returncode == 0:
                try:
                    probe = json.loads(proc.stdout)
                    duration = float(probe["format"]["duration"])
                    audio_streams = [
                        stream
                        for stream in probe.get("streams", [])
                        if stream.get("codec_type") == "audio"
                    ]
                    if duration > 0:
                        if len(audio_streams) != 1:
                            _error(
                                errors,
                                "AUDIO_UNREADABLE",
                                f"{label} 必须恰好包含一个音频流",
                            )
                            return None
                        stream = audio_streams[0]
                        return {
                            "duration_ms": round(duration * 1000),
                            "codec": stream.get("codec_name"),
                            "sample_rate": int(stream.get("sample_rate", 0)),
                            "channels": int(stream.get("channels", 0)),
                        }
                except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                    pass
            _error(errors, "AUDIO_UNREADABLE", f"{label} 无法被 ffprobe 读取")
            return None
        if suffix.lower() == ".wav":
            try:
                with wave.open(str(path), "rb") as handle:
                    return {
                        "duration_ms": round(
                            handle.getnframes() / handle.getframerate() * 1000
                        ),
                        "codec": "pcm_s16le" if handle.getsampwidth() == 2 else None,
                        "sample_rate": handle.getframerate(),
                        "channels": handle.getnchannels(),
                    }
            except (OSError, wave.Error, ZeroDivisionError):
                _error(errors, "AUDIO_UNREADABLE", f"{label} 不是有效 WAV")
                return None
        _error(errors, "FFPROBE_UNAVAILABLE", "系统未安装 ffprobe，无法校验压缩音频")
        return None


def _validate_nvaudio(
    payload: bytes,
    errors: list[str],
    warnings: list[str],
    *,
    expected_book: ParsedBook | None,
    expected_epub_sha256: str | None,
    check_audio: bool,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "chapter_count": 0,
        "segment_count": 0,
        "audio_count": 0,
        "duration_ms": 0,
        "book_id": None,
        "book_title": None,
        "source_epub_sha256": None,
        "content_fingerprint": None,
        "content_fingerprint_algorithm": None,
    }
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except zipfile.BadZipFile:
        _error(errors, "INVALID_NVAUDIO", "book.nvaudio 不是有效 ZIP")
        return result
    with archive:
        _inspect_zip(archive, errors, "book.nvaudio")
        manifest = _read_json(archive, "manifest.json", errors, "book.nvaudio")
        characters = _read_json(archive, "characters.json", errors, "book.nvaudio")
        if not isinstance(manifest, dict) or not isinstance(characters, list):
            return result
        _validate_schema(manifest, "nvaudio-manifest-1.0.schema.json", errors, "nvaudio manifest")
        _validate_schema(characters, "nvaudio-characters-1.0.schema.json", errors, "characters")
        _check_version(manifest.get("format_version"), errors, "nvaudio")
        for key in (
            "book_id",
            "book_title",
            "source_epub_sha256",
            "content_fingerprint",
            "content_fingerprint_algorithm",
        ):
            result[key] = manifest.get(key)
        if manifest.get("format") != NVAUDIO_FORMAT:
            _error(errors, "INVALID_FORMAT", "nvaudio format 无效")
        characters_payload = archive.read("characters.json")
        if manifest.get("characters_sha256") != sha256_bytes(characters_payload):
            _error(errors, "HASH_MISMATCH", "characters.json SHA256 不一致")
        if expected_epub_sha256 and manifest.get("source_epub_sha256") != expected_epub_sha256:
            _error(errors, "HASH_MISMATCH", "nvaudio source_epub_sha256 不一致")
        if (
            expected_book
            and manifest.get("content_fingerprint") != expected_book.content_fingerprint
        ):
            _error(errors, "FINGERPRINT_MISMATCH", "nvaudio content_fingerprint 不一致")

        expected_chapter_order = (
            [chapter.chapter_id for chapter in expected_book.chapters]
            if expected_book
            else []
        )
        expected_chapters_by_id = (
            {chapter.chapter_id: chapter for chapter in expected_book.chapters}
            if expected_book
            else {}
        )
        expected_segments = {
            segment.segment_id
            for chapter in expected_book.chapters
            for segment in chapter.segments
        } if expected_book else set()
        package_segments: set[str] = set()
        package_chapters: set[str] = set()
        package_chapter_order: list[str] = []
        character_ids: set[str] = set()
        for item in characters:
            if not isinstance(item, dict):
                continue
            character_id = item.get("character_id")
            if not isinstance(character_id, str) or not character_id:
                continue
            if character_id in character_ids:
                _error(errors, "DUPLICATE_CHARACTER", f"character_id {character_id} 重复")
            character_ids.add(character_id)
        chapters = manifest.get("chapters", [])
        if not isinstance(chapters, list):
            return result
        referenced_files = {"manifest.json", "characters.json"}
        referenced_assets: set[str] = set()
        previous_sequence = 0
        for chapter_index, chapter in enumerate(chapters):
            if not isinstance(chapter, dict):
                continue
            chapter_id = chapter.get("chapter_id")
            if isinstance(chapter_id, str):
                if chapter_id in package_chapters:
                    _error(errors, "DUPLICATE_CHAPTER", f"chapter_id {chapter_id} 重复")
                package_chapters.add(chapter_id)
                package_chapter_order.append(chapter_id)
            audio_name = chapter.get("audio")
            timeline_name = chapter.get("timeline")
            sequence = chapter.get("sequence")
            if (
                not isinstance(sequence, int)
                or isinstance(sequence, bool)
                or sequence <= previous_sequence
            ):
                _error(errors, "CHAPTER_ORDER", f"章节 {chapter_id} sequence 必须严格递增")
            else:
                previous_sequence = sequence
            expected_chapter = (
                expected_chapters_by_id.get(chapter_id)
                if isinstance(chapter_id, str)
                else None
            )
            if expected_chapter is not None:
                if sequence != expected_chapter.sequence:
                    _error(
                        errors,
                        "CHAPTER_ORDER",
                        f"章节 {chapter_id} sequence 与 EPUB spine 不一致",
                    )
                if chapter.get("href") != expected_chapter.href:
                    _error(errors, "CHAPTER_MISMATCH", f"章节 {chapter_id} href 与 EPUB 不一致")
                if chapter.get("title") != expected_chapter.title:
                    _error(errors, "CHAPTER_MISMATCH", f"章节 {chapter_id} title 与 EPUB 不一致")
            if not isinstance(audio_name, str) or not _safe_file_reference(audio_name):
                _error(errors, "INVALID_PATH", f"章节 {chapter_id} 音频路径无效")
                continue
            if not isinstance(timeline_name, str) or not _safe_file_reference(timeline_name):
                _error(errors, "INVALID_PATH", f"章节 {chapter_id} 时间轴路径无效")
                continue
            for asset_name in (audio_name, timeline_name):
                if asset_name in referenced_assets:
                    _error(errors, "DUPLICATE_PATH", f"资源路径 {asset_name} 被重复引用")
                referenced_assets.add(asset_name)
            audio_payload = _read_member(archive, audio_name, errors, "book.nvaudio")
            timeline = _read_json(archive, timeline_name, errors, "book.nvaudio")
            referenced_files.update({audio_name, timeline_name})
            if audio_payload is None or not isinstance(timeline, dict):
                continue
            result["audio_count"] += 1
            _validate_schema(timeline, "nvaudio-timeline-1.0.schema.json", errors, timeline_name)
            if timeline.get("format_version") is not None:
                _check_version(timeline.get("format_version"), errors, timeline_name)
            if timeline.get("chapter_id") != chapter_id:
                _error(errors, "CHAPTER_MISMATCH", f"{timeline_name} chapter_id 不一致")
            if timeline.get("audio") != audio_name:
                _error(errors, "AUDIO_MISMATCH", f"{timeline_name} audio 引用不一致")
            for issue in validate_timeline(timeline):
                _error(errors, "INVALID_TIMELINE", f"{timeline_name}: {issue}")
            raw_timeline_segments = timeline.get("segments", [])
            timeline_segments = (
                raw_timeline_segments if isinstance(raw_timeline_segments, list) else []
            )
            if chapter.get("segment_count") != len(timeline_segments):
                _error(errors, "COUNT_MISMATCH", f"章节 {chapter_id} segment_count 不一致")
            timeline_segment_ids: list[str] = []
            expected_segments_by_id = (
                {segment.segment_id: segment for segment in expected_chapter.segments}
                if expected_chapter is not None
                else {}
            )
            for segment in timeline_segments:
                if not isinstance(segment, dict):
                    continue
                segment_id = segment.get("segment_id")
                if isinstance(segment_id, str):
                    if segment_id in package_segments:
                        _error(errors, "DUPLICATE_SEGMENT", f"segment_id {segment_id} 重复")
                    package_segments.add(segment_id)
                    timeline_segment_ids.append(segment_id)
                speaker_id = segment.get("speaker_id")
                if isinstance(speaker_id, str) and speaker_id and speaker_id not in character_ids:
                    _error(
                        errors,
                        "UNKNOWN_CHARACTER",
                        f"segment {segment_id} 引用了未知角色 {speaker_id}",
                    )
                source_href = segment.get("source_href")
                if isinstance(source_href, str) and not _safe_file_reference(source_href):
                    _error(
                        errors,
                        "INVALID_PATH",
                        f"segment {segment_id} source_href 不是安全相对路径",
                    )
                expected_segment = (
                    expected_segments_by_id.get(segment_id)
                    if isinstance(segment_id, str)
                    else None
                )
                if expected_segment is not None:
                    declared_fields = {
                        "source_href": expected_segment.source_href,
                        "paragraph_index": expected_segment.paragraph_index,
                        "sentence_index": expected_segment.sentence_index,
                    }
                    for field_name, expected_value in declared_fields.items():
                        if segment.get(field_name) != expected_value:
                            _error(
                                errors,
                                "SEGMENT_METADATA_MISMATCH",
                                f"segment {segment_id} 的 {field_name} 与 EPUB 不一致",
                            )
            if expected_chapter is not None:
                expected_ids = [segment.segment_id for segment in expected_chapter.segments]
                if timeline_segment_ids != expected_ids:
                    _error(
                        errors,
                        "SEGMENT_MISMATCH",
                        f"章节 {chapter_id} 的 segment_id 顺序与 EPUB 不一致",
                    )
            declared_duration = timeline.get("duration_ms")
            if isinstance(declared_duration, int) and not isinstance(declared_duration, bool):
                result["duration_ms"] += declared_duration
            if chapter.get("duration_ms") != declared_duration:
                _error(errors, "DURATION_MISMATCH", f"章节 {chapter_id} duration_ms 不一致")
            if check_audio:
                audio_probe = _probe_audio(
                    audio_payload, Path(audio_name).suffix, errors, f"book.nvaudio/{audio_name}"
                )
                if (
                    audio_probe is not None
                    and isinstance(declared_duration, int)
                    and abs(audio_probe["duration_ms"] - declared_duration)
                    > AUDIO_DURATION_TOLERANCE_MS
                ):
                    _error(
                        errors,
                        "DURATION_MISMATCH",
                        f"{audio_name} 实际 {audio_probe['duration_ms']}ms "
                        f"与时间轴 {declared_duration}ms 不符",
                    )
                if audio_probe is not None:
                    expected_codec = manifest.get("audio_codec")
                    expected_rate = manifest.get("audio_sample_rate")
                    expected_channels = manifest.get("audio_channels")
                    if audio_probe["codec"] != expected_codec:
                        _error(errors, "AUDIO_FORMAT_MISMATCH", f"{audio_name} codec 不一致")
                    if audio_probe["sample_rate"] != expected_rate:
                        _error(
                            errors,
                            "AUDIO_FORMAT_MISMATCH",
                            f"{audio_name} sample_rate 不一致",
                        )
                    if audio_probe["channels"] != expected_channels:
                        _error(
                            errors,
                            "AUDIO_FORMAT_MISMATCH",
                            f"{audio_name} channels 不一致",
                        )
            declared_audio_hash = chapter.get("audio_sha256")
            if declared_audio_hash and declared_audio_hash != sha256_bytes(audio_payload):
                _error(errors, "HASH_MISMATCH", f"{audio_name} SHA256 不一致")
            declared_timeline_hash = chapter.get("timeline_sha256")
            timeline_payload = archive.read(timeline_name)
            if declared_timeline_hash and declared_timeline_hash != sha256_bytes(timeline_payload):
                _error(errors, "HASH_MISMATCH", f"{timeline_name} SHA256 不一致")

        result["chapter_count"] = len(package_chapters)
        result["segment_count"] = len(package_segments)
        if expected_book:
            expected_chapters = set(expected_chapter_order)
            if package_chapters != expected_chapters:
                _error(errors, "CHAPTER_MISMATCH", "包内章节集合与 EPUB spine 不一致")
            if package_chapter_order != expected_chapter_order:
                _error(errors, "CHAPTER_ORDER", "包内章节顺序与 EPUB spine 不一致")
            if package_segments != expected_segments:
                missing = len(expected_segments - package_segments)
                extra = len(package_segments - expected_segments)
                _error(
                    errors,
                    "SEGMENT_MISMATCH",
                    f"包内 segment_id 与 EPUB 不一致（缺 {missing}，多 {extra}）",
                )
        actual_files = {info.filename for info in archive.infolist() if not info.is_dir()}
        if actual_files != referenced_files:
            _error(errors, "UNEXPECTED_FILE", "book.nvaudio 包含未被 manifest 引用的文件")
        declared_count = manifest.get("segment_count")
        if declared_count is not None and declared_count != result["segment_count"]:
            _error(errors, "COUNT_MISMATCH", "nvaudio segment_count 不一致")
    return result


def validate_aibook(path: str | Path, *, check_audio: bool = True) -> ValidationReport:
    package_path = Path(path)
    report = ValidationReport()
    if not package_path.is_file():
        _error(report.errors, "FILE_NOT_FOUND", str(package_path))
        return report
    report.file_size = package_path.stat().st_size
    report.package_sha256 = sha256_file(package_path)
    try:
        archive = zipfile.ZipFile(package_path)
    except (OSError, zipfile.BadZipFile):
        _error(report.errors, "INVALID_AIBOOK", "文件不是有效 ZIP")
        return report
    with archive:
        _inspect_zip(archive, report.errors, "aibook")
        expected_outer_names = {"manifest.json", "book.epub", "book.nvaudio"}
        actual_outer_names = {info.filename for info in archive.infolist() if not info.is_dir()}
        if actual_outer_names != expected_outer_names:
            _error(
                report.errors,
                "UNEXPECTED_FILE",
                "aibook 只能包含 manifest.json、book.epub 和 book.nvaudio",
            )
        manifest = _read_json(archive, "manifest.json", report.errors, "aibook")
        epub_payload = _read_member(archive, "book.epub", report.errors, "aibook")
        nvaudio_payload = _read_member(archive, "book.nvaudio", report.errors, "aibook")
        if not isinstance(manifest, dict) or epub_payload is None or nvaudio_payload is None:
            return report
        _validate_schema(
            manifest,
            "aibook-manifest-1.0.schema.json",
            report.errors,
            "aibook manifest",
        )
        _check_version(manifest.get("format_version"), report.errors, "aibook")
        if manifest.get("format") != AIBOOK_FORMAT:
            _error(report.errors, "INVALID_FORMAT", "aibook format 无效")
        if manifest.get("epub") != "book.epub" or manifest.get("audio_package") != "book.nvaudio":
            _error(report.errors, "INVALID_PATH", "aibook 必须引用 book.epub 和 book.nvaudio")
        if manifest.get("audio_package_sha256") != sha256_bytes(nvaudio_payload):
            _error(report.errors, "HASH_MISMATCH", "book.nvaudio SHA256 与 manifest 不一致")

        epub_sha256 = sha256_bytes(epub_payload)
        report.source_epub_sha256 = epub_sha256
        if manifest.get("source_epub_sha256") != epub_sha256:
            _error(report.errors, "HASH_MISMATCH", "book.epub SHA256 与 manifest 不一致")
        parsed = _parse_epub(epub_payload, report.errors)
        if parsed:
            report.book_title = parsed.title
            report.content_fingerprint = parsed.content_fingerprint
            if manifest.get("book_title") != parsed.title:
                _error(report.errors, "TITLE_MISMATCH", "aibook 书名与 EPUB 元数据不一致")
            if manifest.get("content_fingerprint") != parsed.content_fingerprint:
                _error(report.errors, "FINGERPRINT_MISMATCH", "EPUB 正文指纹与 manifest 不一致")
        else:
            report.book_title = manifest.get("book_title")
            report.content_fingerprint = manifest.get("content_fingerprint")
        nested = _validate_nvaudio(
            nvaudio_payload,
            report.errors,
            report.warnings,
            expected_book=parsed,
            expected_epub_sha256=epub_sha256,
            check_audio=check_audio,
        )
        report.chapter_count = nested["chapter_count"]
        report.segment_count = nested["segment_count"]
        report.audio_count = nested["audio_count"]
        report.duration_ms = nested["duration_ms"]
        report.format_version = manifest.get("format_version")
        for key in (
            "book_id",
            "book_title",
            "source_epub_sha256",
            "content_fingerprint",
            "content_fingerprint_algorithm",
        ):
            if manifest.get(key) != nested.get(key):
                _error(report.errors, "MANIFEST_MISMATCH", f"外层与 nvaudio 的 {key} 不一致")
        for key in ("chapter_count", "segment_count", "audio_count", "duration_ms"):
            if manifest.get(key) != nested[key]:
                _error(report.errors, "COUNT_MISMATCH", f"aibook {key} 与内部包不一致")
    report.valid = not report.errors
    return report


def validate_nvaudio_file(path: str | Path, *, check_audio: bool = True) -> list[str]:
    source = Path(path)
    errors: list[str] = []
    if not source.is_file():
        return [f"FILE_NOT_FOUND: {source}"]
    _validate_nvaudio(
        source.read_bytes(),
        errors,
        [],
        expected_book=None,
        expected_epub_sha256=None,
        check_audio=check_audio,
    )
    return errors


def protocol_version() -> str:
    return FORMAT_VERSION
