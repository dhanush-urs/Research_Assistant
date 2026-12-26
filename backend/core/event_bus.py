"""
Event Bus for Research OS.

Provides system-wide event-driven communication between all components.
"""

import asyncio
import json
from typing import Dict, Any, Callable, List, Optional
from collections import defaultdict, deque
from datetime import datetime, timezone
from pydantic import BaseModel
import logging

logger = logging.getLogger(__name__)


class Event(BaseModel):
    """System event"""
    event_type: str
    data: Dict[str, Any]
    source: Optional[str] = None
    timestamp: datetime
    correlation_id: Optional[str] = None
    metadata: Dict[str, Any] = {}


class EventBus:
    """
    Central event bus for system-wide communication.
    
    Components communicate by publishing events and subscribing
    to event types they care about.
    """
    
    def __init__(self, max_history: int = 10000):
        self.subscribers: Dict[str, List[Callable]] = defaultdict(list)
        self.event_history: deque[Event] = deque(maxlen=max_history)
        self.max_history = max_history
        self._lock = asyncio.Lock()
        self._event_counter = 0
    
    async def emit(
        self,
        event_type: str,
        data: Dict[str, Any],
        source: Optional[str] = None,
        correlation_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Event:
        """
        Emit an event to all subscribers.
        
        Args:
            event_type: Type of event
            data: Event data
            source: Source of the event
            correlation_id: Correlation ID for tracking
            metadata: Additional metadata
            
        Returns:
            The emitted Event object
        """
        event = Event(
            event_type=event_type,
            data=data,
            source=source,
            timestamp=datetime.now(timezone.utc),
            correlation_id=correlation_id,
            metadata=metadata or {}
        )
        
        async with self._lock:
            self.event_history.append(event)
            self._event_counter += 1
        
        # Notify subscribers
        subscribers = self.subscribers.get(event_type, [])
        for callback in subscribers:
            try:
                if asyncio.iscoroutinefunction(callback):
                    await callback(event)
                else:
                    callback(event)
            except Exception as e:
                logger.error(f"Event callback error for {event_type}: {e}")
        
        logger.debug(f"Emitted event: {event_type} (total: {self._event_counter})")
        return event
    
    def subscribe(
        self,
        event_type: str,
        callback: Callable
    ) -> None:
        """
        Subscribe to an event type.
        
        Args:
            event_type: Type of event to subscribe to
            callback: Callback function to invoke on event
        """
        self.subscribers[event_type].append(callback)
        logger.debug(f"Subscribed to {event_type}: {callback.__name__}")
    
    def unsubscribe(
        self,
        event_type: str,
        callback: Callable
    ) -> None:
        """
        Unsubscribe from an event type.
        
        Args:
            event_type: Type of event to unsubscribe from
            callback: Callback function to remove
        """
        if callback in self.subscribers[event_type]:
            self.subscribers[event_type].remove(callback)
            logger.debug(f"Unsubscribed from {event_type}: {callback.__name__}")
    
    async def get_history(
        self,
        event_type: Optional[str] = None,
        since: Optional[datetime] = None,
        source: Optional[str] = None,
        correlation_id: Optional[str] = None,
        limit: int = 100
    ) -> List[Event]:
        """
        Get event history with optional filtering.
        
        Args:
            event_type: Filter by event type
            since: Filter events since this timestamp
            source: Filter by source
            correlation_id: Filter by correlation ID
            limit: Maximum number of events to return
            
        Returns:
            List of matching events
        """
        events = list(self.event_history)
        
        if event_type:
            events = [e for e in events if e.event_type == event_type]
        
        if since:
            events = [e for e in events if e.timestamp >= since]
        
        if source:
            events = [e for e in events if e.source == source]
        
        if correlation_id:
            events = [e for e in events if e.correlation_id == correlation_id]
        
        return events[-limit:]
    
    def get_subscriber_count(self, event_type: str) -> int:
        """Get number of subscribers for an event type"""
        return len(self.subscribers.get(event_type, []))
    
    def get_all_event_types(self) -> List[str]:
        """Get all event types that have subscribers"""
        return list(self.subscribers.keys())
    
    def clear_history(self) -> None:
        """Clear event history"""
        self.event_history.clear()
        self._event_counter = 0
        logger.info("Event history cleared")
    
    def get_stats(self) -> Dict[str, Any]:
        """Get event bus statistics"""
        return {
            "total_events": self._event_counter,
            "history_size": len(self.event_history),
            "event_types": len(self.subscribers),
            "subscribers": {
                event_type: len(subs)
                for event_type, subs in self.subscribers.items()
            }
        }


# Global event bus instance
event_bus = EventBus()
