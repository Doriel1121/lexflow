"""MFA, linked identities, firm security/AI policy, legal corpus, row-level security

Revision ID: d8e2f3a4b5c6
Revises: c7d1e2f3a4b5
Create Date: 2026-11-27
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

from app.db.rls import disable_statements, enable_statements

revision: str = "d8e2f3a4b5c6"
down_revision: Union[str, None] = "c7d1e2f3a4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── MFA ──────────────────────────────────────────────────────────────
    op.add_column("users", sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("users", sa.Column("mfa_secret", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("mfa_pending_secret", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("mfa_recovery_codes", sa.JSON(), nullable=True))
    op.add_column("users", sa.Column("mfa_enabled_at", sa.DateTime(), nullable=True))

    # ── Firm policy ──────────────────────────────────────────────────────
    op.add_column("organizations", sa.Column("require_mfa", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column(
        "organizations",
        sa.Column("ai_processing_policy", sa.String(length=24), nullable=False, server_default="allowed"),
    )

    # ── Linked sign-in identities ────────────────────────────────────────
    op.create_table(
        "user_identities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("provider", "subject", name="uq_user_identities_provider_subject"),
    )
    op.create_index("ix_user_identities_user_id", "user_identities", ["user_id"])

    # ── Shared Israeli legal corpus ──────────────────────────────────────
    op.create_table(
        "legal_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("citation", sa.String(length=500), nullable=False),
        sa.Column("normalized_citation", sa.String(length=500), nullable=False),
        sa.Column("court", sa.String(length=120), nullable=True),
        sa.Column("decision_date", sa.Date(), nullable=True),
        sa.Column("url", sa.String(length=1000), nullable=True),
        sa.Column("license", sa.String(length=200), nullable=True),
        sa.Column("version_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("source_type", "normalized_citation", name="uq_legal_sources_type_citation"),
    )
    op.create_index("ix_legal_sources_normalized_citation", "legal_sources", ["normalized_citation"])
    op.create_table(
        "legal_source_sections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("legal_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("section_key", sa.String(length=50), nullable=False),
        sa.Column("heading", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(768), nullable=True),
        sa.Column("embedding_model", sa.String(length=120), nullable=True),
        sa.UniqueConstraint("source_id", "section_key", name="uq_legal_source_sections_key"),
    )
    op.create_index("ix_legal_source_sections_source_id", "legal_source_sections", ["source_id"])
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_legal_source_sections_embedding_hnsw "
        "ON legal_source_sections USING hnsw (embedding vector_cosine_ops)"
    )

    # ── Row-level security (defense in depth for tenant isolation) ───────
    for statement in enable_statements():
        op.execute(statement)


def downgrade() -> None:
    for statement in disable_statements():
        op.execute(statement)
    op.execute("DROP INDEX IF EXISTS ix_legal_source_sections_embedding_hnsw")
    op.drop_index("ix_legal_source_sections_source_id", table_name="legal_source_sections")
    op.drop_table("legal_source_sections")
    op.drop_index("ix_legal_sources_normalized_citation", table_name="legal_sources")
    op.drop_table("legal_sources")
    op.drop_index("ix_user_identities_user_id", table_name="user_identities")
    op.drop_table("user_identities")
    op.drop_column("organizations", "ai_processing_policy")
    op.drop_column("organizations", "require_mfa")
    for column in ("mfa_enabled_at", "mfa_recovery_codes", "mfa_pending_secret", "mfa_secret", "mfa_enabled"):
        op.drop_column("users", column)
