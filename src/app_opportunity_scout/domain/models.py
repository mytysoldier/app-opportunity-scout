"""Core data contracts independent from external services and settings."""

from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class MarketSourceName(StrEnum):
    APPLE = "apple"
    PRODUCT_HUNT = "product_hunt"


class SourceRunStatus(StrEnum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


class RunOutcome(StrEnum):
    SUCCESS = "success"
    SUCCESS_NO_CANDIDATES = "success_no_candidates"
    PARTIAL_SUCCESS = "partial_success"
    FAILED = "failed"


class MarketItem(BaseModel):
    """Normalized market signal from an external source."""

    model_config = ConfigDict(frozen=True)

    source: MarketSourceName
    source_item_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    url: HttpUrl
    observed_at: datetime
    published_at: datetime | None = None
    categories: tuple[str, ...]
    developer: str | None = None
    rank: int | None = Field(default=None, ge=1)
    rating: float | None = Field(default=None, ge=0, le=5)
    rating_count: int | None = Field(default=None, ge=0)
    votes_count: int | None = Field(default=None, ge=0)
    comments_count: int | None = Field(default=None, ge=0)

    @field_validator("observed_at")
    @classmethod
    def observed_at_must_be_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError("observed_at must be UTC")
        return value

    @property
    def key(self) -> str:
        return f"{self.source}:{self.source_item_id}"


class SourceResult(BaseModel):
    """Result returned by every market source port."""

    model_config = ConfigDict(frozen=True)

    source: MarketSourceName
    status: SourceRunStatus
    items: tuple[MarketItem, ...] = ()
    error_code: str | None = None


class RunSummary(BaseModel):
    """Minimal pipeline output for later stages and notifications."""

    model_config = ConfigDict(frozen=True)

    run_id: str = Field(min_length=1)
    outcome: RunOutcome
    source_results: tuple[SourceResult, ...]
