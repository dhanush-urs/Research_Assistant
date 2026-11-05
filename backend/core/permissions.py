"""
Permissions system for Research OS.

Manages permission checking and enforcement for plugins.
"""

from typing import Dict, List, Set, Optional, Any
from enum import Enum
from pydantic import BaseModel
import logging

from .plugin import Permission

logger = logging.getLogger(__name__)


class PermissionContext(BaseModel):
    """Context for permission checking"""
    plugin_id: str
    plugin_type: str
    operation: str
    resources: List[str] = []
    metadata: Dict[str, Any] = {}


class PermissionResult(BaseModel):
    """Result of permission check"""
    granted: bool
    denied_permissions: List[Permission] = []
    reason: Optional[str] = None


class PermissionManager:
    """
    Manages permission checking and enforcement.
    
    Plugins declare required permissions and the permission manager
    validates requests against available permissions.
    """
    
    def __init__(self):
        self.plugin_permissions: Dict[str, Set[Permission]] = {}
        self.global_permissions: Set[Permission] = set()
        self._initialized = False
    
    def initialize(self, global_permissions: List[Permission]) -> None:
        """
        Initialize the permission manager with global permissions.
        
        Args:
            global_permissions: List of globally available permissions
        """
        self.global_permissions = set(global_permissions)
        self._initialized = True
        logger.info(f"Permission manager initialized with {len(global_permissions)} global permissions")
    
    def register_plugin_permissions(
        self,
        plugin_id: str,
        permissions: List[Permission]
    ) -> None:
        """
        Register permissions required by a plugin.
        
        Args:
            plugin_id: ID of plugin
            permissions: List of required permissions
        """
        self.plugin_permissions[plugin_id] = set(permissions)
        logger.debug(f"Registered {len(permissions)} permissions for plugin {plugin_id}")
    
    def check_permission(
        self,
        permission: Permission,
        context: Optional[PermissionContext] = None
    ) -> bool:
        """
        Check if a permission is granted.
        
        Args:
            permission: Permission to check
            context: Optional context for the check
            
        Returns:
            True if permission is granted, False otherwise
        """
        # Check global permissions
        if permission in self.global_permissions:
            return True
        
        # Check plugin-specific permissions if context provided
        if context and context.plugin_id in self.plugin_permissions:
            if permission in self.plugin_permissions[context.plugin_id]:
                return True
        
        return False
    
    def check_permissions(
        self,
        permissions: List[Permission],
        context: Optional[PermissionContext] = None
    ) -> PermissionResult:
        """
        Check multiple permissions.
        
        Args:
            permissions: List of permissions to check
            context: Optional context for the check
            
        Returns:
            PermissionResult with check results
        """
        denied = []
        
        for permission in permissions:
            if not self.check_permission(permission, context):
                denied.append(permission)
        
        granted = len(denied) == 0
        reason = f"Denied permissions: {[p.value for p in denied]}" if denied else None
        
        return PermissionResult(
            granted=granted,
            denied_permissions=denied,
            reason=reason
        )
    
    def grant_global_permission(self, permission: Permission) -> None:
        """
        Grant a global permission.
        
        Args:
            permission: Permission to grant
        """
        self.global_permissions.add(permission)
        logger.info(f"Granted global permission: {permission.value}")
    
    def revoke_global_permission(self, permission: Permission) -> None:
        """
        Revoke a global permission.
        
        Args:
            permission: Permission to revoke
        """
        self.global_permissions.discard(permission)
        logger.info(f"Revoked global permission: {permission.value}")
    
    def get_plugin_permissions(self, plugin_id: str) -> Set[Permission]:
        """
        Get permissions for a plugin.
        
        Args:
            plugin_id: ID of plugin
            
        Returns:
            Set of permissions
        """
        return self.plugin_permissions.get(plugin_id, set())
    
    def get_all_permissions(self) -> Dict[str, List[str]]:
        """
        Get all permissions in the system.
        
        Returns:
            Dict mapping plugin IDs to permission lists
        """
        result = {
            "global": [p.value for p in self.global_permissions]
        }
        
        for plugin_id, permissions in self.plugin_permissions.items():
            result[plugin_id] = [p.value for p in permissions]
        
        return result


# Global permission manager instance
permission_manager = PermissionManager()
