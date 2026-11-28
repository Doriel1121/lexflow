"""Court filing package assembly for נט המשפט.

The package is what the lawyer uploads: the approved pleading, then — when there are
exhibits — the exhibit index required by Regulation 15 (number, description, page) and
each exhibit behind its own cover sheet ("נספח 3"), all on A4 with consecutive page
numbers. Net HaMishpat accepts PDF only and caps each file (`NET_HAMISHPAT_MAX_FILE_MB`),
so the package is split into volumes under the cap, at exhibit boundaries where possible,
named "<title> - חלק 1 מתוך 2.pdf".

Exhibits are only the documents the lawyer chose, in their order (workflow metadata
"exhibits"). One that cannot be used (encrypted, unsupported format, missing) fails the
assembly with a reason instead of being silently dropped — dropping it would renumber
every exhibit after it and break the pleading's references.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.legal_workflow_constants import (
    RESPONSE_TYPE_TITLES,
    CourtBundleStatus,
    LegalArtifactType,
    ResponseType,
    WorkflowStatus,
    WorkflowStepKey,
    WorkflowStepStatus,
)
from app.crud.legal_workflow import legal_workflow_crud
from app.db.models.document import Document as DBDocument
from app.db.models.legal_workflow import CourtBundle, CourtBundleItem, LegalDraft, LegalWorkflow
from app.schemas.legal_workflow import LegalArtifactCreate
from app.services import legal_pdf, pdf_tools
from app.services.storage import storage_service
from app.services.workflow_engine import workflow_engine

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}


class ExhibitError(ValueError):
    """An exhibit the lawyer chose cannot go into the package."""


def max_volume_bytes(bundle: Optional[CourtBundle] = None) -> int:
    from app.core.config import settings

    cap = max(1, int(settings.NET_HAMISHPAT_MAX_FILE_MB or 30)) * 1024 * 1024
    chosen = getattr(bundle, "max_chunk_bytes", None) if bundle is not None else None
    return min(chosen, cap) if chosen else cap


def safe_filename(name: str, limit: int = 120) -> str:
    """A file name Net HaMishpat and every OS accept: gershayim instead of quotes, no path
    or reserved characters."""
    name = (name or "").replace('"', "״").replace("'", "׳")
    name = re.sub(r'[\\/:*?<>|\x00-\x1f]+', "-", name)
    name = re.sub(r"\s+", " ", name).strip(" .-")
    return name[:limit] or "מסמך"


def document_title(workflow: LegalWorkflow) -> str:
    response_type = (workflow.metadata_json or {}).get("response_type") or ResponseType.OTHER.value
    return RESPONSE_TYPE_TITLES.get(response_type, RESPONSE_TYPE_TITLES[ResponseType.OTHER.value])


def package_base_name(workflow: LegalWorkflow) -> str:
    case_number = (workflow.metadata_json or {}).get("case_number") or ""
    title = document_title(workflow)
    return safe_filename(f"{title} - {case_number}" if case_number else title)


async def load_exhibit_pdf(doc: DBDocument) -> Tuple[bytes, Dict[str, Any]]:
    """The exhibit as PDF bytes, plus flags for the checklist (scanned / converted)."""
    from app.services.storage import cleanup_temp_path, resolve_document_key

    key = resolve_document_key(doc)
    if not key:
        raise ExhibitError("הקובץ המקורי אינו זמין")
    ext = os.path.splitext(doc.filename or "")[1].lower()
    local_path = None
    try:
        local_path = await storage_service.download_to_temp(key)
        with open(local_path, "rb") as fh:
            data = fh.read()
        if pdf_tools.is_pdf(data):
            if legal_pdf.is_encrypted(data):
                raise ExhibitError("קובץ PDF מוגן בסיסמה — נט המשפט דוחה קבצים כאלה")
            return data, {"scanned": not legal_pdf.has_text_layer(data)}
        if ext in IMAGE_EXTENSIONS:
            return legal_pdf.image_to_pdf(data), {"converted": "image", "scanned": True}
        if ext == ".docx":
            text = doc.content or ""
            if not text.strip():
                from pathlib import Path

                from app.services.ocr import OCRService

                text = OCRService()._read_docx(Path(local_path))
            title = os.path.splitext(doc.filename or "")[0]
            return legal_pdf.render_text_document(title, text), {"converted": "word"}
        if ext == ".txt":
            text = data.decode("utf-8", errors="replace")
            return legal_pdf.render_text_document(os.path.splitext(doc.filename or "")[0], text), {"converted": "text"}
        raise ExhibitError(f"סוג קובץ שאינו נתמך ({ext or 'לא ידוע'}) — יש להמיר ל-PDF")
    except ExhibitError:
        raise
    except Exception as exc:
        raise ExhibitError(f"לא ניתן לקרוא את הקובץ ({type(exc).__name__})") from exc
    finally:
        cleanup_temp_path(local_path)


def plan_volumes(unit_ranges: List[Tuple[int, int]], unit_sizes: List[int], cap: int) -> List[Tuple[int, int]]:
    """Group consecutive units (pleading+index, then each exhibit with its cover) into
    volumes whose estimated size stays under the cap. Returns page ranges (inclusive)."""
    volumes: List[Tuple[int, int]] = []
    start: Optional[int] = None
    end = -1
    running = 0
    for (u_start, u_end), size in zip(unit_ranges, unit_sizes):
        if start is not None and running + size > cap * 0.95:
            volumes.append((start, end))
            start, running = None, 0
        if start is None:
            start = u_start
        end = u_end
        running += size
    if start is not None:
        volumes.append((start, end))
    return volumes


class CourtBundleAssembler:
    async def assemble_bundle(self, db: AsyncSession, workflow_id: int, organization_id: int) -> CourtBundle:
        result = await db.execute(
            select(LegalWorkflow)
            .options(
                selectinload(LegalWorkflow.steps),
                selectinload(LegalWorkflow.drafts),
                selectinload(LegalWorkflow.bundles).selectinload(CourtBundle.items),
            )
            .where(LegalWorkflow.id == workflow_id, LegalWorkflow.organization_id == organization_id)
        )
        workflow = result.scalars().first()
        if not workflow:
            raise ValueError(f"Workflow {workflow_id} not found or not accessible")

        bundle = next(
            (
                b for b in sorted(workflow.bundles, key=lambda b: b.created_at or datetime.min, reverse=True)
                if b.status in (CourtBundleStatus.PENDING.value, CourtBundleStatus.ASSEMBLING.value,
                                CourtBundleStatus.FAILED.value)
            ),
            None,
        )
        if not bundle:
            bundle = (
                await db.execute(
                    select(CourtBundle)
                    .options(selectinload(CourtBundle.items))
                    .where(CourtBundle.workflow_id == workflow_id, CourtBundle.organization_id == organization_id)
                    .order_by(CourtBundle.created_at.desc())
                    .limit(1)
                )
            ).scalars().first()
        if not bundle:
            raise ValueError(f"No court bundle found for workflow {workflow_id}")

        bundle.status = CourtBundleStatus.ASSEMBLING.value
        workflow.status = WorkflowStatus.ASSEMBLING_BUNDLE.value
        await db.commit()

        try:
            draft = next((d for d in workflow.drafts if d.id == bundle.approved_draft_id), None)
            if not draft:
                draft = (
                    await db.execute(select(LegalDraft).where(LegalDraft.id == bundle.approved_draft_id))
                ).scalars().first()
            if not draft:
                raise ValueError(f"Approved draft {bundle.approved_draft_id} not found")

            meta = dict(workflow.metadata_json or {})
            title = document_title(workflow)
            case_number = meta.get("case_number") or ""
            base_name = package_base_name(workflow)

            # 1. The pleading as court pages.
            content = draft.content_json
            if not (content or {}).get("content"):
                from app.services.legal_drafting import _plain_text_to_tiptap

                content = _plain_text_to_tiptap(draft.content_text or "")
            pleading = legal_pdf.render_pleading(content)
            pleading_pages = pdf_tools.page_count(pleading)

            # 2. The exhibits the lawyer chose, in order.
            exhibits: List[Dict[str, Any]] = []
            for number, spec in enumerate(meta.get("exhibits") or [], start=1):
                doc = (
                    await db.execute(
                        select(DBDocument).where(
                            DBDocument.id == int(spec.get("document_id") or 0),
                            DBDocument.organization_id == organization_id,
                        )
                    )
                ).scalars().first()
                label = (spec.get("label") or "").strip()
                if not doc:
                    raise ExhibitError(f"נספח {number}: המסמך אינו קיים עוד בתיק")
                label = label or os.path.splitext(doc.filename or "")[0]
                try:
                    data, flags = await load_exhibit_pdf(doc)
                except ExhibitError as exc:
                    raise ExhibitError(f"נספח {number} ({label}): {exc}") from exc
                exhibits.append({
                    "number": number, "label": label, "document_id": doc.id, "pdf": data,
                    "pages": pdf_tools.page_count(data), "flags": flags,
                })

            # 3. Exhibit index + covers, with exact page numbers (two passes: the index's own
            #    length decides where every exhibit starts).
            index_pdf = b""
            covers: List[bytes] = []
            index_pages = 0
            if exhibits:
                header = [line for line in (case_number, title) if line]

                def build_index() -> bytes:
                    return legal_pdf.render_exhibit_index(
                        [{"number": e["number"], "label": e["label"], "page": e.get("page", "000")} for e in exhibits],
                        header_lines=header,
                    )

                index_pages = pdf_tools.page_count(build_index())
                for _ in range(3):
                    page = pleading_pages + index_pages + 1
                    for exhibit in exhibits:
                        exhibit["page"] = page  # the cover sheet's page
                        page += 1 + exhibit["pages"]
                    index_pdf = build_index()
                    if pdf_tools.page_count(index_pdf) == index_pages:
                        break
                    index_pages = pdf_tools.page_count(index_pdf)
                covers = [legal_pdf.render_exhibit_cover(str(e["number"]), e["label"], case_number) for e in exhibits]

            parts: List[bytes] = [pleading] + ([index_pdf] if index_pdf else [])
            unit_ranges: List[Tuple[int, int]] = [(0, pleading_pages + index_pages - 1)]
            cursor = pleading_pages + index_pages
            for exhibit, cover in zip(exhibits, covers):
                parts.extend([cover, exhibit["pdf"]])
                unit_ranges.append((cursor, cursor + exhibit["pages"]))
                cursor += 1 + exhibit["pages"]

            merged = legal_pdf.stamp_page_numbers(pdf_tools.merge(parts))
            total_pages = pdf_tools.page_count(merged)
            total_size = len(merged)

            # 4. Volumes under the Net HaMishpat cap, at exhibit boundaries.
            cap = max_volume_bytes(bundle)
            unit_sizes = [len(pdf_tools.slice_pages(merged, s, e)) for s, e in unit_ranges]
            volume_ranges: List[Tuple[int, int]] = []
            for v_start, v_end in plan_volumes(unit_ranges, unit_sizes, cap):
                piece = pdf_tools.slice_pages(merged, v_start, v_end)
                if len(piece) <= cap or v_start == v_end:
                    volume_ranges.append((v_start, v_end))
                else:  # one exhibit alone is over the cap: split it by size
                    volume_ranges.extend((v_start + a, v_start + b) for a, b, _ in pdf_tools.split_by_size(piece, cap))
            volume_bytes = [
                merged if (s, e) == (0, total_pages - 1) else pdf_tools.slice_pages(merged, s, e)
                for s, e in volume_ranges
            ]
            count = len(volume_bytes)

            # 5. Artifacts: index, the whole package, each volume.
            async def save(data: bytes, key_name: str, display: str, artifact_type: str, extra: Dict[str, Any]):
                # Tenant-prefixed key like every other firm file (the legacy save_file_bytes
                # helper stored workflow files without the organization prefix).
                stored = await storage_service.store_bytes(
                    data, organization_id=organization_id, filename=key_name, category="filings"
                )
                url = storage_service.reference_for(stored.key)
                artifact = await legal_workflow_crud.create_artifact(
                    db, workflow,
                    artifact_in=LegalArtifactCreate(
                        organization_id=organization_id, case_id=workflow.case_id, workflow_id=workflow_id,
                        artifact_type=artifact_type, filename=display, storage_url=url,
                        mime_type="application/pdf", size_bytes=len(data), metadata=extra,
                    ),
                )
                await db.flush()
                return artifact

            if index_pdf:
                toc = await save(index_pdf, "exhibit_index.pdf", "תוכן עניינים - נספחים.pdf",
                                 LegalArtifactType.TABLE_OF_CONTENTS.value, {})
                bundle.toc_artifact_id = toc.id
            final = await save(merged, "package.pdf", f"{base_name}.pdf", LegalArtifactType.FINAL_BUNDLE.value,
                               {"page_count": total_pages})
            bundle.final_artifact_id = final.id

            for item in list(bundle.items):
                await db.delete(item)
            await db.flush()

            volumes_manifest = []
            for index, ((v_start, v_end), data) in enumerate(zip(volume_ranges, volume_bytes), start=1):
                display = f"{base_name}.pdf" if count == 1 else f"{base_name} - חלק {index} מתוך {count}.pdf"
                included = [e["number"] for e in exhibits if v_start <= e["page"] - 1 <= v_end]
                artifact = await save(
                    data, f"volume_{index}.pdf", display, LegalArtifactType.COURT_CHUNK.value,
                    {"page_start": v_start + 1, "page_end": v_end + 1, "exhibits": included},
                )
                db.add(CourtBundleItem(
                    bundle=bundle, artifact_id=artifact.id, item_type=LegalArtifactType.COURT_CHUNK.value,
                    label=display, sort_order=index, page_start=v_start + 1, page_end=v_end + 1,
                    redaction_status="not_required",
                    metadata_json={"size_bytes": len(data), "exhibits": included, "filename": display},
                ))
                volumes_manifest.append({
                    "volume": index, "filename": display, "size_bytes": len(data),
                    "page_start": v_start + 1, "page_end": v_end + 1, "exhibits": included,
                })

            bundle.manifest = {
                "title": title,
                "case_number": case_number,
                "assembled_at": datetime.utcnow().isoformat(),
                "total_pages": total_pages,
                "total_size_bytes": total_size,
                "pleading_pages": pleading_pages,
                "index_pages": index_pages,
                "max_volume_bytes": cap,
                "exhibits": [{k: v for k, v in e.items() if k != "pdf"} for e in exhibits],
                "volumes": volumes_manifest,
                "chunks_count": count,
                # Kept for older clients of the bundle panel.
                "chunks": volumes_manifest,
                "draft_pages": pleading_pages,
                "attachments_count": len(exhibits),
            }
            bundle.status = CourtBundleStatus.READY.value
            bundle.error = None

            now = datetime.utcnow()
            for step in workflow.steps:
                if step.step_key == WorkflowStepKey.BUNDLE_REDACT.value:
                    step.status = WorkflowStepStatus.SKIPPED.value  # v1: no redaction step
                elif step.step_key.startswith("bundle."):
                    step.status = WorkflowStepStatus.COMPLETED.value
                    step.completed_at = now
                    step.progress = 100

            await workflow_engine.transition_workflow(
                db, workflow, WorkflowStatus.READY_FOR_COURT_SUBMISSION.value,
                event_type="workflow.bundle_ready",
                payload={"bundle_id": bundle.id, "volumes": count, "pages": total_pages},
            )
            await db.commit()
            await workflow_engine.publish_workflow_update(db, workflow_id, organization_id, "Court package ready")
            return bundle

        except Exception as e:
            logger.error("Court bundle assembly failed for workflow %s: %s", workflow_id, type(e).__name__, exc_info=True)
            await db.rollback()
            try:
                detail = str(e) if isinstance(e, (ExhibitError, legal_pdf.LegalPdfError)) else type(e).__name__
                bundle.status = CourtBundleStatus.FAILED.value
                bundle.error = {"detail": detail, "failed_at": datetime.utcnow().isoformat()}
                for step in workflow.steps:
                    if step.step_key.startswith("bundle.") and step.status in (
                        WorkflowStepStatus.RUNNING.value, WorkflowStepStatus.PENDING.value
                    ):
                        step.status = WorkflowStepStatus.FAILED.value
                        step.error = {"detail": detail}
                        step.completed_at = datetime.utcnow()
                workflow.status = WorkflowStatus.ASSEMBLY_FAILED.value
                workflow.error = {"detail": detail}
                await db.commit()
                await workflow_engine.publish_workflow_update(db, workflow_id, organization_id, "Bundle assembly failed")
            except Exception as internal_err:
                logger.error("Failed to persist bundle failure status: %s", internal_err, exc_info=True)
            raise


court_bundle_assembler = CourtBundleAssembler()
