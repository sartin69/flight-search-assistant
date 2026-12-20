"""Offline requirement extractor: regex + gazetteer, no network, no API key.

This is the fallback when no LLM key is configured, the LLM call fails, or the
user wants to run the demo for free. It is deliberately transparent so the
evaluation can compare it with the LLM extractor field by field.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from app.airports import (AIRLINE_ALIASES, AIRPORTS, CORE_CODES, NOT_AIRPORT_CODES, TRUSTED_ALIASES,
                          city_index, fold)
from app.models import Cabin, FlightQuery, TimeOfDay

WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tues": 1, "tue": 1,
    "wednesday": 2, "wed": 2, "thursday": 3, "thurs": 3, "thu": 3,
    "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sept": 9, "sep": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                "seven": 7, "ten": 10, "a": 1}

CURRENCY_WORDS = {
    "aed": "AED", "dhs": "AED", "dh": "AED", "dirham": "AED", "dirhams": "AED",
    "inr": "INR", "rs": "INR", "rs.": "INR", "rupees": "INR", "rupee": "INR", "₹": "INR",
    "usd": "USD", "$": "USD", "dollars": "USD", "dollar": "USD", "bucks": "USD",
    "qar": "QAR", "riyals": "SAR", "sar": "SAR", "gbp": "GBP", "£": "GBP", "pounds": "GBP",
    "eur": "EUR", "€": "EUR", "euro": "EUR", "euros": "EUR",
}
_CUR = r"(aed|dhs|dh|dirhams?|inr|rs\.?|rupees?|₹|usd|\$|dollars?|bucks|qar|sar|riyals|gbp|£|pounds|eur|€|euros?)"
_NUM = r"(\d[\d,]*(?:\.\d+)?)\s*(k)?"
_BUDGET_KW = (r"(?:under|below|less than|lower than|cheaper than|max(?:imum)?|at most|up ?to|"
              r"within|budget(?: of| is|:)?|no more than|not more than|not over|<|<=|for)")

_CURRENCY_STATED = re.compile(rf"(?<![a-z]){_CUR}(?![a-z])")

BUDGET_PATTERNS = [
    # "under 900 AED", "max AED 900", "budget of ₹15k"
    re.compile(rf"{_BUDGET_KW}\s*{_CUR}?\s*{_NUM}\s*{_CUR}?"),
    # "900 aed or less", "900 dirhams max"
    re.compile(rf"{_CUR}?\s*{_NUM}\s*{_CUR}?\s*(?:or less|or under|max(?:imum)?|tops|budget|or below)"),
    # bare amount with a currency: "AED 900", "15000 rupees"
    re.compile(rf"{_CUR}\s*{_NUM}(?!\s*(?:am|pm|stops?))"),
    re.compile(rf"(?<![\w/])\d[\d,]*(?:\.\d+)?\s*(k)?\s*{_CUR}(?!\w)"),
]


@dataclass
class RuleExtraction:
    query: FlightQuery
    # A city mentioned without from/to context ("Mumbai" as an answer to
    # "where to?"). The dialog layer decides which slot it fills.
    unassigned_cities: list[str] = field(default_factory=list)
    # Fields whose wording is unambiguous; an LLM answer is overridden on these.
    explicit: set[str] = field(default_factory=set)


def _find_aliases(text: str, aliases: list[tuple[str, str]], taken: list[tuple[int, int]]):
    hits = []
    for alias, code in aliases:
        for m in re.finditer(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", text):
            span = (m.start(), m.end())
            if any(s < span[1] and span[0] < e for s, e in taken):
                continue
            taken.append(span)
            hits.append((m.start(), m.end(), code))
    return sorted(hits)


_NEGATED = re.compile(r"\b(no|not|except|excluding|exclude|avoid|avoiding|without|other than|anything but|but not|"
                      r"skip|never|nothing on|don'?t want|dont want|do not want|hate)\s+"
                      r"((on|with|by|any|the|flying|fly|flights? (on|with|by))\s+){0,2}$")
# The gap between two airlines in one list: "indigo, air india", "indigo or air india", "indigo/emirates".
_LIST_GAP = re.compile(r"\s*(,|/|&|\band\b|\bor\b|\bnor\b)?\s*(,|\band\b|\bor\b)?\s*")
# "indigo not allowed", "emirates is a no", "air india pls no".
_NEGATED_AFTER = re.compile(r"\s*(is |are )?(not (allowed|ok|okay|please|pls)|is a no|pls no|please no|no thanks)\b")
_CUE = re.compile(r"(from|out of|leaving|departing|depart|ex|to|for|towards|into|reach|in|at|via|through|thru|"
                  r"arriving in|arrive in|landing in|se|-|–|→|->|>)\s+$")
_TOKEN = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def _find_airports(original: str, text: str, taken: list[tuple[int, int]]):
    """Longest-match lookup of 1-4 word phrases against ~10k city/airport names."""
    index = city_index()
    tokens = list(_TOKEN.finditer(text))
    same_layout = len(original) == len(text)
    hits, i = [], 0
    while i < len(tokens):
        matched = 0
        for n in (4, 3, 2, 1):
            if i + n > len(tokens):
                continue
            start, end = tokens[i].start(), tokens[i + n - 1].end()
            if any(s < end and start < e for s, e in taken):
                continue
            phrase = " ".join(t.group() for t in tokens[i:i + n])
            raw = original[start:end] if same_layout else phrase
            code = None
            if n == 1 and len(phrase) == 3 and phrase.upper() in AIRPORTS and phrase not in NOT_AIRPORT_CODES \
                    and (raw.isupper() or phrase in CORE_CODES):
                code = phrase.upper()          # "DXB", "JFK", or a core code typed in lowercase
            elif phrase in index:
                trusted = n > 1 or phrase in TRUSTED_ALIASES or raw[:1].isupper() \
                    or _CUE.search(text[max(0, start - 22):start])
                code = index[phrase] if trusted else None
            if code:
                taken.append((start, end))
                hits.append((start, end, code))
                matched = n
                break
        i += matched or 1
    return hits


# "via Mumbai", "through Doha", "layover in Mumbai", "stop in Muscat", "connecting in Delhi".
_VIA_BEFORE = re.compile(r"(via|through|thru|connecting (?:in|at|through|via)|"
                         r"(?:layover|lay over|stopover|stop over|stop|transit|connection|change)s?"
                         r" (?:in|at|through))\s+$")
# "Mumbai layover", "a Doha stopover".
_VIA_AFTER = re.compile(r"\s*(layover|lay over|stopover|stop over|transit|connection)\b")
_CHAIN = r"\s*(to|-|–|→|->|>|2)\s*"


def _assign_cities(text: str, hits: list[tuple[int, int, str]]):
    """-> (origin, destination, via, unassigned)."""
    via = None
    rest = []
    for start, end, code in hits:
        if _VIA_BEFORE.search(text[max(0, start - 30):start]) or _VIA_AFTER.match(text[end:end + 20]):
            via = via or code
        else:
            rest.append((start, end, code))
    hits = rest
    # "Dubai to Mumbai to Jodhpur": the middle city is the layover.
    if via is None:
        for i in range(len(hits) - 2):
            a, b, c = hits[i:i + 3]
            if (re.fullmatch(_CHAIN, text[a[1]:b[0]]) and re.fullmatch(_CHAIN, text[b[1]:c[0]])
                    and not re.search(r"(to|for|towards|into)\s+$", text[max(0, a[0] - 22):a[0]])):
                others = [h[2] for h in hits if h not in (a, b, c) and h[2] not in (a[2], b[2], c[2])]
                return a[2], c[2], b[2], others
    origin = destination = None
    unassigned: list[str] = []
    for i, (start, end, code) in enumerate(hits):
        before = text[max(0, start - 22):start]
        if re.search(r"(from|out of|leaving|departing|depart|ex)\s+$", before):
            origin = origin or code
        elif re.search(r"(to|for|towards|into|reach|arriving in|arrive in|landing in)\s+$", before):
            destination = destination or code
        elif i + 1 < len(hits) and re.fullmatch(_CHAIN, text[end:hits[i + 1][0]]):
            origin = origin or code
            destination = destination or hits[i + 1][2]
        elif code not in (origin, destination):
            unassigned.append(code)
    unassigned = [c for c in unassigned if c not in (origin, destination, via)]
    # Two cities without any cue: assume "<origin> ... <destination>" order.
    if origin is None and destination is None and len(unassigned) >= 2:
        origin, destination, unassigned = unassigned[0], unassigned[1], unassigned[2:]
    elif origin and destination is None and unassigned:
        destination = unassigned.pop(0)
    elif destination and origin is None and unassigned:
        origin = unassigned.pop(0)
    if via in (origin, destination):
        via = None
    return origin, destination, via, unassigned


def _next_weekday(today: date, weekday: int, strictly_after: bool) -> date:
    delta = (weekday - today.weekday()) % 7
    if delta == 0 and strictly_after:
        delta = 7
    return today + timedelta(days=delta)


_ORD = r"(?:st|nd|rd|th)?"
_N = r"(\d+|one|two|three|four|five|six|seven|ten|a)"
_RANGE_SEP = r"\s*(?:-|–|to|till|until|thru|through)\s*"
_LIST_SEP = r"\s*(?:,\s*(?:or|and)?|or|and|/|&)\s*"


def _num(word: str) -> int:
    return int(word) if word.isdigit() else NUMBER_WORDS[word]


@dataclass
class DateInfo:
    depart: Optional[date] = None
    flex: Optional[int] = None
    alts: list[date] = field(default_factory=list)
    # True when the wording leaves no room for interpretation (a written
    # date, a list or range, +/- N days). The LLM path defers to these.
    explicit: bool = False


def _parse_flex(text: str) -> Optional[int]:
    patterns = [
        rf"(?:\+/-|±|\+-|plus or minus|give or take)\s*{_N}\s*days?",
        rf"{_N}\s*days?\s*(?:before\s*(?:or|and|/)\s*after|either (?:side|way)|earlier or later)",
        rf"flexible\s*(?:by|with|of|\+/-|±)?\s*(?:up to\s*)?{_N}\s*days?",
    ]
    for pattern in patterns:
        m = re.search(pattern, text)
        if m:
            return max(1, min(3, _num(m[1])))
    if re.search(r"\b(flexible (?:dates?|on (?:the )?dates?)|dates? (?:are|is) flexible|flexi dates?)\b", text):
        return 2
    return None


def _expand(days: list[int], seps: list[str]) -> list[int]:
    """[20, 22] with a range separator -> [20, 21, 22]; lists stay as written."""
    out = [days[0]]
    for day, sep in zip(days[1:], seps):
        if re.fullmatch(_RANGE_SEP, sep) and day > out[-1]:
            out.extend(range(out[-1] + 1, min(day, out[-1] + 6) + 1))
        else:
            out.append(day)
    return out


def _span(start: Optional[date], end: date) -> Optional[list[date]]:
    """Every day from start to end (end rolls to next year if needed), at most 7."""
    if start is None:
        return None
    while end < start:
        end = end.replace(year=end.year + 1)
    n = min((end - start).days, FlightQuery.MAX_DATES - 1)
    return [start + timedelta(days=i) for i in range(n + 1)]


def _month_range_dates(text: str, today: date) -> Optional[list[date]]:
    """'5th january till 7th january', '30 dec to 2 jan', 'jan 5 until jan 7', '5th jan till the 9th'."""
    months = "|".join(sorted(MONTHS, key=len, reverse=True))
    day = rf"(\d{{1,2}}){_ORD}"
    sep = rf"(?:{_RANGE_SEP}|\s*(?:up ?to|upto|untill)\s*)(?:the\s+)?"

    def make(d1, m1, d2, m2):
        start = _roll_year(today, MONTHS[m1], int(d1))
        try:
            end = date(start.year, MONTHS[m2], int(d2)) if start else None
        except ValueError:
            return None
        return _span(start, end) if end else None

    if m := re.search(rf"\b{day}\s*(?:of\s+)?({months}){sep}{day}\s*(?:of\s+)?({months})\b", text):
        return make(m[1], m[2], m[3], m[4])
    if m := re.search(rf"\b({months})\s+{day}{sep}({months})\s+{day}(?![\d:])", text):
        return make(m[2], m[1], m[4], m[3])
    if m := re.search(rf"\b{day}\s*(?:of\s+)?({months}){sep}{day}\b(?!\s*(?:{months}|am|pm|:|\.\d))", text):
        return make(m[1], m[2], m[3], m[2])
    return None


def _month_day_dates(text: str, today: date) -> Optional[list[date]]:
    """'12 jan', 'jan 12', '12, 14 or 16 jan', '20-22 dec', '5th to 7th feb', 'dec 20-22'."""
    if found := _month_range_dates(text, today):
        return found
    months = "|".join(sorted(MONTHS, key=len, reverse=True))
    sep = rf"(?:{_RANGE_SEP}|{_LIST_SEP})"
    day = rf"\d{{1,2}}{_ORD}"
    m = (re.search(rf"\b({day}(?:{sep}{day})*)\s*(?:of\s+)?({months})\b", text)
         or re.search(rf"\b({months})\s+({day}(?:{sep}{day})*)(?![\d:])", text))
    if not m:
        return None
    days_text, month = (m[1], m[2]) if m[1][0].isdigit() else (m[2], m[1])
    days = [int(d) for d in re.findall(r"\d{1,2}", days_text)]
    seps = re.split(rf"\d{{1,2}}{_ORD}", days_text)[1:-1]
    dates = [_roll_year(today, MONTHS[month], d) for d in _expand(days, seps)]
    return [d for d in dates if d] or None


def _parse_date(text: str, today: date) -> DateInfo:
    info = DateInfo(flex=_parse_flex(text))
    dates: list[date] = []

    if re.search(r"\b(day after tomorrow|parso|parson)\b", text):
        dates = [today + timedelta(days=2)]
    elif m := re.search(rf"\b(?:after|in)\s+{_N}\s+(day|days|week|weeks)\b(?!\s*(?:before|either))"
                        rf"|\b{_N}\s+(day|days|week|weeks)\s+(?:from now|from today|later)\b", text):
        n, unit = (m[1], m[2]) if m[1] else (m[3], m[4])
        dates = [today + timedelta(days=_num(n) * (7 if unit.startswith("week") else 1))]
    elif re.search(r"\b(tomorrow|tmrw|tmr|tomorow|kal)\b", text):
        dates = [today + timedelta(days=1)]
    elif re.search(r"\b(today|tonight|aaj)\b", text):
        dates = [today]
    elif m := re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text):
        dates, info.explicit = [date(int(m[1]), int(m[2]), int(m[3]))], True
    elif found := _month_day_dates(text, today):
        dates, info.explicit = found, True
    elif m := re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", text):  # day/month (UAE & India)
        day, month = int(m[1]), int(m[2])
        if 1 <= month <= 12 and 1 <= day <= 31:
            info.explicit = True
            if m[3]:
                dates = [date(int(m[3]) + (2000 if len(m[3]) == 2 else 0), month, day)]
            else:
                dates = [d for d in [_roll_year(today, month, day)] if d]
    elif m := re.search(rf"\b(?:on\s+(?:the\s+)?|the\s+)(\d{{1,2}})(st|nd|rd|th)\b", text):
        # "on the 23rd": this month, or next month if that day has passed. A month named elsewhere
        # in the message ("in february, on the 12th") wins.
        day = int(m[1])
        months = "|".join(sorted(MONTHS, key=len, reverse=True))
        if named := re.search(rf"\b({months})\b", text):
            if (d := _roll_year(today, MONTHS[named[1]], day)):
                dates, info.explicit = [d], True
        for k in range(0 if dates else 3):
            month, year = (today.month + k - 1) % 12 + 1, today.year + (today.month + k - 1) // 12
            try:
                candidate = date(year, month, day)
            except ValueError:
                continue
            if candidate >= today:
                dates, info.explicit = [candidate], True
                break

    if not dates:
        weekday_names = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
        if re.search(r"\bany ?day next week\b", text):
            monday = _next_weekday(today, 0, strictly_after=True)
            dates, info.explicit = [monday + timedelta(days=i) for i in range(7)], True
        elif m := re.search(rf"\b(next|this|coming|on)?\s*((?:{weekday_names})(?:{_LIST_SEP}(?:{weekday_names}))*)\b",
                            text):
            # "next Friday" and "Friday" both mean the first Friday after today.
            # "this Friday" on a Friday means today.
            names = re.findall(rf"\b({weekday_names})\b", m[2])
            dates = sorted({_next_weekday(today, WEEKDAYS[n], strictly_after=m[1] != "this") for n in names})
            # A named weekday follows a fixed convention ("Sunday" said on a Sunday = next Sunday);
            # Gemini sometimes reads it as today, so the rule value wins.
            info.explicit = True
        elif re.search(r"\b(this|the)\s+weekend\b", text):
            dates, info.explicit = [_next_weekday(today, 5, strictly_after=False)], True
        elif re.search(r"\bnext week\b", text):
            dates, info.explicit = [today + timedelta(days=7)], True   # one date, not a range

    if dates:
        info.depart, info.alts = dates[0], dates[1:]
    if info.flex or info.alts:
        info.explicit = True
    return info


def _roll_year(today: date, month: int, day: int) -> Optional[date]:
    try:
        candidate = date(today.year, month, day)
    except ValueError:
        return None
    if candidate < today:
        candidate = candidate.replace(year=today.year + 1)
    return candidate


def _parse_budget(text: str) -> tuple[Optional[float], Optional[str]]:
    for pattern in BUDGET_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue
        groups = [g for g in m.groups()]
        cur = next((CURRENCY_WORDS[g] for g in groups if g and g in CURRENCY_WORDS), None)
        num = next((g for g in groups if g and re.fullmatch(r"\d[\d,]*(?:\.\d+)?", g)), None)
        if num is None:
            continue
        amount = float(num.replace(",", ""))
        if "k" in [g for g in groups if g]:
            amount *= 1000
        if pattern is BUDGET_PATTERNS[0] and m.group(0).startswith("for") and cur is None:
            continue  # "for 2 people" is not a budget
        if amount < 30 and cur is None:
            continue  # likely a date or passenger count
        return amount, cur or "AED"
    return None, None


def _time_is_clear(text: str) -> bool:
    """A plain time-of-day word ("tonight", "by tonight", "late evening", "red-eye") the LLM can
    misread. Not "noon"/"midday" or "before/after ...", where the wording needs judgement."""
    if re.search(r"\b(noon|midday|before|after)\b", text):
        return False
    return bool(re.search(r"\b(tonight|red[- ]?eye|overnight|midnight|morning|afternoon|evening|night)\b", text))


def _parse_time_of_day(text: str) -> Optional[TimeOfDay]:
    if re.search(r"\b(red[- ]?eye|overnight|late night|night|tonight|midnight)\b", text):
        return TimeOfDay.night
    if re.search(r"\b(raat)\b", text):
        return TimeOfDay.night
    if re.search(r"\b(evening|after work|sunset|shaam|sham)\b", text):
        return TimeOfDay.evening
    if re.search(r"\b(afternoon|after lunch|midday|noon|dopahar)\b", text):
        return TimeOfDay.afternoon
    if re.search(r"\b(morning|early|am flight|sunrise|dawn|subah)\b", text):
        return TimeOfDay.morning
    return None


def _parse_stops(text: str) -> Optional[int]:
    if re.search(r"\b(direct|non[- ]?stop|no stops?|no layovers?|without (any )?(stops?|layovers?)|zero stops?)\b", text):
        return 0
    if re.search(r"\b(one|1|single)\s+(stop|layover|connection)s?\b", text):
        return 1
    if re.search(r"\b(two|2)\s+(stop|layover|connection)s?\b", text):
        return 2
    return None


def _parse_cabin(text: str) -> Optional[Cabin]:
    if re.search(r"\b(premium[- ]?eco(nomy)?|prem eco)\b", text):
        return Cabin.premium_economy
    if re.search(r"\bbusiness( class)?\b", text):
        return Cabin.business
    if re.search(r"\bfirst class\b", text):
        return Cabin.first
    if re.search(r"\beconomy\b", text):
        return Cabin.economy
    return None


def _parse_bags(text: str) -> Optional[int]:
    if re.search(r"\b(no|without)\s+(checked|check[- ]?in|hold)\s+(bag|baggage|luggage)", text):
        return 0
    if re.search(r"\b(two|2)\s+(checked|check[- ]?in|hold)\s+(bags|baggage|luggage)\b", text):
        return 2
    if re.search(r"(?<!cabin )(?<!hand )\b(two|2|do)\s+bags\b", text):
        return 2
    if re.search(r"\b(checked|check[- ]?in|hold)\s+(bag|baggage|luggage)|\bwith (luggage|baggage)\b|"
                 r"(?<!cabin )(?<!hand )\b(ek|one|1|a|single)\s+(bag|suitcase)\b|"
                 r"\b\d{2}\s?kg\b", text):
        return 1
    return None


def extract(message: str, today: date) -> RuleExtraction:
    original = " " + message.replace("’", "'") + " "
    text = fold(original)
    taken: list[tuple[int, int]] = []
    airline_hits, excluded, prev = [], [], None
    for hit in _find_aliases(text, AIRLINE_ALIASES, taken):
        # "no indigo, air india or spicejet": one "no" covers the whole list after it.
        in_list = prev in excluded and _LIST_GAP.fullmatch(text[prev[1]:hit[0]])
        if in_list or _NEGATED.search(text[max(0, hit[0] - 30):hit[0]]) or \
                _NEGATED_AFTER.match(text[hit[1]:hit[1] + 25]):
            excluded.append(hit)
        else:
            airline_hits.append(hit)
        prev = hit
    city_hits = _find_airports(original, text, taken)
    origin, destination, via, unassigned = _assign_cities(text, city_hits)
    max_price, currency = _parse_budget(text)
    when = _parse_date(text, today)
    explicit = {"cabin", "checked_bags"} & {k for k, v in (("cabin", _parse_cabin(text)),
                                                          ("checked_bags", _parse_bags(text))) if v is not None}
    if when.explicit:
        explicit |= {"depart_date", "flex_days", "alt_dates"}
    if _parse_time_of_day(text) is not None and _time_is_clear(text):
        explicit.add("time_of_day")
    if currency and _CURRENCY_STATED.search(text):
        explicit.add("currency")
    if excluded:
        explicit |= {"exclude_airlines", "airline"}
    if via:
        # "via X" / "A to X to B" is unambiguous; an LLM tends to make X the destination.
        explicit |= {"via"} | ({"origin", "destination"} if origin and destination else set())
    query = FlightQuery(
        origin=origin,
        destination=destination,
        depart_date=when.depart,
        flex_days=when.flex,
        alt_dates=when.alts or None,
        max_price=max_price,
        currency=currency,
        time_of_day=_parse_time_of_day(text),
        max_stops=_parse_stops(text),
        airline=airline_hits[0][2] if airline_hits else None,
        cabin=_parse_cabin(text),
        checked_bags=_parse_bags(text),
        via=via,
        exclude_airlines=sorted({h[2] for h in excluded}) or None,
    )
    return RuleExtraction(query=query, unassigned_cities=unassigned, explicit=explicit)
