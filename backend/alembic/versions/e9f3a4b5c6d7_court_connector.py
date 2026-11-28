"""נט המשפט connectivity: Connector tokens, court case links, synced court documents

Revision ID: e9f3a4b5c6d7
Revises: d8e2f3a4b5c6
Create Date: 2026-11-28
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e9f3a4b5c6d7"
down_revision = "d8e2f3a4b5c6"
branch_labels = None
depends_on = None

_TABLES = ("connector_tokens", "court_case_links", "court_documents")


def upgrade() -> None:
    op.create_table(
        "connector_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pairing_code_hash", sa.String(length=64), nullable=True),
        sa.Column("pairing_expires_at", sa.DateTime(), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=True),
        sa.Column("device_label", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("paired_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_connector_tokens_organization_id", "connector_tokens", ["organization_id"])
    op.create_index("ix_connector_tokens_user_id", "connector_tokens", ["user_id"])
    op.create_index("ix_connector_tokens_pairing_code_hash", "connector_tokens", ["pairing_code_hash"])

    op.create_table(
        "court_case_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="SET NULL"), nullable=True),
        sa.Column("case_number", sa.String(length=64), nullable=False),
        sa.Column("court", sa.String(length=160), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=True),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("organization_id", "case_number", name="uq_court_case_link_org_number"),
    )
    op.create_index("ix_court_case_links_organization_id", "court_case_links", ["organization_id"])
    op.create_index("ix_court_case_links_case_id", "court_case_links", ["case_id"])

    op.create_table(
        "court_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("case_number", sa.String(length=64), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=True),
        sa.Column("kind", sa.String(length=60), nullable=True),
        sa.Column("filed_at", sa.DateTime(), nullable=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("documents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("organization_id", "external_id", name="uq_court_document_org_external"),
    )
    op.create_index("ix_court_documents_organization_id", "court_documents", ["organization_id"])
    op.create_index("ix_court_documents_org_case_number", "court_documents", ["organization_id", "case_number"])

    # Same tenant isolation as the other firm tables (see app/db/rls.py).
    ctx = "coalesce(current_setting('app.org_id', true), '')"
    predicate = f"({ctx} = '' OR organization_id = NULLIF({ctx}, '')::integer)"
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING {predicate} WITH CHECK {predicate}")


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    op.drop_table("court_documents")
    op.drop_table("court_case_links")
    op.drop_table("connector_tokens")
