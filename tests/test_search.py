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


def test_google_booking_url_matches_googles_own():
    from datetime import datetime
    from app.flights.links import google_booking_url
    from app.models import Flight, Leg
    legs = [Leg(flight_number="BA136", carrier="BA", number="136", origin="DEL", destination="LHR",
                depart=datetime(2026, 12, 9, 7, 30), arrive=datetime(2026, 12, 9, 11, 55)),
            Leg(flight_number="BA834", carrier="BA", number="834", origin="LHR", destination="DUB",
                depart=datetime(2026, 12, 9, 15, 25), arrive=datetime(2026, 12, 9, 16, 55))]
    f = Flight(flight_id="x", airline="BA", airline_name="British Airways", flight_number="BA136 / BA834",
               origin="DEL", destination="DUB", depart=legs[0].depart, arrive=legs[1].arrive, stops=1,
               price_aed=1907, legs=legs)
    # The tfs Google itself opened for this flight (captured in the browser on 6 Dec 2026).
    assert google_booking_url(f) == (
        "https://www.google.com/travel/flights/booking?tfs=CBwQAhpgEgoyMDI2LTEyLTA5Ih8KA0RFTBIKMjAyNi0xMi0wORoDTEhSKgJC"
        "QTIDMTM2Ih8KA0xIUhIKMjAyNi0xMi0wORoDRFVCKgJCQTIDODM0agcIARIDREVMcgcIARIDRFVCQAFIAXABggELCP___________wGYAQI"
        "&hl=en-US&curr=AED")


def test_cheap_one_stop_on_short_route_is_not_pushed_last():
    # Dubai-Delhi 24 Dec: 744 AED 10h50 one-stop vs 3h40 directs up to 2,565 AED.
    from datetime import datetime, timedelta
    from app.models import Flight

    class Fixed:
        name = "fixed"

        def fetch(self, *a, **k):
            dep = datetime(2026, 12, 24, 9, 0)
            mk = lambda fid, price, mins, stops: Flight(  # noqa: E731
                flight_id=fid, airline="IX", airline_name="x", flight_number="", origin="DXB",
                destination="DEL", depart=dep, arrive=dep + timedelta(minutes=mins), stops=stops, price_aed=price)
            return [mk("ix", 744, 650, 1), mk("ek1", 2175, 220, 0), mk("ek2", 2565, 220, 0),
                    mk("6e", 1257, 220, 0)]

    q = FlightQuery(origin="DXB", destination="DEL", depart_date=date(2026, 12, 24))
    results, _ = search(Fixed(), q, limit=4, today=date(2026, 12, 6))
    order = [r.flight.flight_id for r in results]
    assert order.index("ix") < order.index("ek1")


def test_two_looks_merge_and_keep_lower_price():
    from datetime import datetime
    from app.flights.google import merge_rows
    leg = lambda n: {"number": n, "depart": datetime(2026, 12, 24, 9, 55)}  # noqa: E731
    first = [{"price": 986.0, "legs": [leg("6E1482")]}, {"price": 800.0, "legs": [leg("IX226")]}]
    second = [{"price": 691.0, "legs": [leg("IX108")]}, {"price": 744.0, "legs": [leg("IX226")]}]
    merged = {r["legs"][0]["number"]: r["price"] for r in merge_rows(first, second)}
    assert merged == {"6E1482": 986.0, "IX226": 744.0, "IX108": 691.0}


def test_single_date_search_asks_for_a_second_look():
    from app.flights.provider import THOROUGH
    seen = []

    class Spy:
        name = "spy"

        def fetch(self, *a, **k):
            seen.append(THOROUGH.get())
            return []

    search(Spy(), FlightQuery(origin="DXB", destination="DEL", depart_date=date(2026, 12, 24)),
           today=date(2026, 12, 6))
    search(Spy(), FlightQuery(origin="DXB", destination="DEL", depart_date=date(2026, 12, 24), flex_days=1),
           today=date(2026, 12, 6))
    assert seen[0] is True and not any(seen[1:])
