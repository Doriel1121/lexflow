from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.deadline import DeadlineType

DeadlineStatusLiteral = Literal["suggested", "confirmed", "dismissed"]
DeadlineSourceLiteral = Literal["manual", "ai", "ner", "rule", "court"]


class DeadlineBase(BaseModel):
    deadline_date: datetime
    deadline_type: DeadlineType
    title: Optional[str] = Field(default=None, max_length=300)
    description: Optional[str] = Field(default=None, max_length=4000)
    assignee_id: Optional[int] = None
    is_completed: bool = False


class DeadlineCreate(DeadlineBase):
    document_id: Optional[int] = None
    case_id: Optional[int] = None


class DeadlineUpdate(BaseModel):
    deadline_date: Optional[datetime] = None
    deadline_type: Optional[DeadlineType] = None
    title: Optional[str] = Field(default=None, max_length=300)
    description: Optional[str] = Field(default=None, max_length=4000)
    assignee_id: Optional[int] = None
    is_completed: Optional[bool] = None


class Deadline(DeadlineBase):
    id: int
    document_id: Optional[int] = None
    document_name: Optional[str] = None
    case_id: Optional[int] = None
    organization_id: Optional[int] = None
    created_by_id: Optional[int] = None
    confidence_score: float = 1.0
    status: DeadlineStatusLiteral = "confirmed"
    source: DeadlineSourceLiteral = "manual"
    confirmed_by_id: Optional[int] = None
    confirmed_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
