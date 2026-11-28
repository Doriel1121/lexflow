import re
from typing import List, Dict, Any


def _normalize_ocr_whitespace(text: str) -> str:
    """Collapse OCR line breaks within Hebrew/English words into spaces.

    Many Hebrew PDFs produce text like 'חברת\nמגדלי\nהעתיד\nבע"מ' where
    newlines appear between words that should be on one line.
    """
    # Collapse any sequence of whitespace (including newlines) into a single space
    return re.sub(r"\s+", " ", text).strip()


_LEADING_CONNECTIVES = {
    "בין", "ובין", "לבין", "בין:", "לבין:", "של", "עם", "את", "על", "ידי", 'ע"י', "מטעם", "לטובת", "נגד", "כנגד",
}


class MetadataExtractionService:
    def __init__(self):
        # English case-number formats only. Israeli court numbers (ע"א 1234/20,
        # ת"א 12345-06-23) come from israeli_entities.extract_case_numbers.
        self.case_patterns = [
            r'\b(?:Case|File|Matter|Docket)\s*(?:No\.?|#|:)\s*[A-Z0-9][A-Z0-9/-]{3,}\b',
            r'\b[A-Z]{2,4}-\d{4}-\d{3,6}\b',  # CV-2024-1234
        ]

        # Only identifiers introduced by a keyword. Israeli IDs / company numbers are added
        # from israeli_entities (checksum-validated); a bare 9-digit number is not an ID.
        self.routing_id_patterns = [
            r'\b(?:Passport|Registration|Company No)[\s:#.]+(\d{8,12})\b',
        ]
        
        self.routing_project_patterns = [
            r'\b(?:Project|Site|Venture)[\s:]+([A-Z][a-zA-Z\s0-9]{3,25})\b',
            r'\b(?:Matter of|Re:)[\s]+([A-Z][a-zA-Z\s0-9]{3,30})\b'
        ]
        
        # Organization / Company patterns (English + Hebrew)
        self.routing_organization_patterns = [
            r'\b([A-Z][a-zA-Z\s&]{2,40}(?:Inc|LLC|Ltd|Corp|LLP|LP|Co|PLC|GmbH))\b',
            r'\b([\u0590-\u05FF][\u0590-\u05FF\s]{2,30}(?:בע"מ|ב\.מ\.|בעמ))\b',
        ]
        
        # Amount patterns
        self.amount_patterns = [
            r'\$\s?\d{1,3}(?:,\d{3})*(?:\.\d{2})?',  # $1,000.00
            r'\b\d{1,3}(?:,\d{3})*(?:\.\d{2})?\s?(?:USD|EUR|ILS|NIS|₪)\b',  # 1000 USD
            r'₪\s?\d{1,3}(?:,\d{3})*(?:\.\d{2})?',  # ₪1,000.00
        ]
        
        # Entity patterns: only names a rule can identify reliably.
        self.entity_patterns = [
            r'\b[A-Z][A-Za-z&]+(?:\s[A-Z][A-Za-z&]+){0,4},? (?:Inc|LLC|Ltd|Corp|Co|LLP|LP|PLC|GmbH)\b',  # Company Inc
            # English person names only where the context says it is a person
            # (a bare "Capitalised Capitalised" also matches "This Agreement").
            r'\b(?:between|and|by|Signed:?|Plaintiff:?|Defendant:?)\s+([A-Z][a-z]+\s[A-Z][a-z]+)\b'
            r'(?!\s(?:Inc|LLC|Ltd|Corp|Co|LLP|LP|PLC|GmbH|Corporation|Company))',
            r'\b((?:Mr|Mrs|Ms|Dr|Adv)\.?\s[A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\b',
            r'\b([A-Z][a-z]+\s[A-Z][a-z]+),?\s(?:Esq|Adv)\.?',
            r'((?:[֐-׿\'"׳״]+\s){1,5}בע["״]מ)',  # ... בע"מ
            r'(עו["״]ד\s+[֐-׿]{2,}\s+[֐-׿]{2,})',  # עו"ד <first> <last>
        ]

    async def extract_metadata(self, text: str, language: str = "en") -> Dict[str, List[str]]:
        """Extract metadata from text with error tolerance."""
        try:
            # Pre-normalize OCR whitespace for better regex matching
            normalized_text = _normalize_ocr_whitespace(text)
            metadata = {
                "dates": await self._extract_dates(normalized_text),
                "entities": await self._extract_entities(normalized_text, language),
                "amounts": await self._extract_amounts(normalized_text),
                "case_numbers": await self._extract_case_numbers(normalized_text),
                "routing_ids": await self._extract_routing_ids(normalized_text),
                "routing_projects": await self._extract_routing_projects(normalized_text),
                "routing_organizations": await self._extract_routing_organizations(normalized_text),
            }
            # Israeli identifiers (court case numbers, NIS amounts, company numbers).
            from app.services.israeli_entities import extract_all

            israeli = extract_all(normalized_text)
            for case_number in israeli["case_numbers"]:
                if case_number not in metadata["case_numbers"]:
                    metadata["case_numbers"].append(case_number)
            for company in israeli["companies"]:
                tag = company["number"]
                if tag not in metadata["routing_ids"]:
                    metadata["routing_ids"].append(tag)
            for amount in israeli["amounts_nis"]:
                label = f"₪{amount:,.2f}".rstrip("0").rstrip(".")
                if label not in metadata["amounts"]:
                    metadata["amounts"].append(label)
            return metadata
        except Exception:
            # Error tolerant - return empty metadata on failure
            return {"dates": [], "entities": [], "amounts": [], "case_numbers": [], "routing_ids": [], "routing_projects": [], "routing_organizations": []}

    def classify_document(self, text: str, filename: str = "") -> str:
        """Fast rule-based classification used when the LLM is slow or vague."""
        haystack = f"{filename}\n{text or ''}".lower()
        rules = [
            ("Statement of Claim", ["statement of claim", "complaint", "plaintiff", "defendant"]),
            ("Motion", ["motion", "application", "petition", "בקשה"]),
            ("Court Decision", ["decision", "order", "judgment", "ruling", "פסק דין", "החלטה"]),
            ("Contract", ["agreement", "contract", "terms and conditions", "הסכם", "חוזה"]),
            ("Invoice", ["invoice", "tax invoice", "amount due", "חשבונית"]),
            ("Legal Correspondence", ["dear counsel", "correspondence", "please review", "response deadline", "re:"]),
            ("Power of Attorney", ["power of attorney", "ייפוי כוח"]),
            ("Affidavit", ["affidavit", "sworn", "תצהיר"]),
        ]
        for label, needles in rules:
            if any(needle in haystack for needle in needles):
                return label

        suffix = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
        if suffix in {"jpg", "jpeg", "png", "tif", "tiff"}:
            return "Scanned Image"
        if suffix in {"pdf", "doc", "docx"}:
            return "Legal Document"
        return "Unknown"

    def build_fast_summary(
        self,
        text: str,
        filename: str,
        *,
        classification: str,
        metadata: Dict[str, Any],
    ) -> str:
        """Generate an immediate useful summary without another AI call."""
        parts = [classification or "Document"]

        entities = metadata.get("entities") or []
        if entities:
            parts.append("Parties: " + ", ".join(str(e) for e in entities[:3]))

        dates = metadata.get("dates") or []
        if dates:
            parts.append("Dates found: " + ", ".join(str(d) for d in dates[:3]))

        amounts = metadata.get("amounts") or []
        if amounts:
            parts.append("Amounts: " + ", ".join(str(a) for a in amounts[:3]))

        if len(parts) > 1:
            return ". ".join(parts) + "."

        clean_text = _normalize_ocr_whitespace(text or "")
        if clean_text:
            return clean_text[:280] + ("..." if len(clean_text) > 280 else "")
        return f"Document received: {filename}"

    async def _extract_dates(self, text: str) -> List[str]:
        """Validated calendar dates only, as ISO strings. Clause numbers ("17.2.11.")
        and statute years ("תשכ"ה-1961") are not dates and are excluded."""
        from app.services.israeli_entities import extract_dates

        try:
            return extract_dates(text)
        except Exception:
            return []

    async def _extract_entities(self, text: str, language: str) -> List[str]:
        """High-precision names only: companies with a legal suffix and named advocates.
        Working out who the parties are is left to the AI analysis; the old "any 2-4
        Hebrew words" heuristic turned ordinary sentence fragments into "entities"."""
        entities: List[str] = []
        try:
            for pattern in self.entity_patterns:
                for match in re.findall(pattern, text):
                    words = (match if isinstance(match, str) else match[0]).split()
                    # "בין X בע"מ" / "ובין X בע"מ": drop the connective, keep the name.
                    while len(words) > 2 and words[0] in _LEADING_CONNECTIVES:
                        words = words[1:]
                    value = " ".join(words)
                    if 3 <= len(value) <= 80 and value not in entities:
                        entities.append(value)
            return entities[:30]
        except Exception:
            return []

    async def _extract_amounts(self, text: str) -> List[str]:
        """Monetary amounts with an explicit currency; values under 10 (usually clause
        numbers next to a currency word) are dropped."""
        amounts: List[str] = []
        try:
            for pattern in self.amount_patterns:
                for match in re.findall(pattern, text, re.IGNORECASE):
                    try:
                        if float(re.sub(r"[^\d.]", "", match) or 0) < 10:
                            continue
                    except ValueError:
                        continue
                    if match.strip() not in amounts:
                        amounts.append(match.strip())
            return amounts[:15]
        except Exception:
            return []

    async def _extract_case_numbers(self, text: str) -> List[str]:
        """Extract possible case numbers."""
        case_numbers = []
        try:
            for pattern in self.case_patterns:
                matches = re.findall(pattern, text, re.IGNORECASE)
                case_numbers.extend(matches)
            return list(set(case_numbers))[:10]  # Limit to 10 unique case numbers
        except:
            return []
            
    async def _extract_routing_ids(self, text: str) -> List[str]:
        """Extract primary IDs for intelligent collection auto-routing."""
        ids = []
        try:
            for pattern in self.routing_id_patterns:
                matches = re.findall(pattern, text, re.IGNORECASE)
                for item in matches:
                    ids.append(item[0] if isinstance(item, tuple) else item)
            return list(set(ids))[:5]
        except:
            return []

    async def _extract_routing_projects(self, text: str) -> List[str]:
        """Extract project names for intelligent collection auto-routing."""
        projects = []
        try:
            for pattern in self.routing_project_patterns:
                matches = re.findall(pattern, text, re.IGNORECASE)
                for item in matches:
                    projects.append(item[0] if isinstance(item, tuple) else item)
            return list(set([p.strip() for p in projects]))[:5]
        except:
            return []

    async def _extract_routing_organizations(self, text: str) -> List[str]:
        """Extract company / organization names for intelligent collection auto-routing."""
        orgs = []
        try:
            for pattern in self.routing_organization_patterns:
                matches = re.findall(pattern, text, re.IGNORECASE | re.UNICODE)
                for item in matches:
                    words = (item[0] if isinstance(item, tuple) else item).split()
                    while len(words) > 2 and words[0] in _LEADING_CONNECTIVES:
                        words = words[1:]
                    name = " ".join(words)
                    if name:
                        orgs.append(name)
            return list(set(orgs))[:10]
        except:
            return []

metadata_extraction_service = MetadataExtractionService()
