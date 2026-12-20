"""Apply a FlightQuery to provider results: filter, rank, attach booking links."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Optional

from app.flights.currency import from_aed, supported, to_aed
from app.flights.links import google_flights_url
from app.flights.provider import THOROUGH, FlightProvider, ProviderError
from app.models import Cabin, Flight, FlightQuery, FlightResult, TimeOfDay


def time_bucket(flight: Flight) -> TimeOfDay:
    h = flight.depart.hour
    if 5 <= h < 12:
        return TimeOfDay.morning
    if 12 <= h < 17:
        return TimeOfDay.afternoon
    if 17 <= h < 21:
        return TimeOfDay.evening
    return TimeOfDay.night


def connection_airports(flight: Flight) -> list[str]:
    """Airports the trip stops in on the way, from its legs, Google's layover text or its 'via'."""
    codes = [leg.destination for leg in flight.legs[:-1]]
    codes += [code for code, _ in flight.stated_layovers]
    codes += [c.strip() for c in (flight.via or "").split(",") if c.strip()]
    return list(dict.fromkeys(codes))


def connects_in(flight: Flight, via: str) -> bool:
    """True if the trip lays over in `via`'s city (BOM, or any London airport for LHR)."""
    from app.airports import city_name
    stops = connection_airports(flight)
    if via in stops:
        return True
    city = (city_name(via) or "").lower()
    return bool(city) and any((city_name(code) or "").lower() == city for code in stops)


def matches(flight: Flight, q: FlightQuery) -> bool:
    # An unsupported currency can't be converted, so its budget isn't applied
    # (the reply says so) rather than being misread as AED.
    if q.max_price is not None and supported(q.currency) and flight.price_aed > to_aed(q.max_price, q.currency):
        return False
    if q.time_of_day is not None and time_bucket(flight) != q.time_of_day:
        return False
    if q.max_stops is not None and flight.stops > q.max_stops:
        return False
    if q.airline is not None and flight.airline != q.airline:
        return False
    if q.via is not None and not connects_in(flight, q.via):
        return False
    if q.exclude_airlines and flies_with(flight, set(q.exclude_airlines)):
        return False
    return True


def flies_with(flight: Flight, codes: set[str]) -> bool:
    """True if any flight of the trip is sold by one of these airlines."""
    from app.airports import AIRLINES
    if flight.airline in codes or any(leg.carrier in codes for leg in flight.legs):
        return True
    names = {AIRLINES[c]["name"].lower() for c in codes if c in AIRLINES}
    return any(n.strip().lower() in names for n in flight.airline_name.split("+"))


def rank_key(flight: Flight, sort: str):
    if sort == "price":
        return (flight.price_aed,)
    if sort == "duration":
        return (flight.duration_minutes, flight.price_aed)
    if sort == "departure":
        return (flight.depart, flight.price_aed)
    # Default "best": price plus a cost for each stop, each hour of travel (~40 AED)
    # and very long layovers, so a 39-hour trip doesn't win just by being cheap.
    long_layovers = sum(1 for _, m in flight.layovers if m > 480)
    return (flight.price_aed + flight.stops * 60 + flight.duration_minutes * 0.66 + long_layovers * 250,)


def search(provider: FlightProvider, q: FlightQuery, limit: int = 3, sort: str = "best",
           today: Optional[date] = None) -> tuple[list[FlightResult], int]:
    """Return (top results across every requested date, total number of matches).

    Flexible dates ("12 jan +/- 2 days", "12, 14 or 16 jan") fetch each date
    (at most FlightQuery.MAX_DATES) and rank all flights together; each result
    links to the search for its own date."""
    if q.missing():
        raise ValueError(f"query incomplete: {q.missing()}")
    cabin = q.cabin or Cabin.economy
    currency = (q.currency if supported(q.currency) else "AED") or "AED"
    days = q.dates(today) or [q.depart_date]

    def fetch(day: date):
        return day, provider.fetch(q.origin, q.destination, day, cabin, q.max_stops, q.checked_bags or 0)

    def safe_fetch(day: date):
        try:
            return fetch(day)
        except ProviderError as exc:
            return day, exc

    if len(days) == 1:
        token = THOROUGH.set(True)
        try:
            fetched = [safe_fetch(days[0])]
        finally:
            THOROUGH.reset(token)
    else:  # parallel, so a 7-date search still answers within WhatsApp's webhook timeout
        with ThreadPoolExecutor(max_workers=4) as pool:
            fetched = list(pool.map(safe_fetch, days))
    failed = [r for _, r in fetched if isinstance(r, ProviderError)]
    if len(failed) == len(fetched):
        raise failed[0]   # no live data at all: the caller tells the user
    hits: list[tuple[Flight, str]] = []
    for day, flights in fetched:
        if isinstance(flights, ProviderError):
            continue  # one date failed; the others still answer
        link = google_flights_url(q.origin, q.destination, day, cabin, currency, q.max_stops)
        hits.extend((f, link) for f in flights if matches(f, q))
    if sort == "best" and hits:
        # Trips over twice as long as the fastest match and 8+ hours longer go last. (6 hours
        # pushed a cheap 10h50 one-stop below 2,000+ AED directs on the 3h40 Dubai-Delhi route.)
        fastest = min(f.duration_minutes for f, _ in hits)
        slow = lambda f: f.duration_minutes > max(2 * fastest, fastest + 480)  # noqa: E731
        hits.sort(key=lambda h: (slow(h[0]), rank_key(h[0], sort)))
    else:
        hits.sort(key=lambda h: rank_key(h[0], sort))
    results = [FlightResult(flight=f, price=round(from_aed(f.price_aed, currency)), currency=currency,
                            booking_url=link) for f, link in hits[:limit]]
    return results, len(hits)
