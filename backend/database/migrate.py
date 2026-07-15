from __future__ import annotations

from alembic import command
from alembic.config import Config

from backend.config import SOURCE_ROOT, get_settings


def upgrade_database() -> None:
    config = Config(str(SOURCE_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(SOURCE_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", get_settings().database_url)
    command.upgrade(config, "head")

