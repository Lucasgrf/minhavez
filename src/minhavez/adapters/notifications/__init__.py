"""Outbound Resend email and Next.js ISR revalidation adapters."""

from minhavez.adapters.notifications.nextjs_revalidation import (
    NextJsRevalidationAdapter,
    NoopRevalidationAdapter,
)
from minhavez.adapters.notifications.resend_email import (
    DevNullEmailAdapter,
    ResendEmailAdapter,
)

__all__ = [
    "DevNullEmailAdapter",
    "NextJsRevalidationAdapter",
    "NoopRevalidationAdapter",
    "ResendEmailAdapter",
]
