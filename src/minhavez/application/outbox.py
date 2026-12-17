"""Application service dispatching outbox alert emails and Next.js ISR revalidation."""

from __future__ import annotations

import html
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from minhavez.domain.ports import (
    EmailSenderPort,
    OutboxBatchResult,
    OutboxEventRecord,
    OutboxRepositoryPort,
    RevalidationPort,
)
from minhavez.domain.queue import OutboxEventType

_ALERT_TITLES_PT_BR: dict[str, str] = {
    "rank_reached": "Sua classificação foi alcançada no Diário Oficial",
    "rank_approaching": "Sua classificação está se aproximando na fila",
    "reversal": "Ato de reversão publicado no Diário Oficial",
    "rectification": "Retificação publicada para seu concurso",
}


def _safe_int(val: object) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        try:
            return int(val)
        except ValueError:
            return None
    return None


def _render_alert_email_pt_br(event: OutboxEventRecord) -> tuple[str, str, str]:
    payload = event.payload
    alert_type = str(payload.get("alert_type") or "rank_approaching")
    title = _ALERT_TITLES_PT_BR.get(alert_type, "Atualização na fila do concurso")
    official_url = str(payload.get("official_url") or "")
    pub_date = str(payload.get("publication_date") or "")
    act_type = str(payload.get("act_type") or "")
    sub_rank = _safe_int(payload.get("subscriber_rank"))
    last_called = _safe_int(payload.get("last_called_rank"))
    positions_away = _safe_int(payload.get("positions_away"))
    track_slug = str(payload.get("track_slug") or event.track_slug)

    rank_line = f"Sua posição monitorada: {sub_rank}º" if sub_rank is not None else ""
    called_line = (
        f"Última classificação chamada na trilha: {last_called}º"
        if last_called is not None
        else "Última classificação chamada: consulte o histórico oficial"
    )
    away_line = (
        f"Distância estimada até a próxima chamada: {positions_away} posição(ões)"
        if positions_away is not None and positions_away > 0
        else ""
    )

    subject = f"[MinhaVez] {title} ({track_slug})"
    text_parts = [
        title,
        f"Trilha monitorada: {track_slug}",
        f"Tipo de ato: {act_type} (publicado em {pub_date})",
        rank_line,
        called_line,
        away_line,
        f"Publicação oficial: {official_url}",
        "Aviso importante: Confirme sempre na publicação oficial do Diário Oficial.",
    ]
    text_body = "\n".join(part for part in text_parts if part)

    escaped_url = html.escape(official_url, quote=True)
    parsed_scheme = urlparse(official_url.strip()).scheme.lower()
    link_html = (
        f'<p><a href="{escaped_url}">Abrir publicação oficial no Diário Oficial</a></p>'
        if parsed_scheme in {"http", "https"}
        else f"<p>Publicação oficial: {escaped_url}</p>"
    )
    html_body = (
        f"<h2>{html.escape(title)}</h2>"
        f"<p><strong>Trilha monitorada:</strong> {html.escape(track_slug)}</p>"
        f"<p><strong>Tipo de ato:</strong> {html.escape(act_type)} "
        f"(publicado em {html.escape(pub_date)})</p>"
        + (f"<p>{html.escape(rank_line)}</p>" if rank_line else "")
        + f"<p>{html.escape(called_line)}</p>"
        + (f"<p>{html.escape(away_line)}</p>" if away_line else "")
        + link_html
        + "<p><em>Confirme sempre na publicação oficial do Diário Oficial.</em></p>"
    )
    return subject, html_body, text_body


class OutboxDispatcherService:
    """Delivers claimed outbox events idempotently without losing state or blind-retrying timeouts."""

    def __init__(
        self,
        *,
        repository: OutboxRepositoryPort,
        email_sender: EmailSenderPort,
        revalidator: RevalidationPort,
        max_attempts: int = 5,
    ) -> None:
        self._repo = repository
        self._email_sender = email_sender
        self._revalidator = revalidator
        self._max_attempts = max(1, max_attempts)

    def close(self) -> None:
        """Close underlying email and revalidation adapters if they own network pools."""
        for component in (self._email_sender, self._revalidator):
            close_fn = getattr(component, "close", None)
            if callable(close_fn):
                close_fn()

    def dispatch_pending(
        self, *, limit: int = 50, now: datetime | None = None
    ) -> OutboxBatchResult:
        """Claim and dispatch due outbox events cleanly with backoff and reconciliation states."""
        current_time = now or datetime.now(UTC)
        events = self._repo.claim_pending_events(limit=limit)
        result = OutboxBatchResult(claimed_count=len(events))

        for event in events:
            if event.event_type == OutboxEventType.ISR_REVALIDATION:
                self._dispatch_isr(event=event, now=current_time, result=result)
            else:
                self._dispatch_email(event=event, now=current_time, result=result)

        return result

    def _dispatch_isr(
        self,
        *,
        event: OutboxEventRecord,
        now: datetime,
        result: OutboxBatchResult,
    ) -> None:
        track_slug = str(event.payload.get("track_slug") or event.track_slug)
        raw_contest_slug = event.payload.get("contest_slug")
        contest_slug = str(raw_contest_slug) if isinstance(raw_contest_slug, str) else None
        try:
            self._revalidator.revalidate_track(track_slug=track_slug, contest_slug=contest_slug)
        except Exception as exc:
            self._record_failure(
                event=event,
                error_message=str(exc)[:500],
                now=now,
                result=result,
            )
            return

        self._repo.mark_outbox_processed(event.event_id)
        result.processed_count += 1

    def _dispatch_email(
        self,
        *,
        event: OutboxEventRecord,
        now: datetime,
        result: OutboxBatchResult,
    ) -> None:
        if not event.user_id:
            self._repo.mark_outbox_needs_reconciliation(
                event.event_id, error_message="Missing user_id on notification_alert outbox event."
            )
            result.reconciliation_count += 1
            return

        recipient = self._repo.get_active_user_email(event.user_id)
        if not recipient:
            # User was deleted/anonymized under LGPD: suppress delivery cleanly.
            self._repo.mark_outbox_processed(event.event_id)
            result.suppressed_count += 1
            return

        subject, html_body, text_body = _render_alert_email_pt_br(event)
        try:
            send_outcome = self._email_sender.send_alert_email(
                recipient_email=recipient,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
                idempotency_key=event.idempotency_key,
            )
        except Exception as exc:
            self._record_failure(
                event=event,
                error_message=str(exc)[:500],
                now=now,
                result=result,
            )
            return

        if send_outcome.outcome == "sent":
            self._repo.record_notification_sent(
                event=event, provider_message_id=send_outcome.provider_message_id
            )
            result.processed_count += 1
            return

        if send_outcome.outcome == "ambiguous_timeout":
            self._repo.mark_outbox_needs_reconciliation(
                event.event_id,
                error_message=send_outcome.error_message or "Ambiguous email provider timeout.",
            )
            result.reconciliation_count += 1
            return

        self._record_failure(
            event=event,
            error_message=send_outcome.error_message or send_outcome.outcome,
            now=now,
            result=result,
            terminal=(send_outcome.outcome == "terminal_error"),
        )

    def _record_failure(
        self,
        *,
        event: OutboxEventRecord,
        error_message: str,
        now: datetime,
        result: OutboxBatchResult,
        terminal: bool = False,
    ) -> None:
        next_attempt = event.attempt_count + 1
        if terminal or next_attempt >= self._max_attempts:
            self._repo.mark_outbox_needs_reconciliation(event.event_id, error_message=error_message)
            result.reconciliation_count += 1
            return

        backoff_seconds = 60 * (2**event.attempt_count)
        self._repo.mark_outbox_failed(
            event.event_id,
            error_message=error_message,
            next_attempt_at=now + timedelta(seconds=backoff_seconds),
        )
        result.failed_count += 1
