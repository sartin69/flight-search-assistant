"""Wire providers from environment variables (see .env.example)."""
from __future__ import annotations

import os

from app.flights.provider import ChainProvider, FlightProvider


def build_provider(name: str | None = None) -> FlightProvider:
    """FLIGHT_PROVIDER: auto (default) | google_flights | serpapi.

    auto = Google Flights page -> SerpApi (only if a key is set).
    Live data only: there is no made-up fallback. If every live source fails,
    the bot says so instead of showing flights.
    """
    name = (name or os.getenv("FLIGHT_PROVIDER", "auto")).lower()
    from app.flights.google import GoogleFlightsProvider, SerpApiProvider

    if name == "google_flights":
        chain = [GoogleFlightsProvider()]
    elif name == "serpapi":
        chain = [SerpApiProvider()]
    else:
        chain = [GoogleFlightsProvider()]
        if os.getenv("SERPAPI_API_KEY"):
            chain.append(SerpApiProvider())
    return ChainProvider(chain)
