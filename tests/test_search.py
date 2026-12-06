from datetime import date

from app.flights.search import search, time_bucket
from tests.fake_flights import FakeFlights
from app.models import FlightQuery

P = FakeFlights()


def test_fake_flights_are_deterministic():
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


def test_euro_budget_is_converted_and_unknown_currency_not_misread():
    base = dict(origin="DXB", destination="LHR", depart_date=date(2026, 12, 20))
    eur, _ = search(P, FlightQuery(**base, max_price=500, currency="EUR"), limit=50)
    assert eur and all(r.flight.price_aed <= 500 * 4.2 for r in eur)
    odd, total = search(P, FlightQuery(**base, max_price=500, currency="XYZ"), limit=50)
    _, unfiltered = search(P, FlightQuery(**base), limit=50)
    assert total == unfiltered and odd[0].currency == "AED"


class _Down:
    name = "google_flights"

    def fetch(self, *args, **kwargs):
        raise RuntimeError("blocked")


def test_no_made_up_flights_when_live_data_fails(tmp_path):
    from app.crm.base import LocalCRM
    from app.dialog import LIVE_DOWN, Assistant
    from app.extraction import Extractor
    from app.flights.provider import ChainProvider
    from tests.conftest import TODAY

    bot = Assistant(Extractor("none"), ChainProvider([_Down()]), LocalCRM(tmp_path / "l.jsonl"),
                    today=lambda: TODAY)
    reply = bot.handle("u", "Dubai to Mumbai next Friday")
    assert reply.text == LIVE_DOWN and not reply.results


def test_app_never_wires_a_fake_provider(monkeypatch):
    from app.config import build_provider
    for name in ("auto", "google_flights", "synthetic"):
        monkeypatch.setenv("FLIGHT_PROVIDER", name)
        chain = build_provider()
        assert all(p.name in ("google_flights", "serpapi") for p in chain.providers)


def test_best_ranking_pushes_very_long_trips_down():
    from datetime import datetime, timedelta
    from app.flights.search import rank_key
    from app.models import Flight, Leg

    def trip(price, hours, layover_h=0):
        dep = datetime(2026, 12, 9, 8, 0)
        arr = dep + timedelta(hours=hours)
        legs = []
        if layover_h:
            mid = dep + timedelta(hours=2)
            legs = [Leg(origin="DEL", destination="DOH", depart=dep, arrive=mid),
                    Leg(origin="DOH", destination="DUB", depart=mid + timedelta(hours=layover_h), arrive=arr)]
        return Flight(flight_id=str(price), airline="QR", airline_name="Qatar", flight_number="", origin="DEL",
                      destination="DUB", depart=dep, arrive=arr, stops=1 if layover_h else 0,
                      price_aed=price, legs=legs)

    quick, cheap_slow = trip(1900, 14), trip(1714, 39, layover_h=20)
    assert rank_key(quick, "best") < rank_key(cheap_slow, "best")
