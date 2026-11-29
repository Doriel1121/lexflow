from typing import List
from pydantic import BaseModel
from .document import Document
from .case import CaseListItem
from .client import Client

class GlobalSearchResult(BaseModel):
    documents: List[Document] = []
    cases: List[CaseListItem] = []
    clients: List[Client] = []
    
    @property
    def total_count(self) -> int:
        return len(self.documents) + len(self.cases) + len(self.clients)
