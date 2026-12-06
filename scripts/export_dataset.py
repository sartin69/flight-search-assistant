"""Write a CSV sample of the synthetic dataset (all routes, next 30 days)."""
import csv
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.airports import AIRPORTS  # noqa: E402
from app.flights.synthetic import SyntheticProvider  # noqa: E402

ROUTES = [("DXB", d) for d in ("BOM", "DEL", "BLR", "HYD", "MAA", "COK", "CCJ", "DOH", "LHR", "KHI")]
ROUTES += [(b, a) for a, b in ROUTES] + [("AUH", "DEL"), ("AUH", "BOM"), ("SHJ", "COK"), ("SHJ", "HYD")]


def main(out="data/synthetic_flights_sample.csv", start=date(2026, 12, 7), days=30):
    provider = SyntheticProvider()
    Path(out).parent.mkdir(exist_ok=True)
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["flight_id", "airline", "flight_number", "origin", "destination", "depart", "arrive",
                    "stops", "via", "cabin", "price_aed"])
        for o, d in ROUTES:
            assert o in AIRPORTS and d in AIRPORTS
            for i in range(days):
                for f in provider.fetch(o, d, start + timedelta(days=i)):
                    w.writerow([f.flight_id, f.airline_name, f.flight_number, f.origin, f.destination,
                                f.depart.isoformat(), f.arrive.isoformat(), f.stops, f.via or "",
                                f.cabin.value, f.price_aed])
    print("wrote", out)


if __name__ == "__main__":
    main()
