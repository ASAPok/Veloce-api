"""Unit tests for dynamic protocol discovery and user creation in veloce."""

import os
import sys
import unittest
from unittest.mock import AsyncMock, patch

# Ensure local Veloce-api package takes precedence regardless of CWD
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from veloce.api.inbounds import InboundsAPI, SUPPORTED_USER_PROTOCOLS
from veloce.api.users import DEFAULT_VLESS_FLOW, UsersAPI, _build_proxies
from veloce.client import VeloceClient
from veloce.enums import ProxyType
from veloce.exceptions import VeloceNotFoundError, VeloceValidationError


class TestProxyTypeEnum(unittest.TestCase):
    def test_proxy_type_members(self):
        self.assertEqual(ProxyType.VMESS.value, "vmess")
        self.assertEqual(ProxyType.VLESS.value, "vless")
        self.assertEqual(ProxyType.TROJAN.value, "trojan")
        self.assertEqual(ProxyType.SHADOWSOCKS.value, "shadowsocks")
        self.assertEqual(ProxyType.HYSTERIA2.value, "hysteria2")
        self.assertEqual(ProxyType.WIREGUARD.value, "wireguard")
        self.assertEqual(ProxyType.MTPROTO.value, "mtproto")


class TestBuildProxies(unittest.TestCase):
    def test_default_flow_and_other_protocols(self):
        proxies = _build_proxies(["vless", "trojan", "hysteria2"])
        self.assertEqual(
            proxies,
            {
                "vless": {"flow": DEFAULT_VLESS_FLOW} if DEFAULT_VLESS_FLOW else {},
                "trojan": {},
                "hysteria2": {},
            },
        )

    def test_custom_vless_flow(self):
        proxies = _build_proxies(["vless", "vmess"], vless_flow="custom-flow")
        self.assertEqual(
            proxies,
            {"vless": {"flow": "custom-flow"}, "vmess": {}},
        )

    def test_empty_vless_flow(self):
        proxies = _build_proxies(["vless"], vless_flow="")
        self.assertEqual(proxies, {"vless": {}})


class TestInboundsDynamicProtocols(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = VeloceClient("https://panel.example/api", "test-key")
        self.inbounds: InboundsAPI = self.client.inbounds

    async def test_list_node_inbounds_and_virtual(self):
        async def fake_request(method, endpoint, *args, **kwargs):
            if endpoint == "/inbounds/node-inbounds":
                return (200, [{"tag": "N1", "protocol": "vless", "is_active": True}])
            if endpoint == "/inbounds/virtual":
                return (200, [{"tag": "V1", "protocol": "hysteria2", "is_active": True}])
            return (404, {})

        self.client._request = AsyncMock(side_effect=fake_request)
        node_list = await self.inbounds.list_node_inbounds()
        virt_list = await self.inbounds.list_virtual()
        self.assertEqual(len(node_list), 1)
        self.assertEqual(node_list[0]["tag"], "N1")
        self.assertEqual(len(virt_list), 1)
        self.assertEqual(virt_list[0]["tag"], "V1")

    async def test_fast_path_dict_response_filters_and_normalizes(self):
        self.client._request = AsyncMock(
            return_value=(
                200,
                {
                    "protocols": [
                        "hysteria",
                        "wireguard",
                        "mtproto",
                        "socks",
                        "http",
                        "trojan",
                        "VLESS",
                    ]
                },
            )
        )

        result = await self.inbounds.get_enabled_protocols()
        self.assertEqual(result, ["vless", "trojan", "hysteria2"])
        self.client._request.assert_awaited_once_with("GET", "/inbounds/enabled-protocols")

    async def test_fast_path_list_response(self):
        self.client._request = AsyncMock(
            return_value=(200, ["shadowsocks", "hysteria", "wireguard"])
        )
        result = await self.inbounds.get_enabled_protocols()
        self.assertEqual(result, ["shadowsocks", "hysteria2"])

    async def test_fallback_on_404_filters_and_merges(self):
        async def fake_request(method, endpoint, *args, **kwargs):
            if endpoint == "/inbounds/enabled-protocols":
                raise VeloceNotFoundError("Not found", status_code=404)
            if endpoint == "/inbounds":
                return (
                    200,
                    {
                        "vless": [{"tag": "VLESS_TCP"}],
                        "vmess": [],
                        "socks": [{"tag": "SOCKS_IN"}],
                        "http": [{"tag": "HTTP_IN"}],
                    },
                )
            if endpoint == "/inbounds/node-inbounds":
                return (
                    200,
                    [
                        {"tag": "MP_hidden_trojan", "protocol": "trojan", "is_active": True},
                        {"tag": "IN_MP_hidden_ss", "protocol": "shadowsocks", "is_active": True},
                        {"tag": "IN_inactive_vmess", "protocol": "vmess", "is_active": False},
                        {"tag": "IN_active_hy", "protocol": "hysteria", "is_active": True},
                        {"tag": "IN_wg", "protocol": "wireguard", "is_active": True},
                        {"tag": "IN_mt", "protocol": "mtproto", "is_active": True},
                    ],
                )
            if endpoint == "/inbounds/virtual":
                return (
                    200,
                    [
                        {"tag": "VIRT_trojan", "protocol": "trojan", "is_active": True},
                        {"tag": "VIRT_ss_off", "protocol": "shadowsocks", "is_active": False},
                    ],
                )
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)

        result = await self.inbounds.get_enabled_protocols()
        self.assertEqual(result, ["vless", "trojan", "hysteria2"])

    async def test_fallback_tolerates_individual_endpoint_errors(self):
        async def fake_request(method, endpoint, *args, **kwargs):
            if endpoint == "/inbounds/enabled-protocols":
                raise VeloceNotFoundError("Not found", status_code=404)
            if endpoint == "/inbounds":
                return (200, {"vless": [{"tag": "VLESS_MAIN"}]})
            if endpoint == "/inbounds/node-inbounds":
                raise VeloceNotFoundError("Not found", status_code=404)
            if endpoint == "/inbounds/virtual":
                raise RuntimeError("temporary failure")
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)
        result = await self.inbounds.get_enabled_protocols()
        self.assertEqual(result, ["vless"])

    async def test_cache_ttl_force_refresh_and_invalidation(self):
        calls = 0

        async def fake_request(method, endpoint, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return (200, {"protocols": ["vless"]})
            return (200, {"protocols": ["vless", "trojan"]})

        self.client._request = AsyncMock(side_effect=fake_request)

        # Initial fetch
        first = await self.inbounds.get_enabled_protocols(ttl=60.0)
        self.assertEqual(first, ["vless"])
        self.assertEqual(calls, 1)

        # Mutating returned list must not corrupt cache
        first.append("shadowsocks")

        # Cached hit
        second = await self.inbounds.get_enabled_protocols(ttl=60.0)
        self.assertEqual(second, ["vless"])
        self.assertEqual(calls, 1)

        # Force refresh bypasses cache
        third = await self.inbounds.get_enabled_protocols(force_refresh=True, ttl=60.0)
        self.assertEqual(third, ["vless", "trojan"])
        self.assertEqual(calls, 2)

        # Invalidate cache forces re-fetch on next call
        self.inbounds.invalidate_enabled_protocols_cache()
        fourth = await self.inbounds.get_enabled_protocols(ttl=60.0)
        self.assertEqual(fourth, ["vless", "trojan"])
        self.assertEqual(calls, 3)

        # TTL expiration triggers refresh
        self.inbounds._enabled_protocols_ts -= 120.0
        fifth = await self.inbounds.get_enabled_protocols(ttl=60.0)
        self.assertEqual(fifth, ["vless", "trojan"])
        self.assertEqual(calls, 4)

    async def test_empty_result_is_not_cached(self):
        calls = 0

        async def fake_request(method, endpoint, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return (200, {"protocols": ["wireguard"]})
            return (200, {"protocols": ["vless"]})

        self.client._request = AsyncMock(side_effect=fake_request)

        first = await self.inbounds.get_enabled_protocols()
        self.assertEqual(first, [])
        self.assertIsNone(self.inbounds._enabled_protocols_cache)

        second = await self.inbounds.get_enabled_protocols()
        self.assertEqual(second, ["vless"])
        self.assertEqual(calls, 2)

    async def test_supported_protocols_constant(self):
        self.assertEqual(
            SUPPORTED_USER_PROTOCOLS,
            ("vless", "vmess", "trojan", "shadowsocks", "hysteria2"),
        )


class TestUsersDynamicProxies(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = VeloceClient("https://panel.example/api", "test-key")
        self.users: UsersAPI = self.client.users

    async def test_create_free_uses_dynamic_protocols(self):
        post_payloads = []
        created = False

        async def fake_request(method, endpoint, json_data=None, **kwargs):
            nonlocal created
            if method == "GET" and endpoint == "/user/alice":
                if not created:
                    raise VeloceNotFoundError("not found", status_code=404)
                return (200, {"username": "alice", "subscription_url": "/sub/alice"})
            if method == "GET" and endpoint == "/inbounds/enabled-protocols":
                return (200, {"protocols": ["vless", "trojan"]})
            if method == "POST" and endpoint == "/user":
                post_payloads.append(json_data)
                created = True
                return (200, {"username": "alice"})
            if method == "PUT" and endpoint == "/user/alice":
                return (200, {"username": "alice", "status": "free"})
            raise AssertionError(f"Unexpected {method} {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)

        with patch("veloce.api.users.asyncio.sleep", new=AsyncMock()):
            url = await self.users.create_free("alice")

        self.assertEqual(url, "https://panel.example/sub/alice")
        self.assertEqual(len(post_payloads), 1)
        self.assertEqual(
            post_payloads[0]["proxies"],
            {
                "vless": {"flow": DEFAULT_VLESS_FLOW},
                "trojan": {},
            },
        )
        self.assertNotIn("hysteria2", post_payloads[0]["proxies"])

    async def test_create_paid_uses_dynamic_protocols_and_explicit_override(self):
        post_payloads = []

        async def fake_request(method, endpoint, json_data=None, **kwargs):
            if method == "GET" and endpoint == "/inbounds/enabled-protocols":
                return (200, {"protocols": ["vless"]})
            if method == "POST" and endpoint == "/user":
                post_payloads.append(json_data)
                return (200, {"username": json_data["username"]})
            if method == "GET" and endpoint.startswith("/user/"):
                return (200, {"subscription_url": f"/sub/{endpoint.split('/')[-1]}"})
            raise AssertionError(f"Unexpected {method} {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)

        url1 = await self.users.create_paid("bob", 30)
        self.assertEqual(url1, "https://panel.example/sub/bob")
        self.assertEqual(
            post_payloads[0]["proxies"],
            {"vless": {"flow": DEFAULT_VLESS_FLOW}},
        )

        # Explicit proxies override skips discovery
        url2 = await self.users.create_paid(
            "carol",
            30,
            proxies={"vmess": {}},
        )
        self.assertEqual(url2, "https://panel.example/sub/carol")
        self.assertEqual(post_payloads[1]["proxies"], {"vmess": {}})

    async def test_set_paid_until_new_user_uses_dynamic_protocols(self):
        post_payloads = []
        created = False

        async def fake_request(method, endpoint, json_data=None, **kwargs):
            nonlocal created
            if method == "GET" and endpoint == "/user/dave":
                if not created:
                    raise VeloceNotFoundError("not found", status_code=404)
                return (200, {"username": "dave", "subscription_url": "/sub/dave"})
            if method == "GET" and endpoint == "/inbounds/enabled-protocols":
                return (200, {"protocols": ["vless", "shadowsocks"]})
            if method == "POST" and endpoint == "/user":
                post_payloads.append(json_data)
                created = True
                return (201, {"username": "dave"})
            raise AssertionError(f"Unexpected {method} {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)

        url = await self.users.set_paid_until("dave", 1900000000, vless_flow="custom-flow")
        self.assertEqual(url, "https://panel.example/sub/dave")
        self.assertEqual(
            post_payloads[0]["proxies"],
            {"vless": {"flow": "custom-flow"}, "shadowsocks": {}},
        )

    async def test_retry_on_disabled_protocol_validation_error(self):
        post_payloads = []
        protocol_fetches = 0

        async def fake_request(method, endpoint, json_data=None, **kwargs):
            nonlocal protocol_fetches
            if method == "GET" and endpoint == "/inbounds/enabled-protocols":
                protocol_fetches += 1
                # Even if panel still reports hysteria2 on refresh, client must strip it
                return (200, {"protocols": ["vless", "hysteria2"]})
            if method == "POST" and endpoint == "/user":
                post_payloads.append(json_data)
                if "hysteria2" in json_data["proxies"]:
                    raise VeloceValidationError(
                        "Protocol hysteria2 is disabled on your server",
                        status_code=400,
                        response={"detail": "Protocol hysteria2 is disabled on your server"},
                    )
                return (200, {"username": json_data["username"]})
            if method == "GET" and endpoint == "/user/erin":
                return (200, {"subscription_url": "/sub/erin"})
            raise AssertionError(f"Unexpected {method} {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)

        url = await self.users.create_paid("erin", 15)
        self.assertEqual(url, "https://panel.example/sub/erin")
        self.assertEqual(protocol_fetches, 2)
        self.assertEqual(len(post_payloads), 2)
        self.assertIn("hysteria2", post_payloads[0]["proxies"])
        self.assertEqual(
            post_payloads[1]["proxies"],
            {"vless": {"flow": DEFAULT_VLESS_FLOW}},
        )

    async def test_retry_on_disabled_protocol_400_tuple_and_create_free(self):
        post_payloads = []
        created = False

        async def fake_request(method, endpoint, json_data=None, **kwargs):
            nonlocal created
            if method == "GET" and endpoint == "/user/frank":
                if not created:
                    raise VeloceNotFoundError("not found", status_code=404)
                return (200, {"username": "frank", "subscription_url": "/sub/frank"})
            if method == "GET" and endpoint == "/inbounds/enabled-protocols":
                return (200, {"protocols": ["vless", "trojan"]})
            if method == "POST" and endpoint == "/user":
                post_payloads.append(json_data)
                if "trojan" in json_data["proxies"]:
                    return (400, {"detail": "Protocol trojan is disabled on your server"})
                created = True
                return (200, {"username": "frank"})
            if method == "PUT" and endpoint == "/user/frank":
                return (200, {"username": "frank", "status": "free"})
            raise AssertionError(f"Unexpected {method} {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)

        with patch("veloce.api.users.asyncio.sleep", new=AsyncMock()):
            url = await self.users.create_free("frank")

        self.assertEqual(url, "https://panel.example/sub/frank")
        self.assertEqual(len(post_payloads), 2)
        self.assertEqual(
            post_payloads[1]["proxies"],
            {"vless": {"flow": DEFAULT_VLESS_FLOW}},
        )

    async def test_retry_on_disabled_protocol_in_set_paid_until(self):
        post_payloads = []
        created = False

        async def fake_request(method, endpoint, json_data=None, **kwargs):
            nonlocal created
            if method == "GET" and endpoint == "/user/grace":
                if not created:
                    raise VeloceNotFoundError("not found", status_code=404)
                return (200, {"username": "grace", "subscription_url": "/sub/grace"})
            if method == "GET" and endpoint == "/inbounds/enabled-protocols":
                return (200, {"protocols": ["vless", "hysteria2"]})
            if method == "POST" and endpoint == "/user":
                post_payloads.append(json_data)
                if "hysteria2" in json_data["proxies"]:
                    raise VeloceValidationError(
                        "Protocol hysteria2 is disabled on your server",
                        status_code=400,
                    )
                created = True
                return (200, {"username": "grace"})
            raise AssertionError(f"Unexpected {method} {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)

        url = await self.users.set_paid_until("grace", 1900000000)
        self.assertEqual(url, "https://panel.example/sub/grace")
        self.assertEqual(len(post_payloads), 2)
        self.assertEqual(
            post_payloads[1]["proxies"],
            {"vless": {"flow": DEFAULT_VLESS_FLOW}},
        )

    async def test_no_retry_when_proxies_explicitly_provided(self):
        self.client._request = AsyncMock(
            side_effect=VeloceValidationError(
                "Protocol hysteria2 is disabled on your server",
                status_code=400,
            )
        )
        with self.assertRaises(VeloceValidationError):
            await self.users.create_paid("heidi", 10, proxies={"hysteria2": {}})
        self.client._request.assert_awaited_once()

    async def test_no_retry_on_unrelated_validation_error(self):
        async def fake_request(method, endpoint, json_data=None, **kwargs):
            if method == "GET" and endpoint == "/inbounds/enabled-protocols":
                return (200, {"protocols": ["vless"]})
            if method == "POST" and endpoint == "/user":
                raise VeloceValidationError("Username invalid", status_code=400)
            raise AssertionError(f"Unexpected {method} {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)
        with self.assertRaises(VeloceValidationError):
            await self.users.create_paid("ivan", 10)
        # 1 GET enabled-protocols + 1 POST /user (no retry)
        self.assertEqual(self.client._request.await_count, 2)

    async def test_empty_discovered_protocols_returns_none(self):
        async def fake_request(method, endpoint, json_data=None, **kwargs):
            if method == "GET" and endpoint == "/inbounds/enabled-protocols":
                return (200, {"protocols": []})
            raise AssertionError(f"Unexpected {method} {endpoint}")

        self.client._request = AsyncMock(side_effect=fake_request)
        result = await self.users.create_paid("judy", 10)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
