"""Explicit allowlist Pydantic v2 schemas for `/api/v1` public and private endpoints."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from minhavez.domain.extraction import ActExtraction
from minhavez.domain.ports import ApplyActResult


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PublicContestSummary(_StrictModel):
    """Zero-PII contest summary for public directory and search pages."""

    id: str
    contest_key: str
    organization: str
    reference: str
    track_count: int = Field(ge=0)


class PublicTrackSummary(_StrictModel):
    """Zero-PII queue track card for contest and search views."""

    id: str
    track_slug: str
    contest_id: str
    organization: str
    reference: str
    role: str
    specialty: str
    locality: str
    vacancy_type: str
    last_called_rank: int | None
    total_appointed: int = Field(ge=0)
    total_summoned: int = Field(ge=0)
    updated_at: datetime


class PublicContestDetail(_StrictModel):
    """Zero-PII contest page model listing isolated vacancy tracks."""

    id: str
    contest_key: str
    organization: str
    reference: str
    tracks: list[PublicTrackSummary]


class PublicActHistorySummary(_StrictModel):
    """Zero-PII aggregated summary of queue movements linked to an official act."""

    act_id: str
    publication_date: date
    section: str
    official_url: str
    movement_count: int = Field(ge=0)
    min_rank: int | None
    max_rank: int | None


class PublicTrackDetail(_StrictModel):
    """Zero-PII public track status page DTO (`GET /api/v1/tracks/{track_slug}`)."""

    id: str
    track_slug: str
    contest: PublicContestSummary
    role: str
    specialty: str
    locality: str
    vacancy_type: str
    last_called_rank: int | None
    total_appointed: int = Field(ge=0)
    total_summoned: int = Field(ge=0)
    updated_at: datetime
    recent_acts: list[PublicActHistorySummary]


class PaginatedContestsResponse(_StrictModel):
    items: list[PublicContestSummary]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class PaginatedTracksResponse(_StrictModel):
    items: list[PublicTrackSummary]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class ApiUserRecord(BaseModel):
    """Internal authenticated user state (never leaked onto public DTOs)."""

    user_id: str
    email: str
    role: Literal["user", "reviewer", "admin"]
    created_at: datetime
    deleted_at: datetime | None = None


class MagicLinkRequest(_StrictModel):
    email: EmailStr


class MagicLinkResponse(_StrictModel):
    message: str


class VerifyMagicLinkRequest(_StrictModel):
    token: str = Field(min_length=16, max_length=256)


class UserProfileResponse(_StrictModel):
    id: str
    email: str
    role: Literal["user", "reviewer", "admin"]
    created_at: datetime


class AuthSessionResponse(_StrictModel):
    user: UserProfileResponse
    expires_in_seconds: int = Field(ge=1)


class SubscriptionCreateRequest(_StrictModel):
    track_id: str = Field(min_length=1)
    rank: int = Field(ge=1, le=500_000)
    approaching_threshold: int = Field(default=5, ge=0, le=10_000)


class SubscriptionUpdateRequest(_StrictModel):
    rank: int | None = Field(default=None, ge=1, le=500_000)
    approaching_threshold: int | None = Field(default=None, ge=0, le=10_000)


class SubscriptionItem(_StrictModel):
    id: str
    track_id: str
    track_slug: str
    role: str
    vacancy_type: str
    rank: int = Field(ge=1)
    approaching_threshold: int = Field(ge=0)
    last_called_rank: int | None
    created_at: datetime


class SubscriptionListResponse(_StrictModel):
    items: list[SubscriptionItem]


class ReviewExtractionSnapshot(_StrictModel):
    seq: int
    model_key: str
    prompt_version: str
    schema_version: str
    validation_reasons: list[str]
    payload: dict[str, object] | None
    field_confidence: dict[str, float] | None


class ReviewRecordSummary(_StrictModel):
    reviewer_id: str | None
    decision: str
    notes: str | None
    golden_set_candidate: bool
    created_at: datetime


class ReviewActItem(_StrictModel):
    act_id: str
    version: int = Field(ge=1)
    quality_decision: str
    extraction_status: str
    domain_effect: str
    official_url: str
    source_excerpt: str
    layout_flags: list[str]
    latest_extraction: ReviewExtractionSnapshot | None
    reviews: list[ReviewRecordSummary]


class PaginatedReviewActsResponse(_StrictModel):
    items: list[ReviewActItem]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class ReviewApproveRequest(_StrictModel):
    expected_version: int = Field(ge=1)
    correction: ActExtraction | None = None
    notes: str | None = Field(default=None, max_length=2000)
    golden_set_candidate: bool = False


class ReviewRejectRequest(_StrictModel):
    expected_version: int = Field(ge=1)
    notes: str = Field(min_length=3, max_length=2000)
    golden_set_candidate: bool = False


class ReviewDecisionResponse(_StrictModel):
    act: ReviewActItem
    apply_result: ApplyActResult | None = None
