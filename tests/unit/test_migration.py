from __future__ import annotations

import os
import subprocess
from pathlib import Path

from sqlalchemy import create_engine, inspect


def test_alembic_upgrade_creates_all_required_tables(tmp_path: Path) -> None:
    database = tmp_path / "migration.db"
    env = os.environ.copy()
    env["NVS_DATABASE_URL"] = f"sqlite:///{database}"
    project = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [str(project / ".venv" / "bin" / "alembic"), "upgrade", "head"],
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

