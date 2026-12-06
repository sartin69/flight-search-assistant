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


_CUE = re.compile(r"(from|out of|leaving|departing|depart|ex|to|for|towards|into|reach|in|via|"
                  r"arriving in|arrive in|landing in|se)\s+$")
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


def _assign_cities(text: str, hits: list[tuple[int, int, str]]):
    origin = destination = None
    unassigned: list[str] = []
    for i, (start, end, code) in enumerate(hits):
        before = text[max(0, start - 22):start]
        if re.search(r"(from|out of|leaving|departing|depart|ex)\s+$", before):
            origin = origin or code
        elif re.search(r"(to|for|towards|into|reach|arriving in|arrive in|landing in)\s+$", before):
            destination = destination or code
        elif i + 1 < len(hits) and re.fullmatch(r"\s*(to|-|–|→|->|>|2)\s*",
                                                text[end:hits[i + 1][0]]):
            origin = origin or code
            destination = destination or hits[i + 1][2]
        elif code not in (origin, destination):
            unassigned.append(code)
    unassigned = [c for c in unassigned if c not in (origin, destination)]
    # Two cities without any cue: assume "<origin> ... <destination>" order.
    if origin is None and destination is None and len(unassigned) >= 2:
        origin, destination, unassigned = unassigned[0], unassigned[1], unassigned[2:]
    elif origin and destination is None and unassigned:
        destination = unassigned.pop(0)
    elif destination and origin is None and unassigned:
        origin = unassigned.pop(0)
    return origin, destination, unassigned


def _next_weekday(today: date, weekday: int, strictly_after: bool) -> date:
    delta = (weekday - today.weekday()) % 7
    if delta == 0 and strictly_after:
        delta = 7
    return today + timedelta(days=delta)


def _parse_date(text: str, today: date) -> Optional[date]:
    if re.search(r"day after tomorrow", text):
        return today + timedelta(days=2)
    if re.search(r"\b(tomorrow|tmrw|tmr|tomorow)\b", text):
        return today + timedelta(days=1)
    if re.search(r"\b(today|tonight)\b", text):
        return today

    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))

    month_names = "|".join(sorted(MONTHS, key=len, reverse=True))
    m = (re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?({month_names})\b", text)
         or re.search(rf"\b({month_names})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", text))
    if m:
        a, b = m.group(1), m.group(2)
        day, month = (int(a), MONTHS[b]) if a.isdigit() else (int(b), MONTHS[a])
        return _roll_year(today, month, day)

    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", text)  # day/month (UAE & India)
    if m:
        day, month = int(m[1]), int(m[2])
        if 1 <= month <= 12 and 1 <= day <= 31:
            if m[3]:
                year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
                return date(year, month, day)
            return _roll_year(today, month, day)

    weekday_names = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
    m = re.search(rf"\b(next|this|coming|on)?\s*({weekday_names})\b", text)
    if m:
        # "next Friday" and "Friday" both mean the first Friday after today.
        # "this Friday" on a Friday means today.
        return _next_weekday(today, WEEKDAYS[m[2]], strictly_after=m[1] != "this")

    if re.search(r"\b(this|the)\s+weekend\b", text):
        return _next_weekday(today, 5, strictly_after=False)
    m = re.search(r"\bin\s+(\d+|one|two|three|four|five|six|seven|ten|a)\s+(day|days|week|weeks)\b", text)
    if m:
        n = int(m[1]) if m[1].isdigit() else NUMBER_WORDS[m[1]]
        return today + timedelta(days=n * (7 if m[2].startswith("week") else 1))
    if re.search(r"\bnext week\b", text):
        return today + timedelta(days=7)
    return None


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


def _parse_time_of_day(text: str) -> Optional[TimeOfDay]:
    if re.search(r"\b(red[- ]?eye|overnight|late night|night|tonight|midnight)\b", text):
        return TimeOfDay.night
    if re.search(r"\b(evening|after work|sunset)\b", text):
        return TimeOfDay.evening
    if re.search(r"\b(afternoon|after lunch|midday|noon)\b", text):
        return TimeOfDay.afternoon
    if re.search(r"\b(morning|early|am flight|sunrise|dawn)\b", text):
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
    if re.search(r"\bpremium economy\b", text):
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
    if re.search(r"\b(checked|check[- ]?in|hold)\s+(bag|baggage|luggage)|\bwith (luggage|baggage)\b|"
                 r"\b\d{2}\s?kg\b", text):
        return 1
    return None


def extract(message: str, today: date) -> RuleExtraction:
    original = " " + message.replace("’", "'") + " "
    text = fold(original)
    taken: list[tuple[int, int]] = []
    airline_hits = _find_aliases(text, AIRLINE_ALIASES, taken)
    city_hits = _find_airports(original, text, taken)
    origin, destination, unassigned = _assign_cities(text, city_hits)
    max_price, currency = _parse_budget(text)
    query = FlightQuery(
        origin=origin,
        destination=destination,
        depart_date=_parse_date(text, today),
        max_price=max_price,
        currency=currency,
        time_of_day=_parse_time_of_day(text),
        max_stops=_parse_stops(text),
        airline=airline_hits[0][2] if airline_hits else None,
        cabin=_parse_cabin(text),
        checked_bags=_parse_bags(text),
    )
    return RuleExtraction(query=query, unassigned_cities=unassigned)
