from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from backend.providers.base import BaseProvider, ProviderError, ProviderStatus
from backend.protocol.constants import FORMAT_VERSION, NVAUDIO_FORMAT
from backend.protocol.validation import validate_nvaudio_file, validate_timeline
from backend.utils.files import sha256_file
from backend.utils.paths import ensure_safe_archive_member


NVAUDIO_VERSION = FORMAT_VERSION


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
        for field in ("audio", "timeline"):
            value = chapter.get(field)
            if value:
                try:
                    ensure_safe_archive_member(str(value))
                except ValueError:
                    errors.append(f"章节 {chapter_id or '?'} 的 {field} 路径无效")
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
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix=f".{output_path.name}.", suffix=".tmp", dir=output_path.parent, delete=False
            ) as handle:
                temporary = Path(handle.name)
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
                    try:
                        normalized = ensure_safe_archive_member(archive_name)
                    except ValueError as exc:
                        raise ProviderError(str(exc), code="INVALID_PATH") from exc
                    archive.write(source, str(normalized))
            validation_errors = validate_nvaudio_file(temporary, check_audio=True)
            if validation_errors:
                raise ProviderError(
                    "; ".join(validation_errors), code="INVALID_NVAUDIO"
                )
            temporary.replace(output_path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return {"path": str(output_path), "sha256": sha256_file(output_path), "manifest": manifest}
