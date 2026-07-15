from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, inspect

from backend.config import get_settings
from backend.database import migrate


def test_alembic_upgrade_creates_all_required_tables(tmp_path: Path) -> None:
    database = tmp_path / "migration.db"
    env = os.environ.copy()
    env["NVS_DATABASE_URL"] = f"sqlite:///{database}"
    project = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    tables = set(inspect(create_engine(f"sqlite:///{database}")).get_table_names())
    required = {
        "books", "chapters", "segments", "characters", "character_aliases",
        "voice_profiles", "voice_samples", "voice_models", "segment_analysis",
        "audio_clips", "alignments", "generation_jobs", "job_steps",
        "pronunciation_entries", "export_packages", "app_settings",
    }
    assert required <= tables


def test_sidecar_migration_creates_fresh_runtime_directories(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    app_root = tmp_path / "LocalAppData" / "StoryVoice"
    database = app_root / "database" / "storyvoice.db"
    monkeypatch.setenv("NVS_DATABASE_URL", f"sqlite:///{database}")
    monkeypatch.setenv("NVS_WORKSPACE_ROOT", str(app_root / "workspace"))
    monkeypatch.setenv("NVS_VOICEBANK_ROOT", str(app_root / "voicebank"))
    get_settings.cache_clear()
    try:
        migrate.upgrade_database()

        assert database.is_file()
        assert (app_root / "workspace").is_dir()
        assert (app_root / "voicebank").is_dir()
    finally:
        get_settings.cache_clear()
