from pydantic import BaseModel, Field
from typing import List, Literal, Optional
from datetime import datetime
import uuid
import re

def make_claim_slug(claim: str) -> str:
    """Deterministic, short, readable ID from claim text. Never a UUID."""
    slug = re.sub(r'[^a-z0-9]+', '-', claim.lower())[:60].strip('-')
    return slug or "claim"

class ResearchRequest(BaseModel):
    query: str = Field(..., min_length=3, max_length=10000)

class IntentOutput(BaseModel):
    user_query: str
    resolved_topic: str
    domain: str
    aliases: List[str]
    scale: Literal["small", "medium", "large", "research"]

class PlannerOutput(BaseModel):
    research_goal: str
    tasks: List[str]
    is_comparison_query: bool = False

class MapperOutput(BaseModel):
    topic: str
    subtopics: List[str]

class Source(BaseModel):
    title: str
    url: str
    snippet: str
    credibility_score: float = 0.0
    domain: str = ""

class SearchOutput(BaseModel):
    sources: List[Source]
    filtered_count: int = 0
    duration: int = 0

class ExtractedDocument(BaseModel):
    title: str
    url: str
    content: str
    publication_date: str
    freshness_label: str = "Unknown"
    source_type: str
    word_count: int
    extraction_status: Literal["success", "failed", "timeout", "blocked"]
    domain: str | None = None
    quality_score: int | None = None
    quality_tier: str | None = None
    category: str | None = None
    duplicate_of: str | None = None
    status: str = Field("pending", description="pending, extracted, passed, rejected")
    reject_reason: Optional[str] = None

class ExtractorOutput(BaseModel):
    documents: List[ExtractedDocument]
    total_attempted: int
    total_successful: int
    total_words_extracted: int
    duration: int = 0

class Conflict(BaseModel):
    claim: str
    sources: List[str]
    conflict_detected: bool

class FactCheckOutput(BaseModel):
    documents: List[ExtractedDocument]
    rejected_documents: List[ExtractedDocument] = []
    conflicts: List[Conflict]
    duplicates_removed: int
    average_quality_score: float
    duration: int = 0

class StructuredClaim(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    atomic_statement: str = Field(description="The factual, atomic claim extracted from the text.", default="")
    exact_quote: str = Field(description="The exact word-for-word quote from the source supporting this claim.", default="")
    subject: str = Field(default="")
    predicate: str = Field(default="")
    object_value: str = Field(default="")
    claim_type: str = Field(default="")
    source_id: str = Field(default="")

class ClaimExtractionOutput(BaseModel):
    claims: List[StructuredClaim]
    total_extracted: int
    duration: int = 0
    debugger_logs: list = []

from pydantic import BaseModel, Field, model_validator
from typing import List, Optional, Any
import json

class EvidenceMatch(BaseModel):
    # Deterministic slug-based ID, never a UUID shown to users
    claim_id: str = Field(default="")
    claim: str = Field(default="")
    supporting_sources: List[str] = Field(default_factory=list)
    contradicting_sources: List[str] = Field(default_factory=list)
    support_count: int = Field(default=0)
    contradiction_count: int = Field(default=0)
    confidence: float = Field(default=0.0)

    def model_post_init(self, __context):
        if not self.claim_id and self.claim:
            self.claim_id = make_claim_slug(self.claim)
        elif not self.claim_id:
            self.claim_id = "unknown-claim"

class ClaimVerificationOutput(BaseModel):
    verified_claims: List[EvidenceMatch]
    conflicts: List[EvidenceMatch]
    total_rejected: int
    duration: int = 0
    
    @model_validator(mode='before')
    @classmethod
    def check_verified_claims(cls, data: Any) -> Any:
        if isinstance(data, dict):
            v_claims = data.get("verified_claims", [])
            if isinstance(v_claims, list):
                for i, vc in enumerate(v_claims):
                    if isinstance(vc, dict):
                        required = ['claim', 'supporting_sources', 'contradicting_sources', 'support_count', 'contradiction_count', 'confidence']
                        missing = [f for f in required if f not in vc]
                        if missing:
                            import json
                            print(json.dumps({"claimIndex": i, "verifiedClaim": vc}))
        return data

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

# ---------------------------------------------------------------------------
# Evidence Clustering schemas
# ---------------------------------------------------------------------------

class ClusterGroup(BaseModel):
    """A semantically coherent group of claims about the same subject."""
    cluster_id: str                         # slug-based, stable
    subject: str                            # dominant subject of the cluster
    representative_claim: str              # strongest / most supported claim text
    all_claims: List[str]                  # every claim text in the cluster
    supporting_sources: List[str]          # union of all supporting URLs
    contradicting_sources: List[str]       # union of all contradicting URLs
    support_count: int                     # distinct supporting sources
    contradiction_count: int
    has_contradiction: bool
    avg_confidence: int                    # averaged from member EvidenceMatches
    evidence_strength: float               # composite score for ranking
    claim_type: str = "fact"               # dominant claim type

class ClusteredEvidenceOutput(BaseModel):
    clusters: List[ClusterGroup]
    total_clusters: int
    high_strength_clusters: int            # evidence_strength > 50
    contradicted_clusters: int
    total_claims_processed: int
    total_sources_processed: int

# ---------------------------------------------------------------------------
# Structured citation (used by Writer to avoid raw URLs)
# ---------------------------------------------------------------------------

class CitedSource(BaseModel):
    ref_num: int                           # [1], [2], ...
    title: str
    url: str
    domain: str
    source_type: str
    quality_score: int
    quality_tier: str = "Tier 4"
    publication_date: str = "unknown"
    category: str = "Unknown"

# ---------------------------------------------------------------------------
# Analyst schemas
# ---------------------------------------------------------------------------

class FindingOutput(BaseModel):
    finding: str
    verified_claim_ids: List[str]

class AnalystLLMOutput(BaseModel):
    consensus_findings: List[FindingOutput]
    conflicting_findings: List[FindingOutput]
    emerging_trends: List[str]
    research_gaps: List[str]
    unique_insights: List[str]
    future_predictions: List[str]
    high_confidence_conclusions: List[str]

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
    future_predictions: List[str]
    high_confidence_conclusions: List[str]
    average_confidence: float
    is_partial: bool = False
    verification_coverage: float = 0.0    # percentage of claims that contributed to findings

class SessionRecord(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    query: str
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    report: str

class SessionMetrics(BaseModel):
    session_id: str
    query: str
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    sources_found: int = 0
    sources_used: int = 0
    total_words: int = 0
    successful_extractions: int = 0
    failed_extractions: int = 0
    claims_extracted: int = 0
    claims_verified: int = 0
    claims_rejected: int = 0
    verification_coverage: float = 0.0
    clusters_formed: int = 0
    findings_generated: int = 0
    findings_displayed: int = 0
    source_success_rate: float = 0.0
    source_failure_rate: float = 0.0

class SessionMetadata(BaseModel):
    session_id: str
    query: str
    created_at: str
    total_documents: int
    total_words: int
    successful_extractions: int
    failed_extractions: int

# ---------------------------------------------------------------------------
# Evidence Graph schemas (Phase 3)
# ---------------------------------------------------------------------------

class SourceNode(BaseModel):
    id: str
    url: str
    domain: str
    title: str
    source_type: str
    quality_score: float
    status: str = Field("pending", description="pending, extracted, passed, rejected")
    reject_reason: Optional[str] = None
    extraction_status: Optional[str] = None
    quality_tier: str = "Tier 4"
    credibility_score: float = 0.0
    domain_weight: float = 0.5
    author_idx: float = 0.2
    is_peer_reviewed: bool = False
    publication_date: str = "unknown"
    freshness_label: str = "Unknown"

class ClaimNode(BaseModel):
    id: str
    text: str
    subject: str

class EntityNode(BaseModel):
    id: str
    name: str
    type: str

class TopicNode(BaseModel):
    id: str
    name: str
    semantic_name: str | None = None

class Edge(BaseModel):
    source_id: str
    target_id: str
    relationship: str
    weight: float = 1.0

class EvidenceGraphOutput(BaseModel):
    source_nodes: List[SourceNode]
    claim_nodes: List[ClaimNode]
    entity_nodes: List[EntityNode]
    topic_nodes: List[TopicNode]
    edges: List[Edge]

# ---------------------------------------------------------------------------
# Consensus Engine schemas (Phase 5 & 6 & 8)
# ---------------------------------------------------------------------------

class ConsensusFinding(BaseModel):
    finding: str
    confidence: float
    confidence_explanation: str
    supporting_sources: List[str]
    contradicting_sources: List[str]
    supporting_claims: List[str]
    resolution_status: str = "Consensus"
    severity: str = "Low"

class EmergingFinding(ConsensusFinding):
    resolution_status: str = "Emerging"

class DisputedFinding(ConsensusFinding):
    resolution_status: str = "Disputed"
    opposing_evidence: str = ""

class ConsensusOutput(BaseModel):
    consensus_findings: List[ConsensusFinding]
    emerging_findings: List[EmergingFinding]
    disputed_findings: List[DisputedFinding]
    total_findings: int
