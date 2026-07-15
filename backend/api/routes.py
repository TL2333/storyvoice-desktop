from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.database.models import (
    AudioClip,
    Book,
    Chapter,
    Character,
    ExportPackage,
    GenerationJob,
    Segment,
    VoiceProfile,
    VoiceSample,
)
from backend.database.session import get_db
from backend.config import get_settings
from backend.providers.registry import registry
from backend.schemas.api import (
    AnalyzeRequest,
    BookGenerateRequest,
    BookSummary,
    CharacterResponse,
    CharacterUpdate,
    ExportRequest,
    GenerateRequest,
    JobResponse,
    SegmentResponse,
    SegmentUpdate,
    VoiceProfileCreate,
    VoiceProfileResponse,
    VoiceSampleResponse,
)
from backend.services.book_service import BookService
from backend.services.package_service import PackageService
from backend.services.voice_service import SUPPORTED_VOICE_SAMPLE_SUFFIXES, VoiceService
from backend.workers.persistent import PersistentJobWorker


router = APIRouter(prefix="/api")
Db = Annotated[Session, Depends(get_db)]


def get_worker() -> PersistentJobWorker:
    from backend.main import worker

    return worker


Worker = Annotated[PersistentJobWorker, Depends(get_worker)]


@router.get("/health")
def health(db: Db) -> dict[str, object]:
    db.scalar(select(func.count()).select_from(Book))
    return {
        "status": "ok",
        "service": "storyvoice-desktop",
        "tts_provider": registry.settings.tts_provider,
    }


@router.post("/books/import", response_model=BookSummary, status_code=201)
def import_book(db: Db, epub: UploadFile = File(...)) -> Book:
    if not epub.filename or not epub.filename.lower().endswith(".epub"):
        raise HTTPException(400, "只支持 EPUB 文件")
    with tempfile.NamedTemporaryFile(suffix=".epub", delete=False) as handle:
        temporary = Path(handle.name)
        total = 0
        limit = get_settings().max_upload_mb * 1024 * 1024
        while chunk := epub.file.read(1024 * 1024):
            total += len(chunk)
            if total > limit:
                handle.close()
                temporary.unlink(missing_ok=True)
                raise HTTPException(413, "EPUB 超过上传大小限制")
            handle.write(chunk)
    try:
        book = BookService().import_epub(db, temporary, epub.filename)
        db.commit()
        db.refresh(book)
        return book
    finally:
        temporary.unlink(missing_ok=True)


@router.get("/books", response_model=list[BookSummary])
def list_books(db: Db) -> list[Book]:
    return list(db.scalars(select(Book).order_by(Book.created_at.desc())))


@router.get("/books/{book_id}", response_model=BookSummary)
def get_book(book_id: str, db: Db) -> Book:
    book = db.get(Book, book_id)
    if not book:
        raise HTTPException(404, "书籍不存在")
    return book


@router.get("/books/{book_id}/chapters")
def list_chapters(book_id: str, db: Db) -> list[dict[str, object]]:
    rows = db.execute(
        select(Chapter, func.count(Segment.id))
        .outerjoin(Segment, Segment.chapter_db_id == Chapter.id)
        .where(Chapter.book_id == book_id)
        .group_by(Chapter.id)
        .order_by(Chapter.sequence)
    ).all()
    return [
        {
            "id": chapter.id,
            "chapter_id": chapter.chapter_id,
            "sequence": chapter.sequence,
            "title": chapter.title,
            "href": chapter.href,
            "segment_count": count,
        }
        for chapter, count in rows
    ]


@router.post("/books/{book_id}/analyze", response_model=JobResponse, status_code=202)
def analyze_book(book_id: str, payload: AnalyzeRequest, db: Db, worker: Worker) -> GenerationJob:
    if not db.get(Book, book_id):
        raise HTTPException(404, "书籍不存在")
    return worker.enqueue(job_type="analyze_book", book_id=book_id, payload=payload.model_dump())


@router.get("/books/{book_id}/characters", response_model=list[CharacterResponse])
def list_characters(book_id: str, db: Db) -> list[Character]:
    return list(db.scalars(select(Character).where(Character.book_id == book_id)))


@router.put(
    "/books/{book_id}/characters/{character_id}", response_model=CharacterResponse
)
def update_character(
    book_id: str, character_id: str, payload: CharacterUpdate, db: Db
) -> Character:
    character = db.scalar(
        select(Character).where(
            Character.book_id == book_id, Character.character_id == character_id
        )
    )
    if not character:
        raise HTTPException(404, "角色不存在")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(character, key, value)
    db.commit()
    db.refresh(character)
    return character


@router.get("/books/{book_id}/segments", response_model=list[SegmentResponse])
def list_segments(
    book_id: str,
    db: Db,
    chapter_id: str | None = None,
    review_required: bool | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=5000),
) -> list[Segment]:
    query = select(Segment).where(Segment.book_id == book_id)
    if chapter_id:
        query = query.join(Chapter).where(Chapter.chapter_id == chapter_id)
    if review_required is not None:
        query = query.where(Segment.review_required == review_required)
    return list(db.scalars(query.order_by(Segment.sequence).offset(offset).limit(limit)))


def _unique_segment(db: Session, segment_id: str, book_id: str | None) -> Segment:
    query = select(Segment).where(Segment.segment_id == segment_id)
    if book_id:
        query = query.where(Segment.book_id == book_id)
    rows = list(db.scalars(query.limit(2)))
    if not rows:
        raise HTTPException(404, "句子不存在")
    if len(rows) > 1:
        raise HTTPException(409, "segment_id 在多本书中重复，请提供 book_id")
    return rows[0]


@router.put("/segments/{segment_id}", response_model=SegmentResponse)
def update_segment(
    segment_id: str,
    payload: SegmentUpdate,
    db: Db,
    book_id: str | None = Query(None),
) -> Segment:
    segment = _unique_segment(db, segment_id, book_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(segment, key, value)
    db.commit()
    db.refresh(segment)
    return segment


@router.post("/segments/{segment_id}/generate", response_model=JobResponse, status_code=202)
def generate_segment(
    segment_id: str,
    payload: GenerateRequest,
    db: Db,
    worker: Worker,
    book_id: str | None = Query(None),
) -> GenerationJob:
    segment = _unique_segment(db, segment_id, book_id)
    if not db.get(VoiceProfile, payload.voice_profile_id):
        raise HTTPException(404, "Voice Profile 不存在")
    return worker.enqueue(
        job_type="generate_segment",
        book_id=segment.book_id,
        payload={"segment_db_id": segment.id, **payload.model_dump()},
    )


@router.post("/books/{book_id}/generate", response_model=JobResponse, status_code=202)
def generate_book(
    book_id: str, payload: BookGenerateRequest, db: Db, worker: Worker
) -> GenerationJob:
    if not db.get(Book, book_id) or not db.get(VoiceProfile, payload.voice_profile_id):
        raise HTTPException(404, "书籍或 Voice Profile 不存在")
    return worker.enqueue(job_type="generate_book", book_id=book_id, payload=payload.model_dump())


@router.post("/books/{book_id}/export", response_model=JobResponse, status_code=202)
def export_book(book_id: str, payload: ExportRequest, db: Db, worker: Worker) -> GenerationJob:
    if not db.get(Book, book_id):
        raise HTTPException(404, "书籍不存在")
    return worker.enqueue(job_type="export_book", book_id=book_id, payload=payload.model_dump())


@router.get("/books/{book_id}/export/preflight")
def export_preflight(book_id: str, db: Db) -> dict[str, object]:
    if not db.get(Book, book_id):
        raise HTTPException(404, "书籍不存在")
    return PackageService().preflight(db, book_id)


@router.post("/voice-profiles", response_model=VoiceProfileResponse, status_code=201)
def create_voice_profile(payload: VoiceProfileCreate, db: Db) -> VoiceProfile:
    profile = VoiceService().create_profile(db, payload)
    db.commit()
    return db.scalar(
        select(VoiceProfile)
        .options(selectinload(VoiceProfile.samples))
        .where(VoiceProfile.id == profile.id)
    )  # type: ignore[return-value]


@router.get("/voice-profiles", response_model=list[VoiceProfileResponse])
def list_voice_profiles(db: Db) -> list[VoiceProfile]:
    return list(
        db.scalars(
            select(VoiceProfile)
            .options(selectinload(VoiceProfile.samples))
            .order_by(VoiceProfile.created_at.desc())
        )
    )


def _copy_voice_upload_to_temporary(audio: UploadFile) -> Path:
    if not audio.filename:
        raise HTTPException(400, "声音样本缺少文件名")
    suffix = Path(audio.filename).suffix.lower()
    if suffix not in SUPPORTED_VOICE_SAMPLE_SUFFIXES:
        raise HTTPException(400, "只支持 WAV、MP3、FLAC、M4A、MP4、MKV")

    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
            temporary = Path(handle.name)
            total = 0
            limit = get_settings().max_upload_mb * 1024 * 1024
            while chunk := audio.file.read(1024 * 1024):
                total += len(chunk)
                if total > limit:
                    raise HTTPException(413, "声音样本超过上传大小限制")
                handle.write(chunk)
        return temporary
    except Exception:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


@router.post(
    "/voice-profiles/import",
    response_model=VoiceProfileResponse,
    status_code=201,
)
def import_voice_profile_with_sample(
    db: Db,
    audio: Annotated[UploadFile, File()],
    display_name: Annotated[str, Form()],
    reference_transcript: Annotated[str, Form()],
    language: Annotated[str, Form()] = "zh-CN",
    emotion: Annotated[str, Form()] = "neutral",
    authorization_confirmed: Annotated[bool, Form()] = False,
    authorization_note: Annotated[str | None, Form()] = None,
) -> VoiceProfile:
    name = display_name.strip()
    if not name:
        raise HTTPException(422, "声音名称不能为空")
    payload = VoiceProfileCreate(
        character_name=name,
        display_name=name,
        language=language,
        source_type="authorized_audio",
        authorization_confirmed=authorization_confirmed,
        authorization_note=authorization_note,
        tts_provider="cosyvoice2",
        model_version="local",
    )
    temporary = _copy_voice_upload_to_temporary(audio)
    service = VoiceService()
    profile: VoiceProfile | None = None
    try:
        profile = service.create_profile_with_sample(
            db,
            payload=payload,
            source=temporary,
            original_filename=audio.filename or "voice.wav",
            reference_transcript=reference_transcript,
            language=language,
            emotion=emotion,
            authorization_confirmed=authorization_confirmed,
            authorization_note=authorization_note,
        )
        try:
            db.commit()
        except Exception:
            db.rollback()
            service.remove_profile_storage(profile.id)
            raise
        loaded = db.scalar(
            select(VoiceProfile)
            .options(selectinload(VoiceProfile.samples))
            .where(VoiceProfile.id == profile.id)
        )
        if loaded is None:
            raise RuntimeError("声音档案创建后无法重新读取")
        return loaded
    finally:
        temporary.unlink(missing_ok=True)


@router.post(
    "/voice-profiles/{voice_profile_id}/samples",
    response_model=VoiceSampleResponse,
    status_code=201,
)
def import_voice_sample(
    voice_profile_id: str,
    db: Db,
    audio: Annotated[UploadFile, File()],
    reference_transcript: Annotated[str, Form()],
    language: Annotated[str, Form()] = "zh-CN",
    emotion: Annotated[str, Form()] = "neutral",
    authorization_confirmed: Annotated[bool, Form()] = False,
    authorization_note: Annotated[str | None, Form()] = None,
) -> VoiceSample:
    if not db.get(VoiceProfile, voice_profile_id):
        raise HTTPException(404, "Voice Profile 不存在")
    temporary = _copy_voice_upload_to_temporary(audio)
    try:
        sample = VoiceService().import_sample(
            db,
            voice_profile_id=voice_profile_id,
            source=temporary,
            original_filename=audio.filename or "voice.wav",
            reference_transcript=reference_transcript,
            language=language,
            emotion=emotion,
            authorization_confirmed=authorization_confirmed,
            authorization_note=authorization_note,
        )
        db.commit()
        db.refresh(sample)
        return sample
    finally:
        temporary.unlink(missing_ok=True)


@router.get(
    "/voice-profiles/{voice_profile_id}/samples",
    response_model=list[VoiceSampleResponse],
)
def list_voice_samples(voice_profile_id: str, db: Db) -> list[VoiceSample]:
    if not db.get(VoiceProfile, voice_profile_id):
        raise HTTPException(404, "Voice Profile 不存在")
    return list(
        db.scalars(
            select(VoiceSample)
            .where(VoiceSample.voice_profile_id == voice_profile_id)
            .order_by(VoiceSample.id)
        )
    )


@router.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: str, db: Db) -> GenerationJob:
    job = db.get(GenerationJob, job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    return job


def _job_action(job: GenerationJob | None) -> GenerationJob:
    if not job:
        raise HTTPException(404, "任务不存在")
    return job


@router.post("/jobs/{job_id}/pause", response_model=JobResponse)
def pause_job(job_id: str, worker: Worker) -> GenerationJob:
    return _job_action(worker.pause(job_id))


@router.post("/jobs/{job_id}/resume", response_model=JobResponse)
def resume_job(job_id: str, worker: Worker) -> GenerationJob:
    return _job_action(worker.resume(job_id))


@router.post("/jobs/{job_id}/cancel", response_model=JobResponse)
def cancel_job(job_id: str, worker: Worker) -> GenerationJob:
    return _job_action(worker.cancel(job_id))


@router.post("/jobs/{job_id}/retry", response_model=JobResponse)
def retry_job(job_id: str, worker: Worker) -> GenerationJob:
    return _job_action(worker.retry(job_id))


@router.get("/providers/status")
def provider_status() -> dict[str, object]:
    return {"active_tts": registry.settings.tts_provider, "providers": registry.statuses()}


@router.get("/audio/{clip_id}")
def get_audio(clip_id: str, db: Db) -> FileResponse:
    clip = db.get(AudioClip, clip_id)
    if not clip or not Path(clip.path).is_file():
        raise HTTPException(404, "音频不存在")
    return FileResponse(clip.path, media_type="audio/wav", filename=Path(clip.path).name)


@router.get("/exports/{export_id}/download")
def download_export(export_id: str, db: Db) -> FileResponse:
    package = db.get(ExportPackage, export_id)
    if not package or not Path(package.path).is_file():
        raise HTTPException(404, "导出包不存在")
    return FileResponse(package.path, filename=Path(package.path).name)
