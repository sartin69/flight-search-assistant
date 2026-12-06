from datetime import date

from app.extraction.llm import to_query
from app.extraction.rules import extract
from tests.conftest import TODAY


def q(text):
    return extract(text, TODAY).query


def test_flagship_example():
    r = q("Dubai to Mumbai next Friday, under 900 AED, morning, direct only")
    assert (r.origin, r.destination, r.depart_date) == ("DXB", "BOM", date(2026, 12, 11))
    assert (r.max_price, r.currency, r.time_of_day.value, r.max_stops) == (900, "AED", "morning", 0)


def test_from_to_order_reversed():
    r = q("flying to Delhi from Abu Dhabi tomorrow")
    assert (r.origin, r.destination) == ("AUH", "DEL")


def test_fly_dubai_is_not_the_airline():
    r = q("I want to fly Dubai to Bangalore on 24 dec")
    assert r.airline is None and r.origin == "DXB"


def test_passenger_count_is_not_a_budget():
    assert q("Dubai to Mumbai for 2 people on 16 dec").max_price is None


def test_k_suffix_and_rupee_symbol():
    r = q("Delhi to Dubai budget ₹15k")
    assert (r.max_price, r.currency) == (15000, "INR")


def test_single_city_is_unassigned():
    r = extract("Mumbai", TODAY)
    assert r.query.origin is None and r.unassigned_cities == ["BOM"]


def test_past_date_rolls_to_next_year():
    assert q("DXB to BOM on 3 jan").depart_date == date(2027, 1, 3)


def test_llm_output_is_validated():
    r = to_query({"origin": "dxb", "destination": "XXX", "airline": "ZZ", "max_price": 500,
                  "time_of_day": "dusk", "cabin": "business"})
    assert r.origin == "DXB" and r.destination is None and r.airline is None
    assert r.currency == "AED" and r.time_of_day is None and r.cabin.value == "business"


def test_jaipur_and_checked_bag():
    r = q("5th january from jaipur to dubai dxb below 2000aed, include checkin bag, direct flights")
    assert (r.origin, r.destination, r.depart_date) == ("JAI", "DXB", date(2027, 1, 5))
    assert (r.max_price, r.currency, r.max_stops, r.checked_bags) == (2000, "AED", 0, 1)


def test_world_cities():
    cases = {"New York to London next Friday": ("JFK", "LHR"),
             "flights from São Paulo to Lisbon tomorrow": ("GRU", "LIS"),
             "JFK to LAX tomorrow": ("JFK", "LAX"),
             "Cape Town to Johannesburg tomorrow": ("CPT", "JNB"),
             "Dubai to the Maldives on 20 dec": ("DXB", "MLE")}
    for text, route in cases.items():
        r = q(text)
        assert (r.origin, r.destination) == route, text


def test_common_words_are_not_airports():
    r = q("I want a nice cheap flight from Berlin to Rome on friday, page me")
    assert (r.origin, r.destination) == ("BER", "FCO")
    assert extract("any direct flight for one in the evening", TODAY).unassigned_cities == []


def test_llm_places_resolved_through_gazetteer():
    r = to_query({"origin": "London", "destination": "LON"})
    assert (r.origin, r.destination) == ("LHR", "LHR")
    assert to_query({"origin": "São Paulo", "destination": "JAI"}).origin == "GRU"


def test_llm_prompt_stays_small():
    from app.extraction.llm import build_system_prompt
    assert len(build_system_prompt(TODAY, None)) < 4000


def test_llm_city_codes_resolve_to_airports():
    from app.extraction.llm import _metro_codes, resolve_place
    assert resolve_place("REK") == "KEF" and resolve_place("LON") == "LHR"
    assert all(resolve_place(code) for code in _metro_codes())
