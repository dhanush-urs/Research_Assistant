from pydantic import BaseModel, Field
from typing import List, Literal
from datetime import datetime
import uuid

class ResearchRequest(BaseModel):
    query: str = Field(..., min_length=3, max_length=200)

class PlannerOutput(BaseModel):
    research_goal: str
    tasks: List[str]

class Source(BaseModel):
    title: str
    url: str
    snippet: str

class SearchOutput(BaseModel):
    sources: List[Source]

class ExtractedDocument(BaseModel):
    title: str
    url: str
    content: str
    publication_date: str
    source_type: str
    word_count: int
    extraction_status: Literal["success", "failed", "timeout", "blocked"]

class ExtractorOutput(BaseModel):
    documents: List[ExtractedDocument]
    total_attempted: int
    total_successful: int
    total_words_extracted: int

class AnalystOutput(BaseModel):
    insights: List[str]
    themes: List[str]
    observations: List[str]

class SessionRecord(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    query: str
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    report: str

class SessionMetadata(BaseModel):
    session_id: str
    query: str
    created_at: str
    total_documents: int
    total_words: int
    successful_extractions: int
    failed_extractions: int
