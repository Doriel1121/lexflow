from typing import List, Optional
from datetime import datetime
from pydantic import BaseModel, field_validator

class CaseNoteBase(BaseModel):
    content: str

class CaseNoteCreate(CaseNoteBase):
    pass

class CaseNoteUpdate(CaseNoteBase):
    pass

from .deadline import Deadline

class CaseNote(CaseNoteBase):
    id: int
    case_id: int
    user_id: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class CaseBase(BaseModel):
    title: str
    description: Optional[str] = None
    status: str = "OPEN"

    @field_validator('status')
    @classmethod
    def validate_status(cls, v):
        if isinstance(v, str):
            valid_statuses = ['OPEN', 'CLOSED', 'PENDING']
            if v.upper() not in valid_statuses:
                raise ValueError(f'Status must be one of: {valid_statuses}')
            return v.upper()
        return v

class CaseCreate(CaseBase):
    client_id: Optional[int] = None

class CaseUpdate(CaseBase):
    title: Optional[str] = None
    client_id: Optional[int] = None
    status: Optional[str] = None
    assigned_lawyer_id: Optional[int] = None
    priority: Optional[str] = None


class CaseListItem(BaseModel):
    id: int
    title: str
    description: Optional[str] = None
    status: str = "OPEN"
    client_id: Optional[int] = None
    client_name: Optional[str] = None
    created_by_user_id: int
    assigned_lawyer_id: Optional[int] = None
    assigned_lawyer_name: Optional[str] = None
    priority: Optional[str] = "normal"
    priority_score: Optional[float] = 0.0
    documents_count: int = 0
    notes_count: int = 0
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class CourtCaseInfo(BaseModel):
    """A court case number linked to this case, with what the court system shows for it."""
    id: int
    case_number: str
    court: Optional[str] = None
    title: Optional[str] = None
    judge: Optional[str] = None
    status: Optional[str] = None
    source: Optional[str] = None
    last_synced_at: Optional[datetime] = None


class Case(CaseBase):
    id: int
    client_id: Optional[int] = None
    client_name: Optional[str] = None
    court_cases: List[CourtCaseInfo] = []
    created_by_user_id: int
    assigned_lawyer_id: Optional[int] = None
    assigned_lawyer_name: Optional[str] = None
    priority: Optional[str] = "normal"
    priority_score: Optional[float] = 0.0
    created_at: datetime
    updated_at: datetime
    notes: List[CaseNote] = []
    documents: Optional[List[dict]] = []
    deadlines: List[Deadline] = []

    class Config:
        from_attributes = True
