from datetime import date

from app.extraction import apply_overrides
from app.extraction.llm import to_query
from app.extraction.rules import extract
from app.models import Cabin, FlightQuery
from tests.conftest import TODAY


def q(text):
    return extract(text, TODAY).query


def test_relative_days():
    assert q("Dubai to Mumbai after 2 days").depart_date == date(2026, 12, 8)
    assert q("Dubai to Mumbai after three days").depart_date == date(2026, 12, 9)
    assert q("mumbai se dubai parso").depart_date == date(2026, 12, 8)
    assert q("Dubai to Delhi on the 23rd").depart_date == date(2026, 12, 23)
    assert q("Dubai to Delhi on the 2nd").depart_date == date(2027, 1, 2)


def test_plus_minus_days():
    for text in ("DXB to COK 12 jan, up to 2 days before or after", "DXB COK 12 jan +/- 2 days",
                 "DXB COK 12 jan, flexible by 2 days"):
        r = q(text)
        assert (r.depart_date, r.flex_days, r.alt_dates) == (date(2027, 1, 12), 2, None), text
        assert len(r.dates()) == 5


def test_lists_and_ranges():
    r = q("Abu Dhabi to Delhi 12, 14 or 16 jan")
    assert r.depart_date == date(2027, 1, 12) and r.alt_dates == [date(2027, 1, 14), date(2027, 1, 16)]
    r = q("sharjah to hyderabad 20-22 dec")
    assert r.dates() == [date(2026, 12, 20), date(2026, 12, 21), date(2026, 12, 22)]
    r = q("Chennai to Singapore 5th to 7th feb")
    assert len(r.dates()) == 3
    r = q("Dubai to Bangkok friday or saturday")
    assert r.dates() == [date(2026, 12, 11), date(2026, 12, 12)]
    assert len(q("Dubai to Mumbai any day next week").dates()) == 7


def test_dates_capped_and_not_in_past():
    r = FlightQuery(depart_date=date(2026, 12, 7), flex_days=3,
                    alt_dates=[date(2026, 12, 20), date(2026, 12, 21)])
    days = r.dates(TODAY)
    assert len(days) <= FlightQuery.MAX_DATES and min(days) >= TODAY


def test_new_date_replaces_flexibility():
    old = FlightQuery(depart_date=date(2027, 1, 12), flex_days=2)
    assert old.merged_with(FlightQuery(depart_date=date(2027, 1, 20))).flex_days is None
    assert old.merged_with(FlightQuery(max_stops=0)).flex_days == 2


def test_rules_override_llm_on_unambiguous_wording():
    msg = "London to Dubai on 12/1, premium eco, under 500 euros"
    llm = to_query({"origin": "LHR", "destination": "DXB", "depart_date": "2027-12-01",
                    "max_price": 500, "currency": "AED", "cabin": None})
    fixed = apply_overrides(llm, extract(msg, TODAY))
    assert fixed.depart_date == date(2027, 1, 12)
    assert fixed.cabin == Cabin.premium_economy and fixed.currency == "EUR"
    assert fixed.origin == "LHR"   # cities stay with the LLM


def test_to_query_tolerates_bad_values():
    r = to_query({"depart_date": "2027-01", "alt_dates": ["2027-01-14", "junk"], "flex_days": 9,
                  "max_stops": "x"})
    assert r.depart_date is None and r.alt_dates == [date(2027, 1, 14)]
    assert r.flex_days is None and r.max_stops is None


def test_negated_airline_and_hindi_words():
    assert q("Bengaluru to Dubai 1 Jan, no Air India").airline is None
    r = q("mumbai se doha parso subah, ek bag")
    assert (r.time_of_day.value, r.checked_bags) == ("morning", 1)


def test_dialog_searches_every_date(assistant):
    reply = assistant.handle("u", "Abu Dhabi to Delhi 12, 14 or 16 jan")
    assert reply.results and "3 dates" in reply.text
    assert {r.flight.depart.date() for r in reply.results} <= {date(2027, 1, d) for d in (12, 14, 16)}
    assert all(r.flight.depart.strftime("%Y-%m-%d") in r.booking_url or "tfs=" in r.booking_url
               for r in reply.results)
    later = assistant.handle("u", "day after")
    assert later.query.dates() == [date(2027, 1, d) for d in (13, 15, 17)]
