import json
import os
import asyncio
from pathlib import Path
from datetime import datetime
from typing import Optional, Dict, Any
import logging

logger = logging.getLogger(__name__)


class SessionManager:
    """
    Manages session persistence with checkpointing and resume capability.
    """
    
    def __init__(self, storage_dir: str = "storage/sessions"):
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
    
    def save_checkpoint(self, session_id: str, state: Dict[str, Any], stage: str):
        """
        Save a checkpoint of the current workflow state.
        
        Args:
            session_id: Unique session identifier
            state: Current ResearchState
            stage: Current pipeline stage name
        """
        try:
            session_dir = self.storage_dir / session_id
            session_dir.mkdir(exist_ok=True)
            
            checkpoint_path = session_dir / f"checkpoint_{stage}.json"
            
            # Convert non-serializable objects
            serializable_state = self._make_serializable(state)
            
            checkpoint_data = {
                "session_id": session_id,
                "stage": stage,
                "timestamp": datetime.utcnow().isoformat(),
                "state": serializable_state
            }
            
            with open(checkpoint_path, "w") as f:
                json.dump(checkpoint_data, f, indent=2)
            
            # Also save as latest checkpoint
            latest_path = session_dir / "latest_checkpoint.json"
            with open(latest_path, "w") as f:
                json.dump(checkpoint_data, f, indent=2)
            
            logger.info(f"Saved checkpoint for session {session_id} at stage {stage}")
            
        except Exception as e:
            logger.error(f"Failed to save checkpoint for session {session_id}: {e}")
    
    def load_checkpoint(self, session_id: str, stage: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """
        Load a checkpoint for a session.
        
        Args:
            session_id: Unique session identifier
            stage: Specific stage to load (None for latest)
            
        Returns:
            Checkpoint data or None if not found
        """
        try:
            session_dir = self.storage_dir / session_id
            
            if not session_dir.exists():
                return None
            
            if stage:
                checkpoint_path = session_dir / f"checkpoint_{stage}.json"
            else:
                checkpoint_path = session_dir / "latest_checkpoint.json"
            
            if not checkpoint_path.exists():
                return None
            
            with open(checkpoint_path, "r") as f:
                checkpoint_data = json.load(f)
            
            logger.info(f"Loaded checkpoint for session {session_id} at stage {checkpoint_data.get('stage', 'unknown')}")
            return checkpoint_data
            
        except Exception as e:
            logger.error(f"Failed to load checkpoint for session {session_id}: {e}")
            return None
    
    def get_session_state(self, session_id: str) -> Optional[Dict[str, Any]]:
        """
        Get the latest state for a session.
        
        Args:
            session_id: Unique session identifier
            
        Returns:
            ResearchState or None if not found
        """
        checkpoint = self.load_checkpoint(session_id)
        if checkpoint:
            return checkpoint.get("state")
        return None
    
    def delete_session(self, session_id: str):
        """
        Delete all data for a session.
        
        Args:
            session_id: Unique session identifier
        """
        try:
            session_dir = self.storage_dir / session_id
            if session_dir.exists():
                import shutil
                shutil.rmtree(session_dir)
                logger.info(f"Deleted session {session_id}")
        except Exception as e:
            logger.error(f"Failed to delete session {session_id}: {e}")
    
    def list_sessions(self) -> list[Dict[str, Any]]:
        """
        List all sessions with their metadata.
        
        Returns:
            List of session metadata
        """
        sessions = []
        try:
            for session_dir in self.storage_dir.iterdir():
                if session_dir.is_dir():
                    latest_path = session_dir / "latest_checkpoint.json"
                    if latest_path.exists():
                        with open(latest_path, "r") as f:
                            checkpoint = json.load(f)
                        sessions.append({
                            "session_id": session_dir.name,
                            "stage": checkpoint.get("stage", "unknown"),
                            "timestamp": checkpoint.get("timestamp"),
                            "query": checkpoint.get("state", {}).get("query", "")
                        })
        except Exception as e:
            logger.error(f"Failed to list sessions: {e}")
        
        return sessions
    
    def _make_serializable(self, obj: Any) -> Any:
        """
        Convert non-serializable objects to serializable format.
        
        Args:
            obj: Object to convert
            
        Returns:
            Serializable version of the object
        """
        if isinstance(obj, dict):
            return {k: self._make_serializable(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self._make_serializable(item) for item in obj]
        elif isinstance(obj, (str, int, float, bool, type(None))):
            return obj
        elif hasattr(obj, 'model_dump'):
            return obj.model_dump()
        elif hasattr(obj, '__dict__'):
            return obj.__dict__
        else:
            return str(obj)


# Global session manager instance
session_manager = SessionManager()
