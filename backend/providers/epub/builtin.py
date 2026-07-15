from __future__ import annotations

import hashlib
import re
import subprocess
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from backend.providers.base import BaseProvider, ProviderError, ProviderStatus
from backend.utils.paths import ensure_safe_archive_member


SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？!?；;…])(?=[\s\u3000]*[^”’》」』】）)])")
FALLBACK_BOUNDARY = re.compile(r"(?<=[.!?])\s+")
WHITESPACE = re.compile(r"\s+")


def content_fingerprint(segment_texts: list[str]) -> str:
    """Hash normalized ordered spine segments using the protocol 1.0 algorithm."""
    canonical = "\n".join(
        normalized
        for text in segment_texts
        if (normalized := WHITESPACE.sub(" ", text).strip())
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class ParsedSegment:
    segment_id: str
    chapter_id: str
    sequence: int
    paragraph_index: int
    sentence_index: int
    text: str
    segment_type: str
    source_href: str
    source_fragment: str


@dataclass(slots=True)
class ParsedChapter:
    chapter_id: str
    sequence: int
    title: str
    href: str
    segments: list[ParsedSegment] = field(default_factory=list)


@dataclass(slots=True)
class ParsedBook:
    title: str
    author: str | None
    chapters: list[ParsedChapter]
    content_fingerprint: str


def split_sentences(text: str) -> list[str]:
    normalized = WHITESPACE.sub(" ", text).strip()
    if not normalized:
        return []
    chunks = SENTENCE_BOUNDARY.split(normalized)
    if len(chunks) == 1:
        chunks = FALLBACK_BOUNDARY.split(normalized)
    return [chunk.strip() for chunk in chunks if chunk.strip()]


def classify_segment(text: str) -> str:
    stripped = text.strip()
    if re.match(r"^(系统|提示|通知)[:：]", stripped):
        return "system_message"
    if (stripped.startswith(("“", "\"", "「", "『")) and stripped.endswith(("”", "\"", "」", "』"))):
        return "dialogue"
    if stripped.startswith(("（", "(")) and stripped.endswith(("）", ")")):
        return "inner_monologue"
    return "narration"


class BuiltinEpubProvider(BaseProvider):
    name = "builtin_epub"
    version = "1.0"

    def __init__(
        self,
        max_files: int = 10_000,
        max_uncompressed_mb: int = 500,
        epubcheck_path: str | None = None,
    ) -> None:
        super().__init__(timeout_seconds=120)
        self.max_files = max_files
        self.max_uncompressed_bytes = max_uncompressed_mb * 1024 * 1024
        self.epubcheck_path = epubcheck_path

    def health_check(self) -> ProviderStatus:
        return ProviderStatus(self.name, True, self.loaded, self.version, self.device)

    def infer(self, **kwargs: Any) -> ParsedBook:
        return self.parse(Path(kwargs["path"]))

    def parse(self, path: Path) -> ParsedBook:
        if not path.is_file() or path.suffix.lower() != ".epub":
            raise ProviderError("请选择有效的 .epub 文件", code="INVALID_EPUB")
        self._run_epubcheck(path)
        try:
            with zipfile.ZipFile(path) as archive:
                self._validate_archive(archive)
                container = ET.fromstring(archive.read("META-INF/container.xml"))
                rootfile = container.find(".//{*}rootfile")
                if rootfile is None or not rootfile.attrib.get("full-path"):
                    raise ProviderError("EPUB container.xml 缺少 OPF 路径", code="INVALID_EPUB")
                opf_path = rootfile.attrib["full-path"]
                ensure_safe_archive_member(opf_path)
                opf = ET.fromstring(archive.read(opf_path))
                base = PurePosixPath(opf_path).parent
                manifest = {
                    item.attrib["id"]: item.attrib
                    for item in opf.findall(".//{*}manifest/{*}item")
                    if item.attrib.get("id") and item.attrib.get("href")
                }
                spine_ids = [
                    item.attrib.get("idref", "")
                    for item in opf.findall(".//{*}spine/{*}itemref")
                ]
                navigation_titles = self._navigation_titles(archive, base, manifest)
                title_node = opf.find(".//{*}metadata/{*}title")
                creator_node = opf.find(".//{*}metadata/{*}creator")
                title = (title_node.text or path.stem).strip() if title_node is not None else path.stem
                author = (creator_node.text or "").strip() if creator_node is not None else None
                chapters: list[ParsedChapter] = []
                global_sequence = 0
                fingerprint_parts: list[str] = []
                for spine_index, item_id in enumerate(spine_ids, start=1):
                    item = manifest.get(item_id)
                    if not item:
                        continue
                    href = item["href"].split("#", 1)[0]
                    member = str((base / href).as_posix())
                    ensure_safe_archive_member(member)
                    media_type = item.get("media-type", "")
                    if "html" not in media_type and not href.lower().endswith((".xhtml", ".html", ".htm")):
                        continue
                    chapter = self._parse_chapter(
                        archive.read(member),
                        spine_index,
                        href,
                        global_sequence,
                        navigation_titles.get(href),
                    )
                    if not chapter.segments:
                        continue
                    global_sequence += len(chapter.segments)
                    chapters.append(chapter)
                    fingerprint_parts.extend(segment.text for segment in chapter.segments)
                if not chapters:
                    raise ProviderError("EPUB spine 中没有可用正文", code="EMPTY_EPUB")
                fingerprint = content_fingerprint(fingerprint_parts)
                return ParsedBook(title, author or None, chapters, fingerprint)
        except zipfile.BadZipFile as exc:
            raise ProviderError("EPUB ZIP 容器损坏", code="INVALID_EPUB") from exc
        except ET.ParseError as exc:
            raise ProviderError("EPUB XML 格式无效", code="INVALID_EPUB") from exc
        except KeyError as exc:
            raise ProviderError(f"EPUB 缺少必要文件: {exc}", code="INVALID_EPUB") from exc

    def _run_epubcheck(self, path: Path) -> None:
        if not self.epubcheck_path:
            return
        checker = Path(self.epubcheck_path)
        command = (
            ["java", "-jar", str(checker), str(path)]
            if checker.suffix.lower() == ".jar"
            else [str(checker), str(path)]
        )
        try:
            proc = subprocess.run(
                command, capture_output=True, text=True, timeout=self.timeout_seconds, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProviderError("EPUBCheck 无法运行", code="EPUBCHECK_UNAVAILABLE") from exc
        if proc.returncode != 0:
            detail = (proc.stdout + "\n" + proc.stderr).strip()[-2000:]
            raise ProviderError(detail or "EPUBCheck 验证失败", code="EPUBCHECK_FAILED")

    def _navigation_titles(
        self,
        archive: zipfile.ZipFile,
        opf_base: PurePosixPath,
        manifest: dict[str, dict[str, str]],
    ) -> dict[str, str]:
        titles: dict[str, str] = {}
        candidates = [
            item
            for item in manifest.values()
            if "nav" in item.get("properties", "").split()
            or item.get("media-type") == "application/x-dtbncx+xml"
        ]
        for item in candidates:
            nav_href = item["href"].split("#", 1)[0]
            member = str((opf_base / nav_href).as_posix())
            ensure_safe_archive_member(member)
            try:
                soup = BeautifulSoup(archive.read(member), "lxml-xml")
            except KeyError:
                continue
            nav_base = PurePosixPath(nav_href).parent
            for link in soup.find_all(["a", "content"]):
                target = link.get("href") or link.get("src")
                if not target:
                    continue
                relative = str((nav_base / target.split("#", 1)[0]).as_posix())
                label = link.get_text(" ", strip=True)
                if not label and link.parent:
                    label_node = link.parent.find(["navLabel", "text"])
                    label = label_node.get_text(" ", strip=True) if label_node else ""
                if label:
                    titles[relative] = WHITESPACE.sub(" ", label).strip()
        return titles

    def _validate_archive(self, archive: zipfile.ZipFile) -> None:
        infos = archive.infolist()
        if len(infos) > self.max_files:
            raise ProviderError("EPUB 文件数量超过安全限制", code="EPUB_LIMIT")
        total = 0
        for info in infos:
            ensure_safe_archive_member(info.filename)
            total += info.file_size
            if info.compress_size and info.file_size / info.compress_size > 1000:
                raise ProviderError("EPUB 包含可疑高压缩比条目", code="EPUB_LIMIT")
        if total > self.max_uncompressed_bytes:
            raise ProviderError("EPUB 解压后大小超过安全限制", code="EPUB_LIMIT")
        if "META-INF/container.xml" not in archive.namelist():
            raise ProviderError("不是有效 EPUB：缺少 container.xml", code="INVALID_EPUB")
        if "mimetype" in archive.namelist():
            if archive.read("mimetype").strip() != b"application/epub+zip":
                raise ProviderError("EPUB mimetype 无效", code="INVALID_EPUB")

    def _parse_chapter(
        self,
        payload: bytes,
        chapter_number: int,
        href: str,
        sequence_offset: int,
        navigation_title: str | None = None,
    ) -> ParsedChapter:
        soup = BeautifulSoup(payload, "lxml-xml")
        for element in soup(["script", "style", "svg", "form", "nav"]):
            element.decompose()
        heading = soup.find(["h1", "h2", "h3", "title"])
        title = WHITESPACE.sub(" ", heading.get_text(" ", strip=True)).strip() if heading else ""
        chapter_id = f"ch{chapter_number:03d}"
        chapter = ParsedChapter(
            chapter_id,
            chapter_number,
            navigation_title or title or f"第 {chapter_number} 章",
            href,
        )
        blocks = soup.find_all(["p", "li", "blockquote", "h1", "h2", "h3"])
        paragraph_number = 0
        for block in blocks:
            if block.find_parent(["p", "li", "blockquote"]):
                continue
            text = block.get_text(" ", strip=True)
            sentences = split_sentences(text)
            if not sentences:
                continue
            paragraph_number += 1
            for sentence_number, sentence in enumerate(sentences, start=1):
                segment_id = (
                    f"{chapter_id}-p{paragraph_number:04d}-s{sentence_number:04d}"
                )
                chapter.segments.append(
                    ParsedSegment(
                        segment_id=segment_id,
                        chapter_id=chapter_id,
                        sequence=sequence_offset + len(chapter.segments) + 1,
                        paragraph_index=paragraph_number,
                        sentence_index=sentence_number,
                        text=sentence,
                        segment_type=classify_segment(sentence),
                        source_href=href,
                        source_fragment=f"#nv-{segment_id}",
                    )
                )
        return chapter
