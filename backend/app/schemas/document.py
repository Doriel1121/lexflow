from typing import Any, Dict, List, Optional
from datetime import datetime
from pydantic import BaseModel, Field

from app.schemas.tag import Tag 
from app.schemas.summary import Summary
from app.schemas.document_metadata import DocumentMetadata
from app.db.models.document import DocumentProcessingStatus

class DocumentBase(BaseModel):
    filename: str
    s3_url: str
    case_id: Optional[int] = None
    content: Optional[str] = None
    classification: Optional[str] = None
    language: Optional[str] = None
    page_count: Optional[int] = None
    processing_status: Optional[DocumentProcessingStatus] = None
    processing_stage: Optional[str] = None
    processing_progress: Optional[float] = None
    processed_chunks: Optional[int] = None
    total_chunks: Optional[int] = None
    embedding_failed_count: Optional[int] = None
    ai_health: Optional[Dict[str, Any]] = None

class DocumentCreate(DocumentBase):
    pass

class DocumentUpdate(BaseModel):
    """Client-editable fields only. Storage location and processing state are server-controlled."""
    filename: Optional[str] = Field(default=None, min_length=1, max_length=255)
    case_id: Optional[int] = None
    classification: Optional[str] = Field(default=None, max_length=200)

class DocumentListItem(BaseModel):
    id: int
    filename: str
    case_id: Optional[int] = None
    classification: Optional[str] = None
    language: Optional[str] = None
    page_count: Optional[int] = None
    processing_status: Optional[DocumentProcessingStatus] = None
    processing_stage: Optional[str] = None
    processing_progress: Optional[float] = None
    processed_chunks: Optional[int] = None
    total_chunks: Optional[int] = None
    embedding_failed_count: Optional[int] = None
    ai_health: Optional[Dict[str, Any]] = None
    failure_reason: Optional[str] = None
    uploaded_by_user_id: int
    created_at: datetime
    updated_at: datetime
    tags: List[Tag] = []

    class Config:
        from_attributes = True

class DocumentDetail(DocumentListItem):
    pass

class Document(DocumentBase):
    # Internal storage reference — never serialized to clients (use /download-url).
    s3_url: str = Field(default="", exclude=True)
    failure_reason: Optional[str] = None
    id: int
    uploaded_by_user_id: int
    created_at: datetime
    updated_at: datetime
    tags: List[Tag] = []
    summary: Optional[Summary] = None
    metadata: Optional[DocumentMetadata] = Field(None, validation_alias="document_metadata", serialization_alias="metadata")

    class Config:
        from_attributes = True
        populate_by_name = True
