from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from backend.providers.base import BaseProvider, ProviderError, ProviderStatus
from backend.utils.files import sha256_file


NVAUDIO_FORMAT = "novel-voice-package"
NVAUDIO_VERSION = "1.0"


def validate_timeline(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    duration = payload.get("duration_ms")
    if not isinstance(duration, int) or duration < 0:
        errors.append("duration_ms 必须是非负整数")
        duration = 0
    previous_end = 0
    seen: set[str] = set()
    for index, segment in enumerate(payload.get("segments", [])):
        segment_id = segment.get("segment_id")
        start = segment.get("start_ms")
        end = segment.get("end_ms")
        if not segment_id or segment_id in seen:
            errors.append(f"segments[{index}] 的 segment_id 缺失或重复")
        seen.add(segment_id)
        if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end <= start:
            errors.append(f"segments[{index}] 时间范围无效")
            continue
        if start < previous_end:
            errors.append(f"segments[{index}] 与上一片段重叠")
        if end > duration:
            errors.append(f"segments[{index}] 超出章节总时长")
        previous_end = end
    return errors


def validate_manifest(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("format") != NVAUDIO_FORMAT:
        errors.append("manifest format 无效")
    if payload.get("format_version") != NVAUDIO_VERSION:
        errors.append("manifest format_version 不受支持")
    for key in ("book_id", "book_title", "source_epub_sha256", "content_fingerprint"):
        if not payload.get(key):
            errors.append(f"manifest 缺少 {key}")
    if payload.get("audio_codec") not in {"aac", "opus"}:
        errors.append("manifest audio_codec 无效")
    chapter_ids: set[str] = set()
    for chapter in payload.get("chapters", []):
        chapter_id = chapter.get("chapter_id")
        if not chapter_id or chapter_id in chapter_ids:
            errors.append("章节 ID 缺失或重复")
        chapter_ids.add(chapter_id)
        if not chapter.get("audio") or not chapter.get("timeline"):
            errors.append(f"章节 {chapter_id or '?'} 缺少音频或时间轴")
    return errors


class NvaudioProvider(BaseProvider):
    name = "nvaudio_v1"
    version = NVAUDIO_VERSION

    def health_check(self) -> ProviderStatus:
        return ProviderStatus(self.name, True, False, self.version, self.device)

    def infer(self, **kwargs: Any) -> dict[str, Any]:
        return self.create(**kwargs)

    def create(
        self,
        *,
        output_path: Path,
        manifest: dict[str, Any],
        characters: list[dict[str, Any]],
        assets: list[tuple[Path, str]],
    ) -> dict[str, Any]:
        errors = validate_manifest(manifest)
        if errors:
            raise ProviderError("; ".join(errors), code="INVALID_MANIFEST")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = output_path.with_suffix(output_path.suffix + ".tmp")
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(
                    "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2)
                )
                archive.writestr(
                    "characters.json", json.dumps(characters, ensure_ascii=False, indent=2)
                )
                for source, archive_name in assets:
                    if not source.is_file():
                        raise ProviderError(f"导出资源不存在: {source.name}", code="ASSET_MISSING")
                    archive.write(source, archive_name)
            temporary.replace(output_path)
        finally:
            temporary.unlink(missing_ok=True)
        return {"path": str(output_path), "sha256": sha256_file(output_path), "manifest": manifest}

