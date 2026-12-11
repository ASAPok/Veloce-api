# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.4.0] - 2026-12-12

### Added
- Dynamic enabled-protocols discovery in `InboundsAPI.get_enabled_protocols()` (uses `/inbounds/enabled-protocols` with concurrent fallback across master, node, and virtual inbounds, plus TTL caching and `invalidate_enabled_protocols_cache()`).
- Self-healing single-attempt retry in `UsersAPI` (`create_free()`, `create_paid()`, `set_paid_until()`) when a cached protocol is disabled on the panel.
- New `ProxyType` enum values: `HYSTERIA2`, `WIREGUARD`, `MTPROTO`.
- Unit test suite (`tests/test_dynamic_protocols.py`, 21 async test cases).

## [1.3.1] - 2026-11-13

### Changed
- Reused a persistent `aiohttp.ClientSession` across requests in `VeloceClient` with `aiohttp.ClientTimeout(total=30)`, plus `close()` and async context manager (`__aenter__` / `__aexit__`) support.
- Added `data=` parameter handling in `VeloceClient._request()` for form-encoded requests (`AdminAPI.login()` now sends `application/x-www-form-urlencoded` form data to `/admin/token` instead of JSON).
- URL-encoded path parameters (`username`, `inbound_tag`) via `urllib.parse.quote(..., safe='')` across `UsersAPI`, `AdminAPI`, `InboundsAPI`, and `SystemAPI`.
- Added optional `group_id: Optional[int] = 2` parameter to `UsersAPI.create_paid()`, `set_paid_until()`, and `extend_subscription()`; `create_free()` sets `group_id=None` when downgrading an existing expired user.

### Fixed
- `UsersAPI.get()` now catches `VeloceNotFoundError` specifically instead of a bare `except:`; replaced remaining bare `except:` clauses in `VeloceClient` and `SystemAPI.get_user_online_ips()`.
- `UsersAPI.get_subscription_url()` now strips trailing `/api` via `removesuffix("/api")` instead of `.replace("/api", "")`.

## [1.3.0] - 2026-07-01

### Added
- Whitelist traffic management helpers (`UsersAPI.set_whitelist_limit()`, `UsersAPI.get_whitelist_usage()`, and whitelist fields in `UsersAPI.get_usage()` and `UserResponse`).
- `UsersAPI.create_free()` preserves active paid or unlimited subscriptions instead of downgrading them.

## [1.2.6] - 2026-05-12

### Added
- `users.set_paid_until(username, expire_ts)` restores or creates a paid user until an exact expiration timestamp, useful when billing data is the source of truth.

### Fixed
- Synchronized `veloce.__version__` with package metadata.

## [1.2.5] - 2026-04-20

### Fixed
- `users.revoke_subscription()` and `users.reset_traffic()` now return `False` on API errors instead of raising and crashing bot handlers.
- Synchronized `setup.py` package version with `pyproject.toml` to avoid metadata/version mismatch.

## [1.2.2] - 2026-03-07

### Documentation
- Updated READMEs and CHANGELOG to correctly reflect `ip_limit_ban_delay` and `max_concurrent_inbounds` parameters.

## [1.2.1] - 2026-03-07

### Added
- IP limit settings now support `ip_limit_ban_delay` (grace period) and `max_concurrent_inbounds` in `system.update_ip_limit`.

## [1.1.5] - 2026-02-01

### Fixed
- `create_free()` now sets `status="free"` after creating user (create as active, then update to free)
- Existing users are also updated to `status="free"` instead of `status="active"`
- This ensures users show as "Бесплатный" in panel and get correct free tier inbounds

## [1.1.4] - 2026-01-31

### Fixed
- Reverted `proxies` payload to use empty dict `{"vless": {}}` instead of passing empty string flow
- `flow=""` may cause validation errors if backend expects Enum value or no field

## [1.1.3] - 2026-01-31

### Fixed
- `create_free()` now properly checks if user exists before deciding to create or update
- Previously it blindly tried update after failed create, causing 404 errors

## [1.1.2] - 2026-01-31

### Fixed
- `create_free()` was sending invalid `status="free"` to API (API only accepts "active" or "on_hold")
- Changed to `status="active"` - Free Tier is determined by `expire=1`, not by status field

## [1.0.0] - 2026-01-25

### Added
- Initial release
- Complete API coverage for Veloce Panel
- User management (CRUD, free/paid tiers, subscriptions)
- Admin operations (authentication, management)
- Node management (CRUD, usage stats)
- System operations (stats, inbounds, core control)
- Inbound configuration management
- Core statistics and control
- API keys management
- Pydantic models for type safety
- Retry logic with exponential backoff
- Custom exception classes
- Async/await support throughout
- Comprehensive documentation

### Features
- Lazy-loaded API modules for better performance
- Type hints for IDE autocomplete
- Error handling with descriptive exceptions
- Free tier and paid tier user support
- Automatic inbound switching based on subscription status
