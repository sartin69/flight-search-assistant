"""Check the LLM's cities against the names the customer actually typed.

An LLM sometimes answers with the code of a better-known, similar-sounding
city: Gemini has read "Dubai to Jodhpur" as Jaipur (JAI). The gazetteer knows
both names, so when the LLM's city is nowhere in the message but another city
is, the typed one wins. The LLM still decides everything else: which city is
the origin, nicknames ("Vizag"), country names and garbled spellings.
"""
from __future__ import annotations

import difflib
import re
from functools import lru_cache
from typing import Optional

from app.airports import AIRPORTS, TRUSTED_ALIASES, city_index, fold, haversine_km
from app.models import FlightQuery

FIELDS = ("origin", "destination", "via")
TYPO = 0.8         # "bombey" ~ "bombay": counts as that city, misspelt
CLEAR_TYPO = 0.85  # "jaodhpur" ~ "jodhpur": sure enough to overrule the LLM
SIMILAR = 0.6      # "jodhpur" ~ "jaipur": names an LLM could mix up

NEARBY_KM = 100


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


@lru_cache(maxsize=1)
def _names() -> dict[str, set[str]]:
    """IATA code -> every name of its city, as space-separated plain words."""
    names = {code: {" ".join(_words(n)) for n in [info["city"], *info["aliases"]]} for code, info in AIRPORTS.items()}
    for name, code in city_index().items():
        names[code].add(" ".join(_words(name)))
    return {code: found - {""} for code, found in names.items()}


def _closeness(words: list[str], code: str) -> float:
    """How closely any of the words matches any name of the airport's city."""
    return max((_similar(w, n) for w in words for n in _names()[code]), default=0.0)


def _scan(words: list[str]) -> tuple[dict[str, str], list[str]]:
    """-> ({name: code} for each known place in the message, the words that are not part of one)."""
    index, places, rest, i = city_index(), {}, [], 0
    while i < len(words):
        for n in (4, 3, 2, 1):
            phrase = " ".join(words[i:i + n])
            if i + n <= len(words) and phrase in index:
                places[phrase] = index[phrase]
                i += n
                break
        else:
            rest.append(words[i])
            i += 1
    return places, rest


def _misspelt_city(words: list[str], country: str) -> Optional[str]:
    """The city in this country that a word is a clear misspelling of."""
    best, best_score = None, CLEAR_TYPO
    for word in (w for w in words if len(w) >= 5):
        for name, code in city_index().items():
            if AIRPORTS[code]["country"] == country and (score := _similar(word, name)) > best_score:
                best, best_score = code, score
    return best


def correct_cities(llm_query: FlightQuery, rule_query: FlightQuery, message: str) -> FlightQuery:
    """Replace an LLM city that the message doesn't mention with the one it does."""
    words = _words(message)
    text = f" {' '.join(words)} "
    places, rest = _scan(words)
    chosen = {f: getattr(llm_query, f) for f in FIELDS}

    def mentioned(code: str) -> bool:
        return (code.lower() in words or any(f" {n} " in text for n in _names()[code])
                or _closeness(rest, code) >= TYPO)

    def typed_instead(field: str, code: str) -> Optional[str]:
        country = AIRPORTS[code]["country"]
        free = {n: c for n, c in places.items() if c not in chosen.values()}
        by_rules = getattr(rule_query, field)
        if by_rules and by_rules not in chosen.values():
            # A place in another country must be a well-known one: "to Jordan" is not Jordan, Montana.
            known = any(c == by_rules and n in TRUSTED_ALIASES for n, c in free.items())
            if known:
                return by_rules
            # An airport close by can be the LLM's better choice: Delhi for Noida.
            km = haversine_km(by_rules, code)
            if AIRPORTS[by_rules]["country"] == country and (km is None or km > NEARBY_KM):
                return by_rules
        # No "to"/"from" next to it ("Jodhpur" as a whole reply): only swap names that look alike.
        alike = {n: _closeness([n], code) for n, c in free.items() if AIRPORTS[c]["country"] == country}
        if alike and alike[name := max(alike, key=alike.get)] >= SIMILAR:
            return free[name]
        guess = _misspelt_city(rest, country)
        return guess if guess not in chosen.values() else None

    if chosen["origin"] and chosen["origin"] == chosen["destination"] and rule_query.origin and rule_query.destination:
        # "jaipur to jodhpur" read as Jaipur to Jaipur.
        chosen["origin"], chosen["destination"] = rule_query.origin, rule_query.destination
    for field in FIELDS:
        code = chosen[field]
        if code in AIRPORTS and not mentioned(code):
            chosen[field] = typed_instead(field, code) or code
    return llm_query.model_copy(update=chosen)
