"""Split tickets ("self-transfer"): two separate one-way tickets through a hub.

Off by default. Runs only for a single date, when the user asks ("separate
tickets", "self transfer") or when nothing matches their budget. It searches
origin -> hub and hub -> destination on the same day for up to 3 hubs that lie
roughly on the way, pairs direct flights with a safe gap, and keeps a pair
only if it is cheaper than the cheapest normal ticket.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

from app.airports import AIRPORTS, haversine_km, to_utc
from app.flights.currency import from_aed, supported, to_aed
from app.flights.links import google_flights_url
from app.flights.provider import FlightProvider
from app.flights.search import matches
from app.models import Cabin, Flight, FlightQuery

# Big connecting airports with many low-cost and full-service departures.
SPLIT_HUBS = ["DXB", "DOH", "AUH", "SHJ", "IST", "DEL", "BOM", "MCT", "BAH", "RUH", "CAI",
              "LHR", "FRA", "AMS", "CDG", "SIN", "BKK", "KUL", "CMB", "JED"]
MIN_CONNECTION = 180   # minutes: separate tickets need time to collect bags and check in again
MAX_CONNECTION = 720
MAX_HUBS = 3


@dataclass
class SplitTrip:
    first: Flight
    second: Flight
    price: float            # total, in `currency`
    currency: str
    first_url: str
    second_url: str

    @property
    def layover_minutes(self) -> int:
        gap = to_utc(self.second.depart, self.second.origin) - to_utc(self.first.arrive, self.first.destination)
        return int(gap.total_seconds() // 60)

    @property
    def duration_minutes(self) -> int:
        gap = to_utc(self.second.arrive, self.second.destination) - to_utc(self.first.depart, self.first.origin)
        return int(gap.total_seconds() // 60)


def pick_hubs(origin: str, destination: str, limit: int = MAX_HUBS) -> list[str]:
    """Hubs that add at most 25% to the straight-line distance, least detour first."""
    direct = haversine_km(origin, destination)
    if not direct:
        return []
    scored = []
    for hub in SPLIT_HUBS:
        if hub in (origin, destination) or hub not in AIRPORTS:
            continue
        first, second = haversine_km(origin, hub), haversine_km(hub, destination)
        if first and second and first > 300 and second > 300 and first + second <= direct * 1.25:
            # Prefer hubs nearer the middle: two similar legs both tend to have direct flights.
            scored.append((first + second + 0.3 * abs(first - second), hub))
    return [hub for _, hub in sorted(scored)[:limit]]


def find_split_trips(provider: FlightProvider, q: FlightQuery, beat_price_aed: Optional[float],
                     limit: int = 2) -> list[SplitTrip]:
    """Cheapest split-ticket pairs for q's single date, cheaper than beat_price_aed.
    With q.via set, only that city is tried as the hub."""
    if q.missing() or q.max_stops == 0:
        return []
    cabin = q.cabin or Cabin.economy
    hubs = [q.via] if q.via else pick_hubs(q.origin, q.destination)
    if not hubs:
        return []
    day = q.depart_date
    jobs = [(q.origin, hub) for hub in hubs] + [(hub, q.destination) for hub in hubs]

    def fetch(pair):
        try:
            return pair, provider.fetch(pair[0], pair[1], day, cabin, 0, q.checked_bags or 0)
        except Exception:  # noqa: BLE001 - one failed hub shouldn't stop the others
            return pair, []

    with ThreadPoolExecutor(max_workers=4) as pool:
        found = dict(pool.map(fetch, jobs))

    # Departure-time and airline filters apply to the first flight; budget to the total.
    first_q = q.model_copy(update={"max_price": None, "max_stops": 0, "via": None})
    second_q = q.model_copy(update={"max_price": None, "max_stops": 0, "time_of_day": None, "via": None})
    currency = (q.currency if supported(q.currency) else "AED") or "AED"
    budget_aed = to_aed(q.max_price, q.currency) if q.max_price is not None and supported(q.currency) else None
    trips = []
    for hub in hubs:
        firsts = [f for f in found.get((q.origin, hub), []) if matches(f, first_q)]
        seconds = [f for f in found.get((hub, q.destination), []) if matches(f, second_q)]
        for a in firsts:
            for b in seconds:
                gap = (to_utc(b.depart, b.origin) - to_utc(a.arrive, a.destination)).total_seconds() / 60
                if not MIN_CONNECTION <= gap <= MAX_CONNECTION:
                    continue
                total = a.price_aed + b.price_aed
                if beat_price_aed is not None and total >= beat_price_aed:
                    continue
                if budget_aed is not None and total > budget_aed:
                    continue
                trips.append((total, a, b))
    trips.sort(key=lambda t: t[0])
    out, seen = [], set()
    for total, a, b in trips:
        key = (a.destination, a.flight_number)
        if key in seen:
            continue
        seen.add(key)
        out.append(SplitTrip(
            first=a, second=b, price=round(from_aed(total, currency)), currency=currency,
            first_url=google_flights_url(a.origin, a.destination, day, cabin, currency, 0),
            second_url=google_flights_url(b.origin, b.destination, day, cabin, currency, 0)))
        if len(out) == limit:
            break
    return out
