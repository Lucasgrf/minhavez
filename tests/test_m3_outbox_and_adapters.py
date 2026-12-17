"""TDD unit tests for M3 outbox dispatcher service and notification/ISR adapters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from minhavez.adapters.notifications import (
    NextJsRevalidationAdapter,
    ResendEmailAdapter,
)
from minhavez.adapters.workers.runtime import (
    build_email_sender_from_env,
    build_revalidator_from_env,
)
from minhavez.adapters.workers.tasks import (
    apply_approved_act_task,
    dispatch_pending_outbox_task,
)
from minhavez.application.outbox import OutboxDispatcherService
from minhavez.domain.errors import SourceAuthError
from minhavez.domain.ports import (
    ApplyActResult,
    NotificationSendResult,
    OutboxBatchResult,
    OutboxEventRecord,
)
from minhavez.domain.queue import OutboxDeliveryStatus, OutboxEventType


class _FakeOutboxRepo:
    def __init__(
        self,
        events: list[OutboxEventRecord],
        active_emails: dict[str, str],
    ) -> None:
        self._events = list(events)
        self._active_emails = dict(active_emails)
        self.sent_records: list[tuple[str, str | None]] = []
        self.processed_ids: list[str] = []
        self.failed_records: list[tuple[str, str, datetime]] = []
        self.reconcile_records: list[tuple[str, str]] = []

    def claim_pending_events(self, *, limit: int = 50) -> list[OutboxEventRecord]:
        return self._events[:limit]

    def get_active_user_email(self, user_id: str) -> str | None:
        return self._active_emails.get(user_id)

    def record_notification_sent(
        self, *, event: OutboxEventRecord, provider_message_id: str | None
    ) -> None:
        self.sent_records.append((event.event_id, provider_message_id))

    def mark_outbox_processed(self, event_id: str) -> None:
        self.processed_ids.append(event_id)

    def mark_outbox_failed(
        self, event_id: str, *, error_message: str, next_attempt_at: datetime
    ) -> None:
        self.failed_records.append((event_id, error_message, next_attempt_at))

    def mark_outbox_needs_reconciliation(self, event_id: str, *, error_message: str) -> None:
        self.reconcile_records.append((event_id, error_message))


class _FakeEmailSender:
    def __init__(self, result: NotificationSendResult) -> None:
        self._result = result
        self.calls: list[dict[str, str]] = []

    def send_alert_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        idempotency_key: str,
    ) -> NotificationSendResult:
        self.calls.append(
            {
                "recipient_email": recipient_email,
                "subject": subject,
                "html_body": html_body,
                "text_body": text_body,
                "idempotency_key": idempotency_key,
            }
        )
        return self._result

    def send_magic_link_email(
        self,
        *,
        recipient_email: str,
        magic_link_url: str,
    ) -> NotificationSendResult:
        self.calls.append({"recipient_email": recipient_email, "magic_link_url": magic_link_url})
        return self._result


class _FakeRevalidator:
    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail
        self.revalidated: list[tuple[str, str | None]] = []

    def revalidate_track(self, *, track_slug: str, contest_slug: str | None = None) -> None:
        if self._fail:
            raise RuntimeError("ISR endpoint returned 503")
        self.revalidated.append((track_slug, contest_slug))


def _sample_alert_event(
    *, event_id: str = "evt-1", user_id: str | None = "usr-1"
) -> OutboxEventRecord:
    return OutboxEventRecord(
        event_id=event_id,
        idempotency_key=f"alert:{user_id}:act-1:email:rank_reached",
        event_type=OutboxEventType.NOTIFICATION_ALERT,
        track_id="trk-1",
        track_slug="trf1-analista-ampla",
        act_id="act-1",
        user_id=user_id,
        delivery_status=OutboxDeliveryStatus.PENDING,
        attempt_count=0,
        payload={
            "track_id": "trk-1",
            "track_slug": "trf1-analista-ampla",
            "act_id": "act-1",
            "act_type": "nomeacao",
            "alert_type": "rank_reached",
            "publication_date": "2026-12-16",
            "official_url": "https://www.in.gov.br/web/dou/-/portaria-123",
            "subscriber_rank": 10,
            "last_called_rank": 10,
            "positions_away": 0,
        },
    )


def test_outbox_dispatcher_sends_pt_br_alert_with_official_url_and_isr_revalidation() -> None:
    alert_event = _sample_alert_event()
    isr_event = OutboxEventRecord(
        event_id="evt-isr",
        idempotency_key="isr:trk-1:act-1",
        event_type=OutboxEventType.ISR_REVALIDATION,
        track_id="trk-1",
        track_slug="trf1-analista-ampla",
        act_id="act-1",
        user_id=None,
        delivery_status=OutboxDeliveryStatus.PENDING,
        attempt_count=0,
        payload={
            "track_id": "trk-1",
            "track_slug": "trf1-analista-ampla",
            "act_id": "act-1",
            "last_called_rank": 10,
        },
    )
    repo = _FakeOutboxRepo(
        events=[alert_event, isr_event],
        active_emails={"usr-1": "aprovado@example.com"},
    )
    mailer = _FakeEmailSender(
        NotificationSendResult(outcome="sent", provider_message_id="resend-msg-42")
    )
    revalidator = _FakeRevalidator()

    service = OutboxDispatcherService(
        repository=repo,
        email_sender=mailer,
        revalidator=revalidator,
    )
    result = service.dispatch_pending(now=datetime(2026, 12, 16, 12, 0, tzinfo=UTC))

    assert result.claimed_count == 2
    assert result.processed_count == 2
    assert result.reconciliation_count == 0
    assert result.failed_count == 0
    assert repo.sent_records == [("evt-1", "resend-msg-42")]
    assert repo.processed_ids == ["evt-isr"]
    assert revalidator.revalidated == [("trf1-analista-ampla", None)]

    sent_email = mailer.calls[0]
    assert sent_email["recipient_email"] == "aprovado@example.com"
    assert sent_email["idempotency_key"] == alert_event.idempotency_key
    assert "https://www.in.gov.br/web/dou/-/portaria-123" in sent_email["html_body"]
    assert "https://www.in.gov.br/web/dou/-/portaria-123" in sent_email["text_body"]
    assert "Diário Oficial" in sent_email["text_body"]
    assert "Confirme sempre" in sent_email["text_body"]


def test_outbox_dispatcher_suppresses_deleted_user_immediately() -> None:
    alert_event = _sample_alert_event(user_id="deleted-usr")
    repo = _FakeOutboxRepo(events=[alert_event], active_emails={})
    mailer = _FakeEmailSender(NotificationSendResult(outcome="sent", provider_message_id="x"))
    service = OutboxDispatcherService(
        repository=repo,
        email_sender=mailer,
        revalidator=_FakeRevalidator(),
    )

    result = service.dispatch_pending()
    assert result.suppressed_count == 1
    assert repo.processed_ids == ["evt-1"]
    assert mailer.calls == []


def test_outbox_dispatcher_marks_ambiguous_timeout_as_needs_reconciliation() -> None:
    alert_event = _sample_alert_event()
    repo = _FakeOutboxRepo(
        events=[alert_event],
        active_emails={"usr-1": "aprovado@example.com"},
    )
    mailer = _FakeEmailSender(
        NotificationSendResult(outcome="ambiguous_timeout", error_message="Read timeout")
    )
    service = OutboxDispatcherService(
        repository=repo,
        email_sender=mailer,
        revalidator=_FakeRevalidator(),
    )

    result = service.dispatch_pending()
    assert result.reconciliation_count == 1
    assert repo.failed_records == []
    assert repo.reconcile_records == [("evt-1", "Read timeout")]


def test_outbox_dispatcher_schedules_backoff_for_retryable_errors_until_max_attempts() -> None:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    retryable_event = _sample_alert_event()
    repo = _FakeOutboxRepo(
        events=[retryable_event],
        active_emails={"usr-1": "aprovado@example.com"},
    )
    mailer = _FakeEmailSender(
        NotificationSendResult(outcome="retryable_error", error_message="HTTP 502")
    )
    service = OutboxDispatcherService(
        repository=repo,
        email_sender=mailer,
        revalidator=_FakeRevalidator(),
        max_attempts=5,
    )

    res = service.dispatch_pending(now=now)
    assert res.failed_count == 1
    assert repo.failed_records[0][0] == "evt-1"
    assert repo.failed_records[0][2] == now + timedelta(seconds=60)

    exhausted_event = retryable_event.model_copy(update={"attempt_count": 4})
    repo2 = _FakeOutboxRepo(
        events=[exhausted_event],
        active_emails={"usr-1": "aprovado@example.com"},
    )
    service2 = OutboxDispatcherService(
        repository=repo2,
        email_sender=mailer,
        revalidator=_FakeRevalidator(),
        max_attempts=5,
    )
    res2 = service2.dispatch_pending(now=now)
    assert res2.reconciliation_count == 1
    assert len(repo2.reconcile_records) == 1


def test_resend_email_adapter_maps_success_timeout_and_error_outcomes() -> None:
    seen_headers: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(
            (request.headers["authorization"], request.headers.get("idempotency-key"))
        )
        if request.headers.get("idempotency-key") == "timeout-key":
            raise httpx.ReadTimeout("timeout", request=request)
        if request.headers.get("idempotency-key") == "bad-key":
            return httpx.Response(422, json={"message": "invalid"})
        return httpx.Response(200, json={"id": "msg-abc"})

    transport = httpx.MockTransport(handler)
    adapter = ResendEmailAdapter(
        api_key="test-resend-key",
        from_address="alertas@example.com",
        client=httpx.Client(transport=transport, base_url="https://api.resend.com"),
    )

    ok = adapter.send_alert_email(
        recipient_email="user@example.com",
        subject="Sua vaga",
        html_body="<p>Teste</p>",
        text_body="Teste",
        idempotency_key="ok-key",
    )
    assert ok.outcome == "sent"
    assert ok.provider_message_id == "msg-abc"

    timeout_res = adapter.send_alert_email(
        recipient_email="user@example.com",
        subject="Sua vaga",
        html_body="<p>Teste</p>",
        text_body="Teste",
        idempotency_key="timeout-key",
    )
    assert timeout_res.outcome == "ambiguous_timeout"

    err_res = adapter.send_alert_email(
        recipient_email="user@example.com",
        subject="Sua vaga",
        html_body="<p>Teste</p>",
        text_body="Teste",
        idempotency_key="bad-key",
    )
    assert err_res.outcome == "terminal_error"
    assert seen_headers[0] == ("Bearer test-resend-key", "ok-key")


def test_nextjs_revalidation_adapter_posts_secret_and_raises_on_failure() -> None:
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("x-revalidation-secret") != "sec-123":
            return httpx.Response(401, json={"error": "unauthorized"})
        captured.append({"url": str(request.url), "body": request.content.decode("utf-8")})
        return httpx.Response(200, json={"revalidated": True})

    adapter = NextJsRevalidationAdapter(
        frontend_base_url="http://localhost:3000",
        revalidation_secret="sec-123",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    adapter.revalidate_track(track_slug="trf1-analista-ampla", contest_slug="trf1-2026")
    assert len(captured) == 1
    assert captured[0]["url"] == "http://localhost:3000/api/revalidate"

    bad_adapter = NextJsRevalidationAdapter(
        frontend_base_url="http://localhost:3000",
        revalidation_secret="wrong",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(RuntimeError, match="401"):
        bad_adapter.revalidate_track(track_slug="trf1-analista-ampla")


def test_outbox_terminal_error_isr_failure_unsafe_url_and_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    unsafe_alert = _sample_alert_event(event_id="evt-unsafe")
    unsafe_alert.payload["official_url"] = "javascript:alert(1)"
    isr_fail = OutboxEventRecord(
        event_id="evt-isr-fail",
        idempotency_key="isr:trk-1:act-2",
        event_type=OutboxEventType.ISR_REVALIDATION,
        track_id="trk-1",
        track_slug="trf1-analista-ampla",
        act_id="act-2",
        user_id=None,
        delivery_status=OutboxDeliveryStatus.PENDING,
        attempt_count=0,
        payload={"track_slug": "trf1-analista-ampla"},
    )
    repo = _FakeOutboxRepo(
        events=[unsafe_alert, isr_fail],
        active_emails={"usr-1": "aprovado@example.com"},
    )
    mailer = _FakeEmailSender(
        NotificationSendResult(outcome="terminal_error", error_message="Resend HTTP 422")
    )
    service = OutboxDispatcherService(
        repository=repo,
        email_sender=mailer,
        revalidator=_FakeRevalidator(fail=True),
    )
    batch = service.dispatch_pending(now=now)
    service.close()
    assert batch.reconciliation_count == 1
    assert batch.failed_count == 1
    assert '<a href="javascript:' not in mailer.calls[0]["html_body"]

    # Resend handles 200 OK with non-JSON body and sends magic links cleanly
    def non_json_handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, content=b"OK")

    resend = ResendEmailAdapter(
        api_key="test-resend-key",
        from_address="alertas@example.com",
        client=httpx.Client(
            transport=httpx.MockTransport(non_json_handler),
            base_url="https://api.resend.com",
        ),
    )
    res_magic = resend.send_magic_link_email(
        recipient_email="user@example.com",
        magic_link_url="https://minhavez.example.com/auth/verify?token=abc",
    )
    assert res_magic.outcome == "sent"
    assert res_magic.provider_message_id is None

    # Celery worker task fan-out & outbox dispatch wiring
    delayed: list[int] = []

    class _FakeService:
        def apply_approved_act(self, act_id: str, *, correlation_id: str) -> ApplyActResult:
            del correlation_id
            return ApplyActResult(act_id=act_id, outbox_events_written=2)

    class _FakeDispatcher:
        def __init__(self) -> None:
            self.closed = False

        def dispatch_pending(self, *, limit: int = 50) -> OutboxBatchResult:
            assert limit == 50
            return OutboxBatchResult(claimed_count=1, processed_count=1)

        def close(self) -> None:
            self.closed = True

    fake_disp = _FakeDispatcher()
    monkeypatch.setattr(
        "minhavez.adapters.workers.tasks.build_pipeline_service_from_env",
        lambda **_: _FakeService(),
    )
    monkeypatch.setattr(
        "minhavez.adapters.workers.tasks.build_outbox_dispatcher_from_env",
        lambda **_: fake_disp,
    )
    monkeypatch.setattr(
        dispatch_pending_outbox_task, "delay", lambda *, limit=50: delayed.append(limit)
    )
    apply_res = apply_approved_act_task.run(act_id="act-1", correlation_id="corr-1")
    assert apply_res["outbox_events_written"] == 2
    assert delayed == [50]
    disp_res = dispatch_pending_outbox_task.run(limit=50)
    assert disp_res["processed_count"] == 1
    assert fake_disp.closed is True

    # Production runtime factories fail closed when secrets/HTTPS URLs are missing
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.setenv("FRONTEND_BASE_URL", "http://localhost:3000")
    monkeypatch.setenv("REVALIDATION_SECRET", "real-secret-value")
    with pytest.raises(SourceAuthError):
        build_email_sender_from_env()
    with pytest.raises(SourceAuthError):
        build_revalidator_from_env()
