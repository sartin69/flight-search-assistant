"""Flight providers. Each returns raw flights for one route and day; filtering
and ranking happen in search.py so every provider is treated the same."""
from __future__ import annotations

import contextvars

import logging
from datetime import date
from typing import Protocol

from app.models import Cabin, Flight

log = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    pass


class RateLimited(ProviderError):
    """The source refused because of too many requests in a short time (Google's "unusual traffic" page)."""


class FlightProvider(Protocol):
    name: str

    def fetch(self, origin: str, destination: str, day: date, cabin: Cabin,
              max_stops: int | None = None, checked_bags: int = 0) -> list[Flight]: ...


# Set by search() for single-date searches: providers may take a second look to
# catch fares a single quick call misses. Multi-date searches skip it to stay fast.
THOROUGH: contextvars.ContextVar[bool] = contextvars.ContextVar("THOROUGH", default=False)


class ChainProvider:
    """Try providers in order; fall back to the next on error or empty result."""

    name = "chain"

    def __init__(self, providers: list[FlightProvider]):
        self.providers = providers
        self.last_used: str | None = None

    def fetch(self, origin, destination, day, cabin, max_stops=None, checked_bags=0) -> list[Flight]:
        errors, failures = [], []
        for provider in self.providers:
            try:
                flights = provider.fetch(origin, destination, day, cabin, max_stops, checked_bags)
            except Exception as exc:  # noqa: BLE001 - any provider failure falls through
                log.warning("provider %s failed: %s", provider.name, exc)
                errors.append(f"{provider.name}: {exc}")
                failures.append(exc)
                continue
            if flights:
                self.last_used = provider.name
                return flights
        self.last_used = None
        if len(errors) == len(self.providers):
            # Every live source failed: that is not the same as "no flights".
            kind = RateLimited if any(isinstance(e, RateLimited) for e in failures) else ProviderError
            raise kind("; ".join(errors))
        return []

    def booking_info(self, flight, currency: str):
        """Booking-page details (sellers, bags, price insight) from the first
        provider that offers them, or None."""
        for provider in self.providers:
            fn = getattr(provider, "booking_info", None)
            if fn is None:
                continue
            try:
                info = fn(flight, currency)
            except Exception as exc:  # noqa: BLE001
                log.warning("booking info from %s failed: %s", provider.name, exc)
                continue
            if info is not None:
                return info
        # No API offers it: optionally read Google's seller list with a hidden browser.
        from app.flights import cheapest_site
        if cheapest_site.enabled():
            try:
                return cheapest_site.find_cheapest_site(flight, currency)
            except Exception as exc:  # noqa: BLE001
                log.warning("cheapest-site lookup failed: %s", exc)
        return None
