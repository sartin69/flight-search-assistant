"""Airport and airline gazetteer used by the offline parser, the LLM output
validator and the test suite's fake flights.

Coverage: every airport with an IATA code in the MIT-licensed `airportsdata`
package (~8,000 worldwide), plus hand-curated aliases (Bombay, Calicut, ...)
for the core routes. Aliases are lowercase and accent-free.
"""
from __future__ import annotations

import math
import re
import unicodedata
from functools import lru_cache

CORE_AIRPORTS: dict[str, dict] = {
    "DXB": {"city": "Dubai", "country": "AE", "aliases": ["dubai", "dxb"]},
    "AUH": {"city": "Abu Dhabi", "country": "AE", "aliases": ["abu dhabi", "abudhabi", "auh"]},
    "SHJ": {"city": "Sharjah", "country": "AE", "aliases": ["sharjah", "shj"]},
    "BOM": {"city": "Mumbai", "country": "IN", "aliases": ["mumbai", "bombay", "bom"]},
    "DEL": {"city": "Delhi", "country": "IN", "aliases": ["new delhi", "delhi", "del"]},
    "BLR": {"city": "Bengaluru", "country": "IN", "aliases": ["bengaluru", "bangalore", "blr"]},
    "HYD": {"city": "Hyderabad", "country": "IN", "aliases": ["hyderabad", "hyd"]},
    "MAA": {"city": "Chennai", "country": "IN", "aliases": ["chennai", "madras", "maa"]},
    "COK": {"city": "Kochi", "country": "IN", "aliases": ["kochi", "cochin", "cok"]},
    "CCJ": {"city": "Kozhikode", "country": "IN", "aliases": ["kozhikode", "calicut", "ccj"]},
    "DOH": {"city": "Doha", "country": "QA", "aliases": ["doha", "doh"]},
    "RUH": {"city": "Riyadh", "country": "SA", "aliases": ["riyadh", "ruh"]},
    "MCT": {"city": "Muscat", "country": "OM", "aliases": ["muscat", "mct"]},
    "LHR": {"city": "London", "country": "GB", "aliases": ["london", "heathrow", "lhr"]},
    "KHI": {"city": "Karachi", "country": "PK", "aliases": ["karachi", "khi"]},
    "JAI": {"city": "Jaipur", "country": "IN", "aliases": ["jaipur", "jai"]},
    "LKO": {"city": "Lucknow", "country": "IN", "aliases": ["lucknow", "lko"]},
    "ATQ": {"city": "Amritsar", "country": "IN", "aliases": ["amritsar", "atq"]},
    "AMD": {"city": "Ahmedabad", "country": "IN", "aliases": ["ahmedabad", "amd"]},
    "PNQ": {"city": "Pune", "country": "IN", "aliases": ["pune", "pnq"]},
    "GOI": {"city": "Goa", "country": "IN", "aliases": ["goa", "goi"]},
    "CCU": {"city": "Kolkata", "country": "IN", "aliases": ["kolkata", "calcutta", "ccu"]},
    "TRV": {"city": "Thiruvananthapuram", "country": "IN",
            "aliases": ["thiruvananthapuram", "trivandrum", "trv"]},
    "IXE": {"city": "Mangaluru", "country": "IN", "aliases": ["mangaluru", "mangalore", "ixe"]},
    "BAH": {"city": "Bahrain", "country": "BH", "aliases": ["bahrain", "bah"]},
    "KWI": {"city": "Kuwait City", "country": "KW", "aliases": ["kuwait", "kwi"]},
    "JED": {"city": "Jeddah", "country": "SA", "aliases": ["jeddah", "jed"]},
}

# Airline names are used only to label the test suite's fake flights; schedules and
# prices are generated and do not reflect the real carriers.
AIRLINES: dict[str, dict] = {
    "EK": {"name": "Emirates", "aliases": ["emirates"], "base": "DXB", "premium": 1.35, "bag_fee": 0},
    "FZ": {"name": "flydubai", "aliases": ["flydubai"], "base": "DXB", "premium": 1.0, "bag_fee": 110},
    "EY": {"name": "Etihad", "aliases": ["etihad"], "base": "AUH", "premium": 1.25, "bag_fee": 0},
    "G9": {"name": "Air Arabia", "aliases": ["air arabia"], "base": "SHJ", "premium": 0.85, "bag_fee": 120},
    "6E": {"name": "IndiGo", "aliases": ["indigo"], "base": None, "premium": 0.9, "bag_fee": 130},
    "AI": {"name": "Air India", "aliases": ["air india"], "base": None, "premium": 1.05, "bag_fee": 0},
    "IX": {"name": "Air India Express", "aliases": ["air india express"], "base": None, "premium": 0.8, "bag_fee": 140},
    "QR": {"name": "Qatar Airways", "aliases": ["qatar airways", "qatar"], "base": "DOH", "premium": 1.3, "bag_fee": 0},
}

# Main airport for cities served by several (or sharing a name with a smaller
# town elsewhere). A city not listed here maps to its best-named airport.
PRIMARY = {
    "london": "LHR", "new york": "JFK", "paris": "CDG", "tokyo": "HND", "moscow": "SVO",
    "milan": "MXP", "rome": "FCO", "istanbul": "IST", "washington": "IAD", "chicago": "ORD",
    "houston": "IAH", "los angeles": "LAX", "san francisco": "SFO", "toronto": "YYZ",
    "montreal": "YUL", "sao paulo": "GRU", "rio de janeiro": "GIG", "buenos aires": "EZE",
    "seoul": "ICN", "shanghai": "PVG", "beijing": "PEK", "osaka": "KIX", "bangkok": "BKK",
    "jakarta": "CGK", "kuala lumpur": "KUL", "manila": "MNL", "sydney": "SYD", "melbourne": "MEL",
    "berlin": "BER", "frankfurt": "FRA", "munich": "MUC", "zurich": "ZRH", "geneva": "GVA",
    "amsterdam": "AMS", "brussels": "BRU", "madrid": "MAD", "barcelona": "BCN", "lisbon": "LIS",
    "vienna": "VIE", "athens": "ATH", "cairo": "CAI", "johannesburg": "JNB", "nairobi": "NBO",
    "lagos": "LOS", "singapore": "SIN", "hong kong": "HKG", "taipei": "TPE", "tehran": "IKA",
    "baku": "GYD", "tbilisi": "TBS", "tashkent": "TAS", "almaty": "ALA", "kathmandu": "KTM",
    "dhaka": "DAC", "colombo": "CMB", "islamabad": "ISB", "lahore": "LHE", "kabul": "KBL",
    "dubai": "DXB", "abu dhabi": "AUH", "doha": "DOH", "riyadh": "RUH", "jeddah": "JED",
    "kuwait": "KWI", "bahrain": "BAH", "muscat": "MCT", "amman": "AMM", "beirut": "BEY",
    "delhi": "DEL", "new delhi": "DEL", "mumbai": "BOM", "goa": "GOI", "manchester": "MAN",
    "birmingham": "BHX", "glasgow": "GLA", "dublin": "DUB", "stockholm": "ARN", "oslo": "OSL",
    "copenhagen": "CPH", "helsinki": "HEL", "warsaw": "WAW", "prague": "PRG", "budapest": "BUD",
    "vancouver": "YVR", "mexico city": "MEX", "bogota": "BOG", "lima": "LIM", "santiago": "SCL",
    "perth": "PER", "auckland": "AKL", "miami": "MIA", "boston": "BOS", "dallas": "DFW",
    "atlanta": "ATL", "seattle": "SEA", "orlando": "MCO", "las vegas": "LAS", "denver": "DEN",
    "maldives": "MLE", "orange county": "SNA", "bali": "DPS", "phuket": "HKT", "venice": "VCE",
}
# Country/region names people use as destinations.
EXTRA_ALIASES = {"maldives": "MLE", "bali": "DPS", "nyc": "JFK", "la": None, "dc": None,
                 "heathrow": "LHR", "gatwick": "LGW", "stansted": "STN", "jfk": "JFK",
                 "newark": "EWR", "dubai world central": "DWC", "al maktoum": "DWC",
                 # Cities the airport data spells differently or files under another name.
                 "nagpur": "NAG", "dammam": "DMM", "madinah": "MED", "vizag": "VTZ", "visakhapatnam": "VTZ",
                 "trichy": "TRZ", "tiruchirappalli": "TRZ", "hubli": "HBX", "belgaum": "IXG", "prayagraj": "IXD"}
# City names the airport data gets wrong, as shown to the customer.
CITY_NAMES = {"NAG": "Nagpur", "DMM": "Dammam", "VTZ": "Visakhapatnam"}

HUBS = {"EK": "DXB", "FZ": "DXB", "EY": "AUH", "G9": "SHJ", "QR": "DOH", "AI": "DEL", "6E": "BOM", "IX": "COK"}


_SKIP_NAMES = ("heliport", "seaplane", "air base", "air force", "military", "naval", "army",
               "bus station", "railway", "train station", "ferry", "metropolitan area", "all airports")


def fold(text: str) -> str:
    """Lowercase and strip accents: "São Paulo" -> "sao paulo"."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def _load_world() -> dict[str, dict]:
    airports: dict[str, dict] = {}
    try:
        import airportsdata
        raw = airportsdata.load("IATA")
    except ImportError:  # still works with the core list only
        raw = {}
    for code, a in raw.items():
        name = a.get("name") or ""
        if len(code) != 3 or not a.get("city") or any(w in name.lower() for w in _SKIP_NAMES):
            continue
        airports[code] = {"city": CITY_NAMES.get(code, a["city"]), "country": a["country"], "name": name,
                          "lat": a.get("lat"), "lon": a.get("lon"), "tz": a.get("tz"), "aliases": []}
    for code, info in CORE_AIRPORTS.items():
        airports.setdefault(code, {"name": info["city"], "lat": None, "lon": None})
        airports[code].update(city=info["city"], country=info["country"], aliases=list(info["aliases"]))
    return airports


AIRPORTS: dict[str, dict] = _load_world()


def _rank(code: str) -> tuple:
    """Higher is better when several airports share a city name."""
    name = AIRPORTS[code].get("name", "").lower()
    return (code in CORE_AIRPORTS, "international" in name, "airport" in name, -len(name))


@lru_cache(maxsize=1)
def city_index() -> dict[str, str]:
    """alias -> IATA code, for city names, curated aliases and airport names."""
    candidates: dict[str, list[str]] = {}
    for code, info in AIRPORTS.items():
        names = {fold(info["city"])}
        names.update(info.get("aliases", []))
        short = fold(info.get("name", ""))
        for junk in (" international airport", " international", " airport", " regional", " intl"):
            short = short.replace(junk, "")
        if short and short != fold(info["city"]) and len(short) > 4:
            names.add(short.strip())
        for n in names:
            if n and not (len(n) == 3 and n == code.lower()):
                candidates.setdefault(n, []).append(code)
    index = {alias: max(codes, key=_rank) for alias, codes in candidates.items()}
    index.update({k: v for k, v in PRIMARY.items() if v in AIRPORTS})
    index.update({k: v for k, v in EXTRA_ALIASES.items() if v in AIRPORTS})
    for k, v in EXTRA_ALIASES.items():
        if v is None:
            index.pop(k, None)
    return index


CORE_CODES = {code.lower() for code in CORE_AIRPORTS}
# Aliases safe to match anywhere; other one-word names ("Nice", "Page",
# "Orange") need a from/to cue or a capital letter in the message.
TRUSTED_ALIASES = ({a for info in CORE_AIRPORTS.values() for a in info["aliases"]}
                   | set(PRIMARY) | {k for k, v in EXTRA_ALIASES.items() if v})
# Three-letter words that are also IATA codes; never treat them as airports.
NOT_AIRPORT_CODES = {"aed", "inr", "usd", "gbp", "sar", "qar", "eur", "the", "and", "for", "you",
                     "any", "max", "min", "per", "now", "can", "one", "two", "via", "pls", "not",
                     "fri", "sat", "sun", "mon", "tue", "wed", "thu", "jan", "feb", "mar", "apr",
                     "jun", "jul", "aug", "sep", "oct", "nov", "dec", "eve", "day", "hrs", "kgs"}


def haversine_km(a: str, b: str) -> float | None:
    pa, pb = AIRPORTS.get(a, {}), AIRPORTS.get(b, {})
    if None in (pa.get("lat"), pa.get("lon"), pb.get("lat"), pb.get("lon")):
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (pa["lat"], pa["lon"], pb["lat"], pb["lon"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def nearby_big_airports(code: str, max_km: float = 600, limit: int = 3) -> list[str]:
    """Well-connected airports (our curated list) in the same country within max_km."""
    country = AIRPORTS.get(code, {}).get("country")
    near = []
    for other in CORE_AIRPORTS:
        if other == code or AIRPORTS.get(other, {}).get("country") != country:
            continue
        km = haversine_km(code, other)
        if km is not None and km <= max_km:
            near.append((km, other))
    return [c for _, c in sorted(near)[:limit]]


def to_utc(local, code: str):
    """Convert a naive local time at airport `code` to naive UTC (unchanged if tz unknown)."""
    tz = AIRPORTS.get(code, {}).get("tz")
    if not tz:
        return local
    try:
        from zoneinfo import ZoneInfo
        from datetime import timezone
        return local.replace(tzinfo=ZoneInfo(tz)).astimezone(timezone.utc).replace(tzinfo=None)
    except Exception:  # missing tz database (pip install tzdata on Windows)
        return local


def from_utc(utc, code: str):
    tz = AIRPORTS.get(code, {}).get("tz")
    if not tz:
        return utc
    try:
        from zoneinfo import ZoneInfo
        from datetime import timezone
        return utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz)).replace(tzinfo=None)
    except Exception:
        return utc


def city_name(code: str | None) -> str:
    return AIRPORTS.get(code or "", {}).get("city", code or "?")


@lru_cache(maxsize=1)
def _multi_airport_codes() -> frozenset[str]:
    """Airports in cities served by several airports (London, New York, ...)."""
    import airportsdata
    return frozenset(c for mac in airportsdata.load_iata_macs().values() for c in mac["airports"])


def place_label(code: str | None) -> str:
    """'AUH' -> 'Abu Dhabi (AUH)', so users never have to decode airport codes.
    In multi-airport cities the airport is named too: 'London Heathrow (LHR)'
    vs 'London Gatwick (LGW)', so a change of airport on a connection is visible."""
    if not code or code not in AIRPORTS:
        return code or "?"
    city = city_name(code)
    if code in _multi_airport_codes():
        short = re.sub(r"\b(International|Intl\.?|Airport)\b", "", AIRPORTS[code].get("name", "")).strip()
        short = re.sub(r"\s+", " ", short)
        if short:
            city = short if short.lower().startswith(city.lower()) else f"{city} {short}"
    return f"{city} ({code})"


def _alias_index(table: dict[str, dict]) -> list[tuple[str, str]]:
    pairs = [(alias, code) for code, info in table.items() for alias in info["aliases"]]
    # Longest alias first so "air india express" beats "air india".
    return sorted(pairs, key=lambda p: -len(p[0]))


AIRLINE_ALIASES = _alias_index(AIRLINES)
