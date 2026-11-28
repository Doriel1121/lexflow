"""Shared, read-only Israeli legal corpus (statutes, regulations, rulings).

Not tenant data: every firm reads the same public sources. Used to (a) ground
legal-reasoning answers in actual text and (b) verify statute / case citations
that appear in AI output. Load with ``scripts/ingest_legal_sources.py`` from
licensed or public-domain exports (check each source's terms before ingesting).
"""
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.db.base import Base


class LegalSource(Base):
    __tablename__ = "legal_sources"
    __table_args__ = (
        UniqueConstraint("source_type", "normalized_citation", name="uq_legal_sources_type_citation"),
        Index("ix_legal_sources_normalized_citation", "normalized_citation"),
    )

    id = Column(Integer, primary_key=True)
    source_type = Column(String(20), nullable=False)  # statute | regulation | ruling
    title = Column(Text, nullable=False)  # e.g. 'חוק החוזים (חלק כללי), התשל"ג-1973'
    citation = Column(String(500), nullable=False)  # canonical citation as published
    normalized_citation = Column(String(500), nullable=False)  # see legal_citations.normalize_citation
    court = Column(String(120), nullable=True)
    decision_date = Column(Date, nullable=True)
    url = Column(String(1000), nullable=True)
    license = Column(String(200), nullable=True)
    version_date = Column(Date, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    sections = relationship("LegalSourceSection", back_populates="source", cascade="all, delete-orphan", passive_deletes=True)


class LegalSourceSection(Base):
    __tablename__ = "legal_source_sections"
    __table_args__ = (UniqueConstraint("source_id", "section_key", name="uq_legal_source_sections_key"),)

    id = Column(Integer, primary_key=True)
    source_id = Column(Integer, ForeignKey("legal_sources.id", ondelete="CASCADE"), nullable=False, index=True)
    section_key = Column(String(50), nullable=False)  # e.g. '12', '12(א)', 'para-34'
    heading = Column(Text, nullable=True)
    text = Column(Text, nullable=False)
    embedding = Column(Vector(768), nullable=True)
    embedding_model = Column(String(120), nullable=True)

    source = relationship("LegalSource", back_populates="sections")
