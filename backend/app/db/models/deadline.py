from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    Float,
    Enum,
    Boolean
)
from sqlalchemy.orm import relationship
from app.db.base import Base
from app.db.types import UTCDateTime
import enum

class DeadlineType(enum.Enum):
    HEARING = "hearing"
    FILING = "filing"
    RESPONSE = "response"
    APPEAL = "appeal"
    STATUTE_OF_LIMITATIONS = "statute_of_limitations"
    OTHER = "other"

class DeadlineStatus(str, enum.Enum):
    SUGGESTED = "suggested"   # extracted by AI/NER — must be confirmed by a person
    CONFIRMED = "confirmed"   # created or confirmed by a person; alerts fire only for these
    DISMISSED = "dismissed"
    # A met deadline keeps its review status and sets is_completed / completed_at.


class DeadlineSource(str, enum.Enum):
    MANUAL = "manual"
    AI = "ai"
    NER = "ner"
    RULE = "rule"
    COURT = "court"  # official: synced from the court system (נט המשפט) by the Connector


class Deadline(Base):
    __tablename__ = "deadlines"

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True)
    case_id = Column(Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True)
    assignee_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    
    title = Column(String, nullable=True) # For manual deadlines
    deadline_date = Column(UTCDateTime, nullable=False)
    status = Column(String(16), nullable=False, default=DeadlineStatus.CONFIRMED.value, server_default="confirmed", index=True)
    source = Column(String(16), nullable=False, default=DeadlineSource.MANUAL.value, server_default="manual")
    confirmed_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    deadline_type = Column(
        Enum(
            DeadlineType,
            name="deadlinetype",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        default=DeadlineType.OTHER,
        nullable=False,
    )
    description = Column(String, nullable=True)
    confidence_score = Column(Float, default=1.0) # 1.0 for manual
    
    is_completed = Column(Boolean, default=False)
    completed_at = Column(DateTime, nullable=True)
    alert_sent_at = Column(DateTime, nullable=True)  # tracks when alert notification was sent
    # Smallest alert window already sent: 7, 3, 1 (days before) or -1 (overdue). Escalates, never repeats.
    alert_window_days = Column(Integer, nullable=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    document = relationship("Document", backref="deadlines")
    case = relationship("Case", backref="deadlines")
    organization = relationship("Organization", backref="deadlines")
    assignee = relationship("User", foreign_keys=[assignee_id], backref="assigned_deadlines")
    creator = relationship("User", foreign_keys=[created_by_id], backref="created_deadlines")

    def __repr__(self):
        return f"<Deadline(date='{self.deadline_date}', type='{self.deadline_type.value}')>"
