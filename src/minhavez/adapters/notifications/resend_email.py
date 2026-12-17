"""Resend HTTPS transactional email adapter with zero-PII logging."""

from __future__ import annotations

import html
import logging
from typing import Literal

import httpx

from minhavez.domain.ports import NotificationSendResult

logger = logging.getLogger(__name__)


class ResendEmailAdapter:
    """Delivers transactional emails via Resend REST API with idempotency keys."""

    def __init__(
        self,
        *,
        api_key: str,
        from_address: str,
        client: httpx.Client | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        if not api_key.strip() or api_key.strip().startswith("replace_with_"):
            raise RuntimeError("Valid RESEND_API_KEY is required.")
        if not from_address.strip():
            raise RuntimeError("Valid EMAIL_FROM_ADDRESS is required.")
        self._api_key = api_key.strip()
        self._from_address = from_address.strip()
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url="https://api.resend.com",
            timeout=timeout_seconds,
        )

    def close(self) -> None:
        """Close the internal HTTP client when adapter owns its lifecycle."""
        if self._owns_client:
            self._client.close()

    def send_alert_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        idempotency_key: str,
    ) -> NotificationSendResult:
        """Send an appointment/approaching alert email via Resend."""
        return self._post_email(
            recipient_email=recipient_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            idempotency_key=idempotency_key,
        )

    def send_magic_link_email(
        self,
        *,
        recipient_email: str,
        magic_link_url: str,
    ) -> NotificationSendResult:
        """Send passwordless sign-in email in Brazilian Portuguese."""
        subject = "[MinhaVez] Seu link de acesso seguro"
        text_body = (
            "Olá,\n\n"
            "Use o link abaixo para acessar suas trilhas monitoradas no MinhaVez "
            "(válido por 15 minutos, uso único):\n\n"
            f"{magic_link_url}\n\n"
            "Se você não solicitou este acesso, ignore este e-mail."
        )
        html_body = (
            "<p>Olá,</p>"
            "<p>Use o link abaixo para acessar suas trilhas monitoradas no MinhaVez "
            "(válido por 15 minutos, uso único):</p>"
            f'<p><a href="{html.escape(magic_link_url, quote=True)}">Entrar no MinhaVez</a></p>'
            "<p>Se você não solicitou este acesso, ignore este e-mail.</p>"
        )
        return self._post_email(
            recipient_email=recipient_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            idempotency_key=None,
        )

    def _post_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        idempotency_key: str | None,
    ) -> NotificationSendResult:
        headers: dict[str, str] = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        payload: dict[str, object] = {
            "from": self._from_address,
            "to": [recipient_email],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }

        try:
            response = self._client.post("/emails", headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            logger.warning("Resend request timed out (type=%s)", type(exc).__name__)
            return NotificationSendResult(
                outcome="ambiguous_timeout",
                error_message=f"Resend timeout: {type(exc).__name__}",
            )
        except httpx.TransportError as exc:
            logger.warning("Resend transport error (type=%s)", type(exc).__name__)
            return NotificationSendResult(
                outcome="retryable_error",
                error_message=f"Resend transport error: {type(exc).__name__}",
            )

        if 200 <= response.status_code < 300:
            msg_id: str | None = None
            if response.content:
                try:
                    data = response.json()
                except ValueError:
                    data = None
                if isinstance(data, dict) and data.get("id"):
                    msg_id = str(data["id"])
            return NotificationSendResult(outcome="sent", provider_message_id=msg_id)

        outcome: Literal["retryable_error", "terminal_error"] = (
            "retryable_error"
            if response.status_code == 429 or response.status_code >= 500
            else "terminal_error"
        )
        return NotificationSendResult(
            outcome=outcome,
            error_message=f"Resend HTTP {response.status_code}",
        )


class DevNullEmailAdapter:
    """Development-only email sink that discards emails without logging PII."""

    def __init__(self) -> None:
        self.sent_count = 0

    def send_alert_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        idempotency_key: str,
    ) -> NotificationSendResult:
        del recipient_email, subject, html_body, text_body
        self.sent_count += 1
        logger.info(
            "DevNullEmailAdapter suppressed alert email idempotency_key=%s", idempotency_key
        )
        return NotificationSendResult(
            outcome="sent",
            provider_message_id=f"dev-{idempotency_key[:16]}",
        )

    def send_magic_link_email(
        self,
        *,
        recipient_email: str,
        magic_link_url: str,
    ) -> NotificationSendResult:
        del recipient_email, magic_link_url
        self.sent_count += 1
        logger.info("DevNullEmailAdapter suppressed magic link email.")
        return NotificationSendResult(outcome="sent", provider_message_id="dev-magic-link")
