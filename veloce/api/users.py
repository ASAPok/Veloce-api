"""
Users API - User management endpoints
"""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List
from urllib.parse import quote

from ..exceptions import VeloceAPIError, VeloceNotFoundError

logger = logging.getLogger(__name__)


class UsersAPI:
    """User management operations"""
    
    def __init__(self, client):
        self.client = client
    
    @staticmethod
    def _user_path(username: str, suffix: str = "") -> str:
        return f"/user/{quote(str(username), safe='')}{suffix}"

    async def get(self, username: str) -> Optional[Dict[str, Any]]:
        """
        Get user by username
        
        Args:
            username: Username to fetch
            
        Returns:
            User data or None if not found
        """
        try:
            status, data = await self.client._request("GET", self._user_path(username))
            return data if status == 200 else None
        except VeloceNotFoundError:
            return None
    
    async def list(
        self,
        offset: int = 0,
        limit: int = 10,
        sort: str = "created_at",
        username: Optional[str] = None,
        status: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        List users with pagination
        
        Args:
            offset: Skip first N users
            limit: Max users to return
            sort: Sort field
            username: Filter by username (contains)
            status: Filter by status
            
        Returns:
            {"users": [...], "total": N}
        """
        params = {"offset": offset, "limit": limit, "sort": sort}
        if username:
            params["username"] = username
        if status:
            params["status"] = status
        
        status_code, data = await self.client._request("GET", "/users", params=params)
        return data if status_code == 200 else {"users": [], "total": 0}
    
    async def create_free(self, username: str) -> Optional[str]:
        """
        Create free tier user

        Args:
            username: Username to create
            
        Returns:
            Subscription URL or None
        """
        # First check if user exists
        existing = await self.get(username)
        
        if existing:
            current_status = existing.get("status")
            current_expire = existing.get("expire")
            now_ts = int(datetime.now().timestamp())

            # Never downgrade an active paid/unlimited user to the free tier.
            is_paid_or_unlimited = current_status in ("active", "on_hold") and (
                current_expire is None
                or current_expire == 0
                or (current_expire > 1 and current_expire > now_ts)
            )
            if is_paid_or_unlimited:
                logger.info(
                    "User %s already has an active paid subscription; "
                    "skipping free-tier downgrade",
                    username,
                )
                return await self.get_subscription_url(username)

            # User exists -> update to Free Tier settings
            try:
                await self.update(username, expire=1, data_limit=0, status="free", group_id=None)
            except Exception as e:
                logger.error(f"Failed to update user {username} to free: {e}")
            return await self.get_subscription_url(username)
        
        # User doesn't exist -> create new
        payload = {
            "username": str(username),
            "proxies": {"vless": {"flow": "xtls-rprx-vision"}},
            "inbounds": {},
            "expire": 1,
            "data_limit": 0,
            "status": "active"
        }
        
        try:
            status, resp = await self.client._request("POST", "/user", payload)
            if status in (200, 201):
                await asyncio.sleep(0.5)
                try:
                    await self.update(username, status="free")
                except Exception as e:
                    logger.error(f"Failed to set free status for {username}: {e}")
                return await self.get_subscription_url(username)
            else:
                logger.error(f"Failed to create user {username}: status={status}, resp={resp}")
        except Exception as e:
            logger.error(f"Exception creating free user {username}: {e}")
        
        return None
    
    async def create_paid(
        self,
        username: str,
        days: int,
        group_id: Optional[int] = 2,
    ) -> Optional[str]:
        """
        Create paid user with subscription

        Args:
            username: Username
            days: Subscription days
            group_id: Optional panel group ID (defaults to 2)
            
        Returns:
            Subscription URL
        """
        expire = int((datetime.now() + timedelta(days=days)).timestamp())
        
        payload: Dict[str, Any] = {
            "username": str(username),
            "proxies": {"vless": {"flow": "xtls-rprx-vision"}},
            "inbounds": {},
            "expire": expire,
            "data_limit": 0,
            "status": "active",
        }
        if group_id is not None:
            payload["group_id"] = group_id
        
        status, _ = await self.client._request("POST", "/user", payload)
        if status in (200, 201):
            return await self.get_subscription_url(username)
        return None

    async def set_paid_until(
        self,
        username: str,
        expire_ts: int,
        group_id: Optional[int] = 2,
    ) -> Optional[str]:
        """
        Set an existing or new user to paid until an exact Unix timestamp.

        Args:
            username: Username
            expire_ts: Paid subscription expiration timestamp
            group_id: Optional panel group ID (defaults to 2)

        Returns:
            Subscription URL
        """
        payload: Dict[str, Any] = {
            "expire": int(expire_ts),
            "status": "active",
            "data_limit": 0,
        }
        if group_id is not None:
            payload["group_id"] = group_id

        user = await self.get(username)
        if user:
            status, _ = await self.client._request("PUT", self._user_path(username), payload)
            if status == 200:
                return await self.get_subscription_url(username)
            return None

        payload.update({
            "username": str(username),
            "proxies": {"vless": {"flow": "xtls-rprx-vision"}},
            "inbounds": {},
        })
        status, _ = await self.client._request("POST", "/user", payload)
        if status in (200, 201):
            return await self.get_subscription_url(username)
        return None
    
    async def update(self, username: str, **kwargs) -> bool:
        """
        Update user

        Args:
            username: Username
            **kwargs: Fields to update (expire, data_limit, status,
                      whitelist_data_limit, data_limit_reset_strategy, etc.)
            
        Returns:
            True if successful
        """
        status, _ = await self.client._request("PUT", self._user_path(username), kwargs)
        return status == 200
    
    async def extend_subscription(
        self,
        username: str,
        days: int,
        group_id: Optional[int] = 2,
    ) -> Optional[str]:
        """
        Extend user subscription
        
        Args:
            username: Username
            days: Days to add
            group_id: Optional panel group ID (defaults to 2)
            
        Returns:
            Subscription URL
        """
        user = await self.get(username)
        
        if not user:
            return await self.create_paid(username, days, group_id=group_id)
        
        current_expire = user.get("expire") or 0
        now_ts = int(datetime.now().timestamp())
        
        if not current_expire or current_expire == 1 or current_expire < now_ts:
            new_expire = int((datetime.now() + timedelta(days=days)).timestamp())
        else:
            new_expire = current_expire + (days * 86400)
        
        payload: Dict[str, Any] = {"expire": new_expire, "status": "active"}
        if group_id is not None:
            payload["group_id"] = group_id
        status, _ = await self.client._request("PUT", self._user_path(username), payload)
        
        if status == 200:
            return await self.get_subscription_url(username)
        return None
    
    async def delete(self, username: str) -> bool:
        """Delete user"""
        status, _ = await self.client._request("DELETE", self._user_path(username))
        return status == 200
    
    async def ban(self, username: str) -> bool:
        """Ban (disable) user"""
        return await self.update(username, status="disabled")
    
    async def unban(self, username: str) -> bool:
        """Unban (enable) user"""
        return await self.update(username, status="active")
    
    async def reset_traffic(self, username: str) -> bool:
        """Reset user's used traffic"""
        try:
            status, _ = await self.client._request("POST", self._user_path(username, "/reset"))
            return status == 200
        except VeloceAPIError as e:
            logger.error(f"Failed to reset traffic for {username}: {e}")
            return False
    
    async def revoke_subscription(self, username: str) -> bool:
        """Revoke subscription URL (generate new token)"""
        try:
            status, _ = await self.client._request("POST", self._user_path(username, "/revoke_sub"))
            return status == 200
        except VeloceAPIError as e:
            logger.error(f"Failed to revoke subscription for {username}: {e}")
            return False
    
    async def get_subscription_url(self, username: str) -> Optional[str]:
        """
        Get subscription URL
        
        Args:
            username: Username
            
        Returns:
            Full subscription URL
        """
        user = await self.get(username)
        if not user:
            return None
        
        sub_url = user.get("subscription_url", "")
        if sub_url and sub_url.startswith("/"):
            base = self.client.base_url.removesuffix("/api")
            return f"{base.rstrip('/')}{sub_url}"
        
        return sub_url
    
    async def get_usage(self, username: str) -> Optional[Dict[str, Any]]:
        """
        Get user usage statistics including whitelist traffic.
        
        Returns:
            {
              "used_traffic": bytes,
              "lifetime_used_traffic": bytes,
              "whitelist_used_traffic": bytes,
              "whitelist_data_limit": bytes or None,
              "data_limit": bytes,
              "expire": timestamp,
              "status": str
            }
        """
        user = await self.get(username)
        if not user:
            return None
        
        return {
            "used_traffic": user.get("used_traffic", 0),
            "lifetime_used_traffic": user.get("lifetime_used_traffic", 0),
            "whitelist_used_traffic": user.get("whitelist_used_traffic", 0),
            "whitelist_data_limit": user.get("whitelist_data_limit", None),
            "data_limit": user.get("data_limit", 0),
            "expire": user.get("expire", 0),
            "status": user.get("status", "unknown"),
        }

    async def set_whitelist_limit(self, username: str, limit_bytes: int) -> bool:
        """
        Set (or update) the whitelist traffic quota for a user.
        
        Setting the limit also resets whitelist_used_traffic to 0
        (the panel does this automatically when whitelist_data_limit changes).
        
        Args:
            username: Username
            limit_bytes: Quota in bytes (0 = disable whitelist limit)
            
        Returns:
            True if successful
        """
        return await self.update(username, whitelist_data_limit=limit_bytes)

    async def get_whitelist_usage(self, username: str) -> Optional[Dict[str, Any]]:
        """
        Get whitelist-specific traffic usage for a user.
        
        Returns:
            {
              "whitelist_used_traffic": bytes,
              "whitelist_data_limit": bytes or None,
              "whitelist_remaining": bytes or None,
              "whitelist_percent": float or None
            }
            or None if user not found
        """
        user = await self.get(username)
        if not user:
            return None

        used = user.get("whitelist_used_traffic", 0) or 0
        limit = user.get("whitelist_data_limit", None)
        remaining = (limit - used) if limit else None
        percent = round(used / limit * 100, 2) if limit else None

        return {
            "whitelist_used_traffic": used,
            "whitelist_data_limit": limit,
            "whitelist_remaining": max(remaining, 0) if remaining is not None else None,
            "whitelist_percent": min(percent, 100.0) if percent is not None else None,
        }
