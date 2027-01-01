"""Open-ended deal searches, with made-up fares (no network)."""
from datetime import date, datetime, timedelta

import httpx
import pytest

from app.airports import haversine_km
from app.deal_chat import parse
from app.flights import places
from app.flights.deals import DealFinder, DealRequest, SearchDeals, SerpApiDeals
from app.flights.google import parse_usual_range
from app.flights.provider import ProviderError, RateLimited
from app.models import Flight

TODAY = date(2027, 1, 1)


class FakeTrips:
    """A nonstop and a cheaper one-stop flight on every route; usual price 400-900 per traveller."""
    name = "google_flights"

    def __init__(self, fail=()):
        self.calls, self.fail = [], fail

    def fetch(self, *a, **k):
        from tests.fake_flights import FakeFlights
        return FakeFlights().fetch(*a, **k)

    def fetch_trip(self, origin, destination, day, back, cabin, adults, currency, max_stops=None):
        self.calls.append((origin, destination, day, back, adults))
        if self.fail == "all" or destination in self.fail:
            raise RateLimited("slow down")
        price = (300 + haversine_km(origin, destination) / 10 + day.day) * adults
        out = []
        for stops, factor, hours in ((0, 1.3, 4), (1, 1.0, 9)):
            dep = datetime(day.year, day.month, day.day, 9)
            out.append(Flight(flight_id=f"{destination}{day}{stops}", airline="EK" if stops else "6E",
                              airline_name="Emirates" if stops else "IndiGo", flight_number="X1", origin=origin,
                              destination=destination, depart=dep, arrive=dep + timedelta(hours=hours), stops=stops,
                              price_aed=round(price * factor)))
        return out, (400.0 * adults, 900.0 * adults), f"https://www.google.com/travel/flights/search?tfs={destination}{day}"


@pytest.fixture
def trips():
    return FakeTrips()


@pytest.fixture
def bot(tmp_path, trips, monkeypatch):
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    from app.crm.base import LocalCRM
    from app.dialog import Assistant
    from app.extraction import Extractor
    from app.flights.provider import ChainProvider
    return Assistant(Extractor("none"), ChainProvider([trips]), LocalCRM(tmp_path / "l.jsonl"), today=lambda: TODAY)


# ---- which messages are open-ended ------------------------------------------
@pytest.mark.parametrize("message, sentence", [
    ("beach weekend from Dubai in February", "beach weekend in February from Dubai, round trip"),
    ("anywhere in Europe under 1500 AED from dubai in march", "Europe in March from Dubai, round trip, under 1500 AED"),
    ("dubai to anywhere next month", "anywhere next month from Dubai, round trip"),
    ("Dubai to Tokyo in March", "Dubai to Tokyo in March, round trip"),
    ("see the cherry blossoms in Japan, from Dubai for 10 days, 2 people",
     "cherry blossoms in Japan for 10 days from Dubai, round trip, 2 adults"),
    ("dubai to london 5 feb returning 12 feb, business class",
     "Dubai to London 5 Feb returning 12 Feb, round trip, business class"),
    ("city trip from dubai in april flight under 5 hours 1 stop max no indigo",
     None),
    ("any deals from dubai to bali in june, one way", "Dubai to Bali in June, one way"),
])
def test_open_requests_start_a_deal_search(bot, message, sentence):
    bot.handle("u", message)
    deal = bot.sessions["u"].deal
    assert deal is not None
    if sentence:
        assert deal.request.sentence() == sentence


@pytest.mark.parametrize("message", [
    "Dubai to Mumbai next Friday, under 900 AED, morning, direct only", "Dubai to Goa this weekend",
    "Dubai to Delhi 5 jan for holidays", "Dubai to Mumbai 20-22 dec", "dubai to delhi on 12 jan ± 2 days",
    "jaipur to dubai on 5 jan with a checked bag", "flights to delhi", "hi", "Dubai to Mumbai after 2 days"])
def test_exact_requests_stay_with_the_normal_search(bot, trips, message):
    bot.handle("u", message)
    assert bot.sessions["u"].deal is None and trips.calls == []


def test_follow_ups_after_a_normal_search_stay_there(bot, trips):
    bot.handle("u", "Dubai to Mumbai next Friday")
    for message in ("any time", "evening instead", "cheaper", "day after", "under 900", "direct only"):
        bot.handle("u", message)
    assert trips.calls == []


def test_limits_are_read_out_of_the_message():
    c = parse("romantic getaway from Mumbai next month, 3 adults, nonstop, flight under 5 hours, under 20k INR", TODAY).changes
    assert (c["adults"], c["max_stops"], c["max_hours"], c["max_price"], c["currency"]) == (3, 0, 5, 20000, "INR")
    assert c["when"] == "next month" and "romantic" in c["idea"] and c["origin"] == "BOM"


# ---- the conversation ---------------------------------------------------------
def test_asks_where_from_then_shows_deals(bot, trips):
    assert "Where are you flying from?" in bot.handle("u", "beach weekend in february").text
    r = bot.handle("u", "dubai")
    assert r.deals and len(trips.calls) <= 6
    assert all("beach" in places.PLACES[c[1]].themes for c in trips.calls)
    assert all(d.depart.month == 2 and d.depart.weekday() == 4 and (d.return_date - d.depart).days == 2 for d in r.deals)
    assert "I checked" in r.text and "round trip" in r.text


def test_deals_are_marked_and_come_first(bot):
    r = bot.handle("u", "anywhere from dubai in february")
    marked = [bool(d.badge) for d in r.deals]
    assert marked == sorted(marked, reverse=True) and marked[0]
    assert "(below the usual price, usually 400-900 AED)" in r.text
    high = bot.handle("u", "city break in seoul from dubai in february")
    assert not high.deals[0].badge and "None of these is below" in high.text


def test_refining_keeps_the_rest_of_the_request(bot):
    bot.handle("u", "beach weekend from dubai in february")
    for message in ("nonstop only", "one way", "2 passengers", "under 2000", "in march"):
        r = bot.handle("u", message)
    req = bot.sessions["u"].deal.request
    assert (req.idea, req.length, req.when, req.max_stops, req.one_way, req.adults, req.max_price) == (
        "beach", "weekend", "in march", 0, True, 2, 2000)
    assert r.deals and all(d.stops == 0 and d.price <= 2000 and d.return_date is None for d in r.deals)
    assert "for all 2 travellers" in r.text
    bot.handle("u", "any price")
    bot.handle("u", "mountains instead")
    req = bot.sessions["u"].deal.request
    assert req.max_price is None and req.idea == "mountains" and req.adults == 2


def test_a_new_request_drops_old_limits(bot):
    bot.handle("u", "beach weekend from dubai in february under 2000, nonstop")
    bot.handle("u", "ski trip from delhi in march")
    req = bot.sessions["u"].deal.request
    assert (req.origin, req.idea, req.max_price, req.max_stops) == ("DEL", "ski", None, None)


def test_pick_then_other_dates_then_all_flights(bot, trips):
    first = bot.handle("u", "beach weekend from dubai in february").deals[0]
    r = bot.handle("u", "1")
    assert first.link in r.text
    taps = dict(b for row in r.buttons for b in row)
    dates = bot.handle("u", taps["Other dates"])
    assert len({d.depart for d in dates.deals}) == 4 and {d.to_airport for d in dates.deals} == {first.to_airport}
    exact = next(v for k, v in taps.items() if k.startswith("All flights on"))
    normal = bot.handle("u", exact)
    assert normal.results and bot.sessions["u"].deal is None


def test_more_looks_at_other_places(bot, trips):
    a = bot.handle("u", "anywhere in europe from dubai in march")
    b = bot.handle("u", "more")
    assert b.deals and not {d.to_airport for d in a.deals} & {d.to_airport for d in b.deals}
    assert b.deals[0].link in bot.handle("u", str(len(a.deals) + 1)).text


def test_return_trip_and_travellers_on_exact_dates(bot, trips):
    r = bot.handle("u", "dubai to london 5 feb returning 12 feb for 2 adults")
    assert trips.calls == [("DXB", "LHR", date(2027, 2, 5), date(2027, 2, 12), 2)] and len(r.deals) == 2
    trips.calls.clear()
    bot.handle("v", "dubai to london 5 feb for 2 adults")
    assert trips.calls == [("DXB", "LHR", date(2027, 2, 5), None, 2)]


def test_return_added_after_a_normal_search(bot, trips):
    bot.handle("u", "Dubai to Mumbai 5 feb, direct only")
    bot.handle("u", "returning 9 feb")
    assert trips.calls == [("DXB", "BOM", date(2027, 2, 5), date(2027, 2, 9), 1)]
    assert bot.sessions["u"].deal.request.max_stops == 0


def test_month_or_any_time_answers_the_date_question(bot, trips):
    bot.handle("u", "dubai to delhi")
    r = bot.handle("u", "any time")
    assert r.deals and {c[1] for c in trips.calls} == {"DEL"}
    bot.handle("v", "fly from dubai")
    assert bot.handle("v", "anywhere").deals


def test_reset_and_small_talk(bot):
    bot.handle("u", "anywhere from dubai in february")
    assert "didn't get that" in bot.handle("u", "thanks").text
    bot.handle("u", "new search")
    assert bot.sessions["u"].deal is None


def test_filter_panel_buttons_all_work(bot):
    bot.handle("u", "anywhere from dubai in february under 5000, morning, no indigo")
    panel = bot.handle("u", "show filters")
    assert "Passengers: 1" in panel.text and "not IndiGo" in panel.text
    for label, message in (b for row in panel.buttons for b in row):
        assert len(message.encode()) <= 64
        assert "didn't get that" not in bot.handle("u", message).text, label


# ---- honesty when things go wrong -----------------------------------------------
def test_unknown_idea_says_so(bot):
    r = bot.handle("u", "holiday for stamp collectors from dubai")
    assert not r.deals and "don't know which places fit" in r.text


def test_rate_limit_is_reported_and_partial_results_are_kept(bot, trips):
    trips.fail = "all"
    assert "limiting my searches" in bot.handle("u", "beach weekend from dubai in february").text
    assert len(trips.calls) < 6      # stops asking once Google says slow down
    trips.fail = ("BKK",)
    r = bot.handle("v", "anywhere in southeast asia from dubai in february")
    assert "didn't load because Google asked me to slow down" in r.text or "limiting my searches" in r.text


def test_nothing_fits(bot):
    r = bot.handle("u", "anywhere from dubai in february under 50 aed")
    assert not r.deals and "Nothing fits" in r.text and "I checked 6 places" in r.text and "then 6 places" in r.text
    assert "The cheapest over your budget is" in r.text


def test_unclear_dates_are_admitted():
    assert not places.window("during eid", TODAY).understood


# ---- dates and places --------------------------------------------------------
@pytest.mark.parametrize("when, start, end, back", [
    ("in february", (2027, 2, 1), (2027, 2, 28), None), ("5-12 feb", (2027, 2, 5), (2027, 2, 5), (2027, 2, 12)),
    ("leaving 20 dec returning 3 jan", (2027, 12, 20), (2027, 12, 20), (2028, 1, 3)),
    ("this winter", (2027, 1, 2), (2027, 2, 28), None), ("late march", (2027, 3, 21), (2027, 3, 31), None),
    ("next weekend", (2027, 1, 8), (2027, 1, 8), None)])
def test_windows(when, start, end, back):
    w = places.window(when, TODAY)
    assert (w.start, w.end, w.back) == (date(*start), date(*end), back and date(*back))


@pytest.mark.parametrize("length, n", [("weekend", 2), ("long weekend", 3), ("for 5 days", 5), ("for a week", 7),
                                       ("for two weeks", 14), ("3-4 days", 3), (None, 7)])
def test_nights(length, n):
    assert places.nights(length) == n


def test_places_fit_the_idea():
    assert set(places.suggest("cherry blossoms in japan", "DXB", 3)) == {"HND", "KIX", "CTS"}
    assert "AYT" not in places.suggest("beach", "DXB", 2) and "AYT" in places.suggest("beach", "DXB", 7)
    assert all(places.flight_hours("DXB", c) <= 5 for c in places.suggest("city", "DXB", 3, 5))
    assert places.suggest("stamp collectors", "DXB", 3) == []
    assert "DXB" not in places.suggest(None, "DXB", 3)


def test_llm_places_are_checked(trips):
    class LLM:
        model, base_url = "m", "https://llm.test"
        http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={
            "choices": [{"message": {"content": '{"airports": ["KEF", "XXX", "DXB", "tos"]}'}}]})))
    page = SearchDeals(trips, LLM()).fetch(DealRequest(origin="DXB", idea="whale watching", when="in february"), TODAY)
    assert {d.to_airport for d in page.deals} == {"KEF", "TOS"}
    weekend = SearchDeals(trips, LLM()).fetch(DealRequest(origin="DXB", idea="beach", when="in february", length="weekend"), TODAY)
    assert all(places.flight_hours("DXB", d.to_airport) <= 5 for d in weekend.deals) and "MCT" in {d.to_airport for d in weekend.deals}


# ---- sources -------------------------------------------------------------------
def _html(insight):
    import json
    return f'<script class="ds:1" nonce="">AF_initDataCallback({{key: \'ds:1\', data:{json.dumps([None] * 5 + [insight])}, sideChannel: {{}}}});</script>'


def test_usual_range():
    live = [4, [None, 2350], [None, 2015], [None, -335], [None, 1950], [None, 2450], 1]   # DXB-LHR, 1 Jan 2027
    assert parse_usual_range(_html(live)) == (1950, 2450)
    assert parse_usual_range(_html([4, [None, 2350], [None, 2015], [None, 99], [None, 2450], [None, 1950]])) is None
    assert parse_usual_range(_html(None)) is None


def test_serpapi_source(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "secret")
    seen = {}

    def get(url, params, timeout):
        seen.update(params)
        deal = {"name": "Muscat", "country": "Oman", "price": 600, "average_price": 1000, "flight_link": "https://g.test",
                "outbound_date": "2027-02-05", "return_date": "2027-02-07", "stops": 0, "flight_duration": 70,
                "departure_airport_code": "DXB", "arrival_airport_code": "MCT", "airline": "SalamAir"}
        return httpx.Response(200, json={"deals": [deal, {**deal, "price": 900}, {"name": "broken"}]})
    monkeypatch.setattr(httpx, "get", get)
    page = SerpApiDeals().fetch(DealRequest(origin="DXB", idea="beach", when="in february", max_price=700, max_stops=0), TODAY)
    assert [(d.price, d.percent_off, d.badge) for d in page.deals] == [(600, 40, "40% less than usual")]
    assert seen["stops"] == 1 and seen["max_price"] == 700 and "beach in February" in seen["query"]


def test_finder_falls_back_and_caches(trips, monkeypatch):
    class Broken:
        name = "serpapi_deals"
        available = staticmethod(lambda: True)

        def fetch(self, *a):
            raise ProviderError("down")
    finder = DealFinder([Broken(), SearchDeals(trips)])
    req = DealRequest(origin="DXB", idea="beach", when="in february")
    assert finder.find(req, TODAY).source == "google_flights"
    n = len(trips.calls)
    finder.find(req, TODAY)
    assert len(trips.calls) == n


@pytest.mark.parametrize("pages, tries, error", [
    (["<html>odd page</html>", "ok"], 2, None), (["<html>odd</html>"] * 3, 2, ProviderError),
    (["<html>unusual traffic</html>", "ok"], 1, RateLimited),
    (["<html><title>Verifying...</title></html>", "ok"], 1, RateLimited)])
def test_an_odd_page_is_tried_once_more_but_a_block_is_not(monkeypatch, pages, tries, error):
    from app.flights.google import GoogleFlightsProvider
    provider, seen = GoogleFlightsProvider(min_interval_s=0), []
    provider.retry_after_s = 0
    ok = _html([4, [None, 2350], [None, 2015], [None, -335], [None, 1950], [None, 2450]])

    def get(fetch, query):
        seen.append(1)
        page = pages[len(seen) - 1]
        return ok if page == "ok" else page
    monkeypatch.setattr(provider, "_get", get)
    args = ("DXB", "LHR", date(2027, 2, 5), date(2027, 2, 12))
    if error:
        with pytest.raises(error):
            provider.fetch_trip(*args)
    else:
        assert provider.fetch_trip(*args)[1] == (1950, 2450)
    assert len(seen) == tries
