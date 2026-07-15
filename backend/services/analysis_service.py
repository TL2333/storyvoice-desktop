from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database.models import Book, BookState, Segment, SegmentAnalysis
from backend.providers.llm.mock import MockLLMProvider


class AnalysisService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.provider = MockLLMProvider()

    def analyze(self, db: Session, book_id: str) -> dict[str, int]:
        book = db.get(Book, book_id)
        if not book:
            raise ValueError("书籍不存在")
        book.status = BookState.CHARACTER_ANALYSIS.value
        segments = list(
            db.scalars(select(Segment).where(Segment.book_id == book_id).order_by(Segment.sequence))
        )
        review_count = 0
        for segment in segments:
            result = self.provider.infer(text=segment.text)
            segment.segment_type = result["segment_type"]
            segment.speaker_id = result["speaker_id"]
            segment.emotion = result["emotion"]
            segment.emotion_intensity = result["emotion_intensity"]
            segment.speed = result["speed"]
            segment.pause_before_ms = result["pause_before_ms"]
            segment.pause_after_ms = result["pause_after_ms"]
            segment.confidence = result["confidence"]
            segment.review_required = result["confidence"] < self.settings.low_confidence_threshold
            review_count += int(segment.review_required)
            existing = db.scalar(
                select(SegmentAnalysis).where(SegmentAnalysis.segment_db_id == segment.id)
            )
            if existing:
                existing.raw_result = result
            else:
                db.add(
                    SegmentAnalysis(
                        segment_db_id=segment.id,
                        provider=self.provider.name,
                        model_name="rule-based",
                        model_version=self.provider.version,
                        raw_result=result,
                    )
                )
        book.status = (
            BookState.MANUAL_REVIEW.value if review_count else BookState.VOICE_MAPPING.value
        )
        return {"segments": len(segments), "review_required": review_count}

