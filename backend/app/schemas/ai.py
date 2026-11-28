from typing import List, Optional
from pydantic import BaseModel, Field

class Citation(BaseModel):
    document_id: int
    page: Optional[int] = None
    # Exact supporting passage, verified server-side to occur in the retrieved text.
    quote: Optional[str] = None
    verified: bool = False

class AskAIRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000, json_schema_extra={"example": "What obligations does this contract create?"})
    case_id: Optional[int] = None
    document_ids: Optional[List[int]] = Field(default=None, max_length=50)
    top_k: int = Field(8, ge=1, le=20)

class LegalCitation(BaseModel):
    """A statute/regulation or court case referenced in the answer. ``verified`` is true only
    when it exists in the loaded Israeli legal corpus — otherwise the lawyer must check it."""
    text: str
    kind: str  # "statute" | "case"
    verified: bool = False


class AskAIResponse(BaseModel):
    answer: str
    citations: List[Citation]
    legal_citations: List[LegalCitation] = []
    # True when the answer was produced by AI and must be verified by a lawyer.
    ai_generated: bool = True
