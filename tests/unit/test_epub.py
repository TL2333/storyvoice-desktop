from pathlib import Path

from backend.providers.epub.builtin import BuiltinEpubProvider, split_sentences


def test_text_segmentation_preserves_chinese_punctuation() -> None:
    assert split_sentences("风来了。 天亮了吗？是的！") == ["风来了。", "天亮了吗？", "是的！"]


def test_epub_parse_and_spine_order(sample_epub: Path) -> None:
    parsed = BuiltinEpubProvider().parse(sample_epub)
    assert parsed.title == "风城纪事"
    assert parsed.author == "测试作者"
    assert [chapter.chapter_id for chapter in parsed.chapters] == ["ch001", "ch002"]
    assert parsed.chapters[0].href == "Text/chapter1.xhtml"
    assert any(segment.segment_type == "dialogue" for segment in parsed.chapters[0].segments)


def test_segment_ids_are_stable(sample_epub: Path) -> None:
    provider = BuiltinEpubProvider()
    first = provider.parse(sample_epub)
    second = provider.parse(sample_epub)
    ids1 = [segment.segment_id for chapter in first.chapters for segment in chapter.segments]
    ids2 = [segment.segment_id for chapter in second.chapters for segment in chapter.segments]
    assert ids1 == ids2
    assert ids1[0] == "ch001-p0001-s0001"
    assert len(ids1) == len(set(ids1))

