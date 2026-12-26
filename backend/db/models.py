from sqlalchemy import Boolean, Column, Float, ForeignKey, Integer, String, Text

from .database import Base


class BaseModel(Base):
    __abstract__ = True


class SessionModel(BaseModel):
    __tablename__ = "research_sessions"

    id = Column(String, primary_key=True)
    query = Column(Text, nullable=False)
    title = Column(String, nullable=True)
    status = Column(String, default="COMPLETED")
    created_at = Column(String, nullable=False, index=True)
    updated_at = Column(String, nullable=True)
    report = Column(Text, default="")
    metrics_json = Column(Text, nullable=True)
    state_json = Column(Text, nullable=True)
    project_id = Column(String, nullable=True, index=True)


class SourceModel(BaseModel):
    __tablename__ = "sources"

    id = Column(String, primary_key=True)
    session_id = Column(String, nullable=True, index=True)
    url = Column(String, unique=True, index=True)
    domain = Column(String)
    title = Column(String)
    source_type = Column(String)
    quality_score = Column(Float, default=0.0)
    credibility_score = Column(Float, default=0.0)
    domain_weight = Column(Float, default=0.5)
    author_idx = Column(Float, default=0.2)
    is_peer_reviewed = Column(Boolean, default=False)
    authors_json = Column(Text, nullable=True)
    publication_year = Column(Integer, nullable=True)
    doi = Column(String, nullable=True)
    venue = Column(String, nullable=True)
    pdf_url = Column(String, nullable=True)


class ClaimModel(BaseModel):
    __tablename__ = "claims"

    id = Column(String, primary_key=True)
    session_id = Column(String, nullable=True, index=True)
    source_id = Column(String, ForeignKey("sources.id"), index=True, nullable=True)
    atomic_statement = Column(String)
    exact_quote = Column(String)
    subject = Column(String)
    predicate = Column(String, nullable=True)
    object_value = Column(String, nullable=True)
    claim_type = Column(String, nullable=True)
    verification_status = Column(String, nullable=True)
    confidence = Column(Float, nullable=True)
    embedding_json = Column(Text, nullable=True)


class ConceptNode(BaseModel):
    __tablename__ = "concepts"
    id = Column(String, primary_key=True)
    canonical_name = Column(String)
    definition = Column(String)


class TopicNode(BaseModel):
    __tablename__ = "topics"
    id = Column(String, primary_key=True)
    semantic_label = Column(String)
    cluster_density = Column(Float, default=0.0)


class EdgeModel(BaseModel):
    __tablename__ = "edges"
    id = Column(String, primary_key=True)
    session_id = Column(String, nullable=True, index=True)
    source_id = Column(String, index=True)
    target_id = Column(String, index=True)
    relationship_type = Column(String)  # SUPPORTS, CONTRADICTS, REFINES, DUPLICATES, BELONGS_TO, RELATES_TO
    confidence = Column(Float, default=1.0)
    semantic_divergence = Column(Float, nullable=True)


class MemoryChunkModel(BaseModel):
    __tablename__ = "memory_chunks"

    id = Column(String, primary_key=True)
    session_id = Column(String, nullable=False, index=True)
    project_id = Column(String, nullable=True, index=True)
    source_url = Column(String, nullable=True)
    title = Column(String, nullable=True)
    content = Column(Text, nullable=False)
    created_at = Column(String, nullable=False)
    embedding_json = Column(Text, nullable=True)
