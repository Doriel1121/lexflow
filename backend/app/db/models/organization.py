from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime
from sqlalchemy.orm import relationship # Added this import
from app.db.base import Base

class Organization(Base):
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    slug = Column(String, unique=True, index=True, nullable=False)
    is_active = Column(Boolean, default=True)
    ai_battery_save_mode = Column(Boolean, default=False)
    ai_daily_call_limit = Column(Integer, nullable=True, default=1000)
    ai_monthly_drafting_limit = Column(Integer, nullable=True, default=100)
    ai_monthly_token_limit = Column(Integer, nullable=True, default=None)
    # Security policy set by the firm's admins.
    require_mfa = Column(Boolean, nullable=False, default=False, server_default="false")
    # "allowed" | "redacted" (mask IDs/phones/emails/accounts before external AI) |
    # "self_hosted_only" (only the firm's self-hosted model; otherwise AI is skipped)
    ai_processing_policy = Column(String(24), nullable=False, default="allowed", server_default="allowed")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    notifications = relationship("Notification", back_populates="organization", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Organization(name='{self.name}')>"
