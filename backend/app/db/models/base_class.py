from app.db.base import Base
from app.db.models.organization import Organization  # Phase 1 — tenant root (must be first)
from app.db.models.user import User
from app.db.models.client import Client
from app.db.models.case import Case, CaseNote
from app.db.models.document import Document
from app.db.models.tag import Tag
from app.db.models.summary import Summary
from app.db.models.audit_log import AuditLog
from app.db.models.document_metadata import DocumentMetadata
from app.db.models.document_processing_log import DocumentProcessingLog
from app.db.models.ai_usage_event import AIUsageEvent
from app.db.models.legal_workflow import (
    CourtBundle,
    CourtBundleItem,
    LegalArtifact,
    LegalDraft,
    LegalWorkflow,
    LegalWorkflowStep,
    WorkflowEvent,
)

# This file imports all models so they are registered with SQLAlchemy's
# declarative Base.metadata. This enables Alembic autogenerate and string-based
# relationship() resolution to work correctly.
from app.db.models.identity import UserIdentity  # noqa: F401,E402
from app.db.models.legal_source import LegalSource, LegalSourceSection  # noqa: F401,E402
