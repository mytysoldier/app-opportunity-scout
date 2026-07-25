"""Market-source port shared by all source adapters."""

from datetime import datetime
from typing import Protocol

from app_opportunity_scout.domain.models import SourceResult


class SourceFetchContext(Protocol):
    """Context supplied by the pipeline when fetching a market source."""

    @property
    def observed_at(self) -> datetime: ...


class MarketSource(Protocol):
    """Contract for a source that normalizes data into a SourceResult."""

    def fetch(self, context: SourceFetchContext) -> SourceResult: ...
