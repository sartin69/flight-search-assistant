"""Conversation state machine: ask for missing fields, search, refine, capture.

One Session per user (WhatsApp number). In-memory store; swap for Redis if
you deploy more than one process.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Optional

from app.airports import AIRLINES, city_name, place_label
from app.crm.base import CRM, Lead
from app.extraction import Extractor
from app.flights.currency import supported
from app.flights.links import skyscanner_url
from app.flights.provider import FlightProvider, ProviderError
from app.flights.search import search, time_bucket
from app.models import FlightQuery, FlightResult, TimeOfDay

QUESTIONS = {
    "origin": "Where are you flying from?",
    "destination": "Where would you like to fly to?",
    "depart_date": "What date do you want to fly? (e.g. next Friday, 20 Dec)",
}
LIVE_DOWN = ("I couldn't reach live flight data just now, so I can't show you real options. "
             "Please try again in a minute. I never show made-up flights.")
BUCKETS = [TimeOfDay.morning, TimeOfDay.afternoon, TimeOfDay.evening, TimeOfDay.night]
GREETING = ("Hi! Tell me the flight you're looking for, e.g. *Dubai to Mumbai next Friday, "
            "under 900 AED, morning, direct only*. I'll find matching options and links to book them.")


@dataclass
class Session:
    query: FlightQuery = field(default_factory=FlightQuery)
    awaiting: Optional[str] = None
    sort: str = "best"
    last_results: list[FlightResult] = field(default_factory=list)


@dataclass
class Reply:
    text: str
    results: list[FlightResult] = field(default_factory=list)
    query: Optional[FlightQuery] = None
    lead: Optional[dict] = None
    extractor: Optional[str] = None
    provider: Optional[str] = None


def _hm(minutes: int) -> str:
    return f"{minutes // 60}h{minutes % 60:02d}"


def _is(text: str, pattern: str) -> bool:
    return re.search(pattern, text) is not None


class Assistant:
    def __init__(self, extractor: Extractor, provider: FlightProvider, crm: CRM,
                 today: Callable[[], date] = date.today):
        self.extractor, self.provider, self.crm, self.today = extractor, provider, crm, today
        self.sessions: dict[str, Session] = {}

    # ---- entry point -------------------------------------------------------
    def handle(self, user_id: str, message: str) -> Reply:
        s = self.sessions.setdefault(user_id, Session())
        text = message.strip().lower()

        if _is(text, r"^(reset|start over|new search|clear)\b"):
            self.sessions[user_id] = Session()
            return Reply(GREETING)
        if _is(text, r"^(hi|hello|hey|salam|help|start)[!. ]*$") and not s.last_results:
            return Reply(GREETING)

        if s.last_results and (pick := self._parse_pick(text, len(s.last_results))):
            return self._capture(user_id, s, "option_selected", s.last_results[pick - 1])
        if s.last_results and re.fullmatch(r"(option\s*)?\d", text):
            return Reply(f"Please reply with a number from 1 to {len(s.last_results)}.", query=s.query)
        if _is(text, r"\b(contact me|call me|call back|agent|human|someone to call|reach me)\b"):
            return self._capture(user_id, s, "contact_requested", None)

        before = s.query.model_copy()
        refined = self._apply_refinements(text, s)
        if refined == "nothing_cheaper":
            return Reply("Those are already the cheapest matches. Try *any time* or *1 stop is fine* "
                         "to widen the search.", query=s.query)

        update, unassigned = self.extractor.extract(message, self.today(), s.awaiting)
        if (update.origin and update.destination and s.query.origin
                and (update.origin, update.destination) != (s.query.origin, s.query.destination)):
            s.query, s.sort = FlightQuery(), "best"          # brand-new route = new search
        s.query = s.query.merged_with(update)
        for code in unassigned:
            slot = s.awaiting if s.awaiting in ("origin", "destination") else None
            slot = slot or next((f for f in ("destination", "origin") if getattr(s.query, f) is None), None)
            if slot and getattr(s.query, slot) is None:
                setattr(s.query, slot, code)

        understood = refined or update != FlightQuery() or unassigned
        if not understood and not before.missing():
            return Reply("Sorry, I didn't get that. Reply with a number to pick an option, or refine: "
                         "*cheaper*, *evening instead*, *direct only*, *day after*, or *new search*.",
                         query=s.query, extractor=self.extractor.last_used)
        if (missing := s.query.missing()):
            if not refined and update == FlightQuery() and not unassigned and not s.awaiting:
                return Reply("Sorry, I didn't catch that. " + GREETING, query=s.query,
                             extractor=self.extractor.last_used)
            s.awaiting = missing[0]
            return Reply(QUESTIONS[missing[0]], query=s.query, extractor=self.extractor.last_used)
        s.awaiting = None
        reply = self._search(s)
        if not reply.results and s.sort == "price" and before.max_price != s.query.max_price \
                and _is(text, r"cheap|less expensive|lower price|budget option"):
            s.query = before.model_copy(update={"max_price": before.max_price})
            try:
                s.last_results = search(self.provider, s.query, limit=3, sort="price", today=self.today())[0]
            except ProviderError:
                s.last_results = []
            return Reply("That's already the cheapest option with your filters. Try *any time* or "
                         "*1 stop is fine* to see more.", results=s.last_results, query=s.query,
                         extractor=reply.extractor, provider=reply.provider)
        return reply

    # ---- helpers -----------------------------------------------------------
    @staticmethod
    def _parse_pick(text: str, n: int) -> Optional[int]:
        m = re.fullmatch(r"(?:option\s*|#|no\.?\s*|book\s*(?:option\s*)?|i'?ll take\s*(?:option\s*)?|"
                         r"pick\s*)?([1-9])(?:st|nd|rd)?(?:\s*(?:one|please|pls))?[.!]?", text)
        if not m:
            m = re.fullmatch(r"(first|second|third)( one)?( please)?", text)
            if m:
                return {"first": 1, "second": 2, "third": 3}[m[1]] if {"first": 1, "second": 2,
                                                                        "third": 3}[m[1]] <= n else None
            return None
        k = int(m[1])
        return k if 1 <= k <= n else None

    def _apply_refinements(self, text: str, s: Session):
        q, changed = s.query, False
        if _is(text, r"\b(cheaper|less expensive|lower price|cheapest|budget option)\b"):
            if s.last_results:
                floor = min(r.price for r in s.last_results)
                if q.max_price is not None and floor - 1 >= q.max_price:
                    return "nothing_cheaper"
                q.max_price, q.currency = floor - 1, s.last_results[0].currency
            s.sort, changed = "price", True
        if _is(text, r"\b(faster|quicker|shortest|fastest)\b"):
            s.sort, changed = "duration", True
        if _is(text, r"\b(any ?time|anytime|time doesn'?t matter)\b"):
            q.time_of_day, changed = None, True
        if _is(text, r"\b(stops? (are|is) (fine|ok)|with stops|any stops|layovers? (are|is) (fine|ok))\b"):
            q.max_stops, changed = None, True
        if _is(text, r"\b(any airline|other airlines?|doesn'?t matter which airline)\b"):
            q.airline, changed = None, True
        if _is(text, r"\b(no budget|any price|price doesn'?t matter|remove (the )?budget)\b"):
            q.max_price, changed = None, True
        if q.depart_date and _is(text, r"\b(day before|a day earlier)\b"):
            q.shift_dates(-1)
            changed = True
        if q.depart_date and _is(text, r"\b(day after|next day|a day later)\b") and "tomorrow" not in text:
            q.shift_dates(1)
            changed = True
        if _is(text, r"^(earlier|later)( (please|flight|one|ones))?[.!]?$"):
            current = q.time_of_day or (time_bucket(s.last_results[0].flight) if s.last_results else None)
            if current:
                i = BUCKETS.index(current) + (-1 if text.startswith("earlier") else 1)
                q.time_of_day, changed = BUCKETS[max(0, min(3, i))], True
        return changed

    def _search(self, s: Session) -> Reply:
        try:
            results, total = search(self.provider, s.query, limit=3, sort=s.sort, today=self.today())
        except ProviderError:
            s.last_results = []
            return Reply(LIVE_DOWN, query=s.query, extractor=self.extractor.last_used)
        provider = getattr(self.provider, "last_used", None) or getattr(self.provider, "name", None)
        s.last_results = results
        if not results:
            return Reply(self._no_results(s), query=s.query, extractor=self.extractor.last_used,
                         provider=provider)
        days = s.query.dates(self.today()) or [s.query.depart_date]
        return Reply(self._format(s.query, results, total, provider, days), results=results, query=s.query,
                     extractor=self.extractor.last_used, provider=provider)

    def _no_results(self, s: Session) -> str:
        q = s.query
        relax = [("time_of_day", "any time"), ("max_stops", "1 stop is fine"),
                 ("airline", "any airline"), ("max_price", "no budget")]
        for fieldname, phrase in relax:
            if getattr(q, fieldname) is None:
                continue
            trial = q.model_copy(update={fieldname: None})
            try:
                _, total = search(self.provider, trial, limit=1, today=self.today())
            except ProviderError:
                break
            if total:
                return (f"No flights match all of that. Dropping the {fieldname.replace('_', ' ')} filter "
                        f"gives {total} option(s). Reply *{phrase}* to see them, or change the date.")
        return "I couldn't find any flights for that route and date. Try another date?"

    @staticmethod
    def _format(q: FlightQuery, results: list[FlightResult], total: int, provider: Optional[str],
                days: Optional[list[date]] = None) -> str:
        days = days or [q.depart_date]
        multi = len(days) > 1
        when = (f"{days[0]:%a %d %b}" if not multi else
                f"{len(days)} dates, {days[0]:%d %b}–{days[-1]:%d %b}" if days[-1] - days[0] == timedelta(days=len(days) - 1)
                else f"{len(days)} dates ({', '.join(f'{d:%d %b}' for d in days)})")
        head = (f"✈️ *{place_label(q.origin)} → {place_label(q.destination)}*, "
                f"{when}: {total} match(es), {'best' if multi else 'top'} {len(results)}:")
        lines = [head, ""]
        if q.max_price is not None and not supported(q.currency):
            lines = [head, f"(I can't convert {q.currency}, so prices are in AED and your budget isn't applied.)", ""]
        for i, r in enumerate(results, 1):
            f = r.flight
            stops = "direct" if f.stops == 0 else f"{f.stops} stop{'s' if f.stops > 1 else ''}" + (
                f" via {', '.join(place_label(c.strip()) for c in f.via.split(','))}" if f.via else "")
            if f.stops and len(f.layovers) == f.stops:
                stops = ("🛬 Layover " if f.stops == 1 else "🛬 Layovers ") + " + ".join(
                    f"{_hm(m)} in {place_label(code)}" + (" ⚠️ tight" if m < 60 else " ⚠️ long" if m > 480 else "")
                    for code, m in f.layovers)
            elif f.stops == 0:
                stops = "Direct"
            hours, mins = divmod(f.duration_minutes, 60)
            days_later = (f.arrive.date() - f.depart.date()).days
            plus = f" (+{days_later} day)" if days_later == 1 else f" (+{days_later} days)" if days_later > 1 else ""
            lines.append(f"*{i}.* " + (f"{f.depart:%a %d %b} · " if multi else "") +
                         f"{f.airline_name} {f.flight_number}".rstrip() +
                         f" · {f.depart:%H:%M}→{f.arrive:%H:%M}{plus}\n"
                         f"    ⏱ Total trip {hours}h{mins:02d} · {stops} · *{r.price:,.0f} {r.currency}*")
        if q.checked_bags and not all(r.flight.bags_included for r in results):
            lines += ["", f"🧳 You asked for {q.checked_bags} checked bag(s). Google doesn't show bag fees for "
                          "every fare, so check the airline's fare options before booking."]
        elif q.checked_bags:
            lines += ["", f"🧳 Prices include an estimated fee for {q.checked_bags} checked bag(s)."]
        first = results[0].flight.depart.date()
        lines += ["", f"Compare & book{f' ({first:%d %b})' if multi else ''}: {results[0].booking_url}",
                  f"Skyscanner: {skyscanner_url(q.origin, q.destination, first)}"]
        pick = "*1*" if len(results) == 1 else f"*1-{len(results)}*"
        lines.append(f"Reply {pick} to pick, or refine: *cheaper*, *evening instead*, *direct only*, *day after*.")
        return "\n".join(lines)

    def _capture(self, user_id: str, s: Session, stage: str, selected: Optional[FlightResult]) -> Reply:
        if s.query.missing() and not selected:
            return Reply("Sure, tell me the route and date first so I can pass your preferences along.")
        lead = Lead(phone=user_id, query=s.query, stage=stage, selected=selected)
        info = self.crm.capture(lead)
        if selected:
            f = selected.flight
            text = (f"Great choice: {f.airline_name} {f.flight_number} on {f.depart:%a %d %b} at {f.depart:%H:%M}, "
                    f"{selected.price:,.0f} {selected.currency}.\nBook it here: {selected.booking_url}\n"
                    "I've saved your preferences, and our team can help if you reply *contact me*.")
        else:
            text = "Thanks! I've passed your trip details to our team and someone will reach out on this number."
        return Reply(text, query=s.query, lead=info)
