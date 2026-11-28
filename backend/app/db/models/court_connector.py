"""נט המשפט connectivity: Connector pairing, court case links and synced court documents.

The LexFlow Connector is a browser extension that works inside the lawyer's own logged-in
Net HaMishpat session (there is no public API, and login is personal: national
identification with an SMS code, or a smart card). LexFlow never holds court credentials:
the extension authenticates to LexFlow with a revocable token issued by pairing.
"""
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, Index
from sqlalchemy.dialects.postgresql import JSONB

from app.db.base import Base


class ConnectorToken(Base):
    """A paired Connector install. The token is shown once and stored as a SHA-256 hash;
    a pairing row first holds only a short-lived one-time code (also hashed)."""

    __tablename__ = "connector_tokens"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    pairing_code_hash = Column(String(64), nullable=True, index=True)
    pairing_expires_at = Column(DateTime, nullable=True)
    token_hash = Column(String(64), nullable=True, unique=True)
    device_label = Column(String(120), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    paired_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)


class CourtCaseLink(Base):
    """A court case number (e.g. 'ת"א 34567-08-26') known to the firm, optionally linked to
    a LexFlow case. Documents and events carrying that number route to the case."""

    __tablename__ = "court_case_links"
    __table_args__ = (UniqueConstraint("organization_id", "case_number", name="uq_court_case_link_org_number"),)

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    case_id = Column(Integer, ForeignKey("cases.id", ondelete="SET NULL"), nullable=True, index=True)
    case_number = Column(String(64), nullable=False)  # normalised (israeli_entities.normalize_case_number)
    court = Column(String(160), nullable=True)
    title = Column(String(300), nullable=True)
    source = Column(String(20), nullable=False, default="manual")  # manual | document | connector | email
    details = Column(JSONB, nullable=True)  # parties, judge, status as last synced
    last_synced_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class CourtDocument(Base):
    """A document seen in Net HaMishpat (by the Connector) and the LexFlow document it became.
    `external_id` is the court system's own identifier, so re-syncs never duplicate."""

    __tablename__ = "court_documents"
    __table_args__ = (
        UniqueConstraint("organization_id", "external_id", name="uq_court_document_org_external"),
        Index("ix_court_documents_org_case_number", "organization_id", "case_number"),
    )

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    case_number = Column(String(64), nullable=False)
    external_id = Column(String(200), nullable=False)
    title = Column(String(300), nullable=True)
    kind = Column(String(60), nullable=True)  # החלטה | בקשה | כתב טענות | פרוטוקול | ...
    filed_at = Column(DateTime, nullable=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
