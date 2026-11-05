"""
Health Monitor for Research OS.

Provides comprehensive health monitoring for all plugins and system components.
"""

import asyncio
import psutil
from typing import Dict, List, Optional, Any
from datetime import datetime, timedelta
from pydantic import BaseModel, Field
import logging

from .plugin_registry import PluginRegistry
from .event_bus import EventBus, Event
from .plugin import PluginStatus, PluginHealth

logger = logging.getLogger(__name__)


class SystemHealth(BaseModel):
    """Overall system health"""
    status: str  # healthy, degraded, unhealthy
    uptime_seconds: float
    total_plugins: int
    healthy_plugins: int
    unhealthy_plugins: int
    cpu_percent: float
    memory_percent: float
    disk_percent: float
    last_check: datetime


class ComponentHealth(BaseModel):
    """Health of a specific component"""
    component_id: str
    component_type: str
    status: str
    uptime_seconds: float
    error_count: int
    last_error: Optional[str]
    latency_ms: float
    memory_mb: float
    cpu_percent: float
    last_check: datetime


class HealthCheckResult(BaseModel):
    """Result of a health check"""
    component_id: str
    healthy: bool
    checks: Dict[str, bool] = Field(default_factory=dict)
    metrics: Dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime


class HealthMonitor:
    """
    Comprehensive health monitoring for Research OS.
    
    Monitors plugin health, system resources, and component performance.
    Provides alerts and metrics for observability.
    """
    
    def __init__(self, plugin_registry: PluginRegistry, event_bus: EventBus):
        self.plugin_registry = plugin_registry
        self.event_bus = event_bus
        self.start_time = datetime.utcnow()
        self.health_history: List[SystemHealth] = []
        self.component_health: Dict[str, ComponentHealth] = {}
        self.alert_thresholds = {
            "cpu_percent": 80.0,
            "memory_percent": 85.0,
            "disk_percent": 90.0,
            "error_rate": 0.1,
            "latency_ms": 5000.0
        }
        self._monitoring_task: Optional[asyncio.Task] = None
        self._monitoring_interval = 30  # seconds
        
        # Subscribe to health-related events
        self.event_bus.subscribe("plugin_error", self._on_plugin_error)
        self.event_bus.subscribe("plugin_registered", self._on_plugin_registered)
        self.event_bus.subscribe("plugin_unregistered", self._on_plugin_unregistered)
    
    async def start_monitoring(self, interval_seconds: int = 30) -> None:
        """
        Start continuous health monitoring.
        
        Args:
            interval_seconds: Interval between health checks
        """
        self._monitoring_interval = interval_seconds
        self._monitoring_task = asyncio.create_task(self._monitor_loop())
        logger.info(f"Health monitoring started (interval: {interval_seconds}s)")
    
    async def stop_monitoring(self) -> None:
        """Stop continuous health monitoring"""
        if self._monitoring_task:
            self._monitoring_task.cancel()
            try:
                await self._monitoring_task
            except asyncio.CancelledError:
                pass
        logger.info("Health monitoring stopped")
    
    async def _monitor_loop(self) -> None:
        """Main monitoring loop"""
        while True:
            try:
                await self.check_system_health()
                await asyncio.sleep(self._monitoring_interval)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Health monitoring error: {e}")
                await asyncio.sleep(self._monitoring_interval)
    
    async def check_system_health(self) -> SystemHealth:
        """
        Check overall system health.
        
        Returns:
            SystemHealth with current status
        """
        # Get system resources
        cpu_percent = psutil.cpu_percent(interval=1)
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage('/')
        
        # Check plugin health
        plugin_health = await self.plugin_registry.check_all_health()
        
        total_plugins = len(plugin_health)
        healthy_plugins = sum(
            1 for health in plugin_health.values()
            if health.get("status") in [PluginStatus.IDLE.value, PluginStatus.RUNNING.value]
        )
        unhealthy_plugins = total_plugins - healthy_plugins
        
        # Determine overall status
        if unhealthy_plugins > 0 or cpu_percent > self.alert_thresholds["cpu_percent"]:
            status = "unhealthy"
        elif cpu_percent > self.alert_thresholds["cpu_percent"] * 0.8:
            status = "degraded"
        else:
            status = "healthy"
        
        uptime = (datetime.utcnow() - self.start_time).total_seconds()
        
        system_health = SystemHealth(
            status=status,
            uptime_seconds=uptime,
            total_plugins=total_plugins,
            healthy_plugins=healthy_plugins,
            unhealthy_plugins=unhealthy_plugins,
            cpu_percent=cpu_percent,
            memory_percent=memory.percent,
            disk_percent=disk.percent,
            last_check=datetime.utcnow()
        )
        
        # Store in history
        self.health_history.append(system_health)
        if len(self.health_history) > 1000:
            self.health_history.pop(0)
        
        # Emit health event if status changed
        if len(self.health_history) > 1:
            prev_status = self.health_history[-2].status
            if status != prev_status:
                await self.event_bus.emit(
                    "system_health_changed",
                    {
                        "previous_status": prev_status,
                        "current_status": status,
                        "health": system_health.model_dump()
                    },
                    source="health_monitor"
                )
        
        return system_health
    
    async def check_plugin_health(self, plugin_id: str) -> ComponentHealth:
        """
        Check health of a specific plugin.
        
        Args:
            plugin_id: ID of plugin
            
        Returns:
            ComponentHealth with plugin status
        """
        plugin = await self.plugin_registry.get_plugin(plugin_id)
        if not plugin:
            raise ValueError(f"Plugin {plugin_id} not found")
        
        health = await plugin.health_check()
        
        # Get system resource usage for this plugin
        process = psutil.Process()
        memory_mb = process.memory_info().rss / 1024 / 1024
        cpu_percent = process.cpu_percent()
        
        component_health = ComponentHealth(
            component_id=plugin_id,
            component_type=plugin.plugin_type,
            status=health.status.value,
            uptime_seconds=health.uptime_seconds,
            error_count=health.error_count,
            last_error=health.last_error,
            latency_ms=health.latency_ms,
            memory_mb=memory_mb,
            cpu_percent=cpu_percent,
            last_check=datetime.utcnow()
        )
        
        # Store component health
        self.component_health[plugin_id] = component_health
        
        return component_health
    
    async def run_health_check(self, plugin_id: str) -> HealthCheckResult:
        """
        Run comprehensive health check for a plugin.
        
        Args:
            plugin_id: ID of plugin
            
        Returns:
            HealthCheckResult with check results
        """
        plugin = await self.plugin_registry.get_plugin(plugin_id)
        if not plugin:
            return HealthCheckResult(
                component_id=plugin_id,
                healthy=False,
                timestamp=datetime.utcnow()
            )
        
        checks = {}
        metrics = {}
        
        # Check plugin status
        checks["status"] = plugin.status in [
            PluginStatus.IDLE,
            PluginStatus.RUNNING
        ]
        
        # Check plugin validation
        is_valid = await plugin.validate()
        checks["validation"] = is_valid
        
        # Check plugin health
        health = await plugin.health_check()
        checks["health"] = health.status in [
            PluginStatus.IDLE,
            PluginStatus.RUNNING
        ]
        
        # Check error rate
        checks["error_rate"] = health.error_count < 10
        
        # Collect metrics
        metrics.update({
            "status": plugin.status.value,
            "uptime_seconds": health.uptime_seconds,
            "error_count": health.error_count,
            "latency_ms": health.latency_ms,
            "memory_mb": health.memory_mb,
            "cpu_percent": health.cpu_percent
        })
        
        # Determine overall health
        healthy = all(checks.values())
        
        return HealthCheckResult(
            component_id=plugin_id,
            healthy=healthy,
            checks=checks,
            metrics=metrics,
            timestamp=datetime.utcnow()
        )
    
    async def get_health_history(
        self,
        since: Optional[datetime] = None,
        limit: int = 100
    ) -> List[SystemHealth]:
        """
        Get health history.
        
        Args:
            since: Filter by timestamp
            limit: Maximum number of records
            
        Returns:
            List of SystemHealth records
        """
        history = self.health_history
        
        if since:
            history = [h for h in history if h.last_check >= since]
        
        return history[-limit:]
    
    async def get_component_health(
        self,
        component_id: Optional[str] = None
    ) -> Dict[str, ComponentHealth]:
        """
        Get component health.
        
        Args:
            component_id: Optional component ID to filter by
            
        Returns:
            Dict of component health
        """
        if component_id:
            health = self.component_health.get(component_id)
            if health:
                return {component_id: health}
            return {}
        
        return self.component_health.copy()
    
    def set_alert_threshold(self, metric: str, value: float) -> None:
        """
        Set alert threshold for a metric.
        
        Args:
            metric: Metric name (cpu_percent, memory_percent, etc.)
            value: Threshold value
        """
        if metric in self.alert_thresholds:
            self.alert_thresholds[metric] = value
            logger.info(f"Alert threshold set: {metric} = {value}")
    
    async def _on_plugin_error(self, event) -> None:
        """Handle plugin error event"""
        plugin_id = event.data.get("plugin_id")
        logger.warning(f"Plugin error detected: {plugin_id}")
        
        # Update component health if exists
        if plugin_id in self.component_health:
            health = self.component_health[plugin_id]
            health.error_count += 1
            health.last_error = event.data.get("error")
            health.last_check = datetime.utcnow()
    
    async def _on_plugin_registered(self, event) -> None:
        """Handle plugin registered event"""
        plugin_id = event.data.get("plugin_id")
        logger.debug(f"Plugin registered for monitoring: {plugin_id}")
    
    async def _on_plugin_unregistered(self, event) -> None:
        """Handle plugin unregistered event"""
        plugin_id = event.data.get("plugin_id")
        self.component_health.pop(plugin_id, None)
        logger.debug(f"Plugin removed from monitoring: {plugin_id}")
