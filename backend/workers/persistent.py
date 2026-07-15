from __future__ import annotations

import threading
import time
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from backend.database.models import (
    GenerationJob,
    JobState,
    JobStep,
    Segment,
    VoiceProfile,
)
from backend.database.session import SessionLocal, session_scope
from backend.providers.base import ProviderError
from backend.services.analysis_service import AnalysisService
from backend.services.generation_service import GenerationService
from backend.services.package_service import PackageService


logger = logging.getLogger("novel_voice_studio.worker")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JobControl(RuntimeError):
    pass


class PersistentJobWorker:
    """Single-process persistent queue; intended for exactly one GPU worker."""

    def __init__(self, poll_interval: float = 0.25) -> None:
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        with session_scope() as db:
            db.execute(
                update(GenerationJob)
                .where(GenerationJob.status == JobState.RUNNING.value)
                .values(status=JobState.QUEUED.value, error_message="应用重启后自动恢复")
            )
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="nvs-gpu-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)

    def enqueue(
        self,
        *,
        job_type: str,
        book_id: str | None,
        payload: dict[str, Any],
    ) -> GenerationJob:
        with session_scope() as db:
            job = GenerationJob(job_type=job_type, book_id=book_id, payload_json=payload)
            db.add(job)
            db.flush()
            job_id = job.id
        self._wake.set()
        with SessionLocal() as db:
            return db.get(GenerationJob, job_id)  # type: ignore[return-value]

    def pause(self, job_id: str) -> GenerationJob | None:
        with session_scope() as db:
            job = db.get(GenerationJob, job_id)
            if not job:
                return None
            if job.status == JobState.QUEUED.value:
                job.status = JobState.PAUSED.value
            elif job.status == JobState.RUNNING.value:
                job.pause_requested = True
            return job

    def resume(self, job_id: str) -> GenerationJob | None:
        with session_scope() as db:
            job = db.get(GenerationJob, job_id)
            if not job:
                return None
            if job.status == JobState.PAUSED.value or job.pause_requested:
                job.pause_requested = False
                job.status = JobState.QUEUED.value
            result = job
        self._wake.set()
        return result

    def cancel(self, job_id: str) -> GenerationJob | None:
        with session_scope() as db:
            job = db.get(GenerationJob, job_id)
            if not job:
                return None
            if job.status == JobState.QUEUED.value or (
                job.status == JobState.PAUSED.value and job.started_at is None
            ):
                job.status = JobState.CANCELLED.value
                job.finished_at = utcnow()
            elif job.status in {JobState.RUNNING.value, JobState.PAUSED.value}:
                job.cancel_requested = True
                job.pause_requested = False
                job.status = JobState.RUNNING.value
            return job

    def retry(self, job_id: str) -> GenerationJob | None:
        with session_scope() as db:
            job = db.get(GenerationJob, job_id)
            if not job:
                return None
            if job.status not in {JobState.FAILED.value, JobState.CANCELLED.value}:
                raise ValueError("仅失败或取消的任务可以重试")
            if job.retry_count >= job.max_retries:
                raise ValueError("任务已达到最大重试次数")
            job.status = JobState.QUEUED.value
            job.retry_count += 1
            job.error_message = None
            job.cancel_requested = False
            job.pause_requested = False
            job.finished_at = None
            result = job
        self._wake.set()
        return result

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                processed = self._process_next()
            except Exception:
                logger.exception("Worker loop failed")
                processed = False
            if not processed:
                self._wake.wait(self.poll_interval)
                self._wake.clear()

    def _process_next(self) -> bool:
        with SessionLocal() as db:
            job = db.scalar(
                select(GenerationJob)
                .where(GenerationJob.status == JobState.QUEUED.value)
                .order_by(GenerationJob.created_at)
                .limit(1)
            )
            if not job:
                return False
            job.status = JobState.RUNNING.value
            job.started_at = utcnow()
            job.error_message = None
            step = JobStep(
                job_id=job.id,
                stage=job.job_type,
                status=JobState.RUNNING.value,
                input_json=job.payload_json,
                started_at=utcnow(),
            )
            if job.job_type == "analyze_book":
                step.provider = "mock_rule_based"
                step.model_name = "rule-based"
                step.model_version = "1.0"
            elif job.job_type == "export_book":
                step.provider = "nvaudio_v1"
                step.model_name = "novel-voice-package"
                step.model_version = "1.0"
            elif job.payload_json.get("voice_profile_id"):
                profile = db.get(VoiceProfile, job.payload_json["voice_profile_id"])
                if profile:
                    step.provider = profile.tts_provider
                    step.model_name = (
                        "CosyVoice2-0.5B"
                        if profile.tts_provider == "cosyvoice2"
                        else "deterministic-sine"
                    )
                    step.model_version = profile.model_version
            db.add(step)
            db.commit()
            logger.info("Job %s (%s) started", job.id, job.job_type)
            started = time.monotonic()
            try:
                result = self._dispatch(db, job)
                db.refresh(job)
                if job.cancel_requested:
                    raise JobControl("任务已取消")
                job.status = JobState.COMPLETED.value
                job.progress = 1.0
                job.result_json = result
                step.status = JobState.COMPLETED.value
                step.output_json = result
                peaks: list[float] = []
                if isinstance(result.get("gpu_peak_mb"), (int, float)):
                    peaks.append(float(result["gpu_peak_mb"]))
                for chapter in result.get("chapters", []):
                    if isinstance(chapter, dict) and isinstance(
                        chapter.get("gpu_peak_mb"), (int, float)
                    ):
                        peaks.append(float(chapter["gpu_peak_mb"]))
                step.gpu_peak_mb = max(peaks, default=None)
            except JobControl as exc:
                job.status = JobState.CANCELLED.value
                job.error_message = str(exc)
                step.status = JobState.CANCELLED.value
                step.error_message = str(exc)
            except (ProviderError, ValueError, OSError) as exc:
                job.status = JobState.FAILED.value
                job.error_message = str(exc)
                step.status = JobState.FAILED.value
                step.error_message = str(exc)
                if isinstance(exc, ProviderError):
                    step.output_json = {"error_code": exc.code, "retryable": exc.retryable}
                logger.warning("Job %s failed: %s", job.id, exc)
            except Exception as exc:
                job.status = JobState.FAILED.value
                job.error_message = f"{type(exc).__name__}: {exc}"
                step.status = JobState.FAILED.value
                step.error_message = job.error_message
                logger.exception("Job %s crashed", job.id)
            finally:
                finished = utcnow()
                job.finished_at = finished
                step.finished_at = finished
                step.duration_ms = round((time.monotonic() - started) * 1000)
                db.commit()
                logger.info("Job %s finished with %s", job.id, job.status)
            return True

    def _checkpoint(self, db: Any, job: GenerationJob, progress: float) -> None:
        db.refresh(job)
        if job.cancel_requested:
            raise JobControl("任务已取消")
        while job.pause_requested and not self._stop.is_set():
            job.status = JobState.PAUSED.value
            db.commit()
            time.sleep(0.2)
            db.refresh(job)
        if self._stop.is_set():
            raise JobControl("应用正在停止，任务将在下次启动时恢复")
        job.status = JobState.RUNNING.value
        job.progress = max(job.progress, min(progress, 0.99))
        db.commit()

    def _dispatch(self, db: Any, job: GenerationJob) -> dict[str, Any]:
        payload = job.payload_json
        callback = lambda value: self._checkpoint(db, job, value)
        if job.job_type == "analyze_book":
            result = AnalysisService().analyze(db, str(job.book_id))
            callback(0.99)
            return result
        if job.job_type == "generate_segment":
            segment = db.get(Segment, payload["segment_db_id"])
            profile = db.scalar(
                select(VoiceProfile)
                .options(selectinload(VoiceProfile.samples))
                .where(VoiceProfile.id == payload["voice_profile_id"])
            )
            if not segment or not profile:
                raise ValueError("句子或 Voice Profile 不存在")
            clip = GenerationService().generate_segment(
                db, segment, profile, force=bool(payload.get("force"))
            )
            callback(0.99)
            return {
                "audio_clip_id": clip.id,
                "path": clip.path,
                "duration_ms": clip.duration_ms,
                "gpu_peak_mb": clip.gpu_peak_mb,
            }
        if job.job_type == "generate_book":
            return GenerationService().generate_book(
                db,
                str(job.book_id),
                payload["voice_profile_id"],
                force=bool(payload.get("force")),
                progress=callback,
            )
        if job.job_type == "export_book":
            callback(0.1)
            result = PackageService().export(
                db, str(job.book_id), payload.get("package_type", "nvaudio")
            )
            callback(0.99)
            return result
        raise ValueError(f"不支持的任务类型: {job.job_type}")
