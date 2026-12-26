import json
import logging
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from utils.security import safe_resolve_child_path

logger = logging.getLogger(__name__)


def _atomic_write_json(path: Path, payload: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_f:
            json.dump(payload, tmp_f, indent=2, default=str)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class SessionManager:
    """Manages session checkpointing and recovery with path-traversal protection and atomic writes."""

    def __init__(self, storage_dir: Optional[str] = None):
        default_dir = Path(__file__).resolve().parent.parent / "storage" / "sessions"
        self.storage_dir = Path(storage_dir) if storage_dir else default_dir
        self.storage_dir.mkdir(parents=True, exist_ok=True)

    def _session_dir(self, session_id: str) -> Path:
        return safe_resolve_child_path(self.storage_dir, session_id)

    def save_checkpoint(self, session_id: str, state: Dict[str, Any], stage: str):
        try:
            session_dir = self._session_dir(session_id)
            session_dir.mkdir(parents=True, exist_ok=True)
            safe_stage = "".join(c for c in stage if c.isalnum() or c in ("_", "-"))[:64] or "stage"
            checkpoint_path = session_dir / f"checkpoint_{safe_stage}.json"
            serializable_state = self._make_serializable(state)
            checkpoint_data = {
                "session_id": session_id,
                "stage": safe_stage,
                "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "state": serializable_state,
            }
            _atomic_write_json(checkpoint_path, checkpoint_data)
            _atomic_write_json(session_dir / "latest_checkpoint.json", checkpoint_data)
            logger.info(f"Saved checkpoint for session {session_id} at stage {safe_stage}")
        except Exception as exc:
            logger.error(f"Failed to save checkpoint for session {session_id}: {exc}")

    def load_checkpoint(self, session_id: str, stage: Optional[str] = None) -> Optional[Dict[str, Any]]:
        try:
            session_dir = self._session_dir(session_id)
            if not session_dir.exists():
                return None
            if stage:
                safe_stage = "".join(c for c in stage if c.isalnum() or c in ("_", "-"))[:64]
                checkpoint_path = session_dir / f"checkpoint_{safe_stage}.json"
            else:
                checkpoint_path = session_dir / "latest_checkpoint.json"
            if not checkpoint_path.exists():
                return None
            with open(checkpoint_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as exc:
            logger.error(f"Failed to load checkpoint for session {session_id}: {exc}")
            return None

    def get_session_state(self, session_id: str) -> Optional[Dict[str, Any]]:
        checkpoint = self.load_checkpoint(session_id)
        return checkpoint.get("state") if checkpoint else None

    def delete_session(self, session_id: str):
        try:
            session_dir = self._session_dir(session_id)
            if session_dir.exists() and session_dir != self.storage_dir.resolve():
                shutil.rmtree(session_dir)
                logger.info(f"Deleted session checkpoints for {session_id}")
        except Exception as exc:
            logger.error(f"Failed to delete session {session_id}: {exc}")

    def list_sessions(self) -> list[Dict[str, Any]]:
        sessions = []
        try:
            for session_dir in self.storage_dir.iterdir():
                if session_dir.is_dir():
                    latest_path = session_dir / "latest_checkpoint.json"
                    if latest_path.exists():
                        with open(latest_path, "r", encoding="utf-8") as f:
                            checkpoint = json.load(f)
                        sessions.append({
                            "session_id": session_dir.name,
                            "stage": checkpoint.get("stage", "unknown"),
                            "timestamp": checkpoint.get("timestamp"),
                            "query": checkpoint.get("state", {}).get("query", ""),
                        })
        except Exception as exc:
            logger.error(f"Failed to list sessions: {exc}")
        return sessions

    def _make_serializable(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: self._make_serializable(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._make_serializable(item) for item in obj]
        if isinstance(obj, (str, int, float, bool, type(None))):
            return obj
        if hasattr(obj, "model_dump"):
            return obj.model_dump()
        if hasattr(obj, "__dict__"):
            return {k: self._make_serializable(v) for k, v in obj.__dict__.items() if not k.startswith("_")}
        return str(obj)


session_manager = SessionManager()
