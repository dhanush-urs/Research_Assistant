"""
Tests for the event bus system.
"""

import pytest
import asyncio
from datetime import datetime

from core.event_bus import EventBus, Event


class TestEventBus:
    """Test suite for EventBus"""
    
    @pytest.fixture
    def event_bus(self):
        """Fixture for event bus"""
        return EventBus(max_history=100)
    
    @pytest.mark.asyncio
    async def test_emit_event(self, event_bus):
        """Test event emission"""
        event = await event_bus.emit(
            "test_event",
            {"key": "value"},
            source="test_source"
        )
        
        assert event.event_type == "test_event"
        assert event.data == {"key": "value"}
        assert event.source == "test_source"
        assert isinstance(event.timestamp, datetime)
    
    @pytest.mark.asyncio
    async def test_subscribe_and_emit(self, event_bus):
        """Test subscription and event delivery"""
        received_events = []
        
        def callback(event):
            received_events.append(event)
        
        event_bus.subscribe("test_event", callback)
        
        await event_bus.emit("test_event", {"data": "test"})
        
        assert len(received_events) == 1
        assert received_events[0].event_type == "test_event"
        assert received_events[0].data == {"data": "test"}
    
    @pytest.mark.asyncio
    async def test_async_callback(self, event_bus):
        """Test async callback"""
        received_events = []
        
        async def async_callback(event):
            received_events.append(event)
            await asyncio.sleep(0.01)
        
        event_bus.subscribe("test_event", async_callback)
        
        await event_bus.emit("test_event", {"data": "test"})
        
        assert len(received_events) == 1
    
    @pytest.mark.asyncio
    async def test_unsubscribe(self, event_bus):
        """Test unsubscription"""
        received_events = []
        
        def callback(event):
            received_events.append(event)
        
        event_bus.subscribe("test_event", callback)
        await event_bus.emit("test_event", {"data": "test1"})
        
        assert len(received_events) == 1
        
        event_bus.unsubscribe("test_event", callback)
        await event_bus.emit("test_event", {"data": "test2"})
        
        assert len(received_events) == 1  # Should not receive second event
    
    @pytest.mark.asyncio
    async def test_event_history(self, event_bus):
        """Test event history"""
        await event_bus.emit("event1", {"data": "test1"})
        await event_bus.emit("event2", {"data": "test2"})
        await event_bus.emit("event3", {"data": "test3"})
        
        history = await event_bus.get_history()
        
        assert len(history) == 3
        assert history[0].event_type == "event1"
        assert history[1].event_type == "event2"
        assert history[2].event_type == "event3"
    
    @pytest.mark.asyncio
    async def test_event_history_filtering(self, event_bus):
        """Test event history filtering"""
        await event_bus.emit("event1", {"data": "test1"})
        await event_bus.emit("event2", {"data": "test2"})
        await event_bus.emit("event1", {"data": "test3"})
        
        # Filter by event type
        history = await event_bus.get_history(event_type="event1")
        
        assert len(history) == 2
        assert all(e.event_type == "event1" for e in history)
    
    @pytest.mark.asyncio
    async def test_event_history_limit(self, event_bus):
        """Test event history limit"""
        for i in range(20):
            await event_bus.emit(f"event{i}", {"data": i})
        
        history = await event_bus.get_history(limit=5)
        
        assert len(history) == 5
        assert history[0].event_type == "event15"
        assert history[4].event_type == "event19"
    
    @pytest.mark.asyncio
    async def test_subscriber_count(self, event_bus):
        """Test subscriber count"""
        def callback1(event):
            pass
        
        def callback2(event):
            pass
        
        event_bus.subscribe("test_event", callback1)
        assert event_bus.get_subscriber_count("test_event") == 1
        
        event_bus.subscribe("test_event", callback2)
        assert event_bus.get_subscriber_count("test_event") == 2
        
        event_bus.unsubscribe("test_event", callback1)
        assert event_bus.get_subscriber_count("test_event") == 1
    
    @pytest.mark.asyncio
    async def test_get_all_event_types(self, event_bus):
        """Test getting all event types"""
        event_bus.subscribe("event1", lambda e: None)
        event_bus.subscribe("event2", lambda e: None)
        event_bus.subscribe("event3", lambda e: None)
        
        event_types = event_bus.get_all_event_types()
        
        assert len(event_types) == 3
        assert "event1" in event_types
        assert "event2" in event_types
        assert "event3" in event_types
    
    @pytest.mark.asyncio
    async def test_clear_history(self, event_bus):
        """Test clearing event history"""
        await event_bus.emit("event1", {"data": "test1"})
        await event_bus.emit("event2", {"data": "test2"})
        
        assert len(event_bus.event_history) == 2
        
        event_bus.clear_history()
        
        assert len(event_bus.event_history) == 0
    
    @pytest.mark.asyncio
    async def test_get_stats(self, event_bus):
        """Test getting event bus statistics"""
        event_bus.subscribe("event1", lambda e: None)
        event_bus.subscribe("event2", lambda e: None)
        
        await event_bus.emit("event1", {"data": "test1"})
        await event_bus.emit("event2", {"data": "test2"})
        
        stats = event_bus.get_stats()
        
        assert stats["total_events"] == 2
        assert stats["history_size"] == 2
        assert stats["event_types"] == 2
        assert stats["subscribers"]["event1"] == 1
        assert stats["subscribers"]["event2"] == 1
    
    @pytest.mark.asyncio
    async def test_correlation_id(self, event_bus):
        """Test correlation ID"""
        event = await event_bus.emit(
            "test_event",
            {"data": "test"},
            correlation_id="test_correlation"
        )
        
        assert event.correlation_id == "test_correlation"
    
    @pytest.mark.asyncio
    async def test_metadata(self, event_bus):
        """Test event metadata"""
        event = await event_bus.emit(
            "test_event",
            {"data": "test"},
            metadata={"meta_key": "meta_value"}
        )
        
        assert event.metadata == {"meta_key": "meta_value"}
