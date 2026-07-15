from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy.orm import Session, sessionmaker

import backend.workers.persistent as persistent_module
from backend.database.models import GenerationJob, JobState
from backend.workers.persistent import PersistentJobWorker


def _patch_worker_database(monkeypatch, db: Session) -> sessionmaker:
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)

    @contextmanager
    def scope():
        session = factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    monkeypatch.setattr(persistent_module, "SessionLocal", factory)
    monkeypatch.setattr(persistent_module, "session_scope", scope)
    return factory


def test_interrupted_running_job_is_requeued(db: Session, monkeypatch) -> None:
    factory = _patch_worker_database(monkeypatch, db)
    job = GenerationJob(job_type="noop", status=JobState.RUNNING.value, payload_json={})
    db.add(job)
    db.commit()
    worker = PersistentJobWorker()
    monkeypatch.setattr(worker, "_run", lambda: None)
    worker.start()
    worker.stop()
    with factory() as check:
        recovered = check.get(GenerationJob, job.id)
        assert recovered is not None
        assert recovered.status == JobState.QUEUED.value


def test_failed_job_can_retry_without_recreating_job(db: Session, monkeypatch) -> None:
    factory = _patch_worker_database(monkeypatch, db)
    job = GenerationJob(job_type="generate_segment", status=JobState.FAILED.value, payload_json={})
    db.add(job)
    db.commit()
    worker = PersistentJobWorker()
    retried = worker.retry(job.id)
    assert retried is not None and retried.id == job.id
    with factory() as check:
        updated = check.get(GenerationJob, job.id)
        assert updated is not None
        assert updated.status == JobState.QUEUED.value
        assert updated.retry_count == 1

