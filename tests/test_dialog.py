import json


def test_asks_for_missing_fields_then_searches(assistant):
    assert "from" in assistant.handle("u", "I want to fly to Delhi").text.lower()
    assert "date" in assistant.handle("u", "Abu Dhabi").text.lower()
    reply = assistant.handle("u", "tomorrow")
    assert reply.results and reply.query.origin == "AUH" and reply.query.destination == "DEL"


def test_refinements(assistant):
    first = assistant.handle("u", "Dubai to Mumbai next Friday")
    assert first.results
    evening = assistant.handle("u", "evening instead")
    assert evening.query.time_of_day.value == "evening"
    assert all(17 <= r.flight.depart.hour < 21 for r in evening.results)
    cheaper = assistant.handle("u", "any time")
    floor = min(r.price for r in cheaper.results)
    after = assistant.handle("u", "cheaper")
    assert all(r.price < floor for r in after.results) or "cheapest" in after.text
    nxt = assistant.handle("u", "day after")
    assert str(nxt.query.depart_date) == "2026-12-12"


def test_new_route_starts_fresh(assistant):
    assistant.handle("u", "Dubai to Mumbai next Friday, direct only")
    reply = assistant.handle("u", "Doha to Delhi tomorrow")
    assert reply.query.max_stops is None and reply.query.origin == "DOH"


def test_pick_creates_lead(assistant, tmp_path):
    assistant.handle("+971500000001", "Dubai to Mumbai next Friday")
    reply = assistant.handle("+971500000001", "2")
    assert reply.lead["crm"] == "local" and "every website's price" in reply.text
    assert "contact me" not in reply.text
    record = json.loads((tmp_path / "leads.jsonl").read_text().splitlines()[-1])
    assert record["stage"] == "option_selected" and record["phone"] == "+971500000001"
    assert "Selected:" in record["preferences"]


def test_no_results_suggests_relaxing(assistant):
    reply = assistant.handle("u", "Dubai to Mumbai next Friday under 100 AED, direct, morning")
    assert not reply.results and ("Reply" in reply.text or "couldn't" in reply.text)


def test_gibberish_after_search(assistant):
    assistant.handle("u", "Dubai to Mumbai next Friday")
    assert "didn't get that" in assistant.handle("u", "blah blah").text


def test_checked_bag_note(assistant):
    reply = assistant.handle("u", "Jaipur to Dubai on 5 jan with a checked bag")
    assert reply.query.checked_bags == 1 and "checked bag" in reply.text


def test_airport_codes_are_spelled_out(assistant):
    reply = assistant.handle("u", "Dubai to London 20 dec")
    assert "Dubai (DXB) → London Heathrow (LHR)" in reply.text
    for r in reply.results:
        if r.flight.via:
            assert f"({r.flight.via.split(',')[0].strip()})" in reply.text


def test_total_travel_time_shown(assistant):
    reply = assistant.handle("u", "Delhi to London 20 dec")
    assert all(f"Total trip {r.flight.duration_minutes // 60}h{r.flight.duration_minutes % 60:02d}" in reply.text
               for r in reply.results)


def test_layover_time_shown_separately(assistant):
    from app.models import Flight
    reply = assistant.handle("u", "Delhi to Dublin 9 dec, 1 stop")
    with_legs = [r for r in reply.results if r.flight.stops == 1 and r.flight.layovers]
    assert with_legs
    code, minutes = with_legs[0].flight.layovers[0]
    assert f"Layover {minutes // 60}h{minutes % 60:02d} in" in reply.text and f"({code})" in reply.text


def test_pick_shows_flight_details(assistant):
    from app.flights.details import BookingInfo, Seller
    reply = assistant.handle("u", "Delhi to Dublin 9 dec, 1 stop")
    pick = next(i for i, r in enumerate(reply.results, 1) if r.flight.layovers)
    chosen = reply.results[pick - 1]
    assistant.provider.booking_info = lambda f, cur: BookingInfo(
        sellers=[Seller("EaseMyTrip", 1846, "https://example.test/emt"), Seller("British Airways", 1907)],
        bags="1 free carry-on · 1st checked bag for a fee", price_insight="AED 1,846 is low",
        page_url="https://www.google.com/travel/flights/booking?tfs=x")
    text = assistant.handle("u", str(pick)).text
    assert "Leg 1:" in text and "Leg 2:" in text and "Layover" in text and "in the air" in text
    assert "Cheapest website: *EaseMyTrip, 1,846" in text and "1 free carry-on" in text
    assert "is low" in text and "booking?tfs=x" in text
    assert "fare & refund rules" in text or "check the airline's website" in text
    assert chosen.flight.flight_number.split(" / ")[0] in text


def test_separate_tickets_on_request(assistant):
    from datetime import datetime
    from app.models import Flight

    real_fetch = assistant.provider.fetch

    def fetch(o, d, day, cabin, max_stops=None, bags=0):
        if (o, d) == ("DEL", "DUB"):   # only an expensive one-ticket option
            return [Flight(flight_id="x", airline="AI", airline_name="Air India", flight_number="AI1", origin="DEL",
                           destination="DUB", depart=datetime(2026, 12, 9, 8), arrive=datetime(2026, 12, 9, 20),
                           stops=1, price_aed=5000)]
        if d == "DUB" or o == "DEL":
            return real_fetch(o, d, day, cabin, max_stops, bags)
        return []

    assistant.provider.fetch = fetch
    first = assistant.handle("u", "Delhi to Dublin 9 dec")
    assert "Cheaper with separate tickets" not in first.text          # off by default
    reply = assistant.handle("u", "show separate tickets")
    assert "Cheaper with separate tickets" in reply.text and "Book flight 2" in reply.text
    assert "match(es)" not in reply.text   # no repeat of the normal list
    assert "owes you nothing" in reply.text


def test_separate_tickets_need_a_single_date(assistant):
    assistant.handle("u", "Delhi to Dublin 9 dec +/- 1 day")
    assert "one date at a time" in assistant.handle("u", "separate tickets").text


def test_after_n_days_moves_the_searched_date(assistant):
    assistant.handle("u", "Dubai to Moscow 26 dec")
    assert str(assistant.handle("u", "day after").query.depart_date) == "2026-12-27"
    # Counted from the date asked for (26 Dec), not stacked on earlier shifts.
    assert str(assistant.handle("u", "after 2 days").query.depart_date) == "2026-12-28"
    assert str(assistant.handle("u", "after 4 days").query.depart_date) == "2026-12-30"
    assert str(assistant.handle("u", "2 days earlier").query.depart_date) == "2026-12-24"
    # A new message with a route still counts from today.
    assert str(assistant.handle("u", "Dubai to Mumbai after 2 days").query.depart_date) == "2026-12-08"


def test_misspelled_commands_still_work(assistant):
    from app.dialog import fix_typos
    assert fix_typos("seperate tickets") == "separate tickets"
    assert fix_typos("cheeper") == "cheaper" and fix_typos("evning instead") == "evening instead"
    assert fix_typos("pune to latur") == "pune to latur"      # place names are left alone
    assistant.handle("u", "Delhi to Dublin 9 dec")
    assert "separate tickets" in assistant.handle("u", "seperate tickets").text.lower()


def test_misspelt_month_is_not_read_as_this_month(assistant):
    reply = assistant.handle("m1", "flight from jodhpur to abu dhabi on 9th janaury")
    assert "09 Jan" in reply.text and "Dec" not in reply.text.split("\n")[0]
