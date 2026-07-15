from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.config import Settings
from backend.database.models import Base


def build_epub(path: Path, *, include_dialogue: bool = True) -> Path:
    container = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="book-id">test-book</dc:identifier>
    <dc:title>风城纪事</dc:title><dc:creator>测试作者</dc:creator><dc:language>zh-CN</dc:language>
  </metadata>
  <manifest>
    <item id="ch1" href="Text/chapter1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="Text/chapter2.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="ch1"/><itemref idref="ch2"/></spine>
</package>"""
    dialogue = '<p>“你终于回来了。”</p>' if include_dialogue else "<p>远处的灯依次亮起。</p>"
    chapter1 = f"""<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章 风起</title></head>
<body><h1>第一章 风起</h1><p>风从城外吹来。夜色很深。</p>{dialogue}</body></html>"""
    chapter2 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第二章 灯火</title></head>
<body><h1>第二章 灯火</h1><p>清晨到来！人们推开窗。</p></body></html>"""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("OEBPS/content.opf", opf)
        archive.writestr("OEBPS/Text/chapter1.xhtml", chapter1)
        archive.writestr("OEBPS/Text/chapter2.xhtml", chapter2)
    return path


@pytest.fixture
def sample_epub(tmp_path: Path) -> Path:
    return build_epub(tmp_path / "sample.epub")


@pytest.fixture
def narration_epub(tmp_path: Path) -> Path:
    return build_epub(tmp_path / "narration.epub", include_dialogue=False)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        workspace_root=tmp_path / "workspace",
        voicebank_root=tmp_path / "voicebank",
        tts_provider="mock",
    )


@pytest.fixture
def db(settings: Settings) -> Session:
    engine = create_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        yield session
        session.rollback()
    Base.metadata.drop_all(engine)

