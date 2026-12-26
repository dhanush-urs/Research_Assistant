import os
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "evidence_graph.db")
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL") or f"sqlite+aiosqlite:///{DB_PATH}"

engine = create_async_engine(DATABASE_URL, echo=False)
async_session = async_sessionmaker(
    engine, expire_on_commit=False, class_=AsyncSession
)

Base = declarative_base()


async def _ensure_column(conn, table: str, column: str, ddl_type: str):
    """Safe additive SQLite migration: add column if missing without losing data."""
    res = await conn.execute(text(f"PRAGMA table_info({table})"))
    existing = {row[1] for row in res.fetchall()}
    if column not in existing:
        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Non-destructive additive migrations for existing evidence_graph.db
        await _ensure_column(conn, "sources", "session_id", "TEXT")
        await _ensure_column(conn, "sources", "authors_json", "TEXT")
        await _ensure_column(conn, "sources", "publication_year", "INTEGER")
        await _ensure_column(conn, "sources", "doi", "TEXT")
        await _ensure_column(conn, "sources", "venue", "TEXT")
        await _ensure_column(conn, "sources", "pdf_url", "TEXT")
        await _ensure_column(conn, "claims", "session_id", "TEXT")
        await _ensure_column(conn, "claims", "verification_status", "TEXT")
        await _ensure_column(conn, "claims", "confidence", "REAL")
        await _ensure_column(conn, "edges", "session_id", "TEXT")
