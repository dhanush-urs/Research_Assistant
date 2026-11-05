"""
Memory Degraded Mode Tests - Verify memory monitoring behavior.
"""
import pytest
from unittest.mock import patch, MagicMock
from graph.workflow_plugin import _check_memory

@pytest.fixture
def mock_state():
    return {
        "health": {},
        "event_queue": MagicMock(),
        "logs": [],
        "progress": [],
    }

@patch("graph.workflow_plugin.psutil.virtual_memory")
def test_check_memory_normal(mock_virtual_memory, mock_state):
    """Test memory check below threshold"""
    mock_virtual_memory.return_value = MagicMock(percent=50.0)
    
    _check_memory(mock_state, "extractor", "before")
    
    # Should log memory but not trigger degraded mode
    assert "degraded_mode" not in mock_state["health"] or mock_state["health"].get("degraded_mode") is not True
    mock_state["event_queue"].put_nowait.assert_called()

@patch("graph.workflow_plugin.psutil.virtual_memory")
def test_check_memory_degraded(mock_virtual_memory, mock_state):
    """Test memory check above threshold triggers degraded mode"""
    mock_virtual_memory.return_value = MagicMock(percent=90.0)
    
    _check_memory(mock_state, "extractor", "after")
    
    # Should trigger degraded mode
    assert mock_state["health"].get("degraded_mode") is True
    
    # Should emit warning event
    calls = mock_state["event_queue"].put_nowait.call_args_list
    warning_calls = [c for c in calls if c[0][0].get("status") == "warning"]
    assert len(warning_calls) > 0
    assert "High memory usage" in str(warning_calls[0])

@patch("graph.workflow_plugin.psutil.virtual_memory")
def test_check_memory_exception_handled(mock_virtual_memory, mock_state):
    """Test memory check handles psutil exceptions gracefully"""
    mock_virtual_memory.side_effect = Exception("psutil not available")
    
    # Should not raise
    _check_memory(mock_state, "extractor", "before")
    
    # State should be unchanged
    assert "degraded_mode" not in mock_state["health"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])