"""Core data contracts independent from external services and settings."""

from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Literal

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


class DuplicateDecision(StrEnum):
    """Conservative result of comparing a candidate with existing records."""

    DUPLICATE = "duplicate"
    DISTINCT = "distinct"
    UNCERTAIN = "uncertain"


class GrowthState(StrEnum):
    """Whether a growth measure can be calculated from stored history."""

    KNOWN = "known"
    UNKNOWN = "unknown"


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


class SnapshotSourceResult(BaseModel):
    """Non-sensitive source metadata retained in a weekly snapshot."""

    model_config = ConfigDict(frozen=True)

    source: MarketSourceName
    status: SourceRunStatus
    item_count: int = Field(ge=0)
    error_code: str | None = None


class SnapshotItem(BaseModel):
    """The minimal market data required for future growth comparisons."""

    model_config = ConfigDict(frozen=True)

    source: MarketSourceName
    source_item_id: str = Field(min_length=1)
    rank: int | None = Field(default=None, ge=1)
    rating: float | None = Field(default=None, ge=0, le=5)
    rating_count: int | None = Field(default=None, ge=0)
    votes_count: int | None = Field(default=None, ge=0)
    comments_count: int | None = Field(default=None, ge=0)
    published_at: datetime | None = None

    @property
    def key(self) -> str:
        return f"{self.source}:{self.source_item_id}"


class SnapshotV1(BaseModel):
    """Versioned, deterministic weekly history record."""

    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    run_id: str = Field(min_length=1)
    collected_at: datetime
    source_results: tuple[SnapshotSourceResult, ...]
    items: tuple[SnapshotItem, ...]

    @field_validator("collected_at")
    @classmethod
    def collected_at_must_be_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError("collected_at must be UTC")
        return value

    @property
    def snapshot_date(self) -> date:
        return self.collected_at.date()


class GrowthValue(BaseModel):
    """A growth value that remains unknown when either comparison value is absent."""

    model_config = ConfigDict(frozen=True)

    state: GrowthState
    value: int | None = None

    @classmethod
    def known(cls, value: int) -> "GrowthValue":
        return cls(state=GrowthState.KNOWN, value=value)

    @classmethod
    def unknown(cls) -> "GrowthValue":
        return cls(state=GrowthState.UNKNOWN)


class GrowthDeltas(BaseModel):
    """Growth comparisons at one historical reference point."""

    model_config = ConfigDict(frozen=True)

    reference_date: date | None = None
    rank_change: GrowthValue
    rating_count_change: GrowthValue
    votes_change: GrowthValue
    comments_change: GrowthValue


class GrowthMetrics(BaseModel):
    """Growth measurements for one current item against weekly history."""

    model_config = ConfigDict(frozen=True)

    item_key: str
    previous_week: GrowthDeltas
    four_weeks_ago: GrowthDeltas
    continuous_weeks: GrowthValue
