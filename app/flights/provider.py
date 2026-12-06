"""Flight providers. Each returns raw flights for one route and day; filtering
and ranking happen in search.py so every provider is treated the same."""
from __future__ import annotations

import logging
from datetime import date
from typing import Protocol

from app.models import Cabin, Flight

log = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    pass


class FlightProvider(Protocol):
    name: str

    def fetch(self, origin: str, destination: str, day: date, cabin: Cabin,
              max_stops: int | None = None, checked_bags: int = 0) -> list[Flight]: ...


class ChainProvider:
    """Try providers in order; fall back to the next on error or empty result."""

    name = "chain"

    def __init__(self, providers: list[FlightProvider]):
        self.providers = providers
        self.last_used: str | None = None

    def fetch(self, origin, destination, day, cabin, max_stops=None, checked_bags=0) -> list[Flight]:
        for provider in self.providers:
            try:
                flights = provider.fetch(origin, destination, day, cabin, max_stops, checked_bags)
            except Exception as exc:  # noqa: BLE001 - any provider failure falls through
                log.warning("provider %s failed: %s", provider.name, exc)
                continue
            if flights:
                self.last_used = provider.name
                return flights
        self.last_used = None
        return []
