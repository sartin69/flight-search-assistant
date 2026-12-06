"""Deterministic synthetic schedule generator.

For any (origin, destination, day, cabin) it produces the same flights every
time, seeded from those values, so tests and the eval are reproducible and the
demo works offline for any date. Airline names label the data only: times and
prices are invented. `scripts/export_dataset.py` writes a CSV sample.
"""
from __future__ import annotations

import hashlib
import random
from datetime import date, datetime, timedelta

from app.airports import AIRLINES, AIRPORTS, HUBS, from_utc, haversine_km, to_utc
from app.models import Cabin, Flight

CABIN_MULT = {Cabin.economy: 1.0, Cabin.premium_economy: 1.7, Cabin.business: 3.4, Cabin.first: 6.0}
HOUR_WEIGHTS = [3, 3, 4, 4, 3, 2, 6, 7, 7, 6, 5, 4, 4, 4, 5, 5, 5, 6, 6, 6, 5, 4, 4, 3]
# Rough great-circle-ish block times in minutes between regions.
REGION_MINUTES = {("AE", "IN"): 200, ("AE", "AE"): 50, ("AE", "QA"): 70, ("AE", "SA"): 110,
                  ("AE", "OM"): 70, ("AE", "GB"): 460, ("AE", "PK"): 130, ("IN", "IN"): 130,
                  ("IN", "QA"): 260, ("IN", "GB"): 560, ("QA", "GB"): 420, ("IN", "SA"): 280}


def _block_minutes(a: str, b: str) -> int:
    ca, cb = AIRPORTS[a]["country"], AIRPORTS[b]["country"]
    known = REGION_MINUTES.get((ca, cb)) or REGION_MINUTES.get((cb, ca))
    if known:
        return known
    km = haversine_km(a, b)
    return int(40 + km / 13.5) if km else 240  # ~810 km/h cruise plus taxi/climb


def _carriers(origin: str, destination: str) -> list[str]:
    countries = {AIRPORTS[origin]["country"], AIRPORTS[destination]["country"]}
    pool = [code for code, hub in HUBS.items()
            if AIRPORTS[hub]["country"] in countries or code in ("EK", "QR")]
    return pool or list(AIRLINES)


class SyntheticProvider:
    name = "synthetic"

    def fetch(self, origin: str, destination: str, day: date, cabin: Cabin = Cabin.economy,
              max_stops: int | None = None, checked_bags: int = 0) -> list[Flight]:
        if origin not in AIRPORTS or destination not in AIRPORTS or origin == destination:
            return []
        seed = int(hashlib.sha256(f"{origin}{destination}{day}".encode()).hexdigest()[:12], 16)
        rng = random.Random(seed)
        base_minutes = _block_minutes(origin, destination)
        base_price = 180 + base_minutes * 2.6  # AED
        weekend = 1.15 if day.weekday() in (3, 4, 6) else 1.0
        flights: list[Flight] = []
        for i in range(rng.randint(10, 16)):
            airline = rng.choice(_carriers(origin, destination))
            stops = rng.choices([0, 1, 2], weights=[55, 38, 7])[0]
            via = None
            minutes = base_minutes
            if stops:
                hubs = [h for h in (HUBS.get(airline), "DOH", "MCT", "DEL")
                        if h and h not in (origin, destination)]
                via = rng.choice(hubs) if hubs else None
                if via is None:
                    stops = 0
                else:
                    minutes += rng.randint(90, 300) * stops + 60
            # Departure banks: busier in the morning and evening, like real Gulf-India traffic.
            hour = rng.choices(range(24), weights=HOUR_WEIGHTS)[0]
            depart = datetime.combine(day, datetime.min.time()) + timedelta(
                hours=hour, minutes=rng.choice([0, 5, 15, 25, 30, 40, 45, 55]))
            arrive_utc = to_utc(depart, origin) + timedelta(minutes=minutes + rng.randint(-15, 20))
            arrive = from_utc(arrive_utc, destination)  # local time at the destination
            price = base_price * AIRLINES[airline]["premium"] * weekend * CABIN_MULT[cabin]
            price *= 0.82 if stops else 1.0
            price *= rng.uniform(0.75, 1.45)
            if checked_bags and cabin == Cabin.economy:
                price += AIRLINES[airline]["bag_fee"] * checked_bags  # estimated bag fee
            flights.append(Flight(
                flight_id=f"SYN-{origin}{destination}-{day:%Y%m%d}-{i:02d}",
                airline=airline,
                airline_name=AIRLINES[airline]["name"],
                flight_number=f"{airline}{rng.randint(100, 989)}",
                origin=origin, destination=destination,
                depart=depart, arrive=arrive, stops=stops, via=via, cabin=cabin,
                price_aed=round(price), seats_left=rng.randint(1, 9),
                bags_included=bool(checked_bags),
            ))
        return flights
