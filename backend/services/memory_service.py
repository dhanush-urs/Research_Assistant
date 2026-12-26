"""
SQLite-backed Research Memory & Knowledge Base for Research OS.

Reuses the existing SQLite database (no extra vector DB server required)
to store deduplicated document chunks with project/session isolation and
TF-IDF cosine semantic retrieval.
"""

import hashlib
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from db.database import async_session, init_db
from db.models import MemoryChunkModel

logger = logging.getLogger(__name__)


def _chunk_id(session_id: str, url: str, content: str) -> str:
    digest = hashlib.sha256(f"{session_id}|{url}|{content[:200]}".encode("utf-8")).hexdigest()[:20]
    return f"mem_{digest}"


async def store_session_memory(
    session_id: str,
    state: Dict[str, Any],
    project_id: Optional[str] = None,
) -> int:
    """Persist accepted documents and verified claims into cross-session research memory."""
    await init_db()
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    rows = []

    fc_docs = (state.get("fact_check") or {}).get("documents") or []
    for doc in fc_docs:
        if not isinstance(doc, dict) or doc.get("status") != "passed":
            continue
        content = (doc.get("content") or "").strip()
        if len(content) < 40:
            continue
        # Store concise chunks (up to 2 x 1200 chars per doc)
        for offset in range(0, min(len(content), 2400), 1200):
            piece = content[offset : offset + 1200].strip()
            if not piece:
                continue
            cid = _chunk_id(session_id, doc.get("url", ""), piece)
            rows.append({
                "id": cid,
                "session_id": session_id,
                "project_id": project_id,
                "source_url": doc.get("url", ""),
                "title": doc.get("title", ""),
                "content": piece,
                "created_at": now,
                "embedding_json": None,
            })

    verified = (state.get("claims") or {}).get("verified_claims") or []
    for vc in verified:
        if not isinstance(vc, dict):
            continue
        text = (vc.get("claim") or "").strip()
        if not text:
            continue
        src = (vc.get("supporting_sources") or [""])[0]
        cid = _chunk_id(session_id, src, f"CLAIM:{text}")
        rows.append({
            "id": cid,
            "session_id": session_id,
            "project_id": project_id,
            "source_url": src,
            "title": "Verified Claim",
            "content": text,
            "created_at": now,
            "embedding_json": None,
        })

    if not rows:
        return 0

    async with async_session() as db:
        for row in rows:
            stmt = sqlite_insert(MemoryChunkModel).values(**row).on_conflict_do_nothing(index_elements=["id"])
            await db.execute(stmt)
        await db.commit()
    return len(rows)


async def search_memory(
    query: str,
    project_id: Optional[str] = None,
    session_id: Optional[str] = None,
    top_k: int = 8,
) -> List[Dict[str, Any]]:
    """Retrieve relevant research memory chunks with optional project/session isolation."""
    if not query or not query.strip():
        return []
    await init_db()
    async with async_session() as db:
        stmt = select(MemoryChunkModel)
        if project_id:
            stmt = stmt.where(MemoryChunkModel.project_id == project_id)
        if session_id:
            stmt = stmt.where(MemoryChunkModel.session_id == session_id)
        res = await db.execute(stmt.limit(500))
        chunks = res.scalars().all()

    if not chunks:
        return []

    corpus = [c.content for c in chunks]
    try:
        vec = TfidfVectorizer(stop_words="english")
        matrix = vec.fit_transform([query] + corpus)
        sims = cosine_similarity(matrix[0:1], matrix[1:])[0]
    except ValueError:
        return []

    ranked = sorted(enumerate(sims), key=lambda x: -x[1])
    results = []
    for idx, score in ranked[:top_k]:
        if score <= 0.01:
            continue
        ch = chunks[idx]
        results.append({
            "id": ch.id,
            "session_id": ch.session_id,
            "project_id": ch.project_id,
            "source_url": ch.source_url,
            "title": ch.title,
            "content": ch.content,
            "created_at": ch.created_at,
            "score": round(float(score), 4),
        })
    return results
