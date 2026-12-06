"""Small gazetteer of airports, cities and airlines used by the offline parser
and by the synthetic dataset. Aliases are lowercase."""
from __future__ import annotations

AIRPORTS: dict[str, dict] = {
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

# Airline names are used only to label the synthetic data; schedules and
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

HUBS = {"EK": "DXB", "FZ": "DXB", "EY": "AUH", "G9": "SHJ", "QR": "DOH", "AI": "DEL", "6E": "BOM", "IX": "COK"}


def city_name(code: str | None) -> str:
    return AIRPORTS.get(code or "", {}).get("city", code or "?")


def _alias_index(table: dict[str, dict]) -> list[tuple[str, str]]:
    pairs = [(alias, code) for code, info in table.items() for alias in info["aliases"]]
    # Longest alias first so "air india express" beats "air india" and
    # "new delhi" beats "delhi".
    return sorted(pairs, key=lambda p: -len(p[0]))


AIRPORT_ALIASES = _alias_index(AIRPORTS)
AIRLINE_ALIASES = _alias_index(AIRLINES)
