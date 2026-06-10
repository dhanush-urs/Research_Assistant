from pydantic import BaseModel, Field
from typing import List, Literal
from datetime import datetime
import uuid

class ResearchRequest(BaseModel):
    query: str = Field(..., min_length=3, max_length=200)

class IntentOutput(BaseModel):
    resolved_topic: str
    domain: str
    aliases: List[str]
    scale: Literal["small", "medium", "large"]

class PlannerOutput(BaseModel):
    research_goal: str
    tasks: List[str]

class MapperOutput(BaseModel):
    topic: str
    subtopics: List[str]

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
    quality_score: int | None = None
    category: str | None = None
    duplicate_of: str | None = None

class ExtractorOutput(BaseModel):
    documents: List[ExtractedDocument]
    total_attempted: int
    total_successful: int
    total_words_extracted: int

class Conflict(BaseModel):
    claim: str
    sources: List[str]
    conflict_detected: bool

class FactCheckOutput(BaseModel):
    documents: List[ExtractedDocument]
    conflicts: List[Conflict]
    duplicates_removed: int
    average_quality_score: float

class StructuredClaim(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    claim: str
    subject: str
    value: str
    claim_type: str
    source_id: str

class ClaimExtractionOutput(BaseModel):
    claims: List[StructuredClaim]
    total_extracted: int

class EvidenceMatch(BaseModel):
    claim_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    claim: str
    supporting_sources: List[str]
    contradicting_sources: List[str]
    support_count: int
    contradiction_count: int
    confidence: int

class ClaimVerificationOutput(BaseModel):
    verified_claims: List[EvidenceMatch]
    conflicts: List[EvidenceMatch]
    total_rejected: int

class CompressedDocument(BaseModel):
    title: str
    url: str
    quality_score: int
    category: str | None = None
    summary: str

class EvidenceOutput(BaseModel):
    documents: List[CompressedDocument]
    words_compressed: int
    original_words: int
    compression_ratio: float

class FindingOutput(BaseModel):
    finding: str
    verified_claim_ids: List[str]

class AnalystLLMOutput(BaseModel):
    consensus_findings: List[FindingOutput]
    conflicting_findings: List[FindingOutput]
    emerging_trends: List[str]
    research_gaps: List[str]
    unique_insights: List[str]

class Finding(BaseModel):
    finding: str
    confidence: int
    supporting_sources: List[str]
    contradicting_sources: List[str]
    verified_claim_ids: List[str]

class AnalystOutput(BaseModel):
    consensus_findings: List[Finding]
    conflicting_findings: List[Finding]
    emerging_trends: List[str]
    research_gaps: List[str]
    unique_insights: List[str]
    average_confidence: float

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
