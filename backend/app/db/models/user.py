from datetime import datetime
from sqlalchemy import JSON, Column, Integer, String, Boolean, DateTime, Enum, ForeignKey
from sqlalchemy.orm import relationship
import enum
from app.db.base import Base
from app.core.crypto import EncryptedString

class UserRole(str, enum.Enum):
    ADMIN = "admin"              # System-wide administrator
    ORG_ADMIN = "org_admin"      # Organization administrator (manages org members)
    LAWYER = "lawyer"            # Organization member with write access
    ASSISTANT = "assistant"      # Organization member with write access
    VIEWER = "viewer"            # Organization member with read-only access

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    full_name = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    is_superuser = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Multi-tenant
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    organization = relationship("Organization", backref="users")
    
    # OAuth specific fields
    social_id = Column(String, nullable=True)
    provider = Column(String, nullable=True) # google, microsoft
    google_access_token = Column(EncryptedString, nullable=True)
    google_refresh_token = Column(EncryptedString, nullable=True)

    # Lifecycle / compliance
    terms_accepted_at = Column(DateTime, nullable=True)
    terms_version = Column(String(32), nullable=True)
    last_login_at = Column(DateTime, nullable=True)
    password_changed_at = Column(DateTime, nullable=True)
    deactivated_at = Column(DateTime, nullable=True)

    # Two-factor authentication (TOTP, RFC 6238). Secrets are encrypted at rest;
    # recovery codes are stored as SHA-256 hashes and removed when used.
    mfa_enabled = Column(Boolean, nullable=False, default=False, server_default="false")
    mfa_secret = Column(EncryptedString, nullable=True)
    mfa_pending_secret = Column(EncryptedString, nullable=True)
    mfa_recovery_codes = Column(JSON, nullable=True)
    mfa_enabled_at = Column(DateTime, nullable=True)
    
    # RBAC
    role = Column(
        Enum(
            UserRole,
            name="userrole",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        default=UserRole.LAWYER,
        nullable=False,
    )

    # Audit Logs — never cascade-delete: audit history must survive user removal
    # (the FK is ON DELETE SET NULL; users are deactivated rather than deleted).
    audit_logs = relationship("AuditLog", back_populates="user", passive_deletes=True)
    notifications = relationship("Notification", back_populates="user", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<User(email='{self.email}')>"
