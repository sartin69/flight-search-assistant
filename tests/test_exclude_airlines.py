"""Leaving airlines out: "no indigo, air india", "not emirates"."""
from datetime import date, datetime

import pytest

from app.extraction import combine, rules
from app.extraction.llm import to_query
from app.flights.search import flies_with
from app.models import Flight, FlightQuery, Leg
from tests.conftest import TODAY


@pytest.mark.parametrize("message, wanted, excluded", [
    ("no indigo,air india dubai to delhi 5 jan", None, ["6E", "AI"]),
    ("not emirates pls, dubai-london 20 dec", None, ["EK"]),
    ("avoid indigo and air india express", None, ["6E", "IX"]),
    ("no flydubai or air arabia please", None, ["FZ", "G9"]),
    ("dubai to mumbai, indigo not allowed", None, ["6E"]),
    ("anything but air india", None, ["AI"]),
    ("emirates only, not indigo", "EK", ["6E"]),
    ("delhi to dubai on indigo", "6E", None),
    ("no direct flights, emirates", "EK", None),
])
def test_rules_read_excluded_airlines(message, wanted, excluded):
    q = rules.extract(message, TODAY).query
    assert q.airline == wanted and q.exclude_airlines == excluded


def test_rules_beat_gemini_reading_not_emirates_as_emirates():
    gemini = FlightQuery(origin="DXB", destination="LHR", airline="EK")
    q = combine(gemini, "not emirates pls, dubai-london 20 dec", TODAY)
    assert q.airline is None and q.exclude_airlines == ["EK"]


def test_llm_exclusions_are_validated():
    q = to_query({"origin": "DXB", "destination": "DEL", "airline": "6E",
                  "exclude_airlines": ["IndiGo", "air india", "ZZ"]})
    assert q.exclude_airlines == ["6E", "AI"] and q.airline is None


def _flight(airline, name, carriers):
    t = datetime(2027, 1, 5, 8)
    legs = [Leg(origin="DXB", destination="BOM", carrier=c, depart=t, arrive=t) for c in carriers]
    return Flight(flight_id="x", airline=airline, airline_name=name, flight_number="1", origin="DXB",
                  destination="DEL", depart=t, arrive=t, stops=len(legs) - 1, price_aed=500, legs=legs)


def test_any_leg_on_an_excluded_airline_counts():
    assert flies_with(_flight("EK", "Emirates + IndiGo", ["EK", "6E"]), {"6E"})
    assert flies_with(_flight("XX", "Emirates + IndiGo", []), {"6E"})
    assert not flies_with(_flight("IX", "Air India Express", ["IX"]), {"AI"})


def test_search_leaves_the_airlines_out(assistant):
    full = assistant.handle("u", "dubai to delhi on 5th january")
    airlines = {r.flight.airline for r in full.results}
    assert airlines
    gone = sorted(airlines)[0]
    name = {"6E": "indigo", "AI": "air india", "EK": "emirates", "FZ": "flydubai", "IX": "air india express",
            "G9": "air arabia", "EY": "etihad", "QR": "qatar"}.get(gone)
    if name is None:
        pytest.skip("fake provider airline without an alias")
    reply = assistant.handle("u", f"no {name}")
    assert reply.query.exclude_airlines == [gone]
    assert all(not flies_with(r.flight, {gone}) for r in reply.results)
    assert "Filters applied:" in reply.text and "not " in reply.text


def test_exclusions_add_up_and_can_be_removed(assistant):
    assistant.handle("u", "dubai to delhi on 5th january, no indigo")
    assert assistant.handle("u", "no air india either").query.exclude_airlines == ["6E", "AI"]
    assert assistant.handle("u", "remove the excluded airlines filter").query.exclude_airlines is None
    assistant.handle("u", "no indigo")
    assert assistant.handle("u", "any airline").query.exclude_airlines is None


def test_panel_has_a_minus_button_for_exclusions(assistant):
    assistant.handle("u", "dubai to delhi on 5th january, no indigo or air india")
    panel = assistant.handle("u", "show filters")
    labels = [label for row in panel.buttons for label, _ in row]
    assert "− Not IndiGo or Air India" in labels


def test_wanting_an_airline_takes_it_off_the_excluded_list():
    q = FlightQuery(exclude_airlines=["EK", "6E"]).merged_with(FlightQuery(airline="EK"))
    assert q.airline == "EK" and q.exclude_airlines == ["6E"]
