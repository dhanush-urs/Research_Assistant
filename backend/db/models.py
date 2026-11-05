from sqlalchemy import Column, String, Float, Boolean, ForeignKey
from .database import Base

class BaseModel(Base):
    __abstract__ = True

class SourceModel(BaseModel):
    __tablename__ = "sources"

    id = Column(String, primary_key=True)
    url = Column(String, unique=True, index=True)
    domain = Column(String)
    title = Column(String)
    source_type = Column(String)
    quality_score = Column(Float, default=0.0)
    credibility_score = Column(Float, default=0.0)
    domain_weight = Column(Float, default=0.5)
    author_idx = Column(Float, default=0.2)
    is_peer_reviewed = Column(Boolean, default=False)

class ClaimModel(BaseModel):
    __tablename__ = "claims"

    id = Column(String, primary_key=True)
    source_id = Column(String, ForeignKey("sources.id"), index=True)
    atomic_statement = Column(String)
    exact_quote = Column(String)
    subject = Column(String)
    predicate = Column(String)
    object_value = Column(String)
    claim_type = Column(String)
    # We will serialize embeddings to JSON string for SQLite, since pgvector isn't available
    embedding_json = Column(String, nullable=True) 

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
    source_id = Column(String, index=True)
    target_id = Column(String, index=True)
    relationship_type = Column(String) # SUPPORTS, CONTRADICTS, REFINES, DUPLICATES, RELATES_TO
    confidence = Column(Float, default=1.0)
    semantic_divergence = Column(Float, nullable=True)
