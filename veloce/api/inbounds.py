"""
Inbounds API - Inbound configuration management
"""

import asyncio
import logging
import time
from typing import Dict, Any, Optional, List, Set, Tuple
from urllib.parse import quote

from ..exceptions import VeloceAPIError, VeloceNotFoundError

logger = logging.getLogger(__name__)

# Protocols with a valid Panel settings_model for user proxies
# (excludes socks, http, wireguard, mtproto).
SUPPORTED_USER_PROTOCOLS: Tuple[str, ...] = (
    "vless",
    "vmess",
    "trojan",
    "shadowsocks",
    "hysteria2",
)


def _normalize_protocol(proto: Any) -> str:
    """Normalize protocol name (lowercase; map legacy 'hysteria' to 'hysteria2')."""
    normalized = str(proto or "").strip().lower()
    if normalized == "hysteria":
        return "hysteria2"
    return normalized


class InboundsAPI:
    """Inbound management operations"""

    def __init__(self, client):
        self.client = client
        self._enabled_protocols_cache: Optional[List[str]] = None
        self._enabled_protocols_ts: float = 0.0

    async def list(self) -> List[Dict[str, Any]]:
        """List all inbounds"""
        status, data = await self.client._request("GET", "/inbounds")
        return data if status == 200 else []

    async def list_node_inbounds(self) -> List[Dict[str, Any]]:
        """List all node inbounds"""
        status, data = await self.client._request("GET", "/inbounds/node-inbounds")
        return data if status == 200 and isinstance(data, list) else []

    async def list_virtual(self) -> List[Dict[str, Any]]:
        """List all virtual inbounds"""
        status, data = await self.client._request("GET", "/inbounds/virtual")
        return data if status == 200 and isinstance(data, list) else []

    def invalidate_enabled_protocols_cache(self) -> None:
        """Clear the cached enabled protocols list."""
        self._enabled_protocols_cache = None
        self._enabled_protocols_ts = 0.0

    async def get_enabled_protocols(
        self,
        *,
        force_refresh: bool = False,
        ttl: float = 60.0,
    ) -> List[str]:
        """
        Discover proxy protocols currently enabled on the Veloce panel.

        Tries ``GET /inbounds/enabled-protocols`` first, and falls back to
        combining ``GET /inbounds``, ``GET /inbounds/node-inbounds``, and
        ``GET /inbounds/virtual`` concurrently if the endpoint is unavailable.
        Results are filtered to ``SUPPORTED_USER_PROTOCOLS`` in deterministic
        order and cached in memory for ``ttl`` seconds when non-empty.
        """
        now = time.monotonic()
        if (
            not force_refresh
            and self._enabled_protocols_cache is not None
            and (now - self._enabled_protocols_ts) < ttl
        ):
            return list(self._enabled_protocols_cache)

        # Fast path: dedicated panel endpoint
        try:
            status, data = await self.client._request("GET", "/inbounds/enabled-protocols")
            if status == 200:
                raw_protocols: Optional[List[Any]] = None
                if isinstance(data, dict) and isinstance(data.get("protocols"), list):
                    raw_protocols = data["protocols"]
                elif isinstance(data, list):
                    raw_protocols = data

                if raw_protocols is not None:
                    discovered_fast = {_normalize_protocol(p) for p in raw_protocols}
                    result = [p for p in SUPPORTED_USER_PROTOCOLS if p in discovered_fast]
                    if result:
                        self._enabled_protocols_cache = list(result)
                        self._enabled_protocols_ts = time.monotonic()
                    return result
        except VeloceNotFoundError:
            pass
        except VeloceAPIError as exc:
            if exc.status_code != 404:
                logger.debug("GET /inbounds/enabled-protocols failed, falling back: %s", exc)

        # Fallback: gather master, node, and virtual inbounds concurrently
        inbounds_res, node_res, virtual_res = await asyncio.gather(
            self.client._request("GET", "/inbounds"),
            self.client._request("GET", "/inbounds/node-inbounds"),
            self.client._request("GET", "/inbounds/virtual"),
            return_exceptions=True,
        )

        discovered: Set[str] = set()

        # 1. Master /inbounds (dict: protocol -> list of inbound configs)
        if not isinstance(inbounds_res, Exception):
            st, payload = inbounds_res
            if st == 200 and isinstance(payload, dict):
                for proto, items in payload.items():
                    if isinstance(items, list) and len(items) > 0:
                        discovered.add(_normalize_protocol(proto))
        elif not isinstance(inbounds_res, VeloceNotFoundError):
            logger.debug("Fallback GET /inbounds failed: %s", inbounds_res)

        # 2. Node inbounds (/inbounds/node-inbounds)
        if not isinstance(node_res, Exception):
            st, payload = node_res
            if st == 200 and isinstance(payload, list):
                for item in payload:
                    if not isinstance(item, dict):
                        continue
                    if not item.get("is_active"):
                        continue
                    tag = str(item.get("tag") or "")
                    if tag.startswith(("MP_", "IN_MP_")):
                        continue
                    discovered.add(_normalize_protocol(item.get("protocol")))
        elif not isinstance(node_res, VeloceNotFoundError):
            logger.debug("Fallback GET /inbounds/node-inbounds failed: %s", node_res)

        # 3. Virtual inbounds (/inbounds/virtual)
        if not isinstance(virtual_res, Exception):
            st, payload = virtual_res
            if st == 200 and isinstance(payload, list):
                for item in payload:
                    if not isinstance(item, dict):
                        continue
                    if not item.get("is_active"):
                        continue
                    discovered.add(_normalize_protocol(item.get("protocol")))
        elif not isinstance(virtual_res, VeloceNotFoundError):
            logger.debug("Fallback GET /inbounds/virtual failed: %s", virtual_res)

        result = [p for p in SUPPORTED_USER_PROTOCOLS if p in discovered]
        if result:
            self._enabled_protocols_cache = list(result)
            self._enabled_protocols_ts = time.monotonic()
        return result

    async def get(self, inbound_tag: str) -> Optional[Dict[str, Any]]:
        """Get inbound by tag"""
        status, data = await self.client._request("GET", f"/inbound/{quote(str(inbound_tag), safe='')}")
        return data if status == 200 else None

    async def create(self, inbound_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Create inbound"""
        status, data = await self.client._request("POST", "/inbound", inbound_data)
        return data if status in (200, 201) else None

    async def update(self, inbound_tag: str, inbound_data: Dict[str, Any]) -> bool:
        """Update inbound"""
        status, _ = await self.client._request("PUT", f"/inbound/{quote(str(inbound_tag), safe='')}", inbound_data)
        return status == 200

    async def delete(self, inbound_tag: str) -> bool:
        """Delete inbound"""
        status, _ = await self.client._request("DELETE", f"/inbound/{quote(str(inbound_tag), safe='')}")
        return status == 200
