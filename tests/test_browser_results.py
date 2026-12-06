from datetime import date, datetime

from app.flights.browser_results import parse_row_label
from app.models import Cabin

LABEL = ("From 7080 UAE dirhams. 2 stops flight with Air India and Etihad. Leaves Jodhpur Airport at 12:05 PM on "
         "Monday, January 11 and arrives at Dublin Airport at 6:30 AM on Tuesday, January 12. Total duration 23 hr "
         "55 min.  Layover (1 of 2) is a 2 hr 45 min layover at Indira Gandhi International Airport in New Delhi. "
         "Layover (2 of 2) is a 7 hr 15 min layover at Zayed International Airport in Abu Dhabi. Select flight")


def test_parses_googles_row_description():
    f = parse_row_label(LABEL, "JDH", "DUB", date(2027, 1, 11), Cabin.economy, 0)
    assert f.price_aed == 7080 and f.stops == 2 and f.airline_name == "Air India + Etihad"
    assert f.depart == datetime(2027, 1, 11, 12, 5) and f.arrive == datetime(2027, 1, 12, 6, 30)
    assert f.layovers == [("DEL", 165), ("AUH", 435)]
    assert f.duration_minutes == 23 * 60 + 55     # matches Google's stated total


def test_nonstop_and_year_rollover():
    label = ("From 1,215 UAE dirhams. Nonstop flight with Emirates. Leaves Dubai International Airport at 11:30 PM "
             "on Thursday, December 31 and arrives at Chhatrapati Shivaji Maharaj International Airport Mumbai at "
             "4:05 AM on Friday, January 1. Total duration 3 hr 5 min. Select flight")
    f = parse_row_label(label, "DXB", "BOM", date(2026, 12, 31), Cabin.economy, 0)
    assert f.stops == 0 and f.price_aed == 1215 and f.arrive == datetime(2027, 1, 1, 4, 5)


def test_short_list_note_only_for_browser_rows():
    from app.dialog import Assistant
    from app.flights.search import FlightResult
    from app.models import FlightQuery
    f = parse_row_label(LABEL, "JDH", "DUB", date(2027, 1, 11), Cabin.economy, 0)
    q = FlightQuery(origin="JDH", destination="DUB", depart_date=date(2027, 1, 11))
    r = FlightResult(flight=f, price=f.price_aed, currency="AED", booking_url="https://example.test")
    assert "short list" in Assistant._format(q, [r], 1, "google_flights")
    r.flight = f.model_copy(update={"flight_id": "G-JDHDUB-1"})
    assert "short list" not in Assistant._format(q, [r], 1, "google_flights")
