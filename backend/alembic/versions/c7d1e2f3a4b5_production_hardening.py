"""production hardening: storage keys, processing reliability, deadline review state,
tenant id on chunks, user lifecycle fields, encrypted secrets, missing indexes

Revision ID: c7d1e2f3a4b5
Revises: b1c2d3e4f5a7
Create Date: 2026-11-27
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c7d1e2f3a4b5"
down_revision: Union[str, None] = "b1c2d3e4f5a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── users: lifecycle / compliance ────────────────────────────────────
    op.add_column("users", sa.Column("terms_accepted_at", sa.DateTime(), nullable=True))
    op.add_column("users", sa.Column("terms_version", sa.String(length=32), nullable=True))
    op.add_column("users", sa.Column("last_login_at", sa.DateTime(), nullable=True))
    op.add_column("users", sa.Column("password_changed_at", sa.DateTime(), nullable=True))
    op.add_column("users", sa.Column("deactivated_at", sa.DateTime(), nullable=True))
    # Encrypted values are longer than the plaintext.
    op.alter_column("users", "google_access_token", type_=sa.Text(), existing_nullable=True)
    op.alter_column("users", "google_refresh_token", type_=sa.Text(), existing_nullable=True)
    op.alter_column("email_configs", "webhook_secret", type_=sa.Text(), existing_nullable=True)
    op.alter_column("email_configs", "encrypted_password", type_=sa.Text(), existing_nullable=True)
    # Case-insensitive email uniqueness (login normalizes to lower case).
    op.execute("CREATE INDEX IF NOT EXISTS ix_users_email_lower ON users (lower(email))")

    # ── documents: storage key + reliability ─────────────────────────────
    op.add_column("documents", sa.Column("storage_key", sa.String(length=1024), nullable=True))
    op.add_column("documents", sa.Column("content_sha256", sa.String(length=64), nullable=True))
    op.add_column("documents", sa.Column("file_size_bytes", sa.Integer(), nullable=True))
    op.add_column("documents", sa.Column("failure_reason", sa.Text(), nullable=True))
    op.add_column(
        "documents",
        sa.Column("processing_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("documents", sa.Column("processing_run_id", sa.String(length=36), nullable=True))
    op.add_column("documents", sa.Column("last_heartbeat_at", sa.DateTime(), nullable=True))
    op.create_index("ix_documents_org_sha256", "documents", ["organization_id", "content_sha256"])
    op.create_index("ix_documents_status_heartbeat", "documents", ["processing_status", "last_heartbeat_at"])

    op.create_table(
        "storage_deletions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("storage_key", sa.String(length=1024), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_storage_deletions_organization_id", "storage_deletions", ["organization_id"])

    # ── document_chunks: tenant id, embedding model, idempotency ────────
    op.add_column("document_chunks", sa.Column("organization_id", sa.Integer(), nullable=True))
    op.add_column("document_chunks", sa.Column("embedding_model", sa.String(length=120), nullable=True))
    op.create_foreign_key(
        "fk_document_chunks_organization_id",
        "document_chunks",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.execute(
        """
        UPDATE document_chunks c
        SET organization_id = d.organization_id
        FROM documents d
        WHERE c.document_id = d.id AND c.organization_id IS NULL
        """
    )
    # Earlier non-idempotent retries could insert duplicate chunks; keep the newest.
    op.execute(
        """
        DELETE FROM document_chunks c
        USING document_chunks newer
        WHERE c.document_id = newer.document_id
          AND c.chunk_index = newer.chunk_index
          AND c.id < newer.id
        """
    )
    op.execute("DROP INDEX IF EXISTS ix_document_chunks_doc_chunk")
    op.create_unique_constraint("uq_document_chunks_doc_chunk", "document_chunks", ["document_id", "chunk_index"])
    op.create_index("ix_document_chunks_org", "document_chunks", ["organization_id"])

    # ── deadlines: review state + timezone-aware date ───────────────────
    op.execute(
        "ALTER TABLE deadlines ALTER COLUMN deadline_date TYPE TIMESTAMP WITH TIME ZONE "
        "USING deadline_date AT TIME ZONE 'UTC'"
    )
    op.add_column(
        "deadlines",
        sa.Column("status", sa.String(length=16), nullable=False, server_default="confirmed"),
    )
    op.add_column(
        "deadlines",
        sa.Column("source", sa.String(length=16), nullable=False, server_default="manual"),
    )
    op.add_column("deadlines", sa.Column("confirmed_by_id", sa.Integer(), nullable=True))
    op.add_column("deadlines", sa.Column("confirmed_at", sa.DateTime(), nullable=True))
    op.add_column("deadlines", sa.Column("alert_window_days", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_deadlines_confirmed_by_id", "deadlines", "users", ["confirmed_by_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_deadlines_status", "deadlines", ["status"])
    # Machine-extracted deadlines (no human creator) become suggestions awaiting review.
    op.execute(
        """
        UPDATE deadlines
        SET status = 'suggested', source = 'ai'
        WHERE created_by_id IS NULL AND document_id IS NOT NULL
        """
    )

    # ── audit history must survive user removal ──────────────────────────
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS audit_logs_user_id_fkey")
    op.create_foreign_key(
        "audit_logs_user_id_fkey", "audit_logs", "users", ["user_id"], ["id"], ondelete="SET NULL"
    )

    # ── missing indexes on hot foreign keys ──────────────────────────────
    for name, table, column in (
        ("ix_cases_organization_id", "cases", "organization_id"),
        ("ix_case_notes_case_id", "case_notes", "case_id"),
        ("ix_users_organization_id", "users", "organization_id"),
        ("ix_email_configs_user_id", "email_configs", "user_id"),
        ("ix_email_messages_email_config_id", "email_messages", "email_config_id"),
        ("ix_documents_content_sha256", "documents", "content_sha256"),
        # Declared on the Notification model but never created by an earlier migration.
        ("ix_notifications_user_id_id", "notifications", "user_id, id"),
    ):
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({column})")


def downgrade() -> None:
    for name in (
        "ix_notifications_user_id_id",
        "ix_documents_content_sha256",
        "ix_email_messages_email_config_id",
        "ix_email_configs_user_id",
        "ix_users_organization_id",
        "ix_case_notes_case_id",
        "ix_cases_organization_id",
        "ix_users_email_lower",
    ):
        op.execute(f"DROP INDEX IF EXISTS {name}")

    op.drop_index("ix_deadlines_status", table_name="deadlines")
    op.drop_constraint("fk_deadlines_confirmed_by_id", "deadlines", type_="foreignkey")
    op.drop_column("deadlines", "alert_window_days")
    op.drop_column("deadlines", "confirmed_at")
    op.drop_column("deadlines", "confirmed_by_id")
    op.drop_column("deadlines", "source")
    op.drop_column("deadlines", "status")
    op.execute(
        "ALTER TABLE deadlines ALTER COLUMN deadline_date TYPE TIMESTAMP WITHOUT TIME ZONE "
        "USING deadline_date AT TIME ZONE 'UTC'"
    )

    op.drop_index("ix_document_chunks_org", table_name="document_chunks")
    op.drop_constraint("uq_document_chunks_doc_chunk", "document_chunks", type_="unique")
    op.create_index("ix_document_chunks_doc_chunk", "document_chunks", ["document_id", "chunk_index"])
    op.drop_constraint("fk_document_chunks_organization_id", "document_chunks", type_="foreignkey")
    op.drop_column("document_chunks", "embedding_model")
    op.drop_column("document_chunks", "organization_id")

    op.drop_index("ix_storage_deletions_organization_id", table_name="storage_deletions")
    op.drop_table("storage_deletions")

    op.drop_index("ix_documents_status_heartbeat", table_name="documents")
    op.drop_index("ix_documents_org_sha256", table_name="documents")
    for column in (
        "last_heartbeat_at",
        "processing_run_id",
        "processing_attempts",
        "failure_reason",
        "file_size_bytes",
        "content_sha256",
        "storage_key",
    ):
        op.drop_column("documents", column)

    for column in ("deactivated_at", "password_changed_at", "last_login_at", "terms_version", "terms_accepted_at"):
        op.drop_column("users", column)
