"""Next.js on-demand ISR revalidation HTTP adapter."""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)


class NextJsRevalidationAdapter:
    """Calls Next.js `/api/revalidate` endpoint to refresh updated public track pages."""

    def __init__(
        self,
        *,
        frontend_base_url: str,
        revalidation_secret: str,
        client: httpx.Client | None = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        if not frontend_base_url.strip():
            raise RuntimeError("Valid FRONTEND_BASE_URL is required.")
        if not revalidation_secret.strip() or revalidation_secret.strip().startswith(
            "replace_with_"
        ):
            raise RuntimeError("Valid REVALIDATION_SECRET is required.")
        self._endpoint = f"{frontend_base_url.strip().rstrip('/')}/api/revalidate"
        self._secret = revalidation_secret.strip()
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout_seconds)

    def close(self) -> None:
        """Close the internal HTTP client when adapter owns its lifecycle."""
        if self._owns_client:
            self._client.close()

    def revalidate_track(self, *, track_slug: str, contest_slug: str | None = None) -> None:
        """Trigger Next.js ISR revalidation for a public track and optional contest overview."""
        paths = [f"/acompanhar/{track_slug}"]
        if contest_slug:
            paths.append(f"/concursos/{contest_slug}")

        response = self._client.post(
            self._endpoint,
            headers={"x-revalidation-secret": self._secret},
            json={"track_slug": track_slug, "contest_slug": contest_slug, "paths": paths},
        )
        if response.status_code >= 300:
            raise RuntimeError(f"Next.js ISR revalidation failed with HTTP {response.status_code}")


class NoopRevalidationAdapter:
    """Development-only ISR revalidation sink when Next.js frontend is not attached."""

    def revalidate_track(self, *, track_slug: str, contest_slug: str | None = None) -> None:
        logger.info(
            "NoopRevalidationAdapter skipped ISR revalidation for track=%s contest=%s",
            track_slug,
            contest_slug,
        )
