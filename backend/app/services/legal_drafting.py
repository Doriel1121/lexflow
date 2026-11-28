"""
legal_drafting.py
----------------=
Generates AI-drafted legal response documents for the workflow engine.

Input: source document OCR text, document intelligence analysis, case metadata,
       optional deadlines, and workflow metadata instructions.

Output: A TipTap/ProseMirror JSON document stored as a LegalDraft row.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ai_router import AIIntent, AIRiskLevel, AITask, AITaskContext, ai_router
from app.core.legal_workflow_constants import LegalDraftStatus
from app.services.ai_quota import AIQuotaExceeded, enforce_ai_quota
from app.services.ai_usage_logger import track_ai_call
from app.crud.legal_workflow import legal_workflow_crud
from app.db.models.case import Case as DBCase
from app.db.models.document import Document as DBDocument
from app.db.models.legal_workflow import LegalDraft as DBLegalDraft, LegalWorkflow as DBLegalWorkflow
from app.schemas.legal_workflow import LegalDraftCreate
from app.services.legal_evidence_pack import LegalEvidencePack, legal_evidence_pack_builder

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helper: plain-text → TipTap JSON converter
# ---------------------------------------------------------------------------

def _inline_nodes(line: str) -> List[Dict[str, Any]]:
    """Text nodes for one line; **bold** spans become bold marks."""
    nodes: List[Dict[str, Any]] = []
    for index, part in enumerate(re.split(r"\*\*", line)):
        if not part:
            continue
        node: Dict[str, Any] = {"type": "text", "text": part}
        if index % 2 == 1:
            node["marks"] = [{"type": "bold"}]
        nodes.append(node)
    return nodes or [{"type": "text", "text": line.replace("**", "")}]


_EXHIBIT_REF = re.compile(r"נספח(?:ים)?\s*[\"״']?\s*(\d{1,3})")
_REF_TAIL = re.compile(
    r"\s*(?:,\s*)?(?:מצ[\"״]?ב|מצורפ(?:ים|ות|ת)?|המצורפ(?:ים|ות|ת)?|מצורף)?\s*(?:ו?מסומנ(?:ים|ות|ת)?|ו?מסומן|כ)?\s*$"
)


def extract_exhibit_references(text: str) -> List[Dict[str, Any]]:
    """Exhibits the draft relies on, in order of first mention: "העתק ההסכם מצ"ב ומסומן נספח 2"
    → {"number": 2, "description": "ההסכם"}. Feeds the exhibit builder and the checklist."""
    found: Dict[int, Dict[str, Any]] = {}
    for match in _EXHIBIT_REF.finditer(text or ""):
        number = int(match.group(1))
        if number in found:
            continue
        before = (text or "")[max(0, match.start() - 160):match.start()]
        sentence = re.split(r"[.;:\n]\s|\n", before)[-1]
        copy_at = max(sentence.rfind("העתק "), sentence.rfind("עותק "))
        if copy_at >= 0:
            sentence = sentence[copy_at + 5:]
        description = _REF_TAIL.sub("", sentence).strip(" ,–-")
        found[number] = {"number": number, "description": description[:140]}
    return [found[n] for n in sorted(found)]


def _plain_text_to_tiptap(text: str) -> Dict[str, Any]:
    """
    Convert plain text (with Markdown-ish headings) to a minimal TipTap JSON
    document compatible with @tiptap/starter-kit.

    Supported tokens:
      # Heading 1
      ## Heading 2
      ### Heading 3
      blank line → paragraph separator
      otherwise  → paragraph text
    """
    nodes: List[Dict[str, Any]] = []
    current_paragraph_texts: List[str] = []

    def _flush_paragraph():
        # Lines inside one block stay separate lines (hard breaks): a court header puts the
        # court, the case number and each party on its own line.
        lines = [line for line in current_paragraph_texts if line]
        if lines:
            content: List[Dict[str, Any]] = []
            for index, line in enumerate(lines):
                if index:
                    content.append({"type": "hardBreak"})
                content.extend(_inline_nodes(line))
            nodes.append({"type": "paragraph", "content": content})
        current_paragraph_texts.clear()

    for line in text.splitlines():
        stripped = line.strip()

        # Heading detection
        heading_match = re.match(r"^(#{1,3})\s+(.*)", stripped)
        if heading_match:
            _flush_paragraph()
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip()
            if heading_text:
                nodes.append(
                    {
                        "type": "heading",
                        "attrs": {"level": level},
                        "content": [{"type": "text", "text": heading_text}],
                    }
                )
            continue

        # Blank line = paragraph break
        if not stripped:
            _flush_paragraph()
            continue

        current_paragraph_texts.append(stripped)

    _flush_paragraph()

    # Ensure at least one node so TipTap is happy
    if not nodes:
        nodes.append({"type": "paragraph", "content": [{"type": "text", "text": ""}]})

    return {"type": "doc", "content": nodes}


def _tiptap_to_html(tiptap_json: Dict[str, Any]) -> str:
    """
    Convert a TipTap JSON document to a simple HTML snapshot for PDF generation.
    """
    import html as _html

    html_parts: List[str] = ["<div class='legal-draft' dir='rtl'>"]

    for node in tiptap_json.get("content", []):
        node_type = node.get("type", "")
        content_nodes = node.get("content", [])
        text_content = "".join(
            "<br>" if n.get("type") == "hardBreak" else _html.escape(n.get("text", ""))
            for n in content_nodes
            if n.get("type") in ("text", "hardBreak")
        )

        if node_type == "heading":
            level = node.get("attrs", {}).get("level", 1)
            html_parts.append(f"<h{level}>{text_content}</h{level}>")
        elif node_type == "paragraph":
            html_parts.append(f"<p>{text_content}</p>")
        elif node_type == "bulletList":
            items = node.get("content", [])
            html_parts.append("<ul>")
            for item in items:
                item_text = "".join(
                    n.get("text", "")
                    for para in item.get("content", [])
                    for n in para.get("content", [])
                    if n.get("type") == "text"
                )
                html_parts.append(f"<li>{item_text}</li>")
            html_parts.append("</ul>")
        elif node_type == "orderedList":
            items = node.get("content", [])
            html_parts.append("<ol>")
            for item in items:
                item_text = "".join(
                    n.get("text", "")
                    for para in item.get("content", [])
                    for n in para.get("content", [])
                    if n.get("type") == "text"
                )
                html_parts.append(f"<li>{item_text}</li>")
            html_parts.append("</ol>")
        elif node_type == "blockquote":
            quote_text = "".join(
                n.get("text", "")
                for para in content_nodes
                for n in para.get("content", [])
                if n.get("type") == "text"
            )
            html_parts.append(f"<blockquote>{quote_text}</blockquote>")

    html_parts.append("</div>")
    return "\n".join(html_parts)


def _tiptap_to_plain_text(tiptap_json: Dict[str, Any]) -> str:
    """
    Extract plain text from a TipTap document for search and AI context.
    """
    lines: List[str] = []

    def _extract_text(node: Dict[str, Any]) -> str:
        if node.get("type") == "text":
            return node.get("text", "")
        if node.get("type") == "hardBreak":
            return "\n"
        return "".join(_extract_text(child) for child in node.get("content", []))

    for node in tiptap_json.get("content", []):
        lines.append(_extract_text(node))

    return "\n\n".join(filter(None, lines))


# ---------------------------------------------------------------------------
# Draft input collector
# ---------------------------------------------------------------------------

class DraftInputCollector:
    """
    Gathers all available context needed for draft generation:
    - Source document OCR text
    - Document intelligence analysis
    - Case metadata
    - Workflow metadata (jurisdiction, instructions, etc.)
    - Deadlines from the document metadata
    """

    async def collect(
        self,
        db: AsyncSession,
        workflow: DBLegalWorkflow,
    ) -> Dict[str, Any]:
        context: Dict[str, Any] = {
            "case_id": workflow.case_id,
            "organization_id": workflow.organization_id,
            "workflow_type": workflow.workflow_type,
            "workflow_metadata": workflow.metadata_json or {},
            "ocr_text": "",
            "document_analysis": {},
            "case_title": "",
            "case_description": "",
            "deadlines": [],
            "source_filename": "",
            "source_document_id": workflow.source_document_id,
        }

        # Fetch case metadata
        case_result = await db.execute(select(DBCase).where(DBCase.id == workflow.case_id))
        case = case_result.scalars().first()
        if case:
            context["case_title"] = case.title or ""
            context["case_description"] = case.description or ""

        # Fetch source document
        if workflow.source_document_id:
            doc_result = await db.execute(
                select(DBDocument).where(DBDocument.id == workflow.source_document_id)
            )
            doc = doc_result.scalars().first()
            if doc:
                context["source_filename"] = doc.filename or ""
                context["ocr_text"] = doc.content or ""
                # Explicit query: a lazy relationship load cannot run on an async session
                # (it raised MissingGreenlet in the worker, so drafting never ran there).
                from app.db.models.document_metadata import DocumentMetadata

                metadata = (
                    await db.execute(select(DocumentMetadata).where(DocumentMetadata.document_id == doc.id))
                ).scalars().first()
                if metadata is not None:
                    context["document_analysis"] = {
                        "parties": metadata.entities or [],
                        "key_dates": metadata.dates or [],
                        "financial_terms": metadata.amounts or [],
                        "case_numbers": metadata.case_numbers or [],
                        "classification": metadata.classification_category,
                    }
                    context["deadlines"] = metadata.dates or []

        return context


# ---------------------------------------------------------------------------
# Legal Drafting Service
# ---------------------------------------------------------------------------

class LegalDraftingService:
    """
    Orchestrates AI draft generation for legal response workflows.
    """

    def __init__(self):
        self.collector = DraftInputCollector()
        self.evidence_pack_builder = legal_evidence_pack_builder

    async def generate_draft(
        self,
        db: AsyncSession,
        workflow: DBLegalWorkflow,
        instructions: Optional[str] = None,
    ) -> DBLegalDraft:
        """
        Main entry point: collect inputs, call AI, normalize to TipTap JSON,
        store and return the draft.
        """
        # 1. Collect context
        context = await self.collector.collect(db, workflow)

        # 2. Merge any instructions from call-site or workflow metadata
        if instructions is None:
            instructions = (workflow.metadata_json or {}).get("drafting_instructions")
        evidence_pack = await self.evidence_pack_builder.build_for_workflow(
            db,
            workflow,
            drafting_instructions=instructions,
        )
        context["evidence_pack"] = evidence_pack
        context["court_context"] = await self._court_context(db, workflow, context, evidence_pack)

        # 3. Generate draft text (AI or fallback)
        draft_text = await self._call_ai(db, context, instructions)

        # 4. Convert to TipTap JSON
        tiptap_json = _plain_text_to_tiptap(draft_text)
        html_snapshot = _tiptap_to_html(tiptap_json)
        content_text = _tiptap_to_plain_text(tiptap_json)

        # 5. Title = the filing's Hebrew name and the case ("הודעה לבית המשפט – <case>")
        case_title = context.get("case_title") or f"Case {workflow.case_id}"
        draft_title = f"{context['court_context']['document_title']} – {case_title}"

        # Remember which exhibits the draft relies on (the exhibit builder starts from them).
        meta = dict(workflow.metadata_json or {})
        meta["exhibit_references"] = extract_exhibit_references(content_text)
        meta.setdefault("case_number", context["court_context"].get("case_number") or "")
        meta.setdefault("court", context["court_context"].get("court") or "")
        workflow.metadata_json = meta

        # 6. Check idempotency: if an active draft already exists, skip creation
        existing = await self._get_existing_draft(db, workflow.id)
        if existing:
            logger.info(
                "Draft already exists (id=%s) for workflow %s – skipping creation.",
                existing.id,
                workflow.id,
            )
            return existing

        # 7. Persist the draft
        draft_in = LegalDraftCreate(
            title=draft_title,
            content_json=tiptap_json,
            content_text=content_text,
            html_snapshot=html_snapshot,
            status=LegalDraftStatus.AI_GENERATED,
            editor_format="tiptap_json",
            source_document_id=workflow.source_document_id,
            created_by="ai",
        )
        draft = await legal_workflow_crud.create_draft(db, workflow, draft_in)
        logger.info(
            "AI draft created (id=%s) for workflow %s.",
            draft.id,
            workflow.id,
        )
        return draft

    def _has_hebrew(self, text: str) -> bool:
        return any("֐" <= ch <= "׿" for ch in (text or "")[:4000])

    async def _court_context(
        self,
        db: AsyncSession,
        workflow: DBLegalWorkflow,
        context: Dict[str, Any],
        evidence_pack: Any,
    ) -> Dict[str, Any]:
        """Facts a pleading's header needs: court, case number, which party we represent."""
        from app.core.legal_workflow_constants import RESPONSE_TYPE_GUIDANCE, RESPONSE_TYPE_TITLES, ResponseType
        from app.db.models.client import Client
        from app.db.models.document_metadata import DocumentMetadata
        from app.services.israeli_entities import extract_case_numbers

        meta = workflow.metadata_json or {}
        response_type = meta.get("response_type") or ResponseType.OTHER.value
        text = context.get("ocr_text") or ""

        court = meta.get("court") or ""
        if not court:
            match = re.search(r"(בית\s+(?:ה)?משפט[^\n,]{2,60}|בית\s+הדין[^\n,]{2,60})", text[:1500])
            court = " ".join(match.group(1).split()) if match else ""

        case_number = meta.get("case_number") or ""
        if not case_number:
            found = extract_case_numbers(text[:4000])
            if not found and workflow.source_document_id:
                stored = (
                    await db.execute(
                        select(DocumentMetadata.case_numbers).where(
                            DocumentMetadata.document_id == workflow.source_document_id
                        )
                    )
                ).scalar()
                found = list(stored or [])
            case_number = found[0] if found else ""

        client_name = ""
        case_row = (await db.execute(select(DBCase).where(DBCase.id == workflow.case_id))).scalars().first()
        if case_row and case_row.client_id:
            client = await db.get(Client, case_row.client_id)
            client_name = client.name if client else ""

        our_party, our_role = "", ""
        if client_name:
            client_words = set(re.sub(r"\([^)]*\)", "", client_name).split())
            for party in getattr(evidence_pack, "parties", []) or []:
                name = party.get("name") if isinstance(party, dict) else str(party)
                overlap = client_words & set((name or "").split())
                if name and len(overlap) >= min(2, len(client_words)):
                    our_party = name
                    our_role = (party.get("role") if isinstance(party, dict) else "") or ""
                    break

        # "בית משפט השלום בתל אביב-יפו" → header "בבית משפט השלום בתל אביב-יפו" (never doubled).
        court_header = ("ב" + court) if court.startswith("בית") else (court or "")
        return {
            "court_header": court_header,
            "response_type": response_type,
            "document_title": RESPONSE_TYPE_TITLES.get(response_type, RESPONSE_TYPE_TITLES[ResponseType.OTHER.value]),
            "guidance": RESPONSE_TYPE_GUIDANCE.get(response_type, RESPONSE_TYPE_GUIDANCE[ResponseType.OTHER.value]),
            "court": court,
            "case_number": case_number,
            "client_name": client_name,
            "our_party": our_party or client_name,
            "our_role": our_role,
        }

    async def _call_ai(
        self,
        db: AsyncSession,
        context: Dict[str, Any],
        instructions: Optional[str],
    ) -> str:
        """
        Call the AI provider with a structured legal drafting prompt.
        Returns raw text; falls back to a structured placeholder if AI is unavailable.
        """
        prompt = self._build_prompt(context, instructions)
        provider = ai_router.provider_for(
            AITask.DRAFTING,
            AITaskContext(
                task=AITask.DRAFTING,
                feature="legal_workflow_drafting",
                intent=AIIntent.DRAFTING,
                language="he" if self._has_hebrew(prompt) else "",
                input_chars=len(prompt or ""),
                risk_level=AIRiskLevel.HIGH,
                requires_citations=True,
            ),
        )
        if not provider or not getattr(provider, "active", False):
            logger.warning("AI provider inactive – returning structured placeholder draft.")
            return self._placeholder_draft(context)

        try:
            await enforce_ai_quota(
                db,
                organization_id=context.get("organization_id"),
                task_type="drafting.legal_response",
                input_chars=len(prompt or ""),
            )
            async with track_ai_call(
                db,
                organization_id=context.get("organization_id"),
                task_type="drafting.legal_response",
                provider=provider,
                input_text=prompt,
            ) as usage:
                from app.services.ai_policy import prepare_text

                prompt = await prepare_text(context.get("organization_id"), provider, prompt)
                result = await asyncio.wait_for(
                    provider.generate_text(prompt),
                    timeout=120.0,
                )
                usage["output_chars"] = len(result or "")
            if result:
                return result.strip()
        except AIQuotaExceeded:
            raise
        except asyncio.TimeoutError:
            logger.error("AI draft generation timed out for workflow %s.", context.get("case_id"))
        except Exception as exc:
            logger.error("AI draft generation failed: %s", exc, exc_info=True)

        return self._placeholder_draft(context)

    def _build_prompt(
        self,
        context: Dict[str, Any],
        instructions: Optional[str],
    ) -> str:
        """
        Construct the legal drafting prompt from a compact evidence pack.
        """
        jurisdiction = context.get("workflow_metadata", {}).get("jurisdiction", "")
        court_profile = context.get("workflow_metadata", {}).get("court_profile", {})
        evidence_pack = context.get("evidence_pack")
        if isinstance(evidence_pack, LegalEvidencePack):
            pack = evidence_pack
        else:
            pack = self._fallback_evidence_pack(context, instructions)

        source_doc = pack.source_document
        doc_type = source_doc.get("document_type") or "Legal Document"
        doc_summary = source_doc.get("summary") or "No summary available."
        parties = self._format_list(pack.parties)
        claims = self._format_list(pack.claims)
        key_facts = self._format_list(pack.key_facts)
        dates = self._format_list(pack.dates)
        amounts = self._format_list(pack.amounts)
        obligations = self._format_list(pack.obligations)
        risks = self._format_list(pack.risks)
        missing_items = self._format_list(pack.missing_items)
        excerpts = self._format_source_excerpts(pack.source_excerpts)

        extra_instructions = ""
        if pack.drafting_instructions or instructions:
            extra_instructions = (
                "\n\nAdditional Instructions from the supervising lawyer:\n"
                f"{pack.drafting_instructions or instructions}\n"
            )

        court = context.get("court_context") or {}
        our_party = court.get("our_party") or "[שם הצד המיוצג]"
        our_role = court.get("our_role") or "[תפקיד הצד המיוצג: התובעת / הנתבעת / המבקשת / המשיבה]"

        prompt = f"""You are a senior Israeli litigation attorney. Draft the court filing described below, ready for a lawyer to review and file through נט המשפט.

FILING
------
Type: {court.get('document_title') or 'מסמך לבית המשפט'}
Structure for this type: {court.get('guidance') or ''}
Court: {court.get('court') or '[שם בית המשפט]'}
Case number: {court.get('case_number') or '[מספר תיק]'}
We represent: {our_party} ({our_role})

CASE
----
Case title: {pack.case.get('title') or context.get('case_title', '')}
Case description: {pack.case.get('description') or context.get('case_description', '')}
Source court document: {doc_type}
Jurisdiction: {jurisdiction or 'Israel'} {court_profile or ''}

SOURCE DOCUMENT SUMMARY
-----------------------
{doc_summary}

PARTIES (with roles and ID / company numbers as written in the file)
-------
{parties}

CLAIMS / ALLEGATIONS
--------------------
{claims}

KEY FACTS
---------
{key_facts}

DATES AND DEADLINES
-------------------
{dates}

AMOUNTS
-------
{amounts}

OBLIGATIONS
-----------
{obligations}

RISKS
-----
{risks}

MISSING OR WEAK EVIDENCE
------------------------
{missing_items}

SOURCE EXCERPTS
---------------
{excerpts}
{extra_instructions}
FORMAT (Israeli court filing, Hebrew, plain text)
------
Write in formal legal Hebrew. Separate blocks with ONE blank line; lines inside a block stay on separate lines.
1. Header block: "{court.get('court_header') or 'בבית משפט [שם בית המשפט]'}" on the first line (exactly this text) and the case number "{court.get('case_number') or '[מספר תיק]'}" on the second line.
2. Parties: one block per side. Each line "<role>: <name>, <ID label> <number>" exactly as in the file (ת"ז / ח"פ), then "ע"י ב"כ עו"ד ____" when the lawyer is unknown. Between the sides, a block containing only "- נ ג ד -".
3. Title: one line "# <title>" (centered by the system).
4. Body: numbered paragraphs, each its own block, "1. ...", "2. ..."; sub-points "2.1 ...". Short sentences, one point per paragraph.
5. Exhibits: when relying on a document from the file, write "העתק <document> מצ"ב ומסומן נספח <N>", numbering exhibits 1, 2, 3... in order of first mention. Only cite documents that appear in the file.
6. Ending: the relief requested (where the type calls for it), then a signature block:
____________________
[שם עורך הדין], עו"ד
ב"כ {our_role}

RULES
-----
- Ground every fact, date, amount and name in the file above. Never invent facts, parties, ID numbers, amounts, dates, case law or statutes.
- Where a needed fact is missing, write "____" or a bracketed placeholder ("[להשלים: ...]") instead of guessing.
- Respond to what the source document actually requires of our side (its instructions and deadlines), not to everything in it.
- Do not use markdown other than the single "#" title line. No bold, no bullet lists, no tables.
- Output ONLY the filing text: no preamble, notes or explanations.
"""
        return prompt

    def _fallback_evidence_pack(
        self,
        context: Dict[str, Any],
        instructions: Optional[str],
    ) -> LegalEvidencePack:
        analysis = context.get("document_analysis") or {}
        return LegalEvidencePack(
            case={
                "id": context.get("case_id"),
                "title": context.get("case_title", ""),
                "description": context.get("case_description", ""),
            },
            source_document={
                "id": context.get("source_document_id"),
                "filename": context.get("source_filename", ""),
                "document_type": analysis.get("document_type") or analysis.get("classification") or "Legal Document",
                "summary": analysis.get("summary") or "",
            },
            parties=analysis.get("parties") or [],
            claims=analysis.get("claims") or analysis.get("allegations") or [],
            key_facts=analysis.get("key_facts") or analysis.get("facts") or [],
            dates=analysis.get("key_dates") or context.get("deadlines") or [],
            amounts=analysis.get("financial_terms") or analysis.get("amounts") or [],
            obligations=analysis.get("obligations") or [],
            risks=analysis.get("risks") or [],
            missing_items=analysis.get("missing_items") or analysis.get("missing_documents") or [],
            drafting_instructions=instructions,
        )

    def _format_list(self, items: List[Any]) -> str:
        if not items:
            return "  (none identified)"
        lines = []
        for item in items[:12]:
            if isinstance(item, dict):
                details = ", ".join(
                    f"{key}: {value}"
                    for key, value in item.items()
                    if value not in (None, "", [])
                )
                lines.append(f"  - {details or item}")
            else:
                lines.append(f"  - {item}")
        return "\n".join(lines)

    def _format_source_excerpts(self, excerpts: List[Any]) -> str:
        if not excerpts:
            return "  (no source excerpts available)"
        lines = []
        for index, excerpt in enumerate(excerpts, start=1):
            data = excerpt if isinstance(excerpt, dict) else excerpt.to_dict()
            reference = (
                f"doc={data.get('document_id')}, "
                f"page={data.get('page_number') or 'n/a'}, "
                f"chunk={data.get('chunk_index') if data.get('chunk_index') is not None else 'n/a'}"
            )
            lines.append(
                f"[E{index}] {reference}; reason: {data.get('reason')}\n"
                f"{data.get('text')}"
            )
        return "\n\n".join(lines)

    def _placeholder_draft(self, context: Dict[str, Any]) -> str:
        """Court-format skeleton for when AI is unavailable: the structure is real, every
        fact is a visible placeholder — nothing is invented."""
        court = context.get("court_context") or {}
        title = court.get("document_title") or "מסמך לבית המשפט"
        role = court.get("our_role") or "[תפקיד הצד המיוצג]"
        blocks = [
            (court.get("court_header") or "בבית משפט [שם בית המשפט]") + "\n" + (court.get("case_number") or "[מספר תיק]"),
            role + ": " + (court.get("our_party") or "[שם]") + ', [ת"ז / ח"פ]' + "\n" + 'ע"י ב"כ עו"ד ____',
            "- נ ג ד -",
            '[תפקיד הצד שכנגד]: [שם], [ת"ז / ח"פ]',
            "# " + title,
            "1. [להשלים: הרקע ומה נדרש מאיתנו לפי המסמך שהתקבל]",
            "2. [להשלים: עמדתנו, בפסקאות ממוספרות]",
            "3. [להשלים: הסעד המבוקש]",
            "____________________\n[שם עורך הדין], עו\"ד\nב\"כ " + role,
            "[טיוטה זו נוצרה ללא שירות AI זמין — יש להשלים לפני הגשה]",
        ]
        return "\n\n".join(blocks)

    async def _get_existing_draft(
        self, db: AsyncSession, workflow_id: int
    ) -> Optional[DBLegalDraft]:
        result = await db.execute(
            select(DBLegalDraft)
            .where(DBLegalDraft.workflow_id == workflow_id)
            .order_by(DBLegalDraft.version.desc(), DBLegalDraft.created_at.desc())
            .limit(1)
        )
        return result.scalars().first()


legal_drafting_service = LegalDraftingService()
