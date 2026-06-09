from pydantic import BaseModel, Field
from typing import List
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
    summary: str

class SearchOutput(BaseModel):
    sources: List[Source]

class AnalystOutput(BaseModel):
    insights: List[str]
    themes: List[str]
    key_players: List[str]

class SessionRecord(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    query: str
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    report: str
