"""Authentication, JWT session tokens, revocation, rate limiting, and CSRF helpers."""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlparse

import jwt
from redis import Redis


def _normalize_origin(raw_url: str) -> str | None:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}".lower()
    return None


@dataclass(frozen=True, slots=True)
class AuthSettings:
    """Security configuration for JWT issuance, Magic Links, cookies, and CORS/CSRF."""

    jwt_secret: str
    frontend_base_url: str
    secure_cookies: bool
    extra_cors_origins: tuple[str, ...] = ()
    trusted_proxy_ips: tuple[str, ...] = ()
    jwt_ttl_seconds: int = 7 * 24 * 3600
    privileged_jwt_ttl_seconds: int = 12 * 3600
    magic_link_ttl_seconds: int = 15 * 60
    cookie_name: str = "minhavez_session"

    @classmethod
    def from_env(cls) -> AuthSettings:
        """Load security settings failing closed when staging/production secrets are missing."""
        app_env = os.environ.get("APP_ENV", "development").strip().lower()
        is_prod_like = app_env in {"staging", "production", "prod"}
        raw_secret = os.environ.get("AUTH_JWT_SECRET", "").strip()
        if not raw_secret or raw_secret.startswith("replace_with_") or len(raw_secret) < 32:
            if is_prod_like:
                raise RuntimeError(
                    "AUTH_JWT_SECRET (>=32 chars) is required in staging/production."
                )
            raw_secret = secrets.token_urlsafe(32)

        raw_frontend = os.environ.get("FRONTEND_BASE_URL", "").strip().rstrip("/")
        if is_prod_like:
            parsed = urlparse(raw_frontend)
            host = (parsed.hostname or "").lower()
            if (
                not raw_frontend
                or parsed.scheme != "https"
                or host in {"", "localhost", "127.0.0.1", "::1"}
            ):
                raise RuntimeError(
                    "Explicit HTTPS non-localhost FRONTEND_BASE_URL is required in staging/production."
                )
        frontend_url = raw_frontend or "http://localhost:3000"

        raw_cors = os.environ.get("CORS_ALLOWED_ORIGINS", "")
        extra_origins = tuple(
            orig
            for item in raw_cors.split(",")
            if item.strip() and (orig := _normalize_origin(item)) is not None
        )
        raw_proxies = os.environ.get("TRUSTED_PROXY_IPS", "")
        proxies = tuple(p.strip() for p in raw_proxies.split(",") if p.strip())

        return cls(
            jwt_secret=raw_secret,
            frontend_base_url=frontend_url,
            secure_cookies=is_prod_like,
            extra_cors_origins=extra_origins,
            trusted_proxy_ips=proxies,
        )

    @property
    def allowed_origins(self) -> set[str]:
        """Allowed CORS and CSRF origins derived strictly from configuration."""
        origins: set[str] = set(self.extra_cors_origins)
        primary = _normalize_origin(self.frontend_base_url)
        if primary:
            origins.add(primary)
        elif self.frontend_base_url:
            origins.add(self.frontend_base_url.lower())
        return origins


class JwtTokenService:
    """Issues and verifies HMAC-SHA256 bearer/cookie session JWTs with `jti`."""

    def __init__(self, settings: AuthSettings) -> None:
        self._settings = settings

    def ttl_for_role(self, role: str) -> int:
        if role in {"reviewer", "admin"}:
            return min(self._settings.jwt_ttl_seconds, self._settings.privileged_jwt_ttl_seconds)
        return self._settings.jwt_ttl_seconds

    def create_access_token(self, *, user_id: str, role: str) -> str:
        now = datetime.now(UTC)
        ttl = self.ttl_for_role(role)
        payload = {
            "sub": user_id,
            "role": role,
            "jti": uuid.uuid4().hex,
            "iss": "minhavez",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=ttl)).timestamp()),
        }
        return jwt.encode(payload, self._settings.jwt_secret, algorithm="HS256")

    def decode_access_token(self, token: str) -> tuple[str, str, str, int] | None:
        try:
            payload = jwt.decode(
                token,
                self._settings.jwt_secret,
                algorithms=["HS256"],
                issuer="minhavez",
                options={"require": ["sub", "role", "jti", "exp", "iss"]},
            )
        except jwt.PyJWTError:
            return None
        user_id = payload.get("sub")
        role = payload.get("role")
        jti = payload.get("jti")
        exp = payload.get("exp")
        if (
            not isinstance(user_id, str)
            or not isinstance(role, str)
            or not isinstance(jti, str)
            or not isinstance(exp, int)
        ):
            return None
        return user_id, role, jti, exp


class TokenRevocationPort(Protocol):
    """Server-side session revocation contract checked on authenticated requests."""

    def revoke(self, jti: str, *, exp_timestamp: int) -> None: ...

    def is_revoked(self, jti: str) -> bool: ...


class InMemoryTokenRevocationStore:
    """Thread-safe in-memory revoked-JTI store with automatic expiration cleanup."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._revoked: dict[str, int] = {}

    def revoke(self, jti: str, *, exp_timestamp: int) -> None:
        now_ts = int(time.time())
        with self._lock:
            if len(self._revoked) > 1000:
                self._revoked = {k: v for k, v in self._revoked.items() if v > now_ts}
            self._revoked[jti] = exp_timestamp

    def is_revoked(self, jti: str) -> bool:
        now_ts = int(time.time())
        with self._lock:
            exp_ts = self._revoked.get(jti)
            if exp_ts is None:
                return False
            if exp_ts <= now_ts:
                del self._revoked[jti]
                return False
            return True


class RedisTokenRevocationStore:
    """Distributed Redis-backed JWT revocation list."""

    def __init__(self, redis_client: Redis) -> None:
        self._redis = redis_client

    def revoke(self, jti: str, *, exp_timestamp: int) -> None:
        ttl = max(1, exp_timestamp - int(time.time()))
        self._redis.setex(f"minhavez:revoked:{jti}", ttl, "1")

    def is_revoked(self, jti: str) -> bool:
        return bool(self._redis.exists(f"minhavez:revoked:{jti}"))


def generate_magic_link_token() -> tuple[str, str]:
    """Return `(raw_urlsafe_token, sha256_hex_digest)` for Magic Link single-use storage."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_magic_link_token(raw)


def hash_magic_link_token(raw_token: str) -> str:
    """Hash a raw Magic Link token with SHA-256 before database lookup."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class RateLimiterPort(Protocol):
    """Fixed-window rate limiter contract for abuse protection."""

    def allow(self, key: str) -> bool:
        """Return `True` if request is allowed within current window, else `False`."""
        ...


class FixedWindowRateLimiter:
    """Thread-safe in-memory fixed-window rate limiter with bounded memory eviction."""

    def __init__(self, *, max_requests: int = 5, window_seconds: int = 900) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[int, int]] = {}

    def allow(self, key: str) -> bool:
        bucket = int(time.time() // self._window_seconds)
        with self._lock:
            if len(self._buckets) > 1000:
                self._buckets = {k: v for k, v in self._buckets.items() if v[0] >= bucket}
            prev = self._buckets.get(key)
            if prev is None or prev[0] != bucket:
                self._buckets[key] = (bucket, 1)
                return True
            if prev[1] >= self._max_requests:
                return False
            self._buckets[key] = (bucket, prev[1] + 1)
            return True


class RedisFixedWindowRateLimiter:
    """Distributed Redis-backed fixed-window rate limiter with atomic INCR + EXPIRE."""

    def __init__(
        self,
        redis_client: Redis,
        *,
        max_requests: int = 5,
        window_seconds: int = 900,
    ) -> None:
        self._redis = redis_client
        self._max_requests = max_requests
        self._window_seconds = window_seconds

    def allow(self, key: str) -> bool:
        bucket = int(time.time() // self._window_seconds)
        redis_key = f"minhavez:rl:{bucket}:{hashlib.sha256(key.encode('utf-8')).hexdigest()[:24]}"
        pipe = self._redis.pipeline()
        pipe.incr(redis_key, 1)
        pipe.expire(redis_key, self._window_seconds + 5)
        count_val, _ = pipe.execute()
        return int(count_val) <= self._max_requests


def resolve_client_ip(
    remote_host: str | None,
    x_forwarded_for: str | None,
    trusted_proxy_ips: tuple[str, ...],
) -> str:
    """Resolve client IP without trusting X-Forwarded-For unless peer is a configured proxy."""
    peer = (remote_host or "unknown").strip() or "unknown"
    if not x_forwarded_for or not trusted_proxy_ips:
        return peer
    if "*" not in trusted_proxy_ips and peer not in trusted_proxy_ips:
        return peer
    hops = [h.strip() for h in x_forwarded_for.split(",") if h.strip()]
    for hop in reversed(hops):
        if hop not in trusted_proxy_ips:
            return hop
    return hops[0] if hops else peer


def extract_request_origin(origin_header: str | None, referer_header: str | None) -> str | None:
    """Extract normalized `scheme://host[:port]` from Origin or Referer header."""
    if origin_header:
        origin = _normalize_origin(origin_header)
        if origin:
            return origin
    if referer_header:
        origin = _normalize_origin(referer_header)
        if origin:
            return origin
    return None
