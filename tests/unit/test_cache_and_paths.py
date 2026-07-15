from pathlib import Path

import pytest

from backend.services.cache import generation_cache_key
from backend.utils.paths import ensure_safe_archive_member, safe_join, safe_output_name


def cache_key(text: str = "你好", speed: float = 1.0) -> str:
    return generation_cache_key(
        text=text,
        voice_profile_id="voice",
        emotion="neutral",
        emotion_intensity=0.5,
        speed=speed,
        pronunciation_version=1,
        model_name="mock",
        model_version="1",
    )


def test_cache_key_is_normalized_and_sensitive() -> None:
    assert cache_key("你好") == cache_key("  你好  ")
    assert cache_key("你好", 1.0) != cache_key("你好", 1.1)
    assert len(cache_key()) == 64


def test_safe_paths_reject_traversal(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        ensure_safe_archive_member("../../escape.xhtml")
    with pytest.raises(ValueError):
        ensure_safe_archive_member("/absolute/file")
    with pytest.raises(ValueError):
        safe_join(tmp_path, "..", "outside")
    assert safe_join(tmp_path, "books", "id").is_relative_to(tmp_path)
    output_name = safe_output_name('../../bad:book', '.nvaudio')
    assert "/" not in output_name and "\\" not in output_name
    assert output_name.endswith(".nvaudio")
