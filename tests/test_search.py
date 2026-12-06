from datetime import date

from app.flights.search import search, time_bucket
from app.flights.synthetic import SyntheticProvider
from app.models import FlightQuery

P = SyntheticProvider()


def test_synthetic_is_deterministic():
    a = P.fetch("DXB", "BOM", date(2026, 12, 11))
    b = P.fetch("DXB", "BOM", date(2026, 12, 11))
    assert [f.model_dump() for f in a] == [f.model_dump() for f in b] and len(a) >= 10


def test_filters_are_applied():
    query = FlightQuery(origin="DXB", destination="BOM", depart_date=date(2026, 12, 11),
                        max_price=900, currency="AED", time_of_day="morning", max_stops=0)
    results, total = search(P, query, limit=10)
    assert total == len(results) >= 1
    for r in results:
        assert r.flight.price_aed <= 900 and r.flight.stops == 0
        assert time_bucket(r.flight).value == "morning"
        assert r.booking_url.startswith("https://www.google.com/travel/flights")


def test_budget_in_other_currency_is_converted():
    query = FlightQuery(origin="DEL", destination="DXB", depart_date=date(2026, 12, 10),
                        max_price=12000, currency="INR")
    results, _ = search(P, query, limit=20)
    assert results and all(r.currency == "INR" and r.price <= 12000 for r in results)


def test_sort_by_price():
    query = FlightQuery(origin="DXB", destination="DEL", depart_date=date(2026, 12, 9))
    results, _ = search(P, query, limit=5, sort="price")
    prices = [r.price for r in results]
    assert prices == sorted(prices)
