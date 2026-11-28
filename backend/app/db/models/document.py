import enum
from datetime import datetime
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Float, Table, JSON, Enum, Index, UniqueConstraint, text
from pgvector.sqlalchemy import Vector
from sqlalchemy.orm import relationship
# Using pgvector extension for Postgres (already installed in DB image)
from app.db.base import Base

# Many-to-many relationship for Document and Tag
document_tag_association = Table(
    "document_tag_association",
    Base.metadata,
    Column("document_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
)

class DocumentProcessingStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"

class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_org_created_id", "organization_id", text("created_at DESC"), text("id DESC")),
        Index("ix_documents_user_created_id", "uploaded_by_user_id", text("created_at DESC"), text("id DESC")),
        Index("ix_documents_case_created_id", "case_id", text("created_at DESC"), text("id DESC")),
        Index("ix_documents_org_sha256", "organization_id", "content_sha256"),
        Index("ix_documents_status_heartbeat", "processing_status", "last_heartbeat_at"),
    )


    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String, nullable=False)
    # Internal, non-public reference (``storage://backend/key``) kept for legacy rows.
    # Never returned to clients; files are served via short-lived signed URLs.
    s3_url = Column(String, nullable=False)
    # Tenant-prefixed object key (org/{org_id}/docs/{uuid}/{name}); source of truth for new uploads.
    storage_key = Column(String(1024), nullable=True)
    content_sha256 = Column(String(64), nullable=True)
    file_size_bytes = Column(Integer, nullable=True)
    case_id = Column(Integer, ForeignKey("cases.id"), nullable=True)
    uploaded_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    content = Column(Text, nullable=True) # Extracted text from OCR
    classification = Column(String, nullable=True) # Type of document (e.g., Contract, Ruling)
    language = Column(String, nullable=True) # e.g., 'he', 'en'
    page_count = Column(Integer, default=0) # Number of pages in document

    # Email auto-ingestion provenance
    ingestion_method = Column(String(20), default="manual")  # "manual" | "email_inbound"
    email_from = Column(String(255), nullable=True)
    email_subject = Column(String(512), nullable=True)
    email_received_at = Column(DateTime, nullable=True)
    
    # NEW: Processing Status & Embeddings
    processing_status = Column(
        Enum(
            DocumentProcessingStatus,
            name="documentprocessingstatus",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        default=DocumentProcessingStatus.PENDING,
    )
    processing_stage = Column(String(50), default="uploaded")
    processing_progress = Column(Float, default=0.0)
    processed_chunks = Column(Integer, default=0)
    total_chunks = Column(Integer, default=0)
    embedding_failed_count = Column(Integer, default=0)
    ai_health = Column(JSON, nullable=True)  # e.g. {"analysis": "ok", "embedding": "partial"}

    # Reliability: every run claims the document with a new run id; the reaper uses the
    # heartbeat to requeue documents whose worker died, up to a bounded number of attempts.
    failure_reason = Column(Text, nullable=True)
    processing_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    processing_run_id = Column(String(36), nullable=True)
    last_heartbeat_at = Column(DateTime, nullable=True)

    # Deprecated JSON placeholder. We are moving to the structured DocumentChunk model
    # embeddings = Column(JSON, nullable=True) 

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    case = relationship("Case", back_populates="documents")
    uploaded_by = relationship("User", backref="uploaded_documents")
    organization = relationship("Organization", backref="documents")
    tags = relationship("Tag", secondary=document_tag_association, back_populates="documents")
    summary = relationship("Summary", uselist=False, back_populates="document", cascade="all, delete-orphan") 
    # passive_deletes: rely on ON DELETE CASCADE instead of loading every chunk (and its vector).
    chunks = relationship("DocumentChunk", back_populates="document", cascade="all, delete-orphan", passive_deletes=True)
    document_metadata = relationship("DocumentMetadata", uselist=False, back_populates="document", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Document(filename='{self.filename}', case_id={self.case_id})>"

class StorageDeletion(Base):
    """Outbox of stored objects to delete. Document rows are removed immediately (so no
    deleted content can leak through search/AI); the object deletion is retried by the
    maintenance task until it succeeds."""

    __tablename__ = "storage_deletions"

    id = Column(Integer, primary_key=True)
    storage_key = Column(String(1024), nullable=False)
    organization_id = Column(Integer, nullable=True, index=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    last_error = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_document_chunks_doc_chunk"),
        Index("ix_document_chunks_org", "organization_id"),
    )


    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    # Denormalized tenant id so vector search can filter inside the index scan.
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    chunk_index = Column(Integer, nullable=False)
    text_content = Column(Text, nullable=False)
    # Optional page number this chunk was sourced from (1-based index).
    # For non-paginated content this may be null or 1.
    page_number = Column(Integer, nullable=True)
    
    # Store the highly-dimensional mathematical vector array. (768 for text-embedding-004)
    embedding = Column(Vector(768), nullable=True)
    # Which model produced ``embedding``; vectors from different models are never compared.
    embedding_model = Column(String(120), nullable=True)
    
    # NEW: Store LLM mapping outputs for the Map-Reduce pipeline
    chunk_analysis = Column(JSON, nullable=True)
    
    document = relationship("Document", back_populates="chunks")
