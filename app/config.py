"""Wire providers from environment variables (see .env.example)."""
from __future__ import annotations

import os

from app.flights.provider import ChainProvider, FlightProvider
from app.flights.synthetic import SyntheticProvider


def build_provider(name: str | None = None) -> FlightProvider:
    """FLIGHT_PROVIDER: auto (default) | google_flights | serpapi | synthetic.

    auto = Google Flights page -> SerpApi (only if a key is set) -> synthetic.
    """
    name = (name or os.getenv("FLIGHT_PROVIDER", "auto")).lower()
    if name == "synthetic":
        return ChainProvider([SyntheticProvider()])
    from app.flights.google import GoogleFlightsProvider, SerpApiProvider

    if name == "google_flights":
        chain = [GoogleFlightsProvider()]
    elif name == "serpapi":
        chain = [SerpApiProvider()]
    else:
        chain = [GoogleFlightsProvider()]
        if os.getenv("SERPAPI_API_KEY"):
            chain.append(SerpApiProvider())
    if os.getenv("FALLBACK_TO_SYNTHETIC", "true").lower() != "false":
        chain.append(SyntheticProvider())
    return ChainProvider(chain)
