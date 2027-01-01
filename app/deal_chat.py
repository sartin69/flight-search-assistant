"""Conversation side of Flight Deals: spot an open-ended request, keep its filters, show the deals.

dialog.Assistant.handle() asks DealChat first. It answers requests that an exact route-and-date
search can't: no fixed destination ("somewhere warm"), no fixed date ("Dubai to Tokyo in March"),
or a return trip. Everything else returns None and goes on to the normal search.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Callable, Optional

from app.airports import AIRLINE_ALIASES, AIRLINES, city_index, city_name, place_label
from app.extraction import fix_month_typos, rules
from app.flights.deals import CABIN_WORDS, Deal, DealFinder, DealPage, DealRequest, DealsUnavailable
from app.flights.places import all_dates
from app.flights.provider import ProviderError, RateLimited
from app.models import FlightQuery

PAGE_SIZE = 6
ASK_ORIGIN = "Where are you flying from?"
_I = re.IGNORECASE

_MONTH = ("(?:january|february|march|april|may|june|july|august|september|october|november|december|"
          "jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)")
_DAYNAME = "(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_COUNT = r"(?:\d{1,2}|one|two|three|four|five|six|seven|ten|a)"
_ORD = r"(?:st|nd|rd|th)?"
_A_DAY = (rf"(?:\d{{1,2}}{_ORD}(?:\s+of)?\s+{_MONTH}(?:\s+20\d\d)?|{_MONTH}\s+\d{{1,2}}{_ORD}(?!\d)(?:,?\s+20\d\d)?|"
          r"\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}(?:/\d{2,4})?)")
_JOIN = r"\s*(?:-|–|to|till|until|through)\s*"
_WHEN = re.compile(
    r"\b(?:(?:leaving|departing|returning|return|coming back|come back|and back|back|on|from|between|by|around)\s+)*(?:on\s+)?(?:the\s+)?(?:"
    rf"\d{{1,2}}{_ORD}{_JOIN}{_A_DAY}|{_A_DAY}(?:(?:{_JOIN}|\s+and\s+){_A_DAY})?"
    rf"|(?:(?:in|during|for|sometime in|anytime in|any ?time in)\s+)?(?:early|mid|late|the end of|end of)?[\s-]*{_MONTH}"
    rf"(?:\s*(?:or|and|to|-|–)\s*{_MONTH})?(?:\s+20\d\d)?"
    rf"|(?:in\s+|over\s+)?(?:the\s+)?(?:next|this|coming)\s+(?:few\s+|{_COUNT}\s+)?(?:weekend|weeks?|months?|summer|winter|spring|autumn|{_DAYNAME})"
    r"|(?:in|over|during|for|this|around)\s+(?:the\s+)?(?:summer|winter|spring|autumn|christmas|new year'?s?|easter|eid|diwali|ramadan|holidays|school holidays)"
    rf"|(?:in\s+{_COUNT}\s+(?:days|weeks?|months?))|tomorrow|today|tonight|last[- ]minute|as soon as possible|asap"
    r")\b", _I)
_ANY_DATE = re.compile(r"\b(any ?time|any dates?|any days?|any month|whenever|flexible(?: on)?(?: my| the)?(?: dates?)?|"
                       r"dates? (?:are|is) flexible|(?:the )?cheapest (?:day|date|time|month|week)s?(?: to (?:fly|go|travel))?|"
                       r"when (?:is|are) (?:it|flights?) (?:the )?cheap(?:est)?)\b", _I)
_LENGTH = re.compile(rf"(?<!after )(?<!in )(?<!next )(?<!within )(?<!± )(?<!±)(?<!/- )(?<!/-)(?<!\+ )\b((?:for\s+)?(?:a\s+|the\s+)?(?:long\s+)?weekend|(?:for\s+)?{_COUNT}(?:\s*(?:-|to|or)\s*{_COUNT})?[\s-]+"
                     r"(?:days?|nights?|weeks?)|(?:for\s+)?(?:about\s+)?a\s+(?:week|fortnight|month))\b"
                     r"(?!\s*(?:later|earlier|before|after|sooner|either|from now|from today|ago|flexib))", _I)
_ONE_WAY = re.compile(r"\bone[- ]?way\b", _I)
_RETURN = re.compile(r"\b(?:round[- ]?trip|return(?:ing)?(?: (?:trip|flights?|tickets?))?|(?:and|come|coming) back|both ways|2[- ]way|two[- ]way)\b", _I)
_PEOPLE = re.compile(r"\b(?:(?:for|with)\s+)?(?:(?:us|a family of|family of|group of)\s+)?(\d|one|two|three|four|five|six|seven)\s*"
                     r"(?:adults?|people|persons?|passengers?|travell?ers?|pax|of us|friends)\b"
                     r"|\b(?:a\s+)?(?:family|group) of (\d|three|four|five|six|seven)\b"
                     r"|\bfor (two|three|four|five|six)(?=\s*(?:$|[,.!?]|from|in|to|on|under)\b)", _I)
_HOURS = re.compile(r"\b(?:(?:flights?|flight time|duration|trip|travel time)\s+)?(?:is\s+)?(?:under|below|less than|max(?:imum)?|at most|"
                    r"up ?to|within|no more than|not more than|shorter than)\s+(?:a\s+)?(\d{1,2})[\s-]*(?:h|hrs?|hours?)\b(?:\s*(?:flights?|away|flying))?"
                    r"|\b(\d{1,2})[\s-]*(?:h|hrs?|hours?)\s+(?:or less|max(?:imum)?|tops)\b(?:\s*flights?)?", _I)
_STOPS = re.compile(r"\b(?:only\s+)?(?:direct|non[- ]?stop|no stops?|no layovers?|without (?:any )?(?:stops?|layovers?)|"
                    r"(?:up to |max(?:imum)? |at most )?(?:one|1|single|two|2)\s+(?:stop|layover)s?(?: (?:or (?:fewer|less)|max|is (?:fine|ok)))?)"
                    r"(?:\s+(?:flights?|only))*\b", _I)
_CABIN = re.compile(r"\b(?:in\s+)?(?:premium[- ]?eco(?:nomy)?|business(?: class)?|first class|economy(?: class)?)\b", _I)
_DROP = {   # follow-ups that switch a limit off
    "max_stops": r"any (?:number of )?stops?|stops? (?:are|is) (?:fine|ok)|with stops|layovers? (?:are|is) (?:fine|ok)",
    "max_price": r"any price|no budget|price doesn'?t matter|no price limit",
    "max_hours": r"any (?:duration|length|flight time)|no (?:duration|time) limit",
    "time_of_day": r"any time of (?:the )?day",
    "airline": r"any airline|all airlines|other airlines?",
}
_DROP = {k: re.compile(rf"\b(?:{v})\b", _I) for k, v in _DROP.items()}
_OPEN = re.compile(
    r"\b(anywhere|somewhere|some ?place|any ?where|any (?:place|destination|city|country)|deals?|surprise me|not sure where|"
    r"where (?:can|should|could|to|is|are)|trip ideas?|ideas|get-?aways?|escape|vacation|holidays?|honeymoon|city (?:break|trip|weekend)|"
    r"weekend (?:trip|away|break|in)|cheap(?:est)? flights?(?= from)|cheapest (?:places?|destinations?|countr(?:y|ies)|cit(?:y|ies)))\b", _I)
_THEME = re.compile(
    r"\b(beach(?:es|y)?|ski(?:ing)?|snow(?:y)?|mountains?|islands?|diving|snorkel+ing|surf(?:ing)?|safari|wildlife|nature|"
    r"northern lights|aurora|cherry blossoms?|romantic|warm|hot|sunny|cold|cool|tropical|nightlife|party|food(?:ie)?|culture|cultural|"
    r"histor(?:y|ic|ical)|museums?|temples?|adventure|hiking|trekking|road trip|camping|relax(?:ing)?|spa|shopping|theme parks?|"
    r"christmas markets?|visa[- ]?free|visa on arrival|family[- ]friendly)\b", _I)
_REGIONS = ("europe|eastern europe|western europe|asia|south ?east asia|central asia|east asia|africa|north africa|east africa|"
            "the middle east|middle east|gcc|the gulf|scandinavia|the balkans|balkans|the baltics|the caribbean|caribbean|"
            "south america|latin america|north america|central america|the mediterranean|mediterranean|the alps|alps|schengen|"
            "the caucasus|caucasus|oceania|the levant|south india|north india")
_COUNTRIES = ("japan|south korea|korea|china|thailand|vietnam|indonesia|malaysia|philippines|the philippines|india|sri lanka|nepal|"
              "pakistan|bangladesh|georgia|armenia|azerbaijan|turkey|türkiye|turkiye|greece|italy|spain|portugal|france|germany|"
              "switzerland|austria|netherlands|the netherlands|belgium|uk|the uk|united kingdom|england|scotland|ireland|iceland|norway|"
              "sweden|denmark|finland|poland|hungary|czechia|czech republic|croatia|serbia|bosnia|albania|montenegro|romania|bulgaria|"
              "cyprus|malta|russia|egypt|morocco|tunisia|kenya|tanzania|ethiopia|south africa|uganda|rwanda|jordan|lebanon|"
              "saudi arabia|saudi|oman|iraq|uzbekistan|kazakhstan|kyrgyzstan|tajikistan|usa|the usa|us|the us|united states|america|"
              "canada|mexico|brazil|argentina|peru|chile|colombia|australia|new zealand|seychelles|mauritius|cambodia|laos|mongolia")
_REGION = re.compile(rf"\b({_REGIONS})\b", _I)
_TO_COUNTRY = re.compile(rf"\b(?:to|in|visit|around|across|for|see)\s+({_COUNTRIES})\b", _I)
_COUNTRY = re.compile(rf"\b({_COUNTRIES})\b", _I)
# Words that only dress the request up; what is left after removing them is the trip idea.
_FILLER = re.compile(
    r"\b(hi|hello|hey|please|pls|show|find|get|give|search|look(?:ing)?|want|wanna|need|like|would|i'?d|i'?m|i|me|my|we|us|can|could|you|"
    r"to|a|an|the|some|any|for|of|from|in|on|at|and|or|with|by|go(?:ing)?|fly(?:ing)?|travel(?:l?ing)?|visit|book|take|is|are|it|be|"
    r"cheap(?:er|est)?|best|good|great|low(?:est)?|price[sd]?|budget|fares?|flights?|tickets?|deals?|trips?|options?|only|just|instead|what|how|about|try|"
    r"maybe|then|ok(?:ay)?|now|anywhere|somewhere|anything|something|where|should|there|which|destinations?|places?|possible|returning|return|"
    r"see|good|nice|near|max(?:imum)?|under|below|than|less|more|class|also|but|so|actually|change|make|this|that|one|not|no|ideas?|surprise)\b", _I)

_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}


@dataclass
class Parsed:
    changes: dict = field(default_factory=dict)   # DealRequest fields the message sets
    cities: list[str] = field(default_factory=list)   # cities without a from/to cue
    any_date: bool = False
    returns: bool = False
    exact_date: bool = False
    open_ended: bool = False      # "anywhere", "deals", a theme or a region
    budget_currency: bool = False
    country_only: bool = False    # a country was named, without a theme, region or 'anywhere'
    extras: bool = False          # a layover city or checked bags: only the normal search handles those


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\s*[,;.!?]+\s*", " ", text)).strip(" -–'\"")


def parse(message: str, today: date) -> Parsed:
    """Take the limits, dates and cities out of a message; what is left is the trip idea."""
    p = Parsed()
    text = fix_month_typos(message.replace("’", "'"))
    p.open_ended = bool(_OPEN.search(text) or _THEME.search(text) or _REGION.search(text))

    def take(pattern: re.Pattern) -> Optional[re.Match]:
        nonlocal text
        m = pattern.search(text)
        if m:
            text = f"{text[:m.start()]} , {text[m.end():]}"
        return m

    for name, pattern in _DROP.items():
        if take(pattern):
            p.changes[name] = None
            if name == "airline":
                p.changes["exclude_airlines"] = []
    if take(_ONE_WAY):
        p.changes["one_way"] = True
    if m := take(_PEOPLE):
        word = next(g for g in m.groups() if g).lower()
        n = int(word) if word.isdigit() else _WORD_NUM[word]
        if "friends" in m[0].lower():
            n += 1
        p.changes["adults"] = max(1, min(n, 9))
    if m := take(_HOURS):
        p.changes["max_hours"] = float(m[1] or m[2])
    lowered = rules.fold(text)
    for pattern in rules.BUDGET_PATTERNS if len(lowered) == len(text) else []:
        m = pattern.search(lowered)
        if m and (found := rules._parse_budget(m[0]))[0]:
            p.changes["max_price"], p.changes["currency"] = found
            p.budget_currency = bool(rules._CURRENCY_STATED.search(m[0]))
            text = f"{text[:m.start()]} , {text[m.end():]}"
            break
    if m := take(_STOPS):
        p.changes["max_stops"] = rules._parse_stops(m[0].lower())
    if m := take(_CABIN):
        cabin = rules._parse_cabin(m[0].lower())
        p.changes["cabin"] = cabin.value if cabin else None
    airlines = rules.extract(text, today).query
    if airlines.airline:
        p.changes["airline"], p.changes["exclude_airlines"] = airlines.airline, []
    if airlines.exclude_airlines:
        p.changes["exclude_airlines"] = airlines.exclude_airlines
    if airlines.airline or airlines.exclude_airlines:
        for alias, _ in AIRLINE_ALIASES:
            text = re.sub(rf"(?:\b(?:no|not|except|without|avoid|only|on|with|flying)\s+)*\b{re.escape(alias)}\b(?:\s+only)?",
                          " , ", text, flags=_I)

    p.extras = rules._parse_bags(text.lower()) is not None
    whens = []
    while m := take(_WHEN):
        whens.append(re.sub(r"\s+", " ", m[0]).strip())
    if re.search(r"\b(return|back)", " ".join(whens), _I):
        p.returns = True
    if take(_RETURN):
        p.returns = True
    if p.returns:
        p.changes["one_way"] = False
    if take(_ANY_DATE):
        p.any_date, p.changes["when"] = True, None
    if whens:
        p.changes["when"] = " ".join(whens)
        p.exact_date = rules._parse_date(" ".join(whens).lower(), today).depart is not None
    if m := take(_LENGTH):
        p.changes["length"] = re.sub(r"\s+", " ", m[0]).strip()

    if (time := rules._parse_time_of_day(text.lower())) and not _THEME.search(text):
        p.changes["time_of_day"] = time.value
    region = _REGION.search(text) or _TO_COUNTRY.search(text)
    lookup = text if not region else f"{text[:region.start(1)]}{'#' * len(region[1])}{text[region.end(1):]}"
    lookup = _THEME.sub(lambda t: "#" * len(t[0]), lookup)   # "Nice beach", "Orange..." are not airports
    places = rules.extract(lookup, today)
    origin, destination, cities = places.query.origin, places.query.destination, places.unassigned_cities
    for code in list(cities):
        name = re.escape(city_name(code))
        if not destination and re.search(rf"\b(?:in|at|visit|see)\s+{name}", text, _I):
            destination = code
            cities.remove(code)
        elif not origin and re.search(rf"{name}\s*(?:to|-|–|→)\s*(?:#|any|some|{_COUNTRIES})", lookup + " " + text, _I):
            origin = code
            cities.remove(code)
    p.cities, p.extras = cities, p.extras or places.query.via is not None
    p.country_only = bool(region and not p.open_ended)
    if origin:
        p.changes["origin"] = origin
    if destination:
        p.changes.update(destination=destination, idea=None)
    elif p.open_ended or region:
        for code in (origin, *cities):
            if code:
                info = {city_name(code), code} | {a for a, c in city_index().items() if c == code}
                text = re.sub(rf"\b(?:{'|'.join(re.escape(a) for a in sorted(info, key=len, reverse=True))})\b", " ", text, flags=_I)
        idea = _tidy(_FILLER.sub(" ", text))
        p.changes["destination"] = None
        p.changes["idea"] = (region[1] if region and not _THEME.search(text) else _phrase(text, region)) if idea else None
    return p


def _phrase(text: str, region) -> Optional[str]:
    """The trip idea in the customer's words, without the small talk around it."""
    themes = [m[0].lower() for m in _THEME.finditer(text)]
    extra = [w for w in _tidy(_FILLER.sub(" ", text)).split() if w.lower() not in " ".join(themes)
             and not (region and w.lower() in region[1].lower())]
    idea = " ".join(dict.fromkeys(themes + extra))
    return (f"{idea} in {region[1]}".strip() if region else idea) or None


def _hm(minutes: int) -> str:
    return f"{minutes // 60}h{minutes % 60:02d}"


def _money(amount: float, currency: str) -> str:
    return f"{amount:,.0f} {currency}"


@dataclass
class DealState:
    request: DealRequest = field(default_factory=DealRequest)
    deals: list[Deal] = field(default_factory=list)
    shown: int = 0
    sort: str = "deal"
    batch: int = 0
    more: bool = False    # the finder can look at more places or dates


class DealChat:
    def __init__(self, finder: DealFinder, today: Callable[[], date] = date.today):
        self.finder, self.today = finder, today

    # ---- entry point -------------------------------------------------------
    def handle(self, s, message: str):
        """A Reply, or None when the message belongs to the normal search. `s` is the dialog Session."""
        text = re.sub(r"\s+", " ", message.strip().lower()).rstrip(".!")
        if re.match(r"(reset(?! filters)|start over|new search|clear$)", text):
            return None
        state: Optional[DealState] = s.deal
        if state and state.deals and (reply := self._about_shown(s, state, text)):
            return reply
        p = parse(message, self.today())
        if state is None:
            return self._start(s, p) if self._wants_deals(s, p) else None
        if self._is_exact_search(p):
            s.deal = None   # "Dubai to Mumbai next Friday": back to the normal search
            return None
        return self._refine(s, state, p, text)

    def _wants_deals(self, s, p: Parsed) -> bool:
        c, q = p.changes, s.query
        has_when = bool(c.get("when"))
        new_route = bool(c.get("origin") and c.get("destination"))
        origin = c.get("origin") or q.origin
        destination = c.get("destination") or (None if new_route else q.destination)
        if s.last_results and not new_route and not p.open_ended and not c.get("idea"):
            return bool(p.returns and destination)
        if p.country_only and p.exact_date and not p.returns:
            return False   # "Dubai to Jordan 5 Feb": the normal search picks the airport
        if c.get("idea") or (p.open_ended and not c.get("destination") and not (s.last_results and p.any_date)):
            return not (c.get("destination") and p.exact_date)
        if not destination:
            return bool(s.awaiting == "destination" and p.any_date)
        if p.returns:
            return True
        if c.get("adults", 1) > 1 and new_route and p.exact_date and not p.extras:
            return True    # the normal search prices one traveller only
        vague = (has_when and not p.exact_date) or p.any_date or (c.get("length") and not p.exact_date)
        return bool(vague and (origin or p.open_ended or c.get("destination"))
                    and (c.get("destination") or s.awaiting == "depart_date"))

    @staticmethod
    def _is_exact_search(p: Parsed) -> bool:
        c = p.changes
        return bool(c.get("origin") and c.get("destination") and p.exact_date and not p.returns
                    and (c.get("adults", 1) == 1 or p.extras))

    def _start(self, s, p: Parsed):
        q: FlightQuery = s.query
        req = DealRequest(origin=q.origin)
        if not p.changes.get("idea") and not p.open_ended:
            req.destination = q.destination
        if s.awaiting or s.last_results and not p.changes.get("origin"):   # limits given earlier in the same request still count
            req.max_stops, req.max_price, req.airline = q.max_stops, q.max_price, q.airline
            req.cabin = q.cabin.value if q.cabin else None
            req.currency = q.currency or req.currency
            req.exclude_airlines = list(q.exclude_airlines or [])
            req.time_of_day = q.time_of_day.value if q.time_of_day else None
            if q.depart_date and not p.changes.get("when"):
                req.when = q.depart_date.isoformat()
            elif q.depart_date and p.returns and len(all_dates(p.changes["when"].lower(), self.today())) == 1:
                back = all_dates(p.changes["when"].lower(), self.today())[0]   # "return on 12 feb" after a one-way search
                p.changes["when"] = f"{q.depart_date.isoformat()} to {back.isoformat()}"
        if p.exact_date and not p.returns and p.changes.get("destination"):
            req.one_way = True
        s.deal = DealState(self._merge(req, p))
        if s.awaiting is None:
            s.query = FlightQuery()
        s.last_results, s.awaiting = [], None
        return self._search(s)

    @staticmethod
    def _merge(req: DealRequest, p: Parsed) -> DealRequest:
        changes = dict(p.changes)
        if "currency" in changes and not p.budget_currency:
            changes["currency"] = req.currency        # "under 800" keeps the currency in use
        elif "currency" in changes and changes["currency"] != req.currency and "max_price" not in changes:
            changes["max_price"] = None
        new = replace(req, **changes)
        for code in p.cities:                         # a city on its own: whatever is still missing
            if new.origin is None:
                new.origin = code
            elif code != new.origin:
                new.destination, new.idea = code, None
        return new

    # ---- follow-ups --------------------------------------------------------
    def _about_shown(self, s, state: DealState, text: str):
        from app.dialog import Assistant, Reply
        if text in ("more", "more deals", "show more", "next", "more options"):
            return self._more(s, state)
        if pick := Assistant._parse_pick(text, min(state.shown, 9)):
            return self._pick(s, state.deals[pick - 1])
        if re.fullmatch(r"(option\s*)?\d{1,2}", text):
            m = re.search(r"\d+", text)
            if 1 <= int(m[0]) <= state.shown:
                return self._pick(s, state.deals[int(m[0]) - 1])
            return Reply(f"Please reply with a number from 1 to {state.shown}.")
        sorts = {"price": r"(show )?(the )?(cheaper|cheapest|lowest price)( first| ones?)?( please)?",
                 "time": r"(show )?(the )?(faster|fastest|shorter|shortest|quicker)( flights?| first| ones?)?( please)?",
                 "deal": r"(show )?(the )?(best|biggest) (deals?|savings?|discounts?)( first)?"}
        for name, pattern in sorts.items():
            if re.fullmatch(pattern, text):
                state.sort = name
                self._order(state)
                return self._show(s, 0)
        return None

    def _refine(self, s, state: DealState, p: Parsed, text: str):
        from app.dialog import Reply
        if re.fullmatch(r"(show |see |change |edit |my |the )*filters?", text):
            return self._filters(state)
        if re.search(r"\b(clear|reset|remove|drop|no) (all |the |my )*filters?\b", text):
            state.request = state.request.without_filters()
            return self._search(s)
        fresh = p.changes.get("origin") and (p.changes.get("idea") or p.changes.get("destination") or p.open_ended)
        # A whole new request ("beach from Delhi in May") doesn't inherit the earlier limits.
        changed = self._merge(DealRequest() if fresh and state.request.origin else state.request, p)
        if changed == state.request:
            if state.request.origin is None:
                return Reply("I didn't recognise that city. " + ASK_ORIGIN + " (a city or airport, e.g. *Dubai* or *DEL*)")
            if p.changes or p.cities:
                return self._search(s)
            return Reply("Sorry, I didn't get that. Reply with a number to open a deal, or change the search: "
                         "*nonstop only*, *under 800*, *in March*, *somewhere with mountains*, *one way*, or *new search*.",
                         buttons=self._buttons(state))
        state.request = changed
        return self._search(s)

    # ---- searching and showing ---------------------------------------------
    def _search(self, s):
        from app.dialog import LIVE_DOWN, RATE_LIMITED, Reply
        state: DealState = s.deal
        req = state.request
        s.query = FlightQuery(origin=req.origin, destination=req.destination)
        state.deals, state.shown, state.sort = [], 0, "deal"
        if req.origin is None:
            return Reply(ASK_ORIGIN, query=s.query)
        if req.origin == req.destination:
            req.destination = None
        link = f"See this search on Google's Flight Deals page: {req.url()}"
        try:
            page: DealPage = self.finder.find(req, self.today())
        except DealsUnavailable:
            return Reply(f"I don't know which places fit *{req.trip()}*. Name a country or region, or an idea such as "
                         f"*beach*, *mountains*, *city break* or *anywhere*.\n{link}", query=s.query)
        except ProviderError as exc:
            return Reply(f"{RATE_LIMITED if isinstance(exc, RateLimited) else LIVE_DOWN}\n\n{link}", query=s.query)
        state.deals, state.batch, state.more = page.deals, 0, page.more
        if not page.deals and page.more and not page.limited:   # nothing in the first places or dates: look at the next ones too
            try:
                second = self.finder.find(req, self.today(), 1)
                over = [d for d in (page.over_budget, second.over_budget) if d]
                page = replace(second, checked=f"{page.checked}, then {second.checked}",
                               over_budget=min(over, key=lambda d: d.price, default=None))
                state.deals, state.batch, state.more = page.deals, 1, page.more
            except ProviderError:
                pass   # the first look still stands
        note = "" if page.dates_understood else f"I couldn't tell which dates *{req.when}* means, so I looked at the next few weeks."
        if not state.deals:
            looked = f" I checked {page.checked}." if page.checked else ""
            if d := page.over_budget:
                looked += (f"\n\nThe cheapest over your budget is *{d.name}* for *{_money(d.price, d.currency)}*{self._saving(d)}, "
                           f"{' · '.join(self._facts(d))}: {d.link}\n\n")
            reply = Reply(f"Nothing fits *{req.sentence()}*.{looked} Try other dates, or remove a limit.\n{link}", query=s.query)
            reply.provider, reply.buttons = page.source, self._buttons(state)
            return reply
        self._order(state)
        return self._show(s, 0, page, note)

    def _more(self, s, state: DealState):
        """The next deals in the list, or a fresh look at more places or dates."""
        from app.dialog import RATE_LIMITED, LIVE_DOWN, Reply
        if state.shown < len(state.deals):
            return self._show(s, state.shown)
        while state.more and state.batch < 3:
            try:
                page = self.finder.find(state.request, self.today(), state.batch + 1)
            except ProviderError as exc:
                return Reply(RATE_LIMITED if isinstance(exc, RateLimited) else LIVE_DOWN, buttons=self._buttons(state))
            state.batch, state.more = state.batch + 1, page.more
            if page.deals:
                start = len(state.deals)   # numbers already shown stay valid
                state.deals += sorted(page.deals, key=self._KEYS[state.sort])
                return self._show(s, start, page)
            break
        return Reply("I found nothing more for this search. Try other dates or a looser limit.", buttons=self._buttons(state))

    _KEYS = {"price": lambda d: d.price, "time": lambda d: (d.minutes or 10 ** 6, d.price),
             "deal": lambda d: (not d.badge, -(d.percent_off or 0) if d.badge else 0, d.price)}

    def _order(self, state: DealState) -> None:
        state.deals.sort(key=self._KEYS[state.sort])

    def _show(self, s, start: int, page: Optional[DealPage] = None, note: str = ""):
        from app.dialog import Reply
        state: DealState = s.deal
        req, chunk = state.request, state.deals[start:start + PAGE_SIZE]
        state.shown = start + len(chunk)
        order = {"price": ", cheapest first", "time": ", shortest flight first"}.get(state.sort, "")
        lines = [f"*More options*{order}:" if start else f"*{req.sentence()[0].upper()}{req.sentence()[1:]}*{order}:"]
        lines += [note] if note else []
        lines.append("")
        for i, d in enumerate(chunk, start + 1):
            lines.append(f"*{i}. {d.name}*" + (f", {d.country}" if d.country else "") +
                         f" · *{_money(d.price, d.currency)}*" + self._saving(d))
            lines.append("    " + " · ".join(self._facts(d)))
        hints = ["*one way*" if not req.one_way else "*round trip*"] + ["*nonstop only*"] * (req.max_stops != 0) + \
            ["*in May*"] + ["*more*"] * self._has_more(state)
        lines.append("")
        if page and page.checked:
            lines.append(f"I checked {page.checked}.")
        lines += [f"Prices are {'one way' if req.one_way else 'round trip'}" +
                  (f" for all {req.adults} travellers." if req.adults > 1 else "."),
                  *(["None of these is below its usual price. Other dates may be cheaper: open one and tap *Other dates*."
                     if not req.destination else "None of these is below the usual price."]
                    if state.sort == "deal" and not start and any(d.usual for d in chunk) and not any(d.badge for d in chunk) else []),
                  f"Reply {'*1*' if state.shown == 1 else f'*1-{state.shown}*'} to open one, or change the search: "
                  + ", ".join(hints) + "."]
        return Reply("\n".join(lines), query=s.query, buttons=self._buttons(state), deals=chunk,
                     provider=page.source if page else None)

    @staticmethod
    def _has_more(state: DealState) -> bool:
        return state.shown < len(state.deals) or (state.more and state.batch < 3)

    @staticmethod
    def _saving(d: Deal) -> str:
        text = ", ".join(x for x in (d.badge, d.usual) if x)
        return f" ({text})" if text else ""

    @staticmethod
    def _facts(d: Deal, route: bool = True) -> list[str]:
        out = [f"{d.depart:%a %d %b}" + (f" – {d.return_date:%a %d %b}" if d.return_date else "")]
        if d.times:
            out.append(d.times)
        if d.stops is not None:
            out.append("nonstop" if d.stops == 0 else f"{d.stops} stop{'s' * (d.stops > 1)}")
        if d.minutes:
            out.append(_hm(d.minutes))
        if d.from_airport and route:
            out.append(f"{d.from_airport}–{d.to_airport}")
        return out + ([d.airline] if d.airline else [])

    def _pick(self, s, d: Deal):
        from app.dialog import Reply
        req: DealRequest = s.deal.request
        lines = [f"*{d.name}*" + (f", {d.country}" if d.country else "")]
        if d.from_airport:
            lines.append(f"{place_label(d.from_airport)} → {place_label(d.to_airport)}")
        lines.append(" · ".join(self._facts(d, route=False)))
        people = f" for {req.adults} travellers" if req.adults > 1 else ""
        lines += [f"*{_money(d.price, d.currency)}* {'round trip' if d.return_date else 'one way'}{people}{self._saving(d)}",
                  "", f"See flights and book: {d.link}", "",
                  "Prices change quickly, so the booking site's price is the one that counts."]
        buttons = []
        if d.from_airport:
            if not req.destination:
                when = " ".join(x for x in (req.length, req.when) if x) or "any time"
                buttons.append([("Other dates", f"{d.from_airport} to {d.to_airport} {when}")])
            buttons.append([(f"All flights on {d.depart:%d %b}", f"{d.from_airport} to {d.to_airport} on {d.depart.isoformat()}")])
        return Reply("\n".join(lines), query=s.query, buttons=buttons + [[("Back to the deals", "best deals")]])

    # ---- filters -----------------------------------------------------------
    @staticmethod
    def _buttons(state: DealState) -> list:
        req, rows = state.request, []
        if DealChat._has_more(state):
            rows.append([("More options", "more")])
        rows.append([("Round trip", "round trip") if req.one_way else ("One way", "one way"),
                     ("Any stops", "any stops") if req.max_stops == 0 else ("Nonstop only", "nonstop only")])
        if len(state.deals) > 1:
            rows.append([("Cheapest first", "cheapest first"), ("Shortest first", "shortest first")])
        return rows + [[("Filters", "show filters")]]

    def _filters(self, state: DealState):
        """The Flight Deals filter row: trip type, passengers, cabin, stops, airlines, price, duration."""
        from app.dialog import Reply
        r = state.request
        airline = (AIRLINES[r.airline]["name"] + " only" if r.airline else
                   "not " + ", ".join(AIRLINES[c]["name"] for c in r.exclude_airlines) if r.exclude_airlines else "any")
        stops = "any" if r.max_stops is None else "nonstop" if r.max_stops == 0 else f"up to {r.max_stops}"
        text = "\n".join([
            "*Filters*", f"Trip: {'one way' if r.one_way else 'round trip'}", f"Passengers: {r.adults}",
            f"Cabin: {CABIN_WORDS.get(r.cabin, 'economy')}", f"Stops: {stops}", f"Airlines: {airline}",
            f"Price: {'any' if r.max_price is None else 'up to ' + _money(r.max_price, r.currency)}",
            f"Departure: {r.time_of_day or 'any time of day'}",
            f"Flight time: {'any' if r.max_hours is None else f'up to {r.max_hours:g} hours'}", "",
            "Tap to change one, or type it, e.g. *under 1200*, *no indigo*, *flight under 6 hours*."])
        rows = [[("Round trip", "round trip") if r.one_way else ("One way", "one way")],
                [(f"{n} passenger{'s' * (n > 1)}", f"{n} passengers") for n in (1, 2, 3, 4) if n != r.adults],
                [(label, label) for label, value in (("Economy", None), ("Premium economy", "premium_economy"),
                                                    ("Business class", "business"))
                 if value != (r.cabin if r.cabin != "economy" else None)],
                [(label, msg) for label, msg, value in (("Any stops", "any stops", None), ("Nonstop", "nonstop only", 0),
                                                        ("1 stop or fewer", "1 stop max", 1)) if value != r.max_stops],
                [("Under 5 hours", "flight under 5 hours"), ("Under 10 hours", "flight under 10 hours")]
                if r.max_hours is None else [("Any flight time", "any duration")]]
        if r.max_price is not None:
            rows.append([("Any price", "any price")])
        if r.time_of_day:
            rows.append([("Any time of day", "any time of day")])
        if r.airline or r.exclude_airlines:
            rows.append([("Any airline", "any airline")])
        if r != r.without_filters():
            rows.append([("Clear all filters", "clear filters")])
        return Reply(text, buttons=rows)
