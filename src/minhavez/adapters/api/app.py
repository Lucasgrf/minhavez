"""FastAPI `/api/v1` application factory implementing public, auth, LGPD, and review routes."""

import logging
import os
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis

from minhavez.adapters.api.repository import ApiRepositoryPort, SqlAlchemyApiRepository
from minhavez.adapters.api.schemas import (
    ApiUserRecord,
    AuthSessionResponse,
    MagicLinkRequest,
    MagicLinkResponse,
    PaginatedContestsResponse,
    PaginatedReviewActsResponse,
    PaginatedTracksResponse,
    PublicContestDetail,
    PublicTrackDetail,
    ReviewApproveRequest,
    ReviewDecisionResponse,
    ReviewRejectRequest,
    SubscriptionCreateRequest,
    SubscriptionItem,
    SubscriptionListResponse,
    SubscriptionUpdateRequest,
    UserProfileResponse,
    VerifyMagicLinkRequest,
)
from minhavez.adapters.api.security import (
    AuthSettings,
    FixedWindowRateLimiter,
    InMemoryTokenRevocationStore,
    JwtTokenService,
    RateLimiterPort,
    RedisFixedWindowRateLimiter,
    RedisTokenRevocationStore,
    TokenRevocationPort,
    extract_request_origin,
    generate_magic_link_token,
    hash_magic_link_token,
    resolve_client_ip,
)
from minhavez.adapters.workers.runtime import (
    build_email_sender_from_env,
    get_cached_session_factory,
)
from minhavez.domain.ports import EmailSenderPort

logger = logging.getLogger(__name__)


def _validate_redis_url_for_api(url: str, *, require_tls: bool) -> str:
    cleaned = url.strip()
    if not cleaned or "replace_with_" in cleaned:
        raise RuntimeError("Valid REDIS_URL is required in staging/production.")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if require_tls and host not in {"localhost", "127.0.0.1", "::1"} and parsed.scheme != "rediss":
        raise RuntimeError("REDIS_URL must use rediss:// TLS over non-localhost connections.")
    return cleaned


def create_app(
    *,
    repository: ApiRepositoryPort,
    email_sender: EmailSenderPort,
    settings: AuthSettings,
    rate_limiter: RateLimiterPort | None = None,
    revocation_store: TokenRevocationPort | None = None,
) -> FastAPI:
    """Create a FastAPI instance wired cleanly via Dependency Injection."""
    app = FastAPI(title="MinhaVez API", version="1.0.0")
    jwt_service = JwtTokenService(settings)
    limiter = rate_limiter or FixedWindowRateLimiter(max_requests=5, window_seconds=900)
    revoker = revocation_store or InMemoryTokenRevocationStore()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def add_security_cache_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        path = request.url.path
        private_prefixes = (
            "/api/v1/auth",
            "/api/v1/me",
            "/api/v1/subscriptions",
            "/api/v1/review",
        )
        if path.startswith(private_prefixes):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    def _authenticate_with_token(
        request: Request,
        authorization: str | None = None,
        *,
        enforce_csrf_for_cookie: bool = True,
    ) -> tuple[ApiUserRecord, str, int]:
        bearer_token: str | None = None
        used_cookie = False
        if authorization and authorization.lower().startswith("bearer "):
            bearer_token = authorization[7:].strip()
        elif settings.cookie_name in request.cookies:
            bearer_token = request.cookies.get(settings.cookie_name)
            used_cookie = True

        if not bearer_token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required."
            )

        decoded = jwt_service.decode_access_token(bearer_token)
        if decoded is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session."
            )

        user_id, _role, jti, exp_ts = decoded
        if revoker.is_revoked(jti):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked."
            )

        if (
            enforce_csrf_for_cookie
            and used_cookie
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        ):
            origin = extract_request_origin(
                request.headers.get("origin"), request.headers.get("referer")
            )
            if origin is None or origin not in settings.allowed_origins:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="CSRF origin validation failed.",
                )

        user = repository.get_active_user_by_id(user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Account is inactive."
            )
        return user, jti, exp_ts

    def get_current_auth(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> tuple[ApiUserRecord, str, int]:
        return _authenticate_with_token(request, authorization, enforce_csrf_for_cookie=True)

    def get_current_user(
        auth: Annotated[tuple[ApiUserRecord, str, int], Depends(get_current_auth)],
    ) -> ApiUserRecord:
        return auth[0]

    def require_reviewer(
        user: Annotated[ApiUserRecord, Depends(get_current_user)],
    ) -> ApiUserRecord:
        if user.role not in {"reviewer", "admin"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Reviewer or admin role required.",
            )
        return user

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # ---- Public Zero-PII Endpoints ----

    @app.get("/api/v1/contests", response_model=PaginatedContestsResponse)
    def list_contests(
        q: str | None = Query(default=None, max_length=120),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> PaginatedContestsResponse:
        items, total = repository.list_public_contests(q=q, limit=limit, offset=offset)
        return PaginatedContestsResponse(items=items, total=total, limit=limit, offset=offset)

    @app.get("/api/v1/contests/{contest_ref}", response_model=PublicContestDetail)
    def get_contest(contest_ref: str) -> PublicContestDetail:
        detail = repository.get_public_contest(contest_ref)
        if detail is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contest not found.")
        return detail

    @app.get("/api/v1/tracks", response_model=PaginatedTracksResponse)
    def list_tracks(
        q: str | None = Query(default=None, max_length=120),
        vacancy_type: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> PaginatedTracksResponse:
        if vacancy_type and vacancy_type not in {"ampla", "PcD", "cotas"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid vacancy_type.",
            )
        items, total = repository.list_public_tracks(
            q=q, vacancy_type=vacancy_type, limit=limit, offset=offset
        )
        return PaginatedTracksResponse(items=items, total=total, limit=limit, offset=offset)

    @app.get("/api/v1/tracks/{track_slug}", response_model=PublicTrackDetail)
    def get_track(track_slug: str) -> PublicTrackDetail:
        detail = repository.get_public_track_by_slug(track_slug)
        if detail is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Track not found.")
        return detail

    # ---- Magic Link Auth & Session Management ----

    @app.post(
        "/api/v1/auth/magic-link",
        status_code=status.HTTP_202_ACCEPTED,
        response_model=MagicLinkResponse,
    )
    def request_magic_link(payload: MagicLinkRequest, request: Request) -> MagicLinkResponse:
        client_ip = resolve_client_ip(
            request.client.host if request.client else None,
            request.headers.get("x-forwarded-for"),
            settings.trusted_proxy_ips,
        )
        # Always check per-IP quota BEFORE per-email quota so throttled attackers cannot
        # increment arbitrary victim email buckets.
        if not limiter.allow(f"ip:{client_ip}"):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Muitas solicitações. Aguarde alguns minutos e tente novamente.",
            )

        normalized_email = str(payload.email).strip().lower()
        if not limiter.allow(f"email:{normalized_email}"):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Muitas solicitações. Aguarde alguns minutos e tente novamente.",
            )

        user = repository.get_or_create_active_user_by_email(normalized_email)
        raw_token, token_hash = generate_magic_link_token()
        expires_at = datetime.now(UTC) + timedelta(seconds=settings.magic_link_ttl_seconds)
        repository.store_magic_link_token(
            user_id=user.user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        magic_url = f"{settings.frontend_base_url}/auth/verify?token={raw_token}"
        send_res = email_sender.send_magic_link_email(
            recipient_email=user.email,
            magic_link_url=magic_url,
        )
        if send_res.outcome != "sent":
            logger.warning("Magic link email dispatch failed (outcome=%s)", send_res.outcome)
        return MagicLinkResponse(
            message="Se o e-mail estiver apto, enviamos um link de acesso seguro."
        )

    @app.post("/api/v1/auth/verify", response_model=AuthSessionResponse)
    def verify_magic_link(
        payload: VerifyMagicLinkRequest, response: Response
    ) -> AuthSessionResponse:
        token_hash = hash_magic_link_token(payload.token)
        user = repository.consume_magic_link_token(
            token_hash=token_hash,
            now=datetime.now(UTC),
        )
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token inválido ou expirado.",
            )

        access_jwt = jwt_service.create_access_token(user_id=user.user_id, role=user.role)
        ttl_seconds = jwt_service.ttl_for_role(user.role)
        response.set_cookie(
            key=settings.cookie_name,
            value=access_jwt,
            httponly=True,
            secure=settings.secure_cookies,
            samesite="lax",
            max_age=ttl_seconds,
            path="/",
        )
        return AuthSessionResponse(
            user=UserProfileResponse(
                id=user.user_id,
                email=user.email,
                role=user.role,
                created_at=user.created_at,
            ),
            expires_in_seconds=ttl_seconds,
        )

    @app.post("/api/v1/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
    def logout(
        auth: Annotated[tuple[ApiUserRecord, str, int], Depends(get_current_auth)],
    ) -> Response:
        _user, jti, exp_ts = auth
        revoker.revoke(jti, exp_timestamp=exp_ts)
        resp = Response(status_code=status.HTTP_204_NO_CONTENT)
        resp.delete_cookie(
            key=settings.cookie_name,
            path="/",
            httponly=True,
            secure=settings.secure_cookies,
            samesite="lax",
        )
        return resp

    # ---- Private User Profile & Immediate LGPD Deletion ----

    @app.get("/api/v1/me", response_model=UserProfileResponse)
    def get_me(user: Annotated[ApiUserRecord, Depends(get_current_user)]) -> UserProfileResponse:
        return UserProfileResponse(
            id=user.user_id,
            email=user.email,
            role=user.role,
            created_at=user.created_at,
        )

    @app.delete("/api/v1/me", status_code=status.HTTP_204_NO_CONTENT)
    def delete_me(
        auth: Annotated[tuple[ApiUserRecord, str, int], Depends(get_current_auth)],
    ) -> Response:
        user, jti, exp_ts = auth
        deleted = repository.delete_user_account_lgpd(user.user_id, now=datetime.now(UTC))
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Active account not found."
            )
        revoker.revoke(jti, exp_timestamp=exp_ts)
        resp = Response(status_code=status.HTTP_204_NO_CONTENT)
        resp.delete_cookie(
            key=settings.cookie_name,
            path="/",
            httponly=True,
            secure=settings.secure_cookies,
            samesite="lax",
        )
        return resp

    # ---- Anti-IDOR Private Subscriptions ----

    @app.get("/api/v1/subscriptions", response_model=SubscriptionListResponse)
    def list_subscriptions(
        user: Annotated[ApiUserRecord, Depends(get_current_user)],
    ) -> SubscriptionListResponse:
        return SubscriptionListResponse(items=repository.list_user_subscriptions(user.user_id))

    @app.post(
        "/api/v1/subscriptions",
        status_code=status.HTTP_201_CREATED,
        response_model=SubscriptionItem,
    )
    def create_subscription(
        payload: SubscriptionCreateRequest,
        user: Annotated[ApiUserRecord, Depends(get_current_user)],
    ) -> SubscriptionItem:
        item = repository.create_or_reactivate_subscription(
            user_id=user.user_id,
            track_id=payload.track_id,
            rank=payload.rank,
            approaching_threshold=payload.approaching_threshold,
        )
        if item is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Track not found.")
        return item

    @app.patch("/api/v1/subscriptions/{subscription_id}", response_model=SubscriptionItem)
    def update_subscription(
        subscription_id: str,
        payload: SubscriptionUpdateRequest,
        user: Annotated[ApiUserRecord, Depends(get_current_user)],
    ) -> SubscriptionItem:
        item, conflict = repository.update_user_subscription(
            user_id=user.user_id,
            subscription_id=subscription_id,
            rank=payload.rank,
            approaching_threshold=payload.approaching_threshold,
        )
        if conflict:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Subscription already exists for this track and rank.",
            )
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found."
            )
        return item

    @app.delete("/api/v1/subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_subscription(
        subscription_id: str,
        user: Annotated[ApiUserRecord, Depends(get_current_user)],
    ) -> Response:
        deleted = repository.deactivate_user_subscription(
            user_id=user.user_id, subscription_id=subscription_id
        )
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found."
            )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # ---- RBAC Human Review Console API ----

    @app.get("/api/v1/review/acts", response_model=PaginatedReviewActsResponse)
    def list_review_acts(
        reviewer: Annotated[ApiUserRecord, Depends(require_reviewer)],
        quality_decision: str = Query(default="pending_review"),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> PaginatedReviewActsResponse:
        del reviewer
        if quality_decision not in {
            "pending_review",
            "auto_approved",
            "reviewer_approved",
            "rejected",
        }:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid quality_decision filter.",
            )
        items, total = repository.list_review_acts(
            quality_decision=quality_decision, limit=limit, offset=offset
        )
        return PaginatedReviewActsResponse(items=items, total=total, limit=limit, offset=offset)

    @app.post("/api/v1/review/acts/{act_id}/approve", response_model=ReviewDecisionResponse)
    def approve_review_act(
        act_id: str,
        payload: ReviewApproveRequest,
        reviewer: Annotated[ApiUserRecord, Depends(require_reviewer)],
    ) -> ReviewDecisionResponse:
        updated, apply_res, err = repository.approve_review_act(
            act_id=act_id,
            reviewer_id=reviewer.user_id,
            expected_version=payload.expected_version,
            correction=payload.correction,
            notes=payload.notes,
            golden_set_candidate=payload.golden_set_candidate,
        )
        if err == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Act not found.")
        if err == "conflict":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Act version conflict; reload before submitting decision.",
            )
        if err is not None or updated is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Cannot approve act due to validation requirement ({err}).",
            )
        return ReviewDecisionResponse(act=updated, apply_result=apply_res)

    @app.post("/api/v1/review/acts/{act_id}/reject", response_model=ReviewDecisionResponse)
    def reject_review_act(
        act_id: str,
        payload: ReviewRejectRequest,
        reviewer: Annotated[ApiUserRecord, Depends(require_reviewer)],
    ) -> ReviewDecisionResponse:
        updated, err = repository.reject_review_act(
            act_id=act_id,
            reviewer_id=reviewer.user_id,
            expected_version=payload.expected_version,
            notes=payload.notes,
            golden_set_candidate=payload.golden_set_candidate,
        )
        if err == "not_found":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Act not found.")
        if err == "conflict" or updated is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Act version conflict; reload before submitting decision.",
            )
        return ReviewDecisionResponse(act=updated, apply_result=None)

    return app


def create_app_from_env() -> FastAPI:
    """Build production/development FastAPI application from environment variables."""
    app_env = os.environ.get("APP_ENV", "development").strip().lower()
    is_prod_like = app_env in {"staging", "production", "prod"}
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is required to start the API.")

    settings = AuthSettings.from_env()
    session_factory = get_cached_session_factory(database_url)
    repo = SqlAlchemyApiRepository(session_factory)

    raw_redis_url = os.environ.get("REDIS_URL", "").strip()
    limiter: RateLimiterPort
    revoker: TokenRevocationPort
    if is_prod_like or (raw_redis_url and not raw_redis_url.startswith("replace_with_")):
        resolved_redis = _validate_redis_url_for_api(raw_redis_url, require_tls=is_prod_like)
        redis_client = Redis.from_url(resolved_redis)
        limiter = RedisFixedWindowRateLimiter(redis_client)
        revoker = RedisTokenRevocationStore(redis_client)
    else:
        limiter = FixedWindowRateLimiter()
        revoker = InMemoryTokenRevocationStore()

    return create_app(
        repository=repo,
        email_sender=build_email_sender_from_env(),
        settings=settings,
        rate_limiter=limiter,
        revocation_store=revoker,
    )
