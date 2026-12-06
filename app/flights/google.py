"""Live providers backed by Google Flights results.

GoogleFlightsProvider reads the public Google Flights results page through the
open-source `fast-flights` library (no key). Automated access is against
Google's Terms of Service: keep it to light personal/demo use, cache results,
and expect it to break when Google changes the page.

SerpApiProvider gets the same data through SerpApi's paid API (free plan:
250 searches/month) and is the cleaner choice if you want to share the bot.
"""
from __future__ import annotations

import os
import time
from datetime import date, datetime

import httpx

from app.airports import AIRLINES
from app.flights.provider import ProviderError
from app.models import Cabin, Flight

_NAME_TO_CODE = {info["name"].lower(): code for code, info in AIRLINES.items()}
_SEAT = {Cabin.economy: "economy", Cabin.premium_economy: "premium-economy",
         Cabin.business: "business", Cabin.first: "first"}


def _airline_code(name: str) -> str:
    return _NAME_TO_CODE.get(name.lower(), name[:2].upper())


class _TTLCache:
    def __init__(self, ttl_seconds: int = 900):
        self.ttl, self.data = ttl_seconds, {}

    def get(self, key):
        hit = self.data.get(key)
        return hit[1] if hit and time.time() - hit[0] < self.ttl else None

    def put(self, key, value):
        self.data[key] = (time.time(), value)


class GoogleFlightsProvider:
    name = "google_flights"

    def __init__(self, proxy: str | None = None, min_interval_s: float = 3.0):
        self.proxy = proxy or os.getenv("GOOGLE_FLIGHTS_PROXY") or None
        self.min_interval_s = min_interval_s
        self._last_call = 0.0
        self._cache = _TTLCache()

    def fetch(self, origin, destination, day: date, cabin=Cabin.economy, max_stops=None):
        key = (origin, destination, day, cabin)
        if (cached := self._cache.get(key)) is not None:
            return cached
        try:
            from fast_flights import FlightQuery as GFQuery, Passengers, create_query, get_flights
        except ImportError as exc:
            raise ProviderError("fast-flights not installed") from exc

        wait = self.min_interval_s - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)  # be polite: at most one request every few seconds
        self._last_call = time.time()

        query = create_query(
            flights=[GFQuery(date=day.isoformat(), from_airport=origin, to_airport=destination)],
            seat=_SEAT[cabin], trip="one-way", passengers=Passengers(adults=1),
            language="en-US", currency="AED",
        )
        results = get_flights(query, proxy=self.proxy)
        flights = [f for i, r in enumerate(results) if (f := self._convert(r, i, cabin, day))]
        self._cache.put(key, flights)
        return flights

    @staticmethod
    def _convert(result, index: int, cabin: Cabin, day: date) -> Flight | None:
        try:
            legs = result.flights
            first, last = legs[0], legs[-1]
            depart = datetime(*first.departure.date, *first.departure.time)
            arrive = datetime(*last.arrival.date, *last.arrival.time)
            airline_name = result.airlines[0] if result.airlines else "Unknown"
            return Flight(
                flight_id=f"GF-{first.from_airport.code}{last.to_airport.code}-{day:%Y%m%d}-{index:02d}",
                airline=_airline_code(airline_name), airline_name=airline_name,
                flight_number="", origin=first.from_airport.code, destination=last.to_airport.code,
                depart=depart, arrive=arrive, stops=len(legs) - 1,
                via=", ".join(l.to_airport.code for l in legs[:-1]) or None,
                cabin=cabin, price_aed=float(result.price),
            )
        except (AttributeError, IndexError, TypeError, ValueError):
            return None  # skip rows the parser could not read fully


class SerpApiProvider:
    name = "serpapi"
    URL = "https://serpapi.com/search.json"
    _CLASS = {Cabin.economy: 1, Cabin.premium_economy: 2, Cabin.business: 3, Cabin.first: 4}

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.getenv("SERPAPI_API_KEY")
        self._cache = _TTLCache()

    def fetch(self, origin, destination, day: date, cabin=Cabin.economy, max_stops=None):
        if not self.api_key:
            raise ProviderError("SERPAPI_API_KEY not set")
        key = (origin, destination, day, cabin)
        if (cached := self._cache.get(key)) is not None:
            return cached
        params = {
            "engine": "google_flights", "departure_id": origin, "arrival_id": destination,
            "outbound_date": day.isoformat(), "type": 2, "currency": "AED", "hl": "en",
            "travel_class": self._CLASS[cabin], "api_key": self.api_key,
        }
        resp = httpx.get(self.URL, params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        flights = []
        for i, item in enumerate(data.get("best_flights", []) + data.get("other_flights", [])):
            legs = item.get("flights") or []
            if not legs or "price" not in item:
                continue
            fmt = "%Y-%m-%d %H:%M"
            flights.append(Flight(
                flight_id=f"SA-{origin}{destination}-{day:%Y%m%d}-{i:02d}",
                airline=_airline_code(legs[0].get("airline", "??")),
                airline_name=legs[0].get("airline", "Unknown"),
                flight_number=legs[0].get("flight_number", ""),
                origin=legs[0]["departure_airport"]["id"], destination=legs[-1]["arrival_airport"]["id"],
                depart=datetime.strptime(legs[0]["departure_airport"]["time"], fmt),
                arrive=datetime.strptime(legs[-1]["arrival_airport"]["time"], fmt),
                stops=len(legs) - 1,
                via=", ".join(l["arrival_airport"]["id"] for l in legs[:-1]) or None,
                cabin=cabin, price_aed=float(item["price"]),
            ))
        self._cache.put(key, flights)
        return flights
