"""Flight deals for open-ended requests ("beach weekend in February, under 1,500 AED").

Two sources, tried in this order:
- SerpApiDeals: Google's own Flight Deals results through SerpApi (only with SERPAPI_API_KEY, 1 search per request).
- SearchDeals: free. Picks up to 6 fitting places (or up to 6 dates when the destination is fixed), looks up the
  live Google Flights page for each, and compares the price with the usual price Google gives for that trip.

Google's Flight Deals page itself isn't read: it answers automated browsers with its "unusual traffic" page,
and the bot doesn't try to get past that.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Optional
from urllib.parse import urlencode

import httpx

from app.airports import AIRLINES
from app.extraction import rules
from app.flights import places
from app.flights.provider import ProviderError, RateLimited
from app.models import Cabin

log = logging.getLogger(__name__)
PAGE = "https://www.google.com/travel/flights/deals"
CABIN_WORDS = {"premium_economy": "premium economy", "business": "business class", "first": "first class"}
BADGE_PERCENT = 20   # Google calls a fare a deal when it is at least 20% below the usual price


@dataclass
class DealRequest:
    origin: Optional[str] = None        # IATA code
    destination: Optional[str] = None   # IATA code, only when one city was named
    idea: Optional[str] = None          # "beach", "europe", "cherry blossoms in japan"
    when: Optional[str] = None          # "in february", "5 feb to 12 feb", "next month"
    length: Optional[str] = None        # "weekend", "for a week"
    one_way: bool = False
    adults: int = 1
    max_stops: Optional[int] = None
    cabin: Optional[str] = None
    max_price: Optional[float] = None
    currency: str = "AED"
    max_hours: Optional[float] = None
    airline: Optional[str] = None
    exclude_airlines: list[str] = field(default_factory=list)
    time_of_day: Optional[str] = None

    def trip(self) -> str:
        where = f"to {places.name_of(self.destination)}" if self.destination else self.idea or "anywhere"
        when = re.sub(rf"\b({'|'.join(rules.MONTHS)})\b", lambda m: m[0].capitalize(), self.when or "")
        return " ".join(p for p in (where, self.length, when) if p)

    def sentence(self) -> str:
        """The whole request in plain words, for the reply, SerpApi and the link to Google's page."""
        home = places.name_of(self.origin)
        parts = [f"{home} {self.trip()}" if self.destination else f"{self.trip()} from {home}", "one way" if self.one_way else "round trip"]
        if self.adults > 1:
            parts.append(f"{self.adults} adults")
        if self.max_stops is not None:
            parts.append("nonstop" if self.max_stops == 0 else
                         f"{self.max_stops} stop{'s' * (self.max_stops > 1)} or fewer")
        if self.cabin in CABIN_WORDS:
            parts.append(CABIN_WORDS[self.cabin])
        if self.max_price is not None:
            parts.append(f"under {self.max_price:.0f} {self.currency}")
        if self.max_hours is not None:
            parts.append(f"flight under {self.max_hours:g} hours")
        if self.time_of_day:
            parts.append(f"{self.time_of_day} departure")
        if self.airline:
            parts.append(f"only {AIRLINES[self.airline]['name']}")
        if self.exclude_airlines:
            parts.append("not flying " + " or ".join(AIRLINES[c]["name"] for c in self.exclude_airlines))
        return ", ".join(parts)

    def url(self) -> str:
        """Google's own Flight Deals page with this request typed in, for the customer to open."""
        return PAGE + "?" + urlencode({"q": self.sentence(), "hl": "en-US", "curr": self.currency})

    def without_filters(self) -> "DealRequest":
        return DealRequest(origin=self.origin, destination=self.destination, idea=self.idea, when=self.when,
                           length=self.length, currency=self.currency)


@dataclass
class Deal:
    name: str
    price: float                    # for all travellers together
    currency: str
    depart: date
    link: str
    country: str = ""
    return_date: Optional[date] = None
    percent_off: Optional[int] = None   # below the usual price, when one usual price is known (SerpApi)
    badge: str = ""                 # "40% less than usual" / "below the usual price"; "" = an ordinary fare
    usual: str = ""                 # "usually 650-900 AED"
    stops: Optional[int] = None
    minutes: Optional[int] = None       # outbound flight
    from_airport: str = ""
    to_airport: str = ""
    airline: str = ""
    times: str = ""                 # outbound, "09:40→14:20"


@dataclass
class DealPage:
    deals: list[Deal]
    source: str = ""
    checked: str = ""            # what was looked at, for the reply
    more: bool = False           # another batch of places is available
    dates_understood: bool = True
    limited: bool = False        # Google asked us to slow down part-way
    over_budget: Optional[Deal] = None   # the cheapest trip that misses only the price limit


class DealsUnavailable(ProviderError):
    """The idea can't be turned into places to search."""


def compare(price: float, currency: str, usual) -> dict:
    """The Deal fields that say how a fare compares with `usual`: one price, a (low, high) range, or None."""
    if not usual:
        return {}
    if isinstance(usual, tuple):
        low, high = usual
        return {"usual": f"usually {low:,.0f}-{high:,.0f} {currency}",
                "badge": "below the usual price" if price < low else ""}
    off = round((usual - price) / usual * 100)
    return {"usual": f"usually {usual:,.0f} {currency}", "percent_off": off,
            "badge": f"{off}% less than usual" if off >= BADGE_PERCENT else ""}


class SerpApiDeals:
    name = "serpapi_deals"
    URL = "https://serpapi.com/search.json"

    def available(self) -> bool:
        return bool(os.getenv("SERPAPI_API_KEY"))

    def fetch(self, req: DealRequest, today: date, batch: int = 0) -> DealPage:
        if batch:
            return DealPage([])
        params = {"engine": "google_flights_deals", "departure_id": req.origin, "query": req.sentence(),
                  "currency": req.currency, "hl": "en", "type": 2 if req.one_way else 1, "adults": req.adults,
                  "travel_class": {"premium_economy": 2, "business": 3, "first": 4}.get(req.cabin, 1),
                  "api_key": os.environ["SERPAPI_API_KEY"]}
        if req.max_stops is not None:
            params["stops"] = req.max_stops + 1
        if req.max_price is not None:
            params["max_price"] = int(req.max_price)
        if req.max_hours is not None:
            params["max_duration"] = int(req.max_hours * 60)
        if req.airline:
            params["include_airlines"] = req.airline
        elif req.exclude_airlines:
            params["exclude_airlines"] = ",".join(req.exclude_airlines)
        try:
            resp = httpx.get(self.URL, params=params, timeout=40)
        except httpx.HTTPError as exc:
            raise ProviderError(f"SerpApi: {type(exc).__name__}") from exc   # the URL holds the key
        if resp.status_code == 429:
            raise RateLimited("SerpApi: too many requests or monthly searches used up")
        if resp.status_code >= 400:
            raise ProviderError(f"SerpApi answered {resp.status_code}")
        deals = []
        for d in resp.json().get("deals") or []:
            try:
                usual = float(d["average_price"]) if d.get("average_price") else None
                deal = Deal(
                    name=d["name"], country=d.get("country") or "", price=float(d["price"]), currency=req.currency,
                    link=d.get("flight_link") or req.url(), depart=date.fromisoformat(d["outbound_date"]),
                    return_date=date.fromisoformat(d["return_date"]) if d.get("return_date") else None,
                    stops=d.get("stops"), minutes=d.get("flight_duration"), airline=d.get("airline") or "",
                    from_airport=d.get("departure_airport_code") or "", to_airport=d.get("arrival_airport_code") or "",
                    **compare(float(d["price"]), req.currency, usual))
            except (KeyError, TypeError, ValueError):
                continue
            # SerpApi can go over max_duration when nothing else fits; the other limits are checked too.
            if ((req.max_price is None or deal.price <= req.max_price)
                    and (req.max_stops is None or deal.stops is None or deal.stops <= req.max_stops)
                    and (req.max_hours is None or deal.minutes is None or deal.minutes <= req.max_hours * 60)):
                deals.append(deal)
        return DealPage(deals)


class SearchDeals:
    """Our own deal search on top of ordinary Google Flights lookups."""
    name = "google_flights"
    BATCH = 6   # lookups per reply: Google shows a "verifying" page after too many in a short time

    def __init__(self, flights, llm=None):
        self.flights, self.llm = flights, llm   # GoogleFlightsProvider; optional LLM for free-form ideas
        self._ideas: dict[tuple, list[str]] = {}

    def available(self) -> bool:
        return self.flights is not None

    def _places(self, req: DealRequest, middle: date, stay: int) -> list[str]:
        key = (req.idea, req.origin, middle.month, req.max_hours, stay <= places.SHORT_TRIP_NIGHTS, req.max_price is not None)
        if key not in self._ideas:
            found = places.suggest_with_llm(self.llm, f"{req.trip()}" + (
                f", flight under {req.max_hours:g} hours" if req.max_hours else ""), req.origin, middle) if req.idea else []
            found = places.choose(places.suggest(req.idea, req.origin, middle.month, req.max_hours), found,
                                  req.origin, stay, req.max_price is not None)
            if not found:
                return []       # not remembered: the LLM may answer next time
            if len(self._ideas) > 500:
                self._ideas.clear()
            self._ideas[key] = found
        return self._ideas[key]

    def fetch(self, req: DealRequest, today: date, batch: int = 0) -> DealPage:
        win = places.window(req.when, today)
        if req.one_way and win.back:      # "5-12 feb, one way": any departure day in between
            win = places.Window(win.start, win.back)
        weekend = "weekend" in (req.when or "") and not req.length
        stay = (win.back - win.start).days if win.back else places.nights(req.when if weekend else req.length)
        if req.destination:
            # Every day's search is separate; "more" looks at the days in between.
            days = places.departures(win, req.length, self.BATCH * (batch + 1))
            earlier = set(places.departures(win, req.length, self.BATCH * batch)) if batch else set()
            days = [d for d in days if d not in earlier][:self.BATCH]
            jobs = [(req.destination, d) for d in days]
            more = len(places.departures(win, req.length, 10 ** 4)) > self.BATCH * (batch + 1)
        else:
            day = places.departures(win, req.length, 1)[0]
            found = self._places(req, day, stay)
            if not found:
                raise DealsUnavailable(f"no places known for {req.idea!r}")
            jobs = [(code, day) for code in found[self.BATCH * batch:self.BATCH * (batch + 1)]]
            more = len(found) > self.BATCH * (batch + 1)
        if not jobs:
            return DealPage([])

        slow_down = threading.Event()   # once Google shows its check page, the lookups not yet sent are dropped

        def look(job):
            code, day = job
            if slow_down.is_set():
                return RateLimited("skipped after Google's check page")
            back = None if req.one_way else win.back or day + timedelta(days=stay)
            try:
                return self._best(req, code, day, back, 6 if req.destination and len(jobs) == 1 else 1)
            except ProviderError as exc:
                if isinstance(exc, RateLimited):
                    slow_down.set()
                return exc

        with ThreadPoolExecutor(max_workers=4) as pool:
            answers = list(pool.map(look, jobs))
        errors = [a for a in answers if isinstance(a, ProviderError)]
        if len(errors) == len(jobs):
            raise next((e for e in errors if isinstance(e, RateLimited)), errors[0])
        deals = [d for a in answers if not isinstance(a, ProviderError) for d in a[0]]
        over = [a[1] for a in answers if not isinstance(a, ProviderError) and a[1]]
        if req.destination:
            shown = f"{len(jobs)} departure date{'s' * (len(jobs) > 1)}"
        else:
            shown = f"{len(jobs)} place{'s' * (len(jobs) > 1)} ({', '.join(places.name_of(c) for c, _ in jobs)})"
        empty = [places.name_of(code) for (code, _), a in zip(jobs, answers) if not isinstance(a, ProviderError) and not a[0]]
        if empty and deals and not req.destination:
            shown += f". Nothing suitable for {', '.join(empty)}"
        if errors:
            shown += f"; {len(errors)} of them didn't load" + (" because Google asked me to slow down" if slow_down.is_set() else "")
        return DealPage(deals, checked=shown, more=more, dates_understood=win.understood, limited=slow_down.is_set(),
                        over_budget=min(over, key=lambda d: d.price, default=None))

    def _best(self, req: DealRequest, code: str, day: date, back: Optional[date], limit: int
              ) -> tuple[list[Deal], Optional[Deal]]:
        """(the cheapest trips within the limits, else the cheapest one over the price limit)."""
        from app.flights.search import flies_with, time_bucket
        cabin = Cabin(req.cabin) if req.cabin else Cabin.economy
        flights, usual, link = self.flights.fetch_trip(req.origin, code, day, back, cabin, req.adults,
                                                       req.currency, req.max_stops)
        fitting = [f for f in flights
                   if (req.max_stops is None or f.stops <= req.max_stops)
                   and (req.max_hours is None or f.duration_minutes <= req.max_hours * 60)
                   and (not req.time_of_day or time_bucket(f).value == req.time_of_day)
                   and (not req.airline or f.airline == req.airline)
                   and not (req.exclude_airlines and flies_with(f, set(req.exclude_airlines)))]
        fitting.sort(key=lambda f: (f.price_aed, f.duration_minutes))
        if back and (back - day).days <= places.SHORT_TRIP_NIGHTS and req.max_hours is None:
            fitting = [f for f in fitting if f.duration_minutes <= 600] or fitting   # don't spend a weekend travelling
        affordable = [f for f in fitting if req.max_price is None or f.price_aed <= req.max_price]
        out = []
        for f in affordable[:limit] or fitting[:1]:
            later = (f.arrive.date() - f.depart.date()).days
            out.append(Deal(
                name=places.name_of(code), country=places.country_of(code), price=f.price_aed, currency=req.currency,
                depart=day, return_date=back, link=link,
                stops=f.stops, minutes=f.duration_minutes, from_airport=f.origin, to_airport=f.destination,
                airline=f.airline_name, times=f"{f.depart:%H:%M}→{f.arrive:%H:%M}" + (f" (+{later})" if later > 0 else ""),
                **compare(f.price_aed, req.currency, usual)))
        return (out, None) if affordable else ([], out[0] if out else None)


class DealFinder:
    def __init__(self, sources: list, ttl_seconds: int = 900):
        self.sources, self.ttl, self._cache = sources, ttl_seconds, {}

    def find(self, req: DealRequest, today: date, batch: int = 0) -> DealPage:
        key = (req.url(), today, batch)
        if (hit := self._cache.get(key)) and time.time() - hit[0] < self.ttl:
            return replace(hit[1], deals=list(hit[1].deals))
        errors: list[ProviderError] = []
        page = None
        for source in self.sources:
            if not source.available():
                continue
            try:
                page = source.fetch(req, today, batch)
            except ProviderError as exc:
                log.warning("deals from %s failed: %s", source.name, exc)
                errors.append(exc)
                continue
            page.source = source.name
            if page.deals or batch:
                break
        if page is None:
            if not errors:
                raise ProviderError("no deal source is set up")
            raise next((e for e in errors if isinstance(e, RateLimited)), errors[-1])
        self._cache = {k: v for k, v in self._cache.items() if time.time() - v[0] < self.ttl}
        if not page.limited:   # a part answer isn't kept: the next try may be complete
            self._cache[key] = (time.time(), page)
        return replace(page, deals=list(page.deals))


def build_finder(provider, llm=None) -> DealFinder:
    """The free search uses the chain's own Google provider, so its request spacing is shared."""
    chain = getattr(provider, "providers", [provider])
    flights = next((p for p in chain if hasattr(p, "fetch_trip")), None)
    return DealFinder([SerpApiDeals(), SearchDeals(flights, llm)])
