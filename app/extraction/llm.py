"""Optional LLM requirement extractors.

- OpenAICompatExtractor: any OpenAI-compatible chat API. Presets for Groq and
  Gemini, which both have free tiers (check current limits before relying on them).
- ClaudeExtractor: Anthropic API with strict JSON-schema output.


The model only turns text into fields; it never sees flight data, so it
cannot invent flights or prices. City names are normalised to IATA codes by
the model and validated against the gazetteer afterwards.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from datetime import date
from typing import Optional

from app.airports import AIRLINES, AIRPORTS, CORE_AIRPORTS, city_index, fold
from app.models import FlightQuery

DEFAULT_MODEL = "claude-opus-5-5"

_NULLABLE_STR = {"type": ["string", "null"]}
SCHEMA = {
    "type": "object",
    "properties": {
        "origin": {**_NULLABLE_STR, "description": "IATA airport code"},
        "destination": {**_NULLABLE_STR, "description": "IATA airport code"},
        "depart_date": {**_NULLABLE_STR, "description": "YYYY-MM-DD"},
        "max_price": {"type": ["number", "null"]},
        "currency": {**_NULLABLE_STR, "description": "ISO 4217 code"},
        "time_of_day": {"type": ["string", "null"],
                        "enum": ["morning", "afternoon", "evening", "night", None]},
        "max_stops": {"type": ["integer", "null"]},
        "airline": {**_NULLABLE_STR, "description": "IATA airline code"},
        "cabin": {"type": ["string", "null"],
                  "enum": ["economy", "premium_economy", "business", "first", None]},
        "checked_bags": {"type": ["integer", "null"]},
        "flex_days": {"type": ["integer", "null"], "description": "search +/- this many days (1-3)"},
        "alt_dates": {"type": ["array", "null"], "items": {"type": "string"},
                      "description": "other acceptable dates, YYYY-MM-DD"},
        "via": {**_NULLABLE_STR, "description": "IATA code of the city the trip must connect in"},
        "exclude_airlines": {"type": ["array", "null"], "items": {"type": "string"},
                             "description": "IATA codes of airlines the customer does not want"},
    },
    "required": ["origin", "destination", "depart_date", "max_price", "currency",
                 "time_of_day", "max_stops", "airline", "cabin", "checked_bags",
                 "flex_days", "alt_dates", "via", "exclude_airlines"],
    "additionalProperties": False,
}

SYSTEM = """You extract flight-search requirements from one customer message.
Return only the fields the message states or clearly implies; use null for anything not mentioned.

Rules:
- Today is {today} ({weekday}). Resolve relative dates against today. "Friday" and "next Friday" both mean the first Friday after today; "this Friday" on a Friday means today. Dates like 12/1 are day/month.
- origin/destination: the 3-letter IATA airport code (e.g. {airports}). For a city with several airports, give the city's main international airport (London = LHR, New York = JFK). If unsure of the code, give the city name instead.
- If the message names a single city with no from/to cue and the assistant was waiting for {awaiting}, put it in that field.
- max_price: the upper budget as a number; "15k" is 15000. currency: ISO code such as AED, INR, USD, EUR, GBP, SAR, QAR; default AED when a budget has no currency.
- time_of_day: morning 05-12, afternoon 12-17, evening 17-21, night 21-05 (red-eye = night).
- max_stops: 0 for direct/non-stop, 1 for "one stop is fine", etc.
- airline: IATA code of the one airline the customer wants ("emirates only"). Known airlines: {airlines}.
- exclude_airlines: IATA codes of airlines the customer does NOT want ("no indigo, air india" -> ["6E", "AI"]; "not emirates", "avoid flydubai", "anything but Air India"). Never put an excluded airline in airline. Otherwise null.
- cabin: only if the message names a cabin.
- checked_bags: number of checked (check-in) bags the price must include, if the message asks for any.
- Several acceptable dates: depart_date is the earliest; list the others in alt_dates ("12, 14 or 16 jan" -> depart_date 12 Jan, alt_dates [14 Jan, 16 Jan]; "20-22 dec" -> 20 Dec plus [21 Dec, 22 Dec]; "friday or saturday" likewise).
- flex_days: for "+/- 2 days", "up to 2 days before or after", "flexible by a day": the number of days either side (max 3). Otherwise null.
- Date ranges: "5th till 7th jan", "from 5 jan until 9 jan" -> depart_date the first day, alt_dates every later day up to the last (at most 7 days in all).
- via: a city the customer wants the trip to connect or lay over in ("via Mumbai", "layover in Doha", "stop in Muscat"). "Dubai to Mumbai to Jodhpur" means origin Dubai, via Mumbai, destination Jodhpur. Otherwise null.
- Read through spelling mistakes in city and month names ("febrari" = February, "jaipr" = Jaipur)."""


PRESETS = {
    # provider: (base_url, default model, env var holding the key)
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b", "GROQ_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.5-flash",
               "GEMINI_API_KEY"),
    "openai": ("https://api.openai.com/v1", "gpt-4.1-mini", "OPENAI_API_KEY"),
}


def build_system_prompt(today: date, awaiting: Optional[str]) -> str:
    return SYSTEM.format(
        today=today.isoformat(), weekday=today.strftime("%A"),
        airports=", ".join(f"{c} {i['city']}" for c, i in CORE_AIRPORTS.items()),
        airlines=", ".join(f"{c} {i['name']}" for c, i in AIRLINES.items()),
        awaiting=awaiting or "nothing in particular",
    )


PROMPT_VERSION = 6  # bump when SYSTEM changes, so eval caches don't mix prompt versions

METRO_CODES = {"LON": "LHR", "NYC": "JFK", "PAR": "CDG", "TYO": "HND", "MIL": "MXP", "ROM": "FCO",
               "MOW": "SVO", "WAS": "IAD", "CHI": "ORD", "BJS": "PEK", "SEL": "ICN", "OSA": "KIX",
               "STO": "ARN", "BUE": "EZE", "SAO": "GRU", "RIO": "GIG", "YTO": "YYZ", "YMQ": "YUL",
               "JKT": "CGK", "DXB": "DXB", "TCI": "TFS"}


def resolve_place(value) -> Optional[str]:
    """IATA code, metro code or city/airport name -> known IATA airport code."""
    if not value:
        return None
    text = str(value).strip()
    code = METRO_CODES.get(text.upper(), text.upper())
    if len(code) == 3 and code in AIRPORTS:
        return code
    if (metro := _metro_codes().get(code)):  # IATA city codes like REK (Reykjavik), LON, NYC
        return city_index().get(fold(metro))
    return city_index().get(fold(text))


@lru_cache(maxsize=1)
def _metro_codes() -> dict[str, str]:
    """IATA multi-airport city code -> city name, from airportsdata."""
    import airportsdata
    return {code: info["name"] for code, info in airportsdata.load_iata_macs().items()}


def _iso(value) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _small_int(value, low: int, high: int) -> Optional[int]:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if low <= n <= high else None


def to_query(data: dict) -> FlightQuery:
    """Validate model output against the gazetteer and schema. Anything
    malformed becomes null rather than failing the whole message."""
    data = {k: data.get(k) for k in SCHEMA["properties"]}
    data["depart_date"] = _iso(data.get("depart_date"))
    alts = sorted({d for d in (_iso(v) for v in (data.get("alt_dates") or [])) if d} - {data["depart_date"]})
    data["alt_dates"] = alts[:FlightQuery.MAX_DATES - 1] or None
    data["flex_days"] = _small_int(data.get("flex_days"), 1, 3)
    data["max_stops"] = _small_int(data.get("max_stops"), 0, 2)
    data["checked_bags"] = _small_int(data.get("checked_bags"), 0, 2)
    try:
        data["max_price"] = float(data["max_price"]) if data.get("max_price") is not None else None
    except (TypeError, ValueError):
        data["max_price"] = None
    for key in ("origin", "destination", "via"):
        data[key] = resolve_place(data.get(key))
    if data["via"] in (data["origin"], data["destination"]):
        data["via"] = None
    airline = (data.get("airline") or "").upper()
    data["airline"] = airline if airline in AIRLINES else None
    excluded = data.get("exclude_airlines") if isinstance(data.get("exclude_airlines"), list) else []
    excluded = sorted({c for c in map(_airline_code, excluded) if c})
    data["exclude_airlines"] = excluded or None
    if data["airline"] in excluded:
        data["airline"] = None
    if data.get("currency"):
        data["currency"] = str(data["currency"]).upper()
    if data.get("max_price") is not None and data.get("currency") is None:
        data["currency"] = "AED"
    for key, allowed in (("time_of_day", {"morning", "afternoon", "evening", "night"}),
                         ("cabin", {"economy", "premium_economy", "business", "first"})):
        if data.get(key) not in allowed:
            data[key] = None
    return FlightQuery(**data)


def _airline_code(value) -> Optional[str]:
    """IATA code or airline name ("IndiGo", "air india") -> known IATA code."""
    text = str(value or "").strip()
    if text.upper() in AIRLINES:
        return text.upper()
    low = fold(text)
    return next((c for c, i in AIRLINES.items() if low == i["name"].lower() or low in i["aliases"]), None)


class OpenAICompatExtractor:
    name = "llm"

    def __init__(self, provider: str, model: Optional[str] = None, api_key: Optional[str] = None,
                 base_url: Optional[str] = None):
        import httpx

        preset_url, preset_model, key_env = PRESETS.get(provider, (None, None, "LLM_API_KEY"))
        self.base_url = (base_url or os.getenv("LLM_BASE_URL") or preset_url or "").rstrip("/")
        self.model = model or os.getenv("LLM_MODEL") or preset_model
        self.api_key = api_key or os.getenv(key_env) or os.getenv("LLM_API_KEY")
        if not (self.base_url and self.model and self.api_key):
            raise RuntimeError(f"missing base URL, model or API key for provider {provider!r}")
        self.http = httpx.Client(timeout=float(os.getenv("LLM_TIMEOUT", "30")),
                                 headers={"Authorization": f"Bearer {self.api_key}"})

    def extract(self, message: str, today: date, awaiting: Optional[str] = None) -> FlightQuery:
        system = build_system_prompt(today, awaiting) + (
            "\nRespond with a single JSON object with exactly these keys: "
            + ", ".join(SCHEMA["required"]) + ".")
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": message}],
            "response_format": {"type": "json_object"},
        }
        resp = self.http.post(f"{self.base_url}/chat/completions", json=body)
        if resp.status_code == 400:  # provider without JSON mode: ask in the prompt only
            body.pop("response_format")
            resp = self.http.post(f"{self.base_url}/chat/completions", json=body)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"] or ""
        match = re.search(r"\{.*\}", content, re.S)
        if not match:
            raise ValueError(f"no JSON in model reply: {content[:200]!r}")
        return to_query(json.loads(match.group(0)))


class ClaudeExtractor:
    name = "llm"

    def __init__(self, model: Optional[str] = None, api_key: Optional[str] = None):
        import anthropic  # imported lazily so the offline mode needs no SDK

        self.model = model or os.getenv("LLM_MODEL", DEFAULT_MODEL)
        self.client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()

    def extract(self, message: str, today: date, awaiting: Optional[str] = None) -> FlightQuery:
        system = build_system_prompt(today, awaiting)
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=1024,
            system=system,
            messages=[{"role": "user", "content": message}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason in ("refusal", "max_tokens"):
            raise RuntimeError(f"LLM stopped with {response.stop_reason}")
        text = next(b.text for b in response.content if b.type == "text")
        return to_query(json.loads(text))
