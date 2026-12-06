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
from app.models import FlightQuery

log = logging.getLogger(__name__)


def apply_overrides(llm_query: FlightQuery, rule_result: rules.RuleExtraction) -> FlightQuery:
    """Best of both: on wording the rules read unambiguously (a written date
    like 12/1, a date list or range, +/- N days, a named cabin, a currency
    symbol or code, a bag count) the rule value replaces the LLM's.
    Everything else (cities, vague phrasing) stays with the LLM."""
    if not rule_result.explicit:
        return llm_query
    data = llm_query.model_dump()
    rule_data = rule_result.query.model_dump()
    for key in rule_result.explicit:
        data[key] = rule_data[key]
    return FlightQuery(**data)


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
        rule_result = rules.extract(message, today)
        if self.llm is not None:
            try:
                query = self.llm.extract(message, today, awaiting)
                self.last_used = "llm"
                return apply_overrides(query, rule_result), []
            except Exception as exc:  # noqa: BLE001 - network, quota, parse errors
                log.warning("LLM extraction failed, falling back to rules: %s", exc)
        self.last_used = "rules"
        return rule_result.query, rule_result.unassigned_cities
