#!/usr/bin/env python3
"""Load Israeli legal sources (statutes, regulations, rulings) into the shared corpus.

Input: a JSON Lines file, one source per line:
  {"source_type": "statute",               # statute | regulation | ruling
   "title": "<official title>",
   "citation": "<canonical citation>",      # for rulings: e.g. 'ע"א 1234/20'
   "court": null, "decision_date": null,    # rulings only (YYYY-MM-DD)
   "url": "https://...", "license": "<terms you verified>", "version_date": "2026-01-01",
   "sections": [{"key": "1", "heading": "...", "text": "..."}]}

Only ingest material you are licensed to use (public-domain legislation exports,
court publications under their terms, or a commercial licence). The script upserts
by (source_type, citation), replaces sections, and embeds them with the configured
embedding model so they can ground answers and verify citations.

Usage:
  python scripts/ingest_legal_sources.py data/legislation.jsonl [--no-embed]
"""
import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import delete, select  # noqa: E402

from app.db.models.legal_source import LegalSource, LegalSourceSection  # noqa: E402
from app.db.session import CeleryAsyncSessionLocal  # noqa: E402
from app.services.legal_citations import normalize_citation  # noqa: E402
from app.services.llm import current_embedding_model, llm_service  # noqa: E402


def _date(value):
    return date.fromisoformat(value) if value else None


async def ingest(path: Path, embed: bool) -> None:
    model = current_embedding_model()
    sources = sections = 0
    async with CeleryAsyncSessionLocal() as db:
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            item = json.loads(line)
            if item.get("source_type") not in {"statute", "regulation", "ruling"}:
                raise SystemExit(f"line {line_no}: invalid source_type")
            normalized = normalize_citation(item["citation"])
            existing = (
                await db.execute(
                    select(LegalSource).where(
                        LegalSource.source_type == item["source_type"], LegalSource.normalized_citation == normalized
                    )
                )
            ).scalar_one_or_none()
            source = existing or LegalSource(source_type=item["source_type"], normalized_citation=normalized)
            source.title = item["title"]
            source.citation = item["citation"]
            source.court = item.get("court")
            source.decision_date = _date(item.get("decision_date"))
            source.url = item.get("url")
            source.license = item.get("license")
            source.version_date = _date(item.get("version_date"))
            db.add(source)
            await db.flush()
            await db.execute(delete(LegalSourceSection).where(LegalSourceSection.source_id == source.id))

            rows = [
                LegalSourceSection(source_id=source.id, section_key=str(s["key"])[:50], heading=s.get("heading"), text=s["text"])
                for s in item.get("sections", [])
                if (s.get("text") or "").strip()
            ]
            if embed and rows:
                vectors = await llm_service.generate_embeddings(
                    [f"{source.citation} §{r.section_key}\n{r.text}" for r in rows], task_type="embedding.legal_corpus"
                )
                for row, vector in zip(rows, vectors):
                    if vector is not None:
                        row.embedding, row.embedding_model = vector, model
            db.add_all(rows)
            await db.commit()
            sources += 1
            sections += len(rows)
    print(f"Ingested {sources} sources, {sections} sections (embedding model: {model if embed else 'none'})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path", type=Path)
    parser.add_argument("--no-embed", action="store_true", help="store text only (citation verification still works)")
    args = parser.parse_args()
    asyncio.run(ingest(args.path, embed=not args.no_embed))


if __name__ == "__main__":
    main()
