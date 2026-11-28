import spacy
import re
from app.services.israeli_entities import parse_legal_date
from typing import List, Dict, Any
from datetime import datetime, timedelta
from app.db.models.deadline import DeadlineType

class NERService:
    def __init__(self):
        self._nlp_en = None  # Lazy-loaded on first use
        # Keywords for classification
        self.classification_keywords = {
            DeadlineType.HEARING: ["hearing", "court", "trial", "appearance", "דיון", "משפט", "ישיבה", "קדם משפט"],
            DeadlineType.FILING: ["filing", "submit", "file", "submission", "הגשה", "להגיש", "יוגש", "יוגשו"],
            DeadlineType.RESPONSE: ["response", "answer", "reply", "כתב הגנה", "תגובה", "תשובה"],
            DeadlineType.APPEAL: ["appeal", "reconsideration", "ערעור", "בקשת רשות"],
            DeadlineType.STATUTE_OF_LIMITATIONS: ["statute of limitations", "expiration", "prescription", "התיישנות"],
        }

        # Hebrew months for pattern matching
        self.hebrew_months = [
            "ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני",
            "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר",
            "במרץ", "בינואר", "בפברואר"  # Common prefix
        ]

    @property
    def nlp_en(self):
        if self._nlp_en is None:
            try:
                self._nlp_en = spacy.load("en_core_web_sm")
            except Exception:
                print("Warning: en_core_web_sm not found. English NER will be limited.")
        return self._nlp_en

    def extract_deadlines(self, text: str, language: str = "en") -> List[Dict[str, Any]]:
        """
        Extract deadlines from text with dates and types.
        """
        if language == "he" or self._is_mostly_hebrew(text):
            return self._extract_hebrew_deadlines(text)
        else:
            return self._extract_english_deadlines(text)

    def _is_mostly_hebrew(self, text: str) -> bool:
        hebrew_chars = len(re.findall(r'[\u0590-\u05FF]', text))
        return hebrew_chars > len(text) * 0.2

    # A date is a deadline only when the sentence says so. Documents are full of reference
    # dates — "contract dated 03.05.2025", "invoice of 03.09.2026", the letter's own date,
    # "given today, 27.11.2026" — and treating those as deadlines produced alarms such as
    # "deadline overdue by 574 days".
    _DEADLINE_CUES = (
        "עד ליום", "עד יום", "עד לתאריך", "עד ה", "עד ל", "לא יאוחר", "לכל המאוחר", "יתקיים", "יתקיימו",
        "ייערך", "תיערך", "מועד אחרון", "המועד האחרון", "דיון", "קדם משפט", "ישיבת", "תוגש", "יוגש",
        "יוגשו", "יגיש", "תגיש", "להגיש", "ישולם", "ישולמו", "לשלם", "בתוקף עד", "יפקע", "תפקע", "ימסור",
        "תימסר", "יימסר",
        "by ", "no later than", "on or before", "until", "deadline", "due", "hearing", "scheduled",
        "expires", "before ", "must be filed", "shall be filed",
    )
    _REFERENCE_CUES = (
        "מיום", "מתאריך", "נחתם", "שנחתם", "ניתנה", "ניתן היום", "נערך", "שנערך", "מכתבכם", "מכתבנו",
        "dated", "signed", "of ", "from ", "since ", "issued",
    )

    def _has_deadline_context(self, text: str, start: int, end: int) -> bool:
        before = text[max(0, start - 60):start]
        # Stay within the sentence (Hebrew lines often wrap mid-sentence, so only ". " ends it).
        cut = max(before.rfind(". "), before.rfind("\n\n"))
        if cut >= 0:
            before = before[cut + 1:]
        lowered = before.lower()
        if any(cue in lowered[-16:] for cue in self._REFERENCE_CUES):
            return False
        after = text[end:end + 25].lower()
        return any(cue in lowered for cue in self._DEADLINE_CUES) or "בשעה" in after or " at " in after

    def _is_valid_deadline_date(self, date_obj: datetime) -> bool:
        """Check if date is within realistic legal deadline range."""
        today = datetime.now()
        three_years_ago = today - timedelta(days=3*365)
        ten_years_future = today + timedelta(days=10*365)
        return three_years_ago <= date_obj <= ten_years_future

    def _calculate_deadline_confidence(self, context_before: str, context_after: str, deadline_type: DeadlineType) -> float:
        """Calculate confidence based on deadline keywords and type."""
        deadline_keywords = ["deadline", "must", "shall", "required by", "due", "before", "by", "expires", "סוף", "עד", "חייב", "צריך"]
        context = (context_before + " " + context_after).lower()
        keyword_matches = sum(1 for kw in deadline_keywords if kw in context)
        base_confidence = {
            DeadlineType.HEARING: 0.9,
            DeadlineType.FILING: 0.85,
            DeadlineType.RESPONSE: 0.85,
            DeadlineType.APPEAL: 0.8,
            DeadlineType.STATUTE_OF_LIMITATIONS: 0.75,
            DeadlineType.OTHER: 0.5
        }.get(deadline_type, 0.5)
        return min(0.95, base_confidence + (keyword_matches * 0.05))

    def _extract_english_deadlines(self, text: str) -> List[Dict[str, Any]]:
        deadlines = []
        if not self.nlp_en:
            return self._extract_dates_regex(text)

        doc = self.nlp_en(text)
        
        # Look for DATE entities
        for ent in doc.ents:
            if ent.label_ == "DATE":
                # Attempt to parse date
                parsed_date = parse_legal_date(ent.text)
                if (
                    parsed_date
                    and self._is_valid_deadline_date(parsed_date)
                    and self._has_deadline_context(text, ent.start_char, ent.end_char)
                ):
                    # Get the sentence containing the date for description
                    sentence = ent.sent.text.strip()
                    
                    # Context before and after for classification
                    context_before = text[max(0, ent.start_char - 60):ent.start_char].lower()
                    context_after = text[ent.end_char:min(len(text), ent.end_char + 30)].lower()
                    
                    deadline_type = self._classify_deadline(context_before, context_after)
                    
                    # Clean up description
                    description = sentence
                    if description.strip() == ent.text.strip():
                        # If description is JUST the date, expand it
                        start_idx = max(0, ent.start_char - 60)
                        end_idx = min(len(text), ent.end_char + 40)
                        description = text[start_idx:end_idx].strip()
                    
                    if len(description) > 150:
                        start_idx = max(0, ent.start_char - 70)
                        end_idx = min(len(text), ent.end_char + 50)
                        description = "..." + text[start_idx:end_idx].strip() + "..."

                    confidence = self._calculate_deadline_confidence(
                        context_before, context_after, deadline_type
                    )

                    deadlines.append({
                        "date": parsed_date,
                        "text": ent.text,
                        "description": description,
                        "type": deadline_type,
                        "confidence": confidence
                    })
        
        return deadlines

    def _extract_hebrew_deadlines(self, text: str) -> List[Dict[str, Any]]:
        deadlines = []
        # Custom Hebrew NER for dates
        patterns = [
            r'\d{1,2}\s+(?:ב?[' + '|'.join(self.hebrew_months) + r']+)\s+\d{4}', # 15 במרץ 2025
            r'\d{1,2}[./]\d{1,2}[./]\d{2,4}', # 15.3.25
        ]
        
        for pattern in patterns:
            for match in re.finditer(pattern, text):
                date_str = match.group()
                parsed_date = parse_legal_date(date_str)

                if (
                    parsed_date
                    and self._is_valid_deadline_date(parsed_date)
                    and self._has_deadline_context(text, match.start(), match.end())
                ):
                    context_before = text[max(0, match.start() - 80):match.start()]
                    context_after = text[match.end():min(len(text), match.end() + 40)]
                    
                    deadline_type = self._classify_deadline(context_before.lower(), context_after.lower())
                    
                    # Try to find a logical start of the description (newline or period)
                    desc_start = context_before.rfind('\n')
                    if desc_start == -1: desc_start = context_before.rfind('.')
                    if desc_start == -1: desc_start = 0
                    else: desc_start += 1 # Skip the delimiter
                    
                    description = context_before[desc_start:].strip() + " " + date_str + " " + context_after.split('\n')[0].strip()

                    confidence = self._calculate_deadline_confidence(
                        context_before.lower(), context_after.lower(), deadline_type
                    )

                    deadlines.append({
                        "date": parsed_date,
                        "text": date_str,
                        "description": description.strip(),
                        "type": deadline_type,
                        "confidence": confidence
                    })
                    
        return deadlines

    def _extract_dates_regex(self, text: str) -> List[Dict[str, Any]]:
        # Basic regex fallback for English
        deadlines = []
        pattern = r'\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2},? \d{4}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b'
        for match in re.finditer(pattern, text, re.IGNORECASE):
            date_str = match.group()
            parsed_date = parse_legal_date(date_str)
            if (
                parsed_date
                and self._is_valid_deadline_date(parsed_date)
                and self._has_deadline_context(text, match.start(), match.end())
            ):
                context_before = text[max(0, match.start() - 60):match.start()]
                context_after = text[match.end():min(len(text), match.end() + 30)]
                
                description = context_before.strip() + " " + date_str + " " + context_after.strip()
                deadline_type = self._classify_deadline(context_before.lower(), context_after.lower())

                deadlines.append({
                    "date": parsed_date,
                    "text": date_str,
                    "description": description.strip(),
                    "type": deadline_type,
                    "confidence": self._calculate_deadline_confidence(context_before.lower(), context_after.lower(), deadline_type)
                })
        return deadlines

    def _classify_deadline(self, context_before: str, context_after: str) -> DeadlineType:
        # Prioritize keywords in context_before (closer to the end of context_before is better)
        best_type = DeadlineType.OTHER
        min_score = 999
        
        # Priority weights for types (lower is higher priority)
        type_priority = {
            DeadlineType.STATUTE_OF_LIMITATIONS: 1,
            DeadlineType.APPEAL: 2,
            DeadlineType.HEARING: 3,
            DeadlineType.RESPONSE: 4,
            DeadlineType.FILING: 5,
            DeadlineType.OTHER: 10
        }
        
        for d_type, keywords in self.classification_keywords.items():
            for kw in keywords:
                # Check context_before
                idx = context_before.rfind(kw.lower())
                if idx != -1:
                    dist = len(context_before) - idx
                    # Score is a combination of distance and type priority (multiplier 20)
                    score = dist + (type_priority.get(d_type, 10) * 20)
                    if score < min_score:
                        min_score = score
                        best_type = d_type
                
                # Check context_after with a penalty
                idx = context_after.find(kw.lower())
                if idx != -1:
                    dist = idx + 40 # Penalty for being after the date
                    score = dist + (type_priority.get(d_type, 10) * 20)
                    if score < min_score:
                        min_score = score
                        best_type = d_type
                        
        return best_type

ner_service = NERService()
