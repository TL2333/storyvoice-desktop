"""add offline voice sample metadata

Revision ID: 7d4a6b8c9e10
Revises: 2cb9dcda1012
Create Date: 2026-07-15 00:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "7d4a6b8c9e10"
down_revision: Union[str, Sequence[str], None] = "2cb9dcda1012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "voice_samples",
        sa.Column("source_filename", sa.String(length=500), nullable=False, server_default=""),
    )
    op.add_column(
        "voice_samples",
        sa.Column("source_sha256", sa.String(length=64), nullable=False, server_default=""),
    )
    op.add_column(
        "voice_samples",
        sa.Column("processed_path", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "voice_samples",
        sa.Column("reference_transcript", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "voice_samples",
        sa.Column("language", sa.String(length=30), nullable=False, server_default="zh-CN"),
    )
    op.add_column("voice_samples", sa.Column("sample_rate", sa.Integer(), nullable=True))
    op.add_column(
        "voice_samples",
        sa.Column(
            "authorization_confirmed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column("voice_samples", sa.Column("authorization_note", sa.Text(), nullable=True))
    op.add_column(
        "voice_samples",
        sa.Column("qc_status", sa.String(length=30), nullable=False, server_default="PENDING"),
    )


def downgrade() -> None:
    op.drop_column("voice_samples", "qc_status")
    op.drop_column("voice_samples", "authorization_note")
    op.drop_column("voice_samples", "authorization_confirmed")
    op.drop_column("voice_samples", "sample_rate")
    op.drop_column("voice_samples", "language")
    op.drop_column("voice_samples", "reference_transcript")
    op.drop_column("voice_samples", "processed_path")
    op.drop_column("voice_samples", "source_sha256")
    op.drop_column("voice_samples", "source_filename")
