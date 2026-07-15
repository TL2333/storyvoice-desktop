from backend.providers.package.nvaudio import validate_manifest, validate_timeline


def valid_manifest() -> dict:
    return {
        "format": "novel-voice-package",
        "format_version": "1.0",
        "book_id": "book-id",
        "book_title": "测试",
        "source_epub_sha256": "a" * 64,
        "content_fingerprint": "b" * 64,
        "audio_codec": "aac",
        "audio_sample_rate": 48000,
        "chapters": [
            {
                "chapter_id": "ch001",
                "title": "第一章",
                "audio": "audio/ch001.m4a",
                "timeline": "sync/ch001.json",
            }
        ],
    }


def test_manifest_validation() -> None:
    assert validate_manifest(valid_manifest()) == []
    invalid = valid_manifest()
    invalid["format"] = "wrong"
    invalid["chapters"][0]["audio"] = ""
    errors = validate_manifest(invalid)
    assert any("format" in error for error in errors)
    assert any("音频" in error for error in errors)


def test_timeline_validation_detects_overlap_bounds_and_missing_id() -> None:
    timeline = {
        "duration_ms": 1000,
        "segments": [
            {"segment_id": "a", "start_ms": 0, "end_ms": 700},
            {"segment_id": "", "start_ms": 600, "end_ms": 1200},
        ],
    }
    errors = validate_timeline(timeline)
    assert any("segment_id" in error for error in errors)
    assert any("重叠" in error for error in errors)
    assert any("超出" in error for error in errors)


def test_valid_timeline() -> None:
    timeline = {
        "duration_ms": 1200,
        "segments": [
            {"segment_id": "a", "start_ms": 0, "end_ms": 500},
            {"segment_id": "b", "start_ms": 700, "end_ms": 1100},
        ],
    }
    assert validate_timeline(timeline) == []

