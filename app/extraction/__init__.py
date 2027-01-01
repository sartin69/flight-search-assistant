"""Extractor selection.

Default is the offline rule parser (free, no key). Set LLM_PROVIDER to
groq, gemini, openai, claude or custom (with LLM_BASE_URL) to use an LLM; the
rule parser still answers whenever the LLM call fails."""
from __future__ import annotations

import logging
import os
from datetime import date
from typing import Optional

from app.extraction import rules
from app.extraction.cities import correct_cities
from app.models import FlightQuery

log = logging.getLogger(__name__)


def apply_overrides(llm_query: FlightQuery, rule_result: rules.RuleExtraction) -> FlightQuery:
    """Best of both: on wording the rules read unambiguously (a written date
    like 12/1, a date list or range, +/- N days, a named cabin, a currency
    symbol or code, a bag count) the rule value replaces the LLM's.
    Everything else (vague phrasing, which city is which) stays with the LLM."""
    if not rule_result.explicit:
        return llm_query
    data = llm_query.model_dump()
    rule_data = rule_result.query.model_dump()
    for key in rule_result.explicit:
        data[key] = rule_data[key]
    return FlightQuery(**data)


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december"]


# Words that point at a month even without a day number next to them ("in febrari", "till janury").
_MONTH_CUE = r"\b(in|on|of|till|until|untill|from|by|to|early|mid|late|end|next|this|starting|before|after)\s+$"


def _month_guess(word: str, cutoff: float) -> Optional[str]:
    import difflib
    close = difflib.get_close_matches(word, _MONTHS, n=1, cutoff=cutoff)
    return close[0] if close else None


def fix_month_typos(message: str) -> str:
    """Correct misspelt month names ("janaury", "febrari", "decmber", "aprl") before any parsing."""
    import re

    from app.airports import city_index

    places = {w for name in city_index() for w in name.split()}

    def fix(m: "re.Match") -> str:
        word = m.group(0)
        low = word.lower()
        if len(low) < 4 or low in _MONTHS or low in places:
            return word
        # Only next to a day number ("9th janaury", "janaury 9") or after a word like "in"/"till"
        # ("in febrari"), so ordinary words such as "marched" stay as they are.
        before, after = message[max(0, m.start() - 8):m.start()], message[m.end():m.end() + 8]
        by_number = re.search(r"\d(st|nd|rd|th)?\s*(of\s+)?$", before) or re.match(r"\s*\d", after)
        if not by_number and not (len(low) >= 5 and re.search(_MONTH_CUE, message[max(0, m.start() - 12):m.start()].lower())):
            return word
        guess = _month_guess(low, 0.75)
        return guess if guess else word
    return re.sub(r"[A-Za-z]+", fix, message)


def unclear_month_words(message: str) -> list[str]:
    """Words that look like a badly misspelt month the fixer wasn't sure enough to correct.
    When there are any, Gemini's reading of the date wins over the rule parser's."""
    import re

    from app.airports import city_index

    places = {w for name in city_index() for w in name.split()}
    words = [w for w in re.findall(r"[a-z]+", message.lower()) if len(w) >= 4]
    return [w for w in words if w not in _MONTHS and w not in places
            and not _month_guess(w, 0.75) and _month_guess(w, 0.6)
            and w not in _COMMON_WORDS]


# Ordinary words that are a near miss for a month name.
_COMMON_WORDS = {"marry", "match", "maybe", "many", "mary", "jury", "junk", "jump", "tune", "dune",
                 "number", "member", "remember", "ember", "decent", "octave", "augur", "mayor", "apply",
                 "aprons", "marks", "market", "main", "julie", "summer", "sober", "mumbai", "embers"}


def combine(llm_query: FlightQuery, message: str, today: date) -> FlightQuery:
    """What the bot does with an LLM answer: rule overrides on unambiguous wording, read from the
    message after month typos are fixed, no date override when a month word is too garbled to read,
    and a city the message doesn't mention replaced by the one it does (Jodhpur, not Jaipur). The evaluation calls this too, so its scores match the bot."""
    message = fix_month_typos(message)
    rule_result = rules.extract(message, today)
    if unclear_month_words(message):
        rule_result.explicit -= set(FlightQuery.DATE_FIELDS)
    return correct_cities(apply_overrides(llm_query, rule_result), rule_result.query, message)


class Extractor:
    def __init__(self, provider: Optional[str] = None):
        self.provider = (provider if provider is not None else os.getenv("LLM_PROVIDER", "none")).lower()
        self.llm = None
        if self.provider not in ("", "none", "rules", "offline"):
            try:
                from app.extraction.llm import ClaudeExtractor, OpenAICompatExtractor
                self.llm = (ClaudeExtractor() if self.provider in ("claude", "anthropic")
                            else OpenAICompatExtractor(self.provider))
            except Exception as exc:  # noqa: BLE001
                log.warning("LLM extractor unavailable, using rules: %s", exc)
        self.last_used = "rules"

    def extract(self, message: str, today: date, awaiting: Optional[str] = None
                ) -> tuple[FlightQuery, list[str]]:
        """Return (query, unassigned city codes)."""
        message = fix_month_typos(message)   # "9th janaury" must not become 9 Dec
        if self.llm is not None:
            try:
                query = self.llm.extract(message, today, awaiting)
                self.last_used = "llm"
                return combine(query, message, today), []
            except Exception as exc:  # noqa: BLE001 - network, quota, parse errors
                log.warning("LLM extraction failed, falling back to rules: %s", exc)
        self.last_used = "rules"
        rule_result = rules.extract(message, today)
        return rule_result.query, rule_result.unassigned_cities
