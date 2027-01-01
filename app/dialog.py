"""Conversation state machine: ask for missing fields, search, refine, capture.

One Session per user (WhatsApp number). In-memory store; swap for Redis if
you deploy more than one process.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from typing import Callable, Optional

from app.airports import nearby_big_airports, AIRLINES, city_index, city_name, place_label
from app.crm.base import CRM, Lead
from app.deal_chat import DealChat, DealState
from app.extraction import Extractor
from app.flights.currency import supported
from app.flights.deals import build_finder
from app.flights.details import format_details
from app.flights.links import google_flights_url, skyscanner_url
from app.flights.split import find_split_trips
from app.flights.provider import FlightProvider, ProviderError, RateLimited
from app.flights.search import search, time_bucket
from app.models import Cabin, FlightQuery, FlightResult, TimeOfDay

QUESTIONS = {
    "origin": "Where are you flying from?",
    "destination": "Where would you like to fly to? Say *anywhere* for the best deals.",
    "depart_date": "What date do you want to fly? (e.g. next Friday, 20 Dec) You can also say a month or *any time* to see the best deals.",
}
LIVE_DOWN = ("I couldn't reach live flight data just now, so I can't show you real options. "
             "Please try again in a minute. I never show made-up flights.")
FILTERS_BUTTON = [[("Filters", "show filters")]]
_SHOW_FILTERS = r"^(show|see|view|edit|change|my|open)?\s*(me\s+)?(my\s+|the\s+)?filters?\s*(please|pls)?[?.!]*$"
RATE_LIMITED = ("Google is limiting my searches right now because there were too many in a short time. "
                "Please wait about a minute and send your message again. I never show made-up flights.")
BUCKETS = [TimeOfDay.morning, TimeOfDay.afternoon, TimeOfDay.evening, TimeOfDay.night]
GREETING = ("Hi! Tell me the flight you're looking for, e.g. *Dubai to Mumbai next Friday, "
            "under 900 AED, morning, direct only*. I'll find matching options and links to book them.\n"
            "No fixed plan? Try *beach weekend from Dubai in February* or *anywhere in Europe under 1500 AED*.")


@dataclass
class Session:
    query: FlightQuery = field(default_factory=FlightQuery)
    awaiting: Optional[str] = None
    sort: str = "best"
    last_results: list[FlightResult] = field(default_factory=list)
    split: bool = False   # user asked for separate-ticket (self-transfer) options
    shifted: bool = False  # this message moved the searched date(s)
    # The date(s) the user last asked for. "after 2 days" counts from here, so
    # "26 dec" -> "day after" -> "after 2 days" gives 28 Dec, not 29.
    anchor: Optional[tuple] = None
    deal: Optional[DealState] = None   # an open-ended deals search is in progress (deal_chat.py)


@dataclass
class Reply:
    text: str
    results: list[FlightResult] = field(default_factory=list)
    query: Optional[FlightQuery] = None
    lead: Optional[dict] = None
    extractor: Optional[str] = None
    provider: Optional[str] = None
    # Tap-to-send buttons, rows of (label, message the tap sends). Telegram and the web chat show them.
    buttons: list = field(default_factory=list)
    deals: list = field(default_factory=list)   # flight deals, shown as cards in the web chat


def _hm(minutes: int) -> str:
    return f"{minutes // 60}h{minutes % 60:02d}"


_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "a": 1}
_N = r"\d{1,2}|one|two|three|four|five|six|seven|a"
_LEAD = r"^(?:(?:what|how) about |try |and |ok |okay |then |maybe )?"
_TAIL = r"(?: instead| please| pls)*[.!?]*$"
_SHIFTS = [
    # "after 2 days", "after 2 more days", "+2 days"   (counted from the searched date)
    (re.compile(_LEAD + rf"(?:after|\+) ?(?P<n>{_N})(?: more)? days?(?: later)?" + _TAIL), 1),
    # "2 days later", "3 days after that"
    (re.compile(_LEAD + rf"(?P<n>{_N}) days? (?:later|after|afterwards)(?: that| this)?" + _TAIL), 1),
    # "2 days earlier", "3 days before that", "-1 day"
    (re.compile(_LEAD + rf"(?P<n>{_N}) days? (?:earlier|before|sooner)(?: that| this)?" + _TAIL), -1),
    (re.compile(_LEAD + rf"- ?(?P<n>{_N}) days?" + _TAIL), -1),
]


def _date_shift(text: str):
    """Days to move the current search date for short follow-ups such as
    'after 2 days', '3 days later' or '2 days earlier'. 'in 2 days' and
    '2 days from now' still count from today. None if the message isn't one."""
    text = text.strip()
    for pattern, sign in _SHIFTS:
        m = pattern.match(text)
        if m:
            word = m.group("n")
            return sign * (int(word) if word.isdigit() else _NUM_WORDS[word])
    return None


_TILL = re.compile(r"\b(?:till|until|untill|til|upto|up to|through|thru|to)\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?"
                   r"(?:\s+(?:of\s+)?([a-z]+))?")


def _till_end(text: str, start: date) -> Optional[date]:
    """The last day in 'till 7th january' / 'until the 9th' / 'up to 10 jan', or None.
    'to' alone ("change to 7 jan") only counts with 'from' before it."""
    from app.extraction import fix_month_typos
    from app.extraction.rules import MONTHS
    text = fix_month_typos(text)
    for m in _TILL.finditer(text):
        if m.group(0).startswith("to ") and not re.search(r"\bfrom\b", text[:m.start()]):
            continue
        day, month = int(m[1]), MONTHS.get(m[2] or "")
        for k in range(13):   # the first such day after the start date
            year, mo = start.year + (start.month - 1 + k) // 12, (start.month - 1 + k) % 12 + 1
            if month and mo != month:
                continue
            try:
                end = date(year, mo, day)
            except ValueError:
                continue
            if end > start:
                return end
    return None


_CLEAR_FILTERS = (r"\b((drop|remove|clear|reset|delete|cancel|undo|no|without|ignore)( all| every| the| my| any)*"
                  r" (filters?|preferences)|(all )?filters? (off|removed?|cleared?)|no filters?)\b")


_ONE_FILTER = [(r"morning|afternoon|evening|night|time", "time_of_day"), (r"direct|stops?|non ?stop", "max_stops"),
               (r"budget|price", "max_price"), (r"exclu|avoid|blocked", "exclude_airlines"), (r"airline", "airline"), (r"layover|via|route", "via"),
               (r"cabin|class|business|premium|first", "cabin"), (r"bags?|baggage|luggage", "checked_bags")]


# Words the follow-up commands rely on. A misspelling within one or two letters
# ("seperate", "cheeper", "evning", "direkt") is corrected before matching.
# City names are not touched here: the extractor handles places.
COMMAND_WORDS = ["separate", "tickets", "ticket", "cheaper", "cheapest", "evening", "morning", "afternoon",
                 "night", "direct", "nonstop", "faster", "fastest", "quicker", "earlier", "later", "instead",
                 "transfer", "budget", "airline", "stops", "layover", "layovers", "anytime", "reset", "search",
                 "before", "after", "tomorrow", "please"]


@lru_cache(maxsize=1)
def _place_words() -> frozenset:
    return frozenset(w for name in city_index() for w in name.split())


def fix_typos(text: str) -> str:
    import difflib

    def fix(m: re.Match) -> str:
        word = m.group(0)
        if len(word) < 5 or word in COMMAND_WORDS or word in _place_words():
            return word
        close = difflib.get_close_matches(word, COMMAND_WORDS, n=1, cutoff=0.8)
        return close[0] if close else word
    return re.sub(r"[a-z]+", fix, text)


def _airline_names(codes: list[str]) -> str:
    names = [AIRLINES.get(c, {}).get("name", c) for c in codes]
    return ", ".join(names[:-1]) + " or " + names[-1] if len(names) > 1 else names[0]


def _is(text: str, pattern: str) -> bool:
    return re.search(pattern, text) is not None


class Assistant:
    def __init__(self, extractor: Extractor, provider: FlightProvider, crm: CRM,
                 today: Callable[[], date] = date.today, deals: Optional[DealChat] = None):
        self.extractor, self.provider, self.crm, self.today = extractor, provider, crm, today
        self.deals = deals or DealChat(build_finder(provider, getattr(extractor, "llm", None)), lambda: self.today())
        self.sessions: dict[str, Session] = {}

    # ---- entry point -------------------------------------------------------
    def handle(self, user_id: str, message: str) -> Reply:
        s = self.sessions.setdefault(user_id, Session())
        if (reply := self.deals.handle(s, message)) is not None:
            return reply
        text = fix_typos(message.strip().lower())

        one = re.search(r"\b(?:drop|remove|clear|reset|delete|cancel|no)\s+(?:the\s+|my\s+)?([a-z ]+?)\s+filter\b", text)
        if one and s.query.origin and not re.fullmatch(r"(all|every|any)( the)?", one[1]):
            field = next((f for words, f in _ONE_FILTER if re.search(words, one[1])), None)
            if field:
                setattr(s.query, field, None)
                if field == "max_price":
                    s.sort = "best"
                if not s.query.missing():
                    return self._search(s)
        if _is(text, _SHOW_FILTERS):
            return self._filter_panel(s)
        if _is(text, _CLEAR_FILTERS):
            s.query = FlightQuery(origin=s.query.origin, destination=s.query.destination,
                                  depart_date=s.query.depart_date, flex_days=s.query.flex_days,
                                  alt_dates=s.query.alt_dates)
            s.sort, s.split = "best", False
            if s.query.missing():
                return Reply("Done, no filters now. " + GREETING, query=s.query)
            reply = self._search(s)
            reply.text = "All filters removed.\n\n" + reply.text
            return reply
        if _is(text, r"^(reset|start over|new search|clear)\b"):
            self.sessions[user_id] = Session()
            return Reply(GREETING)
        if _is(text, r"^(hi|hello|hey|salam|help|start)[!. ]*$") and not s.last_results:
            return Reply(GREETING)

        if s.last_results and (pick := self._parse_pick(text, len(s.last_results))):
            return self._capture(user_id, s, "option_selected", s.last_results[pick - 1])
        if s.last_results and re.fullmatch(r"(option\s*)?\d", text):
            return Reply(f"Please reply with a number from 1 to {len(s.last_results)}.", query=s.query)

        before = s.query.model_copy()
        refined = self._apply_refinements(text, s)
        if refined == "nothing_cheaper":
            return Reply("Those are already the cheapest matches. Try *any time* or *1 stop is fine* "
                         "to widen the search.", query=s.query)

        update, unassigned = self.extractor.extract(message, self.today(), s.awaiting)
        if s.shifted:  # the date was moved relative to the search; ignore a from-today reading
            update = update.model_copy(update={k: None for k in FlightQuery.DATE_FIELDS})
            s.shifted = False
        if update.origin and update.destination and s.query.origin:
            # A full route ("delhi to jodhpur on 11th jan") is a new search, even for the same
            # route: filters from the earlier search (e.g. "afternoon") don't carry over.
            s.query, s.sort, s.split = FlightQuery(), "best", False   # brand-new route = new search
        new_route = s.query == FlightQuery() and before != FlightQuery()
        s.query = s.query.merged_with(update)
        # "till 7th january" after a search for 5 Jan: every day from 5 to 7 Jan.
        start = before.depart_date if before.depart_date and not new_route else None
        if start and (end := _till_end(text, start)) and not (update.alt_dates or update.flex_days):
            s.query.depart_date, s.query.flex_days = start, None
            last = min((end - start).days, FlightQuery.MAX_DATES - 1)
            s.query.alt_dates = [start + timedelta(days=i) for i in range(1, last + 1)] or None
            update = update.model_copy(update={"depart_date": start})
        if update.via and s.query.max_stops == 0:
            s.query.max_stops = None          # a layover city needs at least one stop
        if update.max_stops == 0 and not update.via:
            s.query.via = None                # "direct only" drops the layover city
        if update.depart_date is not None:
            s.anchor = (s.query.depart_date, tuple(s.query.alt_dates or ()))
        for code in unassigned:
            slot = s.awaiting if s.awaiting in ("origin", "destination") else None
            slot = slot or next((f for f in ("destination", "origin") if getattr(s.query, f) is None), None)
            if slot and getattr(s.query, slot) is None:
                setattr(s.query, slot, code)

        understood = refined or update != FlightQuery() or unassigned
        if not understood and not before.missing():
            return Reply("Sorry, I didn't get that. Reply with a number to pick an option, or refine: "
                         "*cheaper*, *evening instead*, *direct only*, *day after*, *separate tickets*, or *new search*.",
                         query=s.query, extractor=self.extractor.last_used)
        if (missing := s.query.missing()):
            if not refined and update == FlightQuery() and not unassigned and not s.awaiting:
                return Reply("Sorry, I didn't catch that. " + GREETING, query=s.query,
                             extractor=self.extractor.last_used)
            s.awaiting = missing[0]
            return Reply(QUESTIONS[missing[0]], query=s.query, extractor=self.extractor.last_used)
        s.awaiting = None
        if s.split and s.last_results and s.query == before and update == FlightQuery() \
                and _is(text, r"^\W*(show |any |try |check )?(separate tickets?|self[- ]?transfer|split tickets?)\W*$"):
            # Only "separate tickets" was asked: answer with that section, not the same list again.
            days = s.query.dates(self.today()) or [s.query.depart_date]
            extra = self._split_section(s, days, no_results=False)
            return Reply(extra + "\n\nYour options above still stand: reply a number to see one.", query=s.query,
                         results=s.last_results, extractor=self.extractor.last_used)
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
        if _is(text, r"\b(separate tickets?|self[- ]?transfer|split tickets?)\b"):
            s.split, changed = True, True
        if _is(text, r"\b(faster|quicker|shortest|fastest)\b"):
            s.sort, changed = "duration", True
        if _is(text, r"\b(any ?time|anytime|time doesn'?t matter)\b"):
            q.time_of_day, changed = None, True
        if _is(text, r"\b(stops? (are|is) (fine|ok)|with stops|any stops|layovers? (are|is) (fine|ok))\b"):
            q.max_stops, changed = None, True
        if q.via and _is(text, r"\b(any (route|layover|connection|stop)|any city|remove (the )?(via|layover)|"
                                 r"(layover|connection|route) doesn'?t matter|without (the )?(via|layover city))\b"):
            q.via, changed = None, True
        if _is(text, r"\b(any airline|other airlines?|doesn'?t matter which airline|all airlines)\b"):
            q.airline, q.exclude_airlines, changed = None, None, True
        if _is(text, r"\b(no budget|any price|price doesn'?t matter|remove (the )?budget)\b"):
            q.max_price, changed = None, True
        shift = _date_shift(text) if q.depart_date else None
        if shift:
            # "after 2 days", "3 days later", "2 days earlier" once a date is set count from
            # the date the user asked for, not from today and not from earlier shifts.
            if s.anchor:
                q.depart_date, q.alt_dates = s.anchor[0], list(s.anchor[1]) if s.anchor[1] else None
            q.shift_dates(shift)
            s.shifted, changed = True, True
        elif q.depart_date and _is(text, r"\b(day before|a day earlier)\b"):
            q.shift_dates(-1)
            s.shifted, changed = True, True
        elif q.depart_date and _is(text, r"\b(day after|next day|a day later)\b") and "tomorrow" not in text:
            q.shift_dates(1)
            s.shifted, changed = True, True
        if _is(text, r"^(earlier|later)( (please|flight|one|ones))?[.!]?$"):
            current = q.time_of_day or (time_bucket(s.last_results[0].flight) if s.last_results else None)
            if current:
                i = BUCKETS.index(current) + (-1 if text.startswith("earlier") else 1)
                q.time_of_day, changed = BUCKETS[max(0, min(3, i))], True
        return changed

    def _search(self, s: Session) -> Reply:
        try:
            results, total = search(self.provider, s.query, limit=3, sort=s.sort, today=self.today())
        except ProviderError as exc:
            s.last_results = []
            return Reply(RATE_LIMITED if isinstance(exc, RateLimited) else LIVE_DOWN, query=s.query,
                         extractor=self.extractor.last_used)
        provider = getattr(self.provider, "last_used", None) or getattr(self.provider, "name", None)
        s.last_results = results
        days = s.query.dates(self.today()) or [s.query.depart_date]
        split_text = self._split_section(s, days, no_results=not results)
        if not results:
            text = self._no_results(s)
            return Reply(text + ("\n\n" + split_text if split_text else ""), query=s.query,
                         extractor=self.extractor.last_used, provider=provider, buttons=FILTERS_BUTTON)
        text = self._format(s.query, results, total, provider, days)
        if split_text:
            text += "\n\n" + split_text
        return Reply(text, results=results, query=s.query, extractor=self.extractor.last_used, provider=provider,
                     buttons=FILTERS_BUTTON)

    def _split_section(self, s: Session, days: list[date], no_results: bool) -> str:
        """Separate-ticket options: when asked for, or when nothing fits the budget."""
        q = s.query
        auto = no_results and (q.max_price is not None or q.via is not None)
        if not (s.split or auto):
            return ""
        if len(days) > 1:
            return ("Separate-ticket options work for one date at a time. Pick a date and ask for "
                    "*separate tickets* again.") if s.split else ""
        try:
            cheapest, _ = search(self.provider, q.model_copy(update={"max_price": None}), limit=1,
                                 sort="price", today=self.today())
        except ProviderError:
            return ""
        beat = cheapest[0].flight.price_aed if cheapest else None
        trips = find_split_trips(self.provider, q, beat)
        if not trips:
            if q.via and beat is None:
                return (f"I also checked separate tickets through {place_label(q.via)}: no flights "
                        "connect there within a sensible layover on that date.")
            return ("I checked separate tickets through nearby hubs, and none came out cheaper."
                    if s.split else "")
        title = (f"Through {place_label(q.via)} with separate tickets" if q.via and beat is None
                 else "Cheaper with separate tickets")
        lines = [f"*{title}* (you book each flight yourself):"]
        for i, t in enumerate(trips, 1):
            a, b = t.first, t.second
            lines.append(f"*S{i}.* {a.airline_name} {a.flight_number} {a.depart:%H:%M}→{a.arrive:%H:%M}, then "
                         f"{b.airline_name} {b.flight_number} {b.depart:%H:%M}→{b.arrive:%H:%M}")
            lines.append(f"    Total trip {t.duration_minutes // 60}h{t.duration_minutes % 60:02d} · "
                         f"Layover {t.layover_minutes // 60}h{t.layover_minutes % 60:02d} in "
                         f"{place_label(a.destination)} · *{t.price:,.0f} {t.currency}*")
            lines.append(f"    Book flight 1: {t.first_url}")
            lines.append(f"    Book flight 2: {t.second_url}")
        hubs = ", ".join(dict.fromkeys(place_label(t.first.destination) for t in trips))
        lines.append("Separate tickets: if the first flight is late and you miss the second, the second "
                     "airline owes you nothing. You'll usually collect your bags and check in again, so check "
                     f"whether you need a visa to enter {hubs}.")
        return "\n".join(lines)

    def _no_results(self, s: Session) -> str:
        q = s.query
        if q.via:
            try:
                _, total = search(self.provider, q.model_copy(update={"via": None}), limit=1, today=self.today())
            except ProviderError:
                total = 0
            if total:
                return (f"None of the {total} flight(s) I found stop in {place_label(q.via)}. "
                        "Reply *any route* to see them anyway, or try another date.")
        relax = [("time_of_day", "any time"), ("max_stops", "1 stop is fine"),
                 ("airline", "any airline"), ("exclude_airlines", "any airline"), ("max_price", "no budget")]
        for fieldname, phrase in relax:
            if getattr(q, fieldname) is None:
                continue
            trial = q.model_copy(update={fieldname: None})
            try:
                _, total = search(self.provider, trial, limit=1, today=self.today())
            except ProviderError:
                break
            if total:
                label = "airlines you left out" if fieldname == "exclude_airlines" else fieldname.replace('_', ' ')
                return (f"No flights match all of that. Dropping the {label} filter "
                        f"gives {total} option(s). Reply *{phrase}* to see them, or change the date.")
        # Google often doesn't list small-airport routes (e.g. Jodhpur to Dublin) in the page the bot
        # reads straight away, even though its full site finds them a few seconds later.
        link = google_flights_url(q.origin, q.destination, q.depart_date, q.cabin or Cabin.economy,
                                  (q.currency if supported(q.currency) else "AED") or "AED")
        lines = [f"Google doesn't give me reliable results for {place_label(q.origin)} → "
                 f"{place_label(q.destination)} on {q.depart_date:%a %d %b}. For routes from smaller "
                 "airports it only shows its full list to people, not to automated tools like me, so I "
                 "won't guess. Open the full list yourself:",
                 f"Google Flights: {link}",
                 f"Skyscanner: {skyscanner_url(q.origin, q.destination, q.depart_date)}"]
        near = [c for c in nearby_big_airports(q.origin) if c != q.destination]
        if near:
            first = place_label(near[0]).split(" (")[0]
            lines.append(f"\nOr I can search from a nearby bigger airport: "
                         f"{', '.join(place_label(c) for c in near)}. Reply e.g. *from {first} instead*.")
        return "\n".join(lines)

    def _filter_panel(self, s: Session) -> Reply:
        """Filters in use with − buttons, and the ones you can add with + buttons."""
        q = s.query
        if q.missing():
            return Reply("Search for a flight first (e.g. *Delhi to Jodhpur 11 January*), then I can show "
                         "and change its filters.", query=q)
        days = q.dates(self.today()) or [q.depart_date]
        when = f"{days[0]:%a %d %b}" + (f"–{days[-1]:%d %b}" if len(days) > 1 else "")
        active = self._active_filters(q)
        text = (f"*Filters for {place_label(q.origin)} → {place_label(q.destination)}, {when}*\n"
                + ("In use: " + ", ".join(active) + "." if active else "No filters in use.")
                + "\nTap − to remove a filter or + to add one. I'll search again straight away.")
        minus, plus = [], []
        if q.time_of_day:
            minus.append((f"− {q.time_of_day.value.capitalize()}", "remove the time filter"))
        if q.max_stops is not None:
            minus.append(("− Direct only" if q.max_stops == 0 else f"− Max {q.max_stops} stops",
                          "remove the direct filter"))
        if q.via:
            minus.append((f"− Via {city_name(q.via)}", "remove the layover filter"))
        if q.airline:
            minus.append((f"− {AIRLINES.get(q.airline, {}).get('name', q.airline)} only", "remove the airline filter"))
        if q.exclude_airlines:
            minus.append((f"− Not {_airline_names(q.exclude_airlines)}", "remove the excluded airlines filter"))
        if q.max_price is not None:
            minus.append((f"− Under {q.max_price:,.0f} {q.currency or 'AED'}", "remove the budget filter"))
        if q.cabin and q.cabin != Cabin.economy:
            minus.append((f"− {q.cabin.value.replace('_', ' ').capitalize()}", "remove the cabin filter"))
        if q.checked_bags:
            minus.append((f"− {q.checked_bags} checked bag{'s' if q.checked_bags > 1 else ''}", "remove the bags filter"))
        for bucket in BUCKETS:
            if bucket != q.time_of_day:
                plus.append((f"+ {bucket.value.capitalize()}", f"{bucket.value} instead"))
        if q.max_stops is None:
            plus.append(("+ Direct only", "direct only"))
        if not q.cabin or q.cabin == Cabin.economy:
            plus.append(("+ Business class", "business class"))
        if not q.checked_bags:
            plus.append(("+ Checked bag", "with a checked bag"))
        rows = [minus[i:i + 2] for i in range(0, len(minus), 2)] + [plus[i:i + 2] for i in range(0, len(plus), 2)]
        if active:
            rows.append([("Clear all filters", "clear filters")])
        return Reply(text, query=q, results=s.last_results, buttons=rows)

    @staticmethod
    def _active_filters(q: FlightQuery) -> list[str]:
        hours = {TimeOfDay.morning: "05:00–12:00", TimeOfDay.afternoon: "12:00–17:00",
                 TimeOfDay.evening: "17:00–21:00", TimeOfDay.night: "21:00–05:00"}
        out = []
        if q.time_of_day:
            out.append(f"{q.time_of_day.value} departures ({hours[q.time_of_day]})")
        if q.max_stops is not None:
            out.append("direct only" if q.max_stops == 0 else f"max {q.max_stops} stop{'s' if q.max_stops > 1 else ''}")
        if q.via:
            out.append(f"layover in {place_label(q.via)}")
        if q.airline:
            out.append(AIRLINES.get(q.airline, {}).get("name", q.airline) + " only")
        if q.exclude_airlines:
            out.append("not " + _airline_names(q.exclude_airlines))
        if q.max_price is not None:
            out.append(f"under {q.max_price:,.0f} {q.currency or 'AED'}")
        if q.cabin and q.cabin != Cabin.economy:
            out.append(q.cabin.value.replace("_", " "))
        if q.checked_bags:
            out.append(f"{q.checked_bags} checked bag{'s' if q.checked_bags > 1 else ''}")
        return out

    @staticmethod
    def _format(q: FlightQuery, results: list[FlightResult], total: int, provider: Optional[str],
                days: Optional[list[date]] = None) -> str:
        days = days or [q.depart_date]
        multi = len(days) > 1
        when = (f"{days[0]:%a %d %b}" if not multi else
                f"{len(days)} dates, {days[0]:%d %b}–{days[-1]:%d %b}" if days[-1] - days[0] == timedelta(days=len(days) - 1)
                else f"{len(days)} dates ({', '.join(f'{d:%d %b}' for d in days)})")
        via = f" via {place_label(q.via)}" if q.via else ""
        head = (f"*{place_label(q.origin)} → {place_label(q.destination)}*{via}, "
                f"{when}: {total} match(es), {'best' if multi else 'top'} {len(results)}:")
        lines = [head, ""]
        if q.max_price is not None and not supported(q.currency):
            lines = [head, f"(I can't convert {q.currency}, so prices are in AED and your budget isn't applied.)", ""]
        for i, r in enumerate(results, 1):
            f = r.flight
            stops = "direct" if f.stops == 0 else f"{f.stops} stop{'s' if f.stops > 1 else ''}" + (
                f" via {', '.join(place_label(c.strip()) for c in f.via.split(','))}" if f.via else "")
            if f.stops and len(f.layovers) == f.stops:
                stops = ("Layover " if f.stops == 1 else "Layovers ") + " + ".join(
                    f"{_hm(m)} in {place_label(code)}"
                    for code, m in f.layovers)
            elif f.stops == 0:
                stops = "Direct"
            hours, mins = divmod(f.duration_minutes, 60)
            days_later = (f.arrive.date() - f.depart.date()).days
            plus = f" (+{days_later} day)" if days_later == 1 else f" (+{days_later} days)" if days_later > 1 else ""
            lines.append(f"*{i}.* " + (f"{f.depart:%a %d %b} · " if multi else "") +
                         f"{f.airline_name} {f.flight_number}".rstrip() +
                         f" · {f.depart:%H:%M}→{f.arrive:%H:%M}{plus}\n"
                         f"    Total trip {hours}h{mins:02d} · {stops} · *{r.price:,.0f} {r.currency}*")
        if q.checked_bags and not all(r.flight.bags_included for r in results):
            lines += ["", f"You asked for {q.checked_bags} checked bag(s). Google doesn't show bag fees for "
                          "every fare, so check the airline's fare options before booking."]
        elif q.checked_bags:
            lines += ["", f"Prices include an estimated fee for {q.checked_bags} checked bag(s)."]
        first = results[0].flight.depart.date()
        if any(r.flight.flight_id.startswith("GB-") for r in results):
            lines += ["", "For this route Google only gives automated tools like me a short list. Open the "
                          "links below yourself to see the full list, including cheaper airline combinations "
                          "and self-transfer routes."]
        lines += ["", f"Compare & book{f' ({first:%d %b})' if multi else ''}: {results[0].booking_url}",
                  f"Skyscanner: {skyscanner_url(q.origin, q.destination, first)}"]
        if (active := Assistant._active_filters(q)):
            lines += ["", "Filters applied: " + ", ".join(active) + ". Tap *Filters* (or reply *show filters*) to change them."]
        pick = "*1*" if len(results) == 1 else f"*1-{len(results)}*"
        lines.append(f"Reply {pick} to pick, or refine: *cheaper*, *evening instead*, *direct only*, *day after*, *separate tickets*.")
        return "\n".join(lines)

    def _capture(self, user_id: str, s: Session, stage: str, selected: FlightResult) -> Reply:
        lead = Lead(phone=user_id, query=s.query, stage=stage, selected=selected)
        info = self.crm.capture(lead)
        booking = None
        get_booking = getattr(self.provider, "booking_info", None)
        if get_booking is not None:
            try:
                booking = get_booking(selected.flight, selected.currency)
            except Exception:  # noqa: BLE001 - details are a bonus; the flight itself is still shown
                booking = None
        text = format_details(selected, booking)
        others = len(s.last_results)
        text += f"\n\nReply another number (1-{others}) to compare, or refine the search." if others > 1 else ""
        return Reply(text, query=s.query, lead=info)
