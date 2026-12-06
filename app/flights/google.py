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
import os
import threading
import time
from datetime import date, datetime

import httpx

from app.airports import AIRLINES
from app.flights.provider import ProviderError
from app.models import Cabin, Flight, Leg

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
    marker = html.find('class="ds:1"')
    if marker < 0:
        raise ProviderError("results data not found (consent page or layout change?)")
    start = html.index(">", marker) + 1
    script = html[start:html.index("</script>", start)]
    body = script.split("data:", 1)[1]
    body = body[: body.rindex(",")]
    if body.rstrip().endswith("errorHasStatus: true"):
        return []
    payload = json.loads(body)
    rows, seen = [], set()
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
                    })
                key = tuple((l["number"], l["depart"]) for l in parsed_legs)
                if key in seen:
                    continue
                seen.add(key)
                rows.append({"price": float(price), "airlines": item[0][1] or [], "legs": parsed_legs,
                             "best": section == 2})
            except (IndexError, TypeError, ValueError, KeyError):
                continue
    return rows


class GoogleFlightsProvider:
    name = "google_flights"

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

        with self._lock:  # be polite: requests start at least min_interval_s apart
            wait = self.min_interval_s - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.time()

        query = create_query(
            flights=[GFQuery(date=day.isoformat(), from_airport=origin, to_airport=destination)],
            seat=_SEAT[cabin], trip="one-way", passengers=Passengers(adults=1),
            language="en-US", currency="AED", checked_bags=checked_bags or 0,
        )
        html = fetch_flights_html(query, proxy=self.proxy)
        flights = [self._convert(r, i, cabin, day) for i, r in enumerate(parse_results_html(html))]
        self._cache.put(key, flights)
        return flights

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
            legs=[Leg(flight_number=l["number"], origin=l["from"], destination=l["to"], depart=l["depart"],
                      arrive=l["arrive"], aircraft=l.get("aircraft")) for l in legs],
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
