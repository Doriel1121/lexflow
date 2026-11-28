from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.db.base import Base


class UserIdentity(Base):
    """External sign-in identity (Google, Microsoft) linked to a LexFlow user.

    Matching is by the provider's immutable subject (Microsoft: ``tid:oid``, Google:
    ``sub``) — never by a mutable email claim (cf. the "nOAuth" account-takeover class).
    """

    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("provider", "subject", name="uq_user_identities_provider_subject"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(32), nullable=False)
    subject = Column(String(255), nullable=False)
    email = Column(String(320), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_used_at = Column(DateTime, nullable=True)
