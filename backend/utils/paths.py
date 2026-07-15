from __future__ import annotations

import re
from pathlib import Path, PurePosixPath


def ensure_safe_archive_member(member: str) -> PurePosixPath:
    candidate = member[:-1] if member.endswith("/") else member
    raw_parts = candidate.split("/")
    if (
        "\\" in member
        or not candidate
        or not member.strip()
        or member.startswith("/")
        or re.match(r"^[A-Za-z]:", member)
        or any(ord(character) < 32 for character in member)
        or any(part in {"", ".", ".."} for part in raw_parts)
    ):
        raise ValueError(f"不安全的归档路径: {member}")
    normalized = PurePosixPath(member)
    if normalized.is_absolute():
        raise ValueError(f"不安全的归档路径: {member}")
    return normalized


def safe_join(root: Path, *parts: str) -> Path:
    root = root.resolve()
    candidate = root.joinpath(*parts).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError("目标路径越出允许的工作目录")
    return candidate


def safe_filename(name: str) -> str:
    candidate = Path(name.replace("\\", "/")).name
    if candidate in {"", ".", ".."}:
        raise ValueError("无效文件名")
    return candidate


def safe_output_name(title: str, suffix: str) -> str:
    candidate = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .")
    if not candidate:
        candidate = "book"
    if candidate.upper() in {
        "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5",
        "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5",
        "LPT6", "LPT7", "LPT8", "LPT9",
    }:
        candidate = "_" + candidate
    return candidate[:120] + suffix
