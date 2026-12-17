"""Offline TDD tests for FastAPI `/api/v1` security, zero-PII DTOs, LGPD, and RBAC review API."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from minhavez.adapters.api.app import create_app, create_app_from_env
from minhavez.adapters.api.repository import ApiRepositoryPort
from minhavez.adapters.api.schemas import (
    ApiUserRecord,
    PublicActHistorySummary,
    PublicContestDetail,
    PublicContestSummary,
    PublicTrackDetail,
    PublicTrackSummary,
    ReviewActItem,
    ReviewExtractionSnapshot,
    ReviewRecordSummary,
    SubscriptionItem,
)
from minhavez.adapters.api.security import (
    AuthSettings,
    FixedWindowRateLimiter,
    InMemoryTokenRevocationStore,
    JwtTokenService,
    resolve_client_ip,
)
from minhavez.domain.extraction import ActExtraction, ActType, PersonExtraction, VacancyType
from minhavez.domain.models import GazetteSection
from minhavez.domain.ports import ApplyActResult, NotificationSendResult


@dataclass
class _FakeTokenRecord:
    user_id: str
    expires_at: datetime
    consumed_at: datetime | None = None


@dataclass
class _FakeSubscriptionRecord:
    user_id: str
    track_id: str
    rank: int
    approaching_threshold: int
    is_active: bool
    created_at: datetime


@dataclass
class _FakeActRecord:
    act_id: str
    version: int
    quality_decision: str
    extraction_status: str
    domain_effect: str
    official_url: str
    source_excerpt: str
    layout_flags: list[str]
    extractions: list[ReviewExtractionSnapshot] = field(default_factory=list)
    reviews: list[ReviewRecordSummary] = field(default_factory=list)


class _InMemoryMailer:
    def __init__(self) -> None:
        self.magic_links: list[tuple[str, str]] = []

    def send_alert_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        idempotency_key: str,
    ) -> NotificationSendResult:
        del recipient_email, subject, html_body, text_body, idempotency_key
        return NotificationSendResult(outcome="sent", provider_message_id="msg-1")

    def send_magic_link_email(
        self,
        *,
        recipient_email: str,
        magic_link_url: str,
    ) -> NotificationSendResult:
        self.magic_links.append((recipient_email, magic_link_url))
        return NotificationSendResult(outcome="sent", provider_message_id="magic-1")


class _InMemoryApiRepo(ApiRepositoryPort):
    def __init__(self, apply_hook: Callable[[str], ApplyActResult] | None = None) -> None:
        self._apply_hook = apply_hook
        self.contest_id = str(uuid.uuid4())
        self.track_id = str(uuid.uuid4())
        self.act_id = str(uuid.uuid4())
        self.reject_act_id = str(uuid.uuid4())
        self.bad_ext_act_id = str(uuid.uuid4())
        self.user_a_id = str(uuid.uuid4())
        self.user_b_id = str(uuid.uuid4())
        self.reviewer_id = str(uuid.uuid4())

        now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        self.users: dict[str, ApiUserRecord] = {
            self.user_a_id: ApiUserRecord(
                user_id=self.user_a_id, email="alice@example.com", role="user", created_at=now
            ),
            self.user_b_id: ApiUserRecord(
                user_id=self.user_b_id, email="bob@example.com", role="user", created_at=now
            ),
            self.reviewer_id: ApiUserRecord(
                user_id=self.reviewer_id,
                email="reviewer@minhavez.example.com",
                role="reviewer",
                created_at=now,
            ),
        }
        self.tokens: dict[str, _FakeTokenRecord] = {}
        self.subscriptions: dict[str, _FakeSubscriptionRecord] = {}
        sample_payload = ActExtraction(
            tipo_ato=ActType.NOMEACAO,
            orgao="TRF1",
            concurso_ref="TRF1 2025",
            cargo="Analista Judiciario",
            pessoas=[
                PersonExtraction(nome="JOAO DA SILVA", classificacao=1, tipo_vaga=VacancyType.AMPLA)
            ],
            data_publicacao=date(2026, 12, 16),
            trecho_fonte="Nomear JOAO DA SILVA (1o lugar) - Analista",
            confianca={"tipo_ato": 0.9, "concurso_ref": 0.72},
        ).model_dump(mode="json")
        self.acts: dict[str, _FakeActRecord] = {
            self.act_id: _FakeActRecord(
                act_id=self.act_id,
                version=1,
                quality_decision="pending_review",
                extraction_status="completed",
                domain_effect="not_applied",
                official_url="https://www.in.gov.br/web/dou/-/portaria-1",
                source_excerpt="Nomear JOAO DA SILVA (1o lugar) - Analista",
                layout_flags=[],
                extractions=[
                    ReviewExtractionSnapshot(
                        seq=1,
                        model_key="gemini-3.5-flash-lite",
                        prompt_version="v1",
                        schema_version="v1",
                        validation_reasons=["below_threshold"],
                        payload=sample_payload,
                        field_confidence={"tipo_ato": 0.9, "concurso_ref": 0.72},
                    )
                ],
            ),
            self.reject_act_id: _FakeActRecord(
                act_id=self.reject_act_id,
                version=1,
                quality_decision="pending_review",
                extraction_status="schema_invalid",
                domain_effect="not_applied",
                official_url="https://www.in.gov.br/web/dou/-/aviso-2",
                source_excerpt="Aviso administrativo sem nomeacao",
                layout_flags=[],
            ),
            self.bad_ext_act_id: _FakeActRecord(
                act_id=self.bad_ext_act_id,
                version=1,
                quality_decision="pending_review",
                extraction_status="completed",
                domain_effect="not_applied",
                official_url="https://www.in.gov.br/web/dou/-/corrupt-3",
                source_excerpt="Ato corrompido",
                layout_flags=[],
                extractions=[
                    ReviewExtractionSnapshot(
                        seq=1,
                        model_key="gemini-3.5-flash-lite",
                        prompt_version="v1",
                        schema_version="v1",
                        validation_reasons=["schema_invalid"],
                        payload={"invalid": True},
                        field_confidence={},
                    )
                ],
            ),
        }
        self.applied_acts: list[str] = []

    def _contest_summary(self) -> PublicContestSummary:
        return PublicContestSummary(
            id=self.contest_id,
            contest_key="trf1::trf1 2025",
            organization="TRF1",
            reference="TRF1 2025",
            track_count=1,
        )

    def _track_summary(self) -> PublicTrackSummary:
        return PublicTrackSummary(
            id=self.track_id,
            track_slug="trf1-analista-ampla",
            contest_id=self.contest_id,
            organization="TRF1",
            reference="TRF1 2025",
            role="Analista Judiciario",
            specialty="",
            locality="",
            vacancy_type="ampla",
            last_called_rank=1,
            total_appointed=1,
            total_summoned=0,
            updated_at=datetime(2026, 12, 16, 12, 0, tzinfo=UTC),
        )

    def list_public_contests(
        self, *, q: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[PublicContestSummary], int]:
        item = self._contest_summary()
        items = [item] if not q or q.lower() in item.organization.lower() else []
        return items[offset : offset + limit], len(items)

    def get_public_contest(self, contest_ref: str) -> PublicContestDetail | None:
        if contest_ref not in {self.contest_id, "trf1::trf1 2025"}:
            return None
        return PublicContestDetail(
            id=self.contest_id,
            contest_key="trf1::trf1 2025",
            organization="TRF1",
            reference="TRF1 2025",
            tracks=[self._track_summary()],
        )

    def list_public_tracks(
        self,
        *,
        q: str | None = None,
        vacancy_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[PublicTrackSummary], int]:
        items = [self._track_summary()]
        if q:
            items = [t for t in items if q.lower() in t.role.lower() or q.lower() in t.track_slug]
        if vacancy_type:
            items = [t for t in items if t.vacancy_type == vacancy_type]
        return items[offset : offset + limit], len(items)

    def get_public_track_by_slug(self, track_slug: str) -> PublicTrackDetail | None:
        if track_slug != "trf1-analista-ampla":
            return None
        return PublicTrackDetail(
            id=self.track_id,
            track_slug="trf1-analista-ampla",
            contest=self._contest_summary(),
            role="Analista Judiciario",
            specialty="",
            locality="",
            vacancy_type="ampla",
            last_called_rank=1,
            total_appointed=1,
            total_summoned=0,
            updated_at=datetime(2026, 12, 16, 12, 0, tzinfo=UTC),
            recent_acts=[
                PublicActHistorySummary(
                    act_id=self.act_id,
                    publication_date=date(2026, 12, 16),
                    section=GazetteSection.DO2.value,
                    official_url="https://www.in.gov.br/web/dou/-/portaria-1",
                    movement_count=1,
                    min_rank=1,
                    max_rank=1,
                )
            ],
        )

    def get_or_create_active_user_by_email(self, email: str) -> ApiUserRecord:
        normalized = email.strip().lower()
        for user in self.users.values():
            if user.deleted_at is None and user.email.lower() == normalized:
                return user
        new_id = str(uuid.uuid4())
        user = ApiUserRecord(
            user_id=new_id,
            email=normalized,
            role="user",
            created_at=datetime.now(UTC),
            deleted_at=None,
        )
        self.users[new_id] = user
        return user

    def get_active_user_by_id(self, user_id: str) -> ApiUserRecord | None:
        user = self.users.get(user_id)
        if user is None or user.deleted_at is not None:
            return None
        return user

    def store_magic_link_token(
        self, *, user_id: str, token_hash: str, expires_at: datetime
    ) -> None:
        self.tokens[token_hash] = _FakeTokenRecord(
            user_id=user_id,
            expires_at=expires_at,
        )

    def consume_magic_link_token(self, *, token_hash: str, now: datetime) -> ApiUserRecord | None:
        record = self.tokens.get(token_hash)
        if record is None or record.consumed_at is not None or record.expires_at <= now:
            return None
        user = self.get_active_user_by_id(record.user_id)
        if user is None:
            return None
        record.consumed_at = now
        return user

    def delete_user_account_lgpd(self, user_id: str, *, now: datetime) -> bool:
        user = self.users.get(user_id)
        if user is None or user.deleted_at is not None:
            return False
        self.users[user_id] = user.model_copy(
            update={"email": f"deleted-{user_id}@deleted.invalid", "deleted_at": now}
        )
        for sub in self.subscriptions.values():
            if sub.user_id == user_id:
                sub.is_active = False
        self.tokens = {k: v for k, v in self.tokens.items() if v.user_id != user_id}
        return True

    def list_user_subscriptions(self, user_id: str) -> list[SubscriptionItem]:
        items: list[SubscriptionItem] = []
        for sub_id, sub in self.subscriptions.items():
            if sub.user_id == user_id and sub.is_active:
                items.append(
                    SubscriptionItem(
                        id=sub_id,
                        track_id=sub.track_id,
                        track_slug="trf1-analista-ampla",
                        role="Analista Judiciario",
                        vacancy_type="ampla",
                        rank=sub.rank,
                        approaching_threshold=sub.approaching_threshold,
                        last_called_rank=1,
                        created_at=sub.created_at,
                    )
                )
        return items

    def create_or_reactivate_subscription(
        self,
        *,
        user_id: str,
        track_id: str,
        rank: int,
        approaching_threshold: int,
    ) -> SubscriptionItem | None:
        if track_id != self.track_id:
            return None
        for sub_id, sub in self.subscriptions.items():
            if sub.user_id == user_id and sub.track_id == track_id and sub.rank == rank:
                sub.is_active = True
                sub.approaching_threshold = approaching_threshold
                return next(s for s in self.list_user_subscriptions(user_id) if s.id == sub_id)
        sub_id = str(uuid.uuid4())
        self.subscriptions[sub_id] = _FakeSubscriptionRecord(
            user_id=user_id,
            track_id=track_id,
            rank=rank,
            approaching_threshold=approaching_threshold,
            is_active=True,
            created_at=datetime.now(UTC),
        )
        return next(s for s in self.list_user_subscriptions(user_id) if s.id == sub_id)

    def update_user_subscription(
        self,
        *,
        user_id: str,
        subscription_id: str,
        rank: int | None = None,
        approaching_threshold: int | None = None,
    ) -> tuple[SubscriptionItem | None, bool]:
        sub = self.subscriptions.get(subscription_id)
        if sub is None or sub.user_id != user_id or not sub.is_active:
            return None, False
        new_rank = rank if rank is not None else sub.rank
        for other_id, other in self.subscriptions.items():
            if (
                other_id != subscription_id
                and other.user_id == user_id
                and other.track_id == sub.track_id
                and other.rank == new_rank
            ):
                return None, True
        sub.rank = new_rank
        if approaching_threshold is not None:
            sub.approaching_threshold = approaching_threshold
        item = next(s for s in self.list_user_subscriptions(user_id) if s.id == subscription_id)
        return item, False

    def deactivate_user_subscription(self, *, user_id: str, subscription_id: str) -> bool:
        sub = self.subscriptions.get(subscription_id)
        if sub is None or sub.user_id != user_id or not sub.is_active:
            return False
        sub.is_active = False
        return True

    def list_review_acts(
        self, *, quality_decision: str = "pending_review", limit: int = 50, offset: int = 0
    ) -> tuple[list[ReviewActItem], int]:
        matched = [
            self._to_review_item(a)
            for a in self.acts.values()
            if a.quality_decision == quality_decision
        ]
        return matched[offset : offset + limit], len(matched)

    def _to_review_item(self, a: _FakeActRecord) -> ReviewActItem:
        return ReviewActItem(
            act_id=a.act_id,
            version=a.version,
            quality_decision=a.quality_decision,
            extraction_status=a.extraction_status,
            domain_effect=a.domain_effect,
            official_url=a.official_url,
            source_excerpt=a.source_excerpt,
            layout_flags=list(a.layout_flags),
            latest_extraction=a.extractions[-1] if a.extractions else None,
            reviews=list(a.reviews),
        )

    def approve_review_act(
        self,
        *,
        act_id: str,
        reviewer_id: str,
        expected_version: int,
        correction: ActExtraction | None,
        notes: str | None,
        golden_set_candidate: bool,
    ) -> tuple[ReviewActItem | None, ApplyActResult | None, str | None]:
        act = self.acts.get(act_id)
        if act is None:
            return None, None, "not_found"
        if act.version != expected_version or act.quality_decision != "pending_review":
            return None, None, "conflict"
        if not act.extractions and correction is None:
            return None, None, "missing_extraction"
        effective_payload = (
            correction.model_dump(mode="json")
            if correction is not None
            else act.extractions[-1].payload
        )
        try:
            parsed = ActExtraction.model_validate(effective_payload)
        except Exception:
            return None, None, "invalid_extraction"
        if parsed.tipo_ato != ActType.OUTRO and not (
            parsed.concurso_ref and parsed.concurso_ref.strip()
        ):
            return None, None, "missing_concurso_ref"
        if parsed.tipo_ato == ActType.TORNAR_SEM_EFEITO and not parsed.pessoas:
            return None, None, "missing_pessoas"

        prev_ext_len = len(act.extractions)
        prev_rev_len = len(act.reviews)
        if correction is not None:
            schema_version = act.extractions[-1].schema_version if act.extractions else "v1"
            act.extractions.append(
                ReviewExtractionSnapshot(
                    seq=len(act.extractions) + 1,
                    model_key="human-reviewer",
                    prompt_version="human-review-v1",
                    schema_version=schema_version,
                    validation_reasons=[],
                    payload=correction.model_dump(mode="json"),
                    field_confidence={},
                )
            )
        act.version += 1
        act.quality_decision = "reviewer_approved"
        act.reviews.append(
            ReviewRecordSummary(
                reviewer_id=reviewer_id,
                decision="approved",
                notes=notes,
                golden_set_candidate=golden_set_candidate,
                created_at=datetime.now(UTC),
            )
        )
        apply_res = None
        if self._apply_hook is not None:
            try:
                apply_res = self._apply_hook(act_id)
            except ValueError:
                del act.extractions[prev_ext_len:]
                del act.reviews[prev_rev_len:]
                act.version -= 1
                act.quality_decision = "pending_review"
                return None, None, "queue_application_failed"
        return self._to_review_item(act), apply_res, None

    def reject_review_act(
        self,
        *,
        act_id: str,
        reviewer_id: str,
        expected_version: int,
        notes: str,
        golden_set_candidate: bool,
    ) -> tuple[ReviewActItem | None, str | None]:
        act = self.acts.get(act_id)
        if act is None:
            return None, "not_found"
        if act.version != expected_version or act.quality_decision != "pending_review":
            return None, "conflict"
        act.version += 1
        act.quality_decision = "rejected"
        act.reviews.append(
            ReviewRecordSummary(
                reviewer_id=reviewer_id,
                decision="rejected",
                notes=notes,
                golden_set_candidate=golden_set_candidate,
                created_at=datetime.now(UTC),
            )
        )
        return self._to_review_item(act), None


def _build_test_context() -> tuple[TestClient, _InMemoryApiRepo, _InMemoryMailer, JwtTokenService]:
    repo = _InMemoryApiRepo()

    def apply_act(act_id: str) -> ApplyActResult:
        repo.applied_acts.append(act_id)
        return ApplyActResult(
            act_id=act_id,
            track_id=repo.track_id,
            track_ids=[repo.track_id],
            movements_written=1,
            outbox_events_written=2,
            last_called_rank=1,
        )

    repo._apply_hook = apply_act
    mailer = _InMemoryMailer()
    settings = AuthSettings(
        jwt_secret="unit-test-hmac-secret-at-least-32-bytes",
        frontend_base_url="http://localhost:3000",
        secure_cookies=False,
    )
    jwt_service = JwtTokenService(settings)
    app = create_app(
        repository=repo,
        email_sender=mailer,
        settings=settings,
        rate_limiter=FixedWindowRateLimiter(max_requests=3, window_seconds=900),
        revocation_store=InMemoryTokenRevocationStore(),
    )
    return TestClient(app), repo, mailer, jwt_service


def test_public_endpoints_use_strict_allowlist_dto_with_zero_pii() -> None:
    client, repo, _, _ = _build_test_context()

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    contests = client.get("/api/v1/contests")
    assert contests.status_code == 200
    body_text = json.dumps(contests.json())
    assert "JOAO DA SILVA" not in body_text
    assert "alice@example.com" not in body_text

    contest_detail = client.get(f"/api/v1/contests/{repo.contest_id}")
    assert contest_detail.status_code == 200
    assert contest_detail.json()["tracks"][0]["track_slug"] == "trf1-analista-ampla"

    tracks_list = client.get("/api/v1/tracks?q=Analista&vacancy_type=ampla")
    assert tracks_list.status_code == 200
    assert tracks_list.json()["total"] == 1

    track = client.get("/api/v1/tracks/trf1-analista-ampla")
    assert track.status_code == 200
    track_json = track.json()
    assert track_json["last_called_rank"] == 1
    assert track_json["recent_acts"][0]["movement_count"] == 1
    serialized = json.dumps(track_json)
    assert "JOAO DA SILVA" not in serialized
    assert "candidate_entity_key" not in serialized
    assert "candidate_name_hash" not in serialized


def test_magic_link_single_use_rate_limit_cookie_csrf_and_logout() -> None:
    client, repo, mailer, _ = _build_test_context()

    for _ in range(3):
        resp = client.post("/api/v1/auth/magic-link", json={"email": "alice@example.com"})
        assert resp.status_code == 202
    throttled = client.post("/api/v1/auth/magic-link", json={"email": "alice@example.com"})
    assert throttled.status_code == 429

    # IP bucket exhausted from above must reject requests BEFORE burning a victim email's bucket
    victim_blocked = client.post("/api/v1/auth/magic-link", json={"email": "victim@example.com"})
    assert victim_blocked.status_code == 429

    assert len(mailer.magic_links) == 3
    last_url = mailer.magic_links[-1][1]
    raw_token = parse_qs(urlparse(last_url).query)["token"][0]
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    assert token_hash in repo.tokens

    verify_ok = client.post("/api/v1/auth/verify", json={"token": raw_token})
    assert verify_ok.status_code == 200
    assert "minhavez_session" in verify_ok.cookies
    session_cookie_val = verify_ok.cookies["minhavez_session"]

    replay = client.post("/api/v1/auth/verify", json={"token": raw_token})
    assert replay.status_code == 401

    csrf_blocked = client.post(
        "/api/v1/subscriptions",
        json={"track_id": repo.track_id, "rank": 10, "approaching_threshold": 3},
    )
    assert csrf_blocked.status_code == 403

    csrf_ok = client.post(
        "/api/v1/subscriptions",
        headers={"Origin": "http://localhost:3000"},
        json={"track_id": repo.track_id, "rank": 10, "approaching_threshold": 3},
    )
    assert csrf_ok.status_code == 201

    logout_csrf_blocked = client.post("/api/v1/auth/logout")
    assert logout_csrf_blocked.status_code == 403

    logout_ok = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": "http://localhost:3000"},
    )
    assert logout_ok.status_code == 204
    assert (
        client.get(
            "/api/v1/me", headers={"Authorization": f"Bearer {session_cookie_val}"}
        ).status_code
        == 401
    )


def test_anti_idor_subscriptions_crud_and_immediate_lgpd_deletion() -> None:
    client, repo, _, jwt_service = _build_test_context()
    alice_jwt = jwt_service.create_access_token(user_id=repo.user_a_id, role="user")
    bob_jwt = jwt_service.create_access_token(user_id=repo.user_b_id, role="user")

    create = client.post(
        "/api/v1/subscriptions",
        headers={"Authorization": f"Bearer {alice_jwt}"},
        json={"track_id": repo.track_id, "rank": 12, "approaching_threshold": 4},
    )
    assert create.status_code == 201
    sub_id = create.json()["id"]

    # Bob cannot update or delete Alice's subscription (returns 404 anti-IDOR)
    assert (
        client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            headers={"Authorization": f"Bearer {bob_jwt}"},
            json={"rank": 99},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/subscriptions/{sub_id}",
            headers={"Authorization": f"Bearer {bob_jwt}"},
        ).status_code
        == 404
    )

    # Alice updates and deletes her own subscription cleanly
    alice_patch = client.patch(
        f"/api/v1/subscriptions/{sub_id}",
        headers={"Authorization": f"Bearer {alice_jwt}"},
        json={"rank": 15, "approaching_threshold": 2},
    )
    assert alice_patch.status_code == 200
    assert alice_patch.json()["rank"] == 15

    alice_del_sub = client.delete(
        f"/api/v1/subscriptions/{sub_id}",
        headers={"Authorization": f"Bearer {alice_jwt}"},
    )
    assert alice_del_sub.status_code == 204
    assert (
        client.get(
            "/api/v1/subscriptions",
            headers={"Authorization": f"Bearer {alice_jwt}"},
        ).json()["items"]
        == []
    )

    # Alice deletes her own account under LGPD -> immediate anonymization & suppression
    alice_del = client.delete(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {alice_jwt}"},
    )
    assert alice_del.status_code == 204
    assert repo.users[repo.user_a_id].deleted_at is not None
    assert repo.users[repo.user_a_id].email.startswith("deleted-")
    assert (
        client.get("/api/v1/me", headers={"Authorization": f"Bearer {alice_jwt}"}).status_code
        == 401
    )

    re_signup = client.post("/api/v1/auth/magic-link", json={"email": "alice@example.com"})
    assert re_signup.status_code == 202


def test_rbac_review_console_approve_reject_concurrency_and_append_only() -> None:
    client, repo, _, jwt_service = _build_test_context()
    user_jwt = jwt_service.create_access_token(user_id=repo.user_a_id, role="user")
    reviewer_jwt = jwt_service.create_access_token(user_id=repo.reviewer_id, role="reviewer")

    assert client.get("/api/v1/review/acts").status_code == 401
    assert (
        client.get(
            "/api/v1/review/acts", headers={"Authorization": f"Bearer {user_jwt}"}
        ).status_code
        == 403
    )

    queue_resp = client.get(
        "/api/v1/review/acts",
        headers={"Authorization": f"Bearer {reviewer_jwt}"},
    )
    assert queue_resp.status_code == 200
    assert queue_resp.json()["total"] == 3

    # Corrupt persisted extraction -> 422 instead of unhandled 500
    corrupt_resp = client.post(
        f"/api/v1/review/acts/{repo.bad_ext_act_id}/approve",
        headers={"Authorization": f"Bearer {reviewer_jwt}"},
        json={"expected_version": 1},
    )
    assert corrupt_resp.status_code == 422

    stale = client.post(
        f"/api/v1/review/acts/{repo.act_id}/approve",
        headers={"Authorization": f"Bearer {reviewer_jwt}"},
        json={"expected_version": 99},
    )
    assert stale.status_code == 409

    corrected = ActExtraction(
        tipo_ato=ActType.NOMEACAO,
        orgao="TRF1",
        concurso_ref="TRF1 2025",
        cargo="Analista Judiciario",
        pessoas=[
            PersonExtraction(
                nome="JOAO DA SILVA",
                classificacao=2,
                tipo_vaga=VacancyType.AMPLA,
            )
        ],
        data_publicacao=date(2026, 12, 16),
        trecho_fonte="Nomear JOAO DA SILVA (1o lugar) - Analista",
        confianca={"tipo_ato": 1.0},
    ).model_dump(mode="json")

    approve_ok = client.post(
        f"/api/v1/review/acts/{repo.act_id}/approve",
        headers={"Authorization": f"Bearer {reviewer_jwt}"},
        json={
            "expected_version": 1,
            "correction": corrected,
            "notes": "Corrigida classificacao conforme portaria.",
            "golden_set_candidate": True,
        },
    )
    assert approve_ok.status_code == 200
    body = approve_ok.json()
    assert body["act"]["version"] == 2
    assert body["act"]["quality_decision"] == "reviewer_approved"
    assert repo.applied_acts == [repo.act_id]
    exts = repo.acts[repo.act_id].extractions
    assert len(exts) == 2
    assert exts[0].model_key == "gemini-3.5-flash-lite"
    assert exts[1].model_key == "human-reviewer"
    assert body["act"]["reviews"][0]["golden_set_candidate"] is True

    # Already decided act cannot be approved/rejected again even with version=2
    reapprove = client.post(
        f"/api/v1/review/acts/{repo.act_id}/approve",
        headers={"Authorization": f"Bearer {reviewer_jwt}"},
        json={"expected_version": 2},
    )
    assert reapprove.status_code == 409

    # Reject flow with stale version vs valid version
    reject_stale = client.post(
        f"/api/v1/review/acts/{repo.reject_act_id}/reject",
        headers={"Authorization": f"Bearer {reviewer_jwt}"},
        json={"expected_version": 9, "notes": "Sem impacto em fila."},
    )
    assert reject_stale.status_code == 409

    reject_ok = client.post(
        f"/api/v1/review/acts/{repo.reject_act_id}/reject",
        headers={"Authorization": f"Bearer {reviewer_jwt}"},
        json={
            "expected_version": 1,
            "notes": "Ato meramente administrativo sem nomeacao.",
            "golden_set_candidate": False,
        },
    )
    assert reject_ok.status_code == 200
    reject_body = reject_ok.json()
    assert reject_body["act"]["version"] == 2
    assert reject_body["act"]["quality_decision"] == "rejected"
    assert reject_body["apply_result"] is None
    assert repo.applied_acts == [repo.act_id]


def test_review_approve_rollback_and_prod_security_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fail_client, fail_repo, _, fail_jwt = _build_test_context()
    target_id = fail_repo.act_id

    def _boom(_aid: str) -> ApplyActResult:
        raise ValueError("Cannot resolve prior movement")

    fail_repo._apply_hook = _boom
    rev_jwt = fail_jwt.create_access_token(user_id=fail_repo.reviewer_id, role="reviewer")
    err_resp = fail_client.post(
        f"/api/v1/review/acts/{target_id}/approve",
        headers={"Authorization": f"Bearer {rev_jwt}"},
        json={"expected_version": 1},
    )
    assert err_resp.status_code == 422
    assert fail_repo.acts[target_id].version == 1
    assert fail_repo.acts[target_id].quality_decision == "pending_review"
    assert fail_repo.acts[target_id].reviews == []

    # Trusted proxy IP resolution & CORS_ALLOWED_ORIGINS + fail-closed prod checks
    assert resolve_client_ip("10.0.0.2", "203.0.113.9, 10.0.0.2", ()) == "10.0.0.2"
    assert resolve_client_ip("10.0.0.2", "203.0.113.9, 10.0.0.2", ("10.0.0.2",)) == "203.0.113.9"

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@db.example.com:5432/mv")
    monkeypatch.setenv("AUTH_JWT_SECRET", "prod-test-secret-minimum-32-chars-xx")
    monkeypatch.setenv("FRONTEND_BASE_URL", "https://minhavez.example.com")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://admin.minhavez.example.com")
    settings = AuthSettings.from_env()
    assert settings.allowed_origins == {
        "https://minhavez.example.com",
        "https://admin.minhavez.example.com",
    }
    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(RuntimeError, match="REDIS_URL"):
        create_app_from_env()
