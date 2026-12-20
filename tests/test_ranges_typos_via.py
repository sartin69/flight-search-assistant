"""Date ranges ("till 7th january"), month typos ("febrari") and layover cities ("via Mumbai")."""
from datetime import date

import pytest

from app.extraction import Extractor, fix_month_typos, rules, unclear_month_words
from app.extraction.llm import to_query
from app.flights.search import connects_in
from app.models import Flight, FlightQuery, Leg
from tests.conftest import TODAY


def _dates(reply):
    return [d.isoformat() for d in reply.query.dates(TODAY)]


# ---- "till <date>" ----------------------------------------------------------

def test_till_followup_turns_the_date_into_a_range(assistant):
    assistant.handle("u", "dubai to jaipur on 5th january")
    reply = assistant.handle("u", "tell me till 7th january")
    assert _dates(reply) == ["2027-01-05", "2027-01-06", "2027-01-07"]
    assert "3 dates, 05 Jan–07 Jan" in reply.text


@pytest.mark.parametrize("follow_up, last", [
    ("until the 9th", "2027-01-09"),
    ("show me flights till 8 jan", "2027-01-08"),
    ("up to 6th january please", "2027-01-06"),
    ("till 7th janury", "2027-01-07"),
])
def test_till_wordings(assistant, follow_up, last):
    assistant.handle("u", "dubai to jaipur on 5th january")
    dates = _dates(assistant.handle("u", follow_up))
    assert dates[0] == "2027-01-05" and dates[-1] == last


def test_till_is_capped_at_seven_dates(assistant):
    assistant.handle("u", "dubai to jaipur on 5th january")
    dates = _dates(assistant.handle("u", "till 30th january"))
    assert dates == [f"2027-01-{d:02d}" for d in range(5, 12)]


def test_change_to_a_date_is_not_a_range(assistant):
    assistant.handle("u", "dubai to jaipur on 5th january")
    assert _dates(assistant.handle("u", "change to 12 jan")) == ["2027-01-12"]


@pytest.mark.parametrize("message, first, last", [
    ("dubai to jaipur 5th january till 7th january", "2027-01-05", "2027-01-07"),
    ("dubai to jaipur from 5th till 7th january", "2027-01-05", "2027-01-07"),
    ("dubai to delhi 30 dec to 2 jan", "2026-12-30", "2027-01-02"),
    ("jan 5 until jan 8 dubai to delhi", "2027-01-05", "2027-01-08"),
    ("dubai to delhi 5th jan till the 9th", "2027-01-05", "2027-01-09"),
])
def test_ranges_in_one_message(message, first, last):
    q = rules.extract(message, TODAY).query
    dates = q.dates(TODAY)
    assert dates[0].isoformat() == first and dates[-1].isoformat() == last
    assert len(dates) == (dates[-1] - dates[0]).days + 1


def test_time_after_a_date_is_not_a_range():
    q = rules.extract("dubai to delhi 5 jan at 7pm", TODAY).query
    assert q.depart_date == date(2027, 1, 5) and not q.alt_dates


# ---- month typos ------------------------------------------------------------

@pytest.mark.parametrize("typo, month", [
    ("febrari", 2), ("feburary", 2), ("fbruary", 2), ("febraury", 2), ("janury", 1), ("jaunary", 1),
    ("decmber", 12), ("agust", 8), ("septmber", 9), ("octobr", 10), ("novmber", 11), ("aprl", 4),
    ("marhc", 3), ("jully", 7),
])
def test_month_typos_next_to_a_day(typo, month):
    q = rules.extract(fix_month_typos(f"dubai to jaipur 5th {typo}"), TODAY).query
    assert q.depart_date.month == month and q.depart_date.day == 5


@pytest.mark.parametrize("message, fixed", [
    ("dubai to delhi in febrari", "dubai to delhi in february"),
    ("febrari 5 dubai to delhi", "february 5 dubai to delhi"),
    ("5th of febrari", "5th of february"),
])
def test_month_typos_after_a_cue(message, fixed):
    assert fix_month_typos(message) == fixed


@pytest.mark.parametrize("message", ["i marched on", "i will remember", "maybe tomorrow", "mumbai to delhi"])
def test_ordinary_words_are_not_months(message):
    assert fix_month_typos(message) == message
    assert unclear_month_words(message) == []


class _FakeLLM:
    def __init__(self, query):
        self.query = query

    def extract(self, message, today, awaiting=None):
        return self.query


def test_gemini_reads_the_date_when_a_month_typo_is_unclear():
    """'on the 5th fbrri': the rules only see 'on the 5th' (this month). Gemini's 5 Feb must win."""
    ex = Extractor("none")
    ex.llm = _FakeLLM(FlightQuery(origin="DXB", destination="DEL", depart_date=date(2027, 2, 5)))
    query, _ = ex.extract("dubai to delhi on the 5th fbrri", TODAY)
    assert query.depart_date == date(2027, 2, 5)


def test_rules_still_win_on_clear_dates():
    ex = Extractor("none")
    ex.llm = _FakeLLM(FlightQuery(origin="DXB", destination="DEL", depart_date=date(2027, 3, 2)))
    query, _ = ex.extract("dubai to delhi 3/2", TODAY)
    assert query.depart_date == date(2027, 2, 3)


# ---- layover city -----------------------------------------------------------

@pytest.mark.parametrize("message, origin, destination, via", [
    ("dubai to mumbai to jodhpur flights on 5th january", "DXB", "JDH", "BOM"),
    ("dubai - mumbai - jodhpur 5 jan", "DXB", "JDH", "BOM"),
    ("dubai to jaipur flights via mumbai layover on 5th january", "DXB", "JAI", "BOM"),
    ("dubai to jaipur with a layover in mumbai", "DXB", "JAI", "BOM"),
    ("from dubai to jaipur through delhi", "DXB", "JAI", "DEL"),
    ("Dubai to London with a Doha stopover", "DXB", "LHR", "DOH"),
    ("fly to jaipur from dubai via muscat", "DXB", "JAI", "MCT"),
    ("dubai to jaipur, stop in delhi", "DXB", "JAI", "DEL"),
    ("dubai to delhi 12 jan", "DXB", "DEL", None),
])
def test_layover_city_extraction(message, origin, destination, via):
    r = rules.extract(message, TODAY)
    assert (r.query.origin, r.query.destination, r.query.via) == (origin, destination, via)
    assert ("via" in r.explicit) == (via is not None)


def test_llm_via_is_validated():
    q = to_query({"origin": "Dubai", "destination": "Jodhpur", "via": "Mumbai"})
    assert (q.origin, q.destination, q.via) == ("DXB", "JDH", "BOM")
    assert to_query({"origin": "DXB", "destination": "BOM", "via": "BOM"}).via is None


def test_via_search_only_shows_flights_connecting_there(assistant):
    reply = assistant.handle("u", "dubai to jaipur via delhi on 5th january")
    assert reply.query.via == "DEL" and reply.results
    assert "via Delhi (DEL)" in reply.text.splitlines()[0]
    assert all(connects_in(r.flight, "DEL") for r in reply.results)


def test_three_cities_with_no_matching_connection(assistant):
    reply = assistant.handle("u", "dubai to mumbai to jodhpur on 5th january")
    assert reply.query.destination == "JDH" and reply.query.via == "BOM"
    assert "stop in Mumbai (BOM)" in reply.text and "any route" in reply.text
    assert "Through Mumbai (BOM) with separate tickets" in reply.text


def test_any_route_and_direct_only_drop_the_layover_city(assistant):
    assistant.handle("u", "dubai to jaipur via delhi on 5th january")
    assert assistant.handle("u", "any route").query.via is None
    assert assistant.handle("u", "via delhi").query.via == "DEL"
    reply = assistant.handle("u", "direct only")
    assert reply.query.via is None and reply.query.max_stops == 0


def test_via_after_direct_only_allows_stops(assistant):
    assistant.handle("u", "dubai to jaipur on 5th january, direct only")
    reply = assistant.handle("u", "via delhi")
    assert reply.query.via == "DEL" and reply.query.max_stops is None


def test_connects_in_matches_the_whole_city():
    from datetime import datetime
    legs = [Leg(origin="DXB", destination="LGW", depart=datetime(2027, 1, 5, 8), arrive=datetime(2027, 1, 5, 12)),
            Leg(origin="LGW", destination="JFK", depart=datetime(2027, 1, 5, 15), arrive=datetime(2027, 1, 5, 18))]
    f = Flight(flight_id="x", airline="EK", airline_name="Emirates", flight_number="EK1", origin="DXB",
               destination="JFK", depart=legs[0].depart, arrive=legs[1].arrive, stops=1, price_aed=1000, legs=legs)
    assert connects_in(f, "LGW") and connects_in(f, "LHR") and not connects_in(f, "DOH")


# ---- filters: shown, dropped, not carried into a new search ----------------

def test_filters_are_listed_under_the_results(assistant):
    reply = assistant.handle("u", "delhi to jodhpur on 5th january afternoon under 900 aed")
    assert "Filters applied: afternoon departures (12:00–17:00), under 900 AED" in reply.text
    assert "Filters applied" not in assistant.handle("u", "delhi to jodhpur on 5th january").text


def test_restating_the_route_starts_without_old_filters(assistant):
    assistant.handle("u", "delhi to jodhpur on 5th january afternoon direct")
    q = assistant.handle("u", "delhi to jodhpur flights on 11th january").query
    assert q.time_of_day is None and q.max_stops is None and q.depart_date == date(2027, 1, 11)


def test_a_new_date_alone_keeps_the_filters(assistant):
    assistant.handle("u", "delhi to jodhpur on 5th january afternoon")
    reply = assistant.handle("u", "11th january")
    assert reply.query.time_of_day.value == "afternoon" and "Filters applied: afternoon" in reply.text


@pytest.mark.parametrize("command", ["drop all filters", "reset filters", "clear filters", "remove all the filters",
                                     "no filters", "drop all filter please"])
def test_clear_filters_keeps_route_and_date(assistant, command):
    assistant.handle("u", "delhi to jodhpur on 5th january evening direct under 900 aed via mumbai")
    reply = assistant.handle("u", command)
    q = reply.query
    assert (q.origin, q.destination, q.depart_date) == ("DEL", "JDH", date(2027, 1, 5))
    assert (q.time_of_day, q.max_stops, q.max_price, q.via) == (None, None, None, None)
    assert reply.text.startswith("All filters removed") and "Filters applied" not in reply.text


@pytest.mark.parametrize("command, gone, kept", [
    ("remove the afternoon filter", "time_of_day", "max_stops"),
    ("drop the direct filter", "max_stops", "time_of_day"),
])
def test_remove_one_filter(assistant, command, gone, kept):
    assistant.handle("u", "delhi to jodhpur on 5th january afternoon direct")
    q = assistant.handle("u", command).query
    assert getattr(q, gone) is None and getattr(q, kept) is not None


# ---- rate limits get their own message ---------------------------------------

def test_google_unusual_traffic_page_is_a_rate_limit():
    from app.flights.google import parse_results_html
    from app.flights.provider import RateLimited
    page = "<html><body>Our systems have detected unusual traffic from your computer network.</body></html>"
    with pytest.raises(RateLimited):
        parse_results_html(page)


def test_rate_limit_reply_says_why(tmp_path):
    from app.crm.base import LocalCRM
    from app.dialog import RATE_LIMITED, Assistant
    from app.flights.provider import ChainProvider, ProviderError, RateLimited

    class Limited:
        name = "google_flights"

        def fetch(self, *args, **kwargs):
            raise RateLimited("unusual traffic")

    class Down:
        name = "google_flights"

        def fetch(self, *args, **kwargs):
            raise ProviderError("timeout")

    limited = Assistant(Extractor("none"), ChainProvider([Limited()]), LocalCRM(tmp_path / "a.jsonl"),
                        today=lambda: TODAY)
    assert limited.handle("u", "dubai to delhi 12 jan").text == RATE_LIMITED
    down = Assistant(Extractor("none"), ChainProvider([Down()]), LocalCRM(tmp_path / "b.jsonl"), today=lambda: TODAY)
    assert "couldn't reach live flight data" in down.handle("u", "dubai to delhi 12 jan").text


def test_google_verifying_page_is_a_rate_limit():
    from app.flights.google import parse_results_html
    from app.flights.provider import RateLimited
    with pytest.raises(RateLimited):
        parse_results_html("<html><title>Verifying your request...</title></html>")


# ---- tap-to-edit filter panel -----------------------------------------------------

def _labels(reply):
    return [label for row in reply.buttons for label, _ in row]


def test_results_carry_a_filters_button(assistant):
    reply = assistant.handle("u", "delhi to jodhpur on 5th january")
    assert reply.buttons == [[("Filters", "show filters")]]


def test_filter_panel_shows_minus_and_plus(assistant):
    assistant.handle("u", "delhi to jodhpur on 5th january afternoon direct")
    panel = assistant.handle("u", "show filters")
    labels = _labels(panel)
    assert "In use: afternoon departures" in panel.text
    assert "− Afternoon" in labels and "− Direct only" in labels and "Clear all filters" in labels
    assert "+ Morning" in labels and "+ Afternoon" not in labels and "+ Direct only" not in labels


def test_every_panel_button_works(assistant):
    assistant.handle("u", "delhi to jodhpur on 5th january afternoon direct business class with a checked bag "
                          "under 5000 aed on indigo")
    panel = assistant.handle("u", "filters")
    for label, command in [b for row in panel.buttons for b in row]:
        assistant.handle("u", "delhi to jodhpur on 5th january afternoon direct business class with a checked bag "
                              "under 5000 aed on indigo")
        q = assistant.handle("u", command).query
        if label == "− Afternoon":
            assert q.time_of_day is None
        elif label == "− Direct only":
            assert q.max_stops is None
        elif label.startswith("− Under"):
            assert q.max_price is None
        elif label.startswith("− IndiGo"):
            assert q.airline is None
        elif label == "− Business":
            assert q.cabin is None
        elif label.startswith("− 1 checked"):
            assert not q.checked_bags
        elif label == "+ Morning":
            assert q.time_of_day.value == "morning"
        elif label.startswith("Clear all"):
            assert q.time_of_day is None and q.max_stops is None and q.airline is None
    fresh = assistant.handle("u", "delhi to jodhpur on 6th january")
    assert fresh.query.max_stops is None
    for command in ("direct only", "with a checked bag", "business class"):
        q = assistant.handle("u", command).query
    assert q.max_stops == 0 and q.checked_bags == 1 and q.cabin.value == "business"


def test_filter_panel_before_any_search(assistant):
    assert "Search for a flight first" in assistant.handle("u", "show filters").text


def test_month_named_away_from_the_day():
    q = rules.extract(fix_month_typos("Dubai to Kochi in febrari, on the 12th"), TODAY).query
    assert q.depart_date == date(2027, 2, 12)


def test_the_llm_answers_ordinary_messages():
    """Regression: the LLM must be asked for every message, not only ones with a garbled month."""
    ex = Extractor("none")
    ex.llm = _FakeLLM(FlightQuery(origin="DXB", destination="BOM", depart_date=date(2026, 12, 11),
                                  time_of_day="evening"))
    query, _ = ex.extract("dxb 2 bom fri eve", TODAY)
    assert ex.last_used == "llm" and query.time_of_day.value == "evening" and query.destination == "BOM"


def test_eval_combines_like_the_bot():
    from app.extraction import combine
    gemini = FlightQuery(origin="BOM", destination="DXB", depart_date=date(2027, 2, 5))
    assert combine(gemini, "Mumbai to Dubai on 5th febrari", TODAY).depart_date == date(2027, 2, 5)
    gemini = FlightQuery(origin="DXB", destination="COK", depart_date=date(2027, 2, 12))
    assert combine(gemini, "Dubai to Kochi in febrari, on the 12th", TODAY).depart_date == date(2027, 2, 12)


# ---- rule values win over the LLM on clear time words and weekdays (19 Dec eval misses) ----

@pytest.mark.parametrize("message, gemini, field, expected", [
    ("Need to reach Karachi from Dubai by tonight", {"time_of_day": None}, "time_of_day", "night"),
    ("Flight from Doha to Delhi on Friday the 18th, late evening", {"time_of_day": "night"}, "time_of_day", "evening"),
    ("Abu Dhabi to London on Sunday, business", {"depart_date": date(2026, 12, 6)}, "depart_date", date(2026, 12, 13)),
    ("Kochi to Abu Dhabi next week", {"depart_date": date(2026, 12, 11),
                                      "alt_dates": [date(2026, 12, 12), date(2026, 12, 13)]}, "depart_date", date(2026, 12, 13)),
])
def test_rules_fix_known_gemini_misses(message, gemini, field, expected):
    from app.extraction import combine
    q = combine(FlightQuery(**gemini), message, TODAY)
    got = getattr(q, field)
    assert (got.value if hasattr(got, "value") else got) == expected
    if field == "depart_date":
        assert not q.alt_dates


def test_gemini_keeps_judgement_calls():
    """'before noon' needs judgement: the rules read 'noon' as afternoon, so Gemini's morning stays."""
    from app.extraction import combine
    q = combine(FlightQuery(time_of_day="morning"), "Hyderabad to Dubai leaving before noon on the 14th", TODAY)
    assert q.time_of_day.value == "morning"
