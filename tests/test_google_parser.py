"""Google Flights page parser, on a fixture shaped like the real `ds:1` data
(structure observed on a live results page, December 2026)."""
import json
from datetime import date, datetime

from app.flights.google import GoogleFlightsProvider, parse_results_html
from app.models import Cabin


def leg(frm, to, dep, arr, day, arr_day, code, num, name):
    row = [None] * 23
    row[3], row[6], row[8], row[10], row[20], row[21] = frm, to, dep, arr, day, arr_day
    row[22] = [code, num, None, name]
    return row


def item(price, airlines, legs):
    return [[None, airlines, legs], [[None, price]]]


def page(best, other):
    payload = [None] * 8
    payload[2], payload[3] = [best], [other]
    payload[7] = [None, [[], []]]
    return f'<script class="ds:1" nonce="x">AF_initDataCallback({{key: \'ds:1\', data:{json.dumps(payload)}, sideChannel: {{}}}});</script>'


HTML = page(
    best=[item(1115, ["Air India Express"], [leg("JAI", "DXB", [22, 55], [1, 20], [2027, 1, 5], [2027, 1, 6], "IX", "213", "Air India Express")]),
          item(1215, ["Air India Express"], [leg("JAI", "DXB", [13], [15, 25], [2027, 1, 5], [2027, 1, 5], "IX", "209", "Air India Express")])],
    other=[item(1229, ["IndiGo"], [leg("JAI", "HYD", [21], [None, 30], [2027, 1, 5], [2027, 1, 6], "6E", "471", "IndiGo"),
                                   leg("HYD", "DXB", [7, 45], [10], [2027, 1, 6], [2027, 1, 6], "6E", "1465", "IndiGo")]),
           item(None, ["Mystery Air"], [leg("JAI", "DXB", [9], [11], [2027, 1, 5], [2027, 1, 5], "ZZ", "1", "Mystery Air")])],
)


def test_reads_best_and_other_sections_and_skips_missing_price():
    rows = parse_results_html(HTML)
    assert [r["price"] for r in rows] == [1115, 1215, 1229]
    assert rows[0]["best"] and not rows[2]["best"]
    assert rows[1]["legs"][0]["depart"] == datetime(2027, 1, 5, 13, 0)
    assert rows[2]["legs"][0]["arrive"] == datetime(2027, 1, 6, 0, 30)


def test_converts_to_flights():
    rows = parse_results_html(HTML)
    f = GoogleFlightsProvider._convert(rows[2], 2, Cabin.economy, date(2027, 1, 5))
    assert (f.airline, f.flight_number, f.stops, f.via) == ("6E", "6E471 / 6E1465", 1, "HYD")
    direct = GoogleFlightsProvider._convert(rows[0], 0, Cabin.economy, date(2027, 1, 5))
    assert direct.stops == 0 and direct.airline == "IX"
    assert direct.duration_minutes == 235  # 22:55 IST -> 01:20 GST is 3h55, not 2h25


def test_missing_data_script_raises():
    import pytest
    from app.flights.provider import ProviderError
    with pytest.raises(ProviderError):
        parse_results_html("<html>consent</html>")


def test_serpapi_booking_info(monkeypatch):
    from datetime import datetime
    import httpx
    from app.flights.google import SerpApiProvider
    from app.models import Flight, Leg

    search = {"best_flights": [{"flights": [{"flight_number": "BA 136"}, {"flight_number": "BA 834"}],
                                "booking_token": "tok"}],
              "price_insights": {"lowest_price": 1846, "price_level": "low", "typical_price_range": [1900, 3600]}}
    booking = {"booking_options": [
        {"together": {"book_with": "British Airways", "price": 1907, "airline": True,
                      "booking_request": {"url": "https://www.google.com/travel/clk/f", "post_data": "u=a"}}},
        {"together": {"book_with": "EaseMyTrip", "price": 1846, "baggage_prices": ["1 free carry-on",
                      "1st checked bag: 150"], "extensions": ["No refunds"],
                      "booking_request": {"url": "https://www.google.com/travel/clk/f", "post_data": "u=b"}}}]}

    class Resp:
        def __init__(self, body): self.body = body
        def raise_for_status(self): pass
        def json(self): return self.body

    monkeypatch.setattr(httpx, "get", lambda url, params, timeout: Resp(booking if "booking_token" in params else search))
    legs = [Leg(flight_number="BA136", carrier="BA", number="136", origin="DEL", destination="LHR",
                depart=datetime(2026, 12, 9, 7, 30), arrive=datetime(2026, 12, 9, 11, 55)),
            Leg(flight_number="BA834", carrier="BA", number="834", origin="LHR", destination="DUB",
                depart=datetime(2026, 12, 9, 15, 25), arrive=datetime(2026, 12, 9, 16, 55))]
    f = Flight(flight_id="x", airline="BA", airline_name="British Airways", flight_number="BA136 / BA834",
               origin="DEL", destination="DUB", depart=legs[0].depart, arrive=legs[1].arrive, stops=1,
               price_aed=1907, legs=legs)
    info = SerpApiProvider(api_key="test").booking_info(f, "AED")
    cheapest = min(info.sellers, key=lambda s: s.price)
    assert cheapest.name == "EaseMyTrip" and cheapest.url.endswith("?u=b")
    assert info.bags == "1 free carry-on · 1st checked bag: 150" and info.refund == "No refunds"
    assert info.price_insight == "AED 1,846 is low for this trip; it usually costs AED 1,900–3,600"
