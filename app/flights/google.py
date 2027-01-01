"""Live providers backed by Google Flights results.

GoogleFlightsProvider reads the public Google Flights results page through the
open-source `fast-flights` library (no key). Automated access is against
Google's Terms of Service: keep it to light personal/demo use, cache results,
and expect it to break when Google changes the page.

SerpApiProvider gets the same data through SerpApi's paid API (free plan:
250 searches/month) and is the cleaner choice if you want to share the bot.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import date, datetime

import httpx

from app.airports import AIRLINES
from app.flights.provider import THOROUGH, ProviderError, RateLimited
from app.models import Cabin, Flight, Leg

log = logging.getLogger(__name__)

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


def parse_results_html(html: str) -> list[dict]:
    """Read flights from the `ds:1` data script on a Google Flights results page.

    fast-flights' own parser reads only the "other flights" block (payload[3])
    and crashes on rows without a price, so we read both the "best flights"
    block (payload[2]) and payload[3], and skip rows we can't parse.
    """
    payload = _payload(html)
    return _rows(payload) if payload else []


def parse_usual_range(html: str) -> tuple[float, float] | None:
    """What this trip usually costs (low, high), from Google's price insight; None when it gives none.

    payload[5] = [_, [_, lowest now], [_, ?], [_, ?], [_, usual low], [_, usual high], ...]. The positions were read
    from live pages on 1 Jan 2027. [2] isn't used: for one trip it was 545 where the page called 737 "typical"."""
    try:
        insight = (_payload(html) or [])[5]
        now, low, high = (float(insight[i][1]) for i in (1, 4, 5))
        return (low, high) if 0 < low <= high and now > 0 else None
    except (IndexError, TypeError, KeyError, ValueError):
        return None


def _payload(html: str) -> list | None:
    """The decoded `ds:1` data, or None when Google says there are no results."""
    marker = html.find('class="ds:1"')
    if marker < 0:
        low = html[:20000].lower()
        if any(sign in low for sign in ("unusual traffic", "/sorry/", "too many requests",
                                        "verifying your request", "<title>verifying", "sgsync")):
            raise RateLimited("Google is limiting requests (unusual-traffic page)")
        raise ProviderError("results data not found (consent page or layout change?)")
    start = html.index(">", marker) + 1
    script = html[start:html.index("</script>", start)]
    body = script.split("data:", 1)[1]
    body = body[: body.rindex(",")]
    if body.rstrip().endswith("errorHasStatus: true"):
        return None
    return json.loads(body)


def _rows(payload: list) -> list[dict]:
    rows, seen = [], set()
    # payload[11]: [[airline code, name, official baggage-policy URL], ...]
    baggage = {}
    for entry in (payload[11] if len(payload) > 11 and isinstance(payload[11], list) else []):
        if isinstance(entry, list) and len(entry) > 2 and isinstance(entry[0], str) and isinstance(entry[2], str):
            baggage[entry[0]] = entry[2]
    for section in (2, 3):
        block = payload[section][0] if len(payload) > section and payload[section] else None
        for item in block or []:
            try:
                price = item[1][0][1]
                legs = item[0][2]
                if price is None or not legs:
                    continue
                parsed_legs = []
                for leg in legs:
                    hh, mm = ([*(leg[8] or []), None, None])[:2]
                    ah, am = ([*(leg[10] or []), None, None])[:2]
                    info = leg[22] if len(leg) > 22 and isinstance(leg[22], list) else []
                    parsed_legs.append({
                        "from": leg[3], "to": leg[6],
                        "depart": datetime(*leg[20], hh or 0, mm or 0),
                        "arrive": datetime(*leg[21], ah or 0, am or 0),
                        "airline": info[0] if info else None,
                        "number": f"{info[0]}{info[1]}" if len(info) > 1 else "",
                        "aircraft": leg[17] if len(leg) > 17 and isinstance(leg[17], str) else None,
                        "legroom": leg[14] if len(leg) > 14 and isinstance(leg[14], str) else None,
                        "carrier": info[0] if info else None,
                        "num": str(info[1]) if len(info) > 1 else None,
                    })
                key = tuple((l["number"], l["depart"]) for l in parsed_legs)
                if key in seen:
                    continue
                seen.add(key)
                carriers = {l["carrier"] for l in parsed_legs if l["carrier"]}
                rows.append({"price": float(price), "airlines": item[0][1] or [], "legs": parsed_legs,
                             "best": section == 2,
                             "baggage_urls": {c: u for c, u in baggage.items() if c in carriers}})
            except (IndexError, TypeError, ValueError, KeyError):
                continue
    return rows


def _row_key(row: dict) -> tuple:
    return tuple((l["number"], l["depart"]) for l in row["legs"])


def merge_rows(first: list[dict], second: list[dict]) -> list[dict]:
    """Union of two result pages; the same itinerary keeps its lower price."""
    merged = {_row_key(r): r for r in first}
    for r in second:
        k = _row_key(r)
        if k not in merged or r["price"] < merged[k]["price"]:
            merged[k] = r
    return list(merged.values())


class GoogleFlightsProvider:
    name = "google_flights"
    retry_after_s = 2.0

    def __init__(self, proxy: str | None = None, min_interval_s: float = 1.0):
        self.proxy = proxy or os.getenv("GOOGLE_FLIGHTS_PROXY") or None
        self.min_interval_s = min_interval_s
        self._last_call = 0.0
        self._lock = threading.Lock()   # flexible-date searches fetch dates in parallel
        self._cache = _TTLCache()

    def fetch(self, origin, destination, day: date, cabin=Cabin.economy, max_stops=None,
              checked_bags: int = 0):
        key = (origin, destination, day, cabin, checked_bags)
        if (cached := self._cache.get(key)) is not None:
            return cached
        try:
            from fast_flights import FlightQuery as GFQuery, Passengers, create_query, fetch_flights_html
        except ImportError as exc:
            raise ProviderError("fast-flights not installed") from exc

        query = create_query(
            flights=[GFQuery(date=day.isoformat(), from_airport=origin, to_airport=destination)],
            seat=_SEAT[cabin], trip="one-way", passengers=Passengers(adults=1),
            language="en-US", currency="AED", checked_bags=checked_bags or 0,
        )
        rows = parse_results_html(self._get(fetch_flights_html, query))
        if rows and THOROUGH.get():
            # Google's quick page is a sample: two calls a minute apart can differ (one Dubai-Delhi
            # call missed the 691 AED Air India Express fare, the next had it). Look twice, merge.
            try:
                rows = merge_rows(rows, parse_results_html(self._get(fetch_flights_html, query)))
            except ProviderError as exc:  # second look blocked: keep what the first one found
                log.warning("second Google look failed, keeping the first: %s", exc)
        flights = [self._convert(r, i, cabin, day) for i, r in enumerate(rows)]
        if not flights:
            flights = self._rendered_fallback(origin, destination, day, cabin)
        self._cache.put(key, flights)
        return flights

    def fetch_trip(self, origin, destination, day: date, back: date | None, cabin=Cabin.economy, adults: int = 1,
                   currency: str = "AED", max_stops=None) -> tuple[list[Flight], tuple[float, float] | None, str]:
        """(outbound flights, Google's usual price range, link) for a one-way or round trip.

        Prices are in `currency`, for all travellers and, with `back`, for the whole round trip: that is
        how Google shows them. So Flight.price_aed holds `currency` here, not always AED."""
        key = ("trip", origin, destination, day, back, cabin, adults, currency, max_stops)
        if (cached := self._cache.get(key)) is not None:
            return cached
        try:
            from fast_flights import FlightQuery as GFQuery, Passengers, create_query, fetch_flights_html
        except ImportError as exc:
            raise ProviderError("fast-flights not installed") from exc
        legs = [GFQuery(date=day.isoformat(), from_airport=origin, to_airport=destination)]
        if back:
            legs.append(GFQuery(date=back.isoformat(), from_airport=destination, to_airport=origin))
        query = create_query(flights=legs, seat=_SEAT[cabin], trip="round-trip" if back else "one-way",
                             passengers=Passengers(adults=adults), language="en-US", currency=currency,
                             max_stops=max_stops)
        for attempt in (1, 2):   # Google now and then sends a page without results; the next try is fine
            try:
                html = self._get(fetch_flights_html, query)
                flights = [self._convert(r, i, cabin, day) for i, r in enumerate(parse_results_html(html))]
                break
            except RateLimited:
                raise            # asking again would only make it worse
            except Exception as exc:  # noqa: BLE001 - network trouble or an odd page
                if attempt == 2:
                    raise exc if isinstance(exc, ProviderError) else ProviderError(f"{type(exc).__name__}: {exc}") from exc
                log.info("trip page %s-%s unreadable, trying once more: %s", origin, destination, exc)
                time.sleep(self.retry_after_s)
        found = (flights, parse_usual_range(html), query.url())
        self._cache.put(key, found)
        return found

    def _get(self, fetch_flights_html, query) -> str:
        with self._lock:  # be polite: requests start at least min_interval_s apart
            wait = self.min_interval_s - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.time()
        return fetch_flights_html(query, proxy=self.proxy)

    @staticmethod
    def _rendered_fallback(origin, destination, day: date, cabin) -> list[Flight]:
        """Small-airport routes often come back empty until Google's site loads them; read
        the loaded page with the hidden browser if it's switched on."""
        from app.flights import cheapest_site
        if not cheapest_site.enabled() or os.getenv("BROWSER_RESULTS", "links").lower() != "list":
            # Off by default: Google gives automated browsers a different, shorter list than people
            # see, so those flights often can't be found or booked from the links we give.
            return []
        from app.flights.browser_results import fetch_rendered
        from app.flights.links import google_flights_url
        try:
            return fetch_rendered(google_flights_url(origin, destination, day, cabin, "AED"),
                                  origin, destination, day, cabin)
        except Exception as exc:  # noqa: BLE001
            log.warning("rendered results fallback failed: %s", exc)
            return []

    @staticmethod
    def _convert(row: dict, index: int, cabin: Cabin, day: date) -> Flight:
        legs = row["legs"]
        name = row["airlines"][0] if row["airlines"] else "Unknown"
        return Flight(
            flight_id=f"GF-{legs[0]['from']}{legs[-1]['to']}-{day:%Y%m%d}-{index:02d}",
            airline=legs[0]["airline"] or _airline_code(name), airline_name=" + ".join(row["airlines"]) or name,
            flight_number=" / ".join(l["number"] for l in legs if l["number"]),
            origin=legs[0]["from"], destination=legs[-1]["to"],
            depart=legs[0]["depart"], arrive=legs[-1]["arrive"], stops=len(legs) - 1,
            via=", ".join(l["to"] for l in legs[:-1]) or None,
            cabin=cabin, price_aed=row["price"],
            legs=[Leg(flight_number=l["number"], carrier=l.get("carrier"), number=l.get("num"), origin=l["from"],
                      destination=l["to"], depart=l["depart"], arrive=l["arrive"], aircraft=l.get("aircraft"),
                      legroom=l.get("legroom")) for l in legs],
            baggage_urls=row.get("baggage_urls") or {},
        )


class SerpApiProvider:
    name = "serpapi"
    URL = "https://serpapi.com/search.json"
    _CLASS = {Cabin.economy: 1, Cabin.premium_economy: 2, Cabin.business: 3, Cabin.first: 4}

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.getenv("SERPAPI_API_KEY")
        self._cache = _TTLCache()

    def fetch(self, origin, destination, day: date, cabin=Cabin.economy, max_stops=None,
              checked_bags: int = 0):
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
        if resp.status_code == 429:
            raise RateLimited("SerpApi: too many requests or monthly searches used up")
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
                legs=[Leg(flight_number=l.get("flight_number", ""), origin=l["departure_airport"]["id"],
                          destination=l["arrival_airport"]["id"],
                          depart=datetime.strptime(l["departure_airport"]["time"], fmt),
                          arrive=datetime.strptime(l["arrival_airport"]["time"], fmt),
                          aircraft=l.get("airplane")) for l in legs],
            ))
        self._cache.put(key, flights)
        return flights

    # ---- details for one picked flight (2 SerpApi searches; cached ones are free) ----
    def booking_info(self, flight: Flight, currency: str = "AED"):
        """Sellers with prices and links, bag allowance/fees, refund notes and
        Google's price insight for one itinerary, via SerpApi's documented
        booking_token flow. None when no key is set or the flight isn't found."""
        from app.flights.details import BookingInfo, Seller

        if not self.api_key or not flight.legs:
            return None
        day = flight.depart.date().isoformat()
        base = {"engine": "google_flights", "departure_id": flight.origin, "arrival_id": flight.destination,
                "outbound_date": day, "type": 2, "currency": currency, "hl": "en",
                "travel_class": self._CLASS.get(flight.cabin, 1), "api_key": self.api_key}
        search = httpx.get(self.URL, params=base, timeout=30)
        search.raise_for_status()
        data = search.json()
        wanted = [_norm_flight_no(l.flight_number) for l in flight.legs]
        token = None
        for item in data.get("best_flights", []) + data.get("other_flights", []):
            numbers = [_norm_flight_no(l.get("flight_number", "")) for l in item.get("flights") or []]
            if numbers == wanted:
                token = item.get("booking_token")
                break
        insight = _price_insight(data.get("price_insights"), currency)
        if not token:
            return BookingInfo(price_insight=insight) if insight else None
        resp = httpx.get(self.URL, params={**base, "booking_token": token}, timeout=30)
        resp.raise_for_status()
        booking = resp.json()
        sellers, bags, refund = [], None, None
        for option in booking.get("booking_options", []):
            part = option.get("together") or option.get("departing") or {}
            if part.get("price") is None:
                continue
            req = part.get("booking_request") or {}
            url = req.get("url")
            if url and req.get("post_data"):
                url = f"{url}?{req['post_data']}"
            sellers.append(Seller(name=part.get("book_with", "?"), price=float(part["price"]), url=url,
                                  is_airline=bool(part.get("airline"))))
        if sellers:
            cheapest_option = min((o.get("together") or o.get("departing") or {} for o in
                                   booking.get("booking_options", [])), key=lambda p: p.get("price") or 1e12)
            bag_list = cheapest_option.get("baggage_prices") or []
            bags = " · ".join(bag_list) or None
            notes = [e for e in cheapest_option.get("extensions") or [] if "refund" in e.lower()]
            refund = notes[0] if notes else None
        return BookingInfo(sellers=sellers, bags=bags, price_insight=insight, refund=refund)


def _norm_flight_no(text: str) -> str:
    return (text or "").replace(" ", "").upper()


def _price_insight(data, currency: str):
    if not data or data.get("lowest_price") is None:
        return None
    level = data.get("price_level")
    text = f"{currency} {data['lowest_price']:,.0f} is {level} for this trip" if level else \
        f"Lowest price now: {currency} {data['lowest_price']:,.0f}"
    low_high = data.get("typical_price_range") or []
    if len(low_high) == 2:
        text += f"; it usually costs {currency} {low_high[0]:,.0f}–{low_high[1]:,.0f}"
    return text
