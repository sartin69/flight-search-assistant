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
    assert reply.lead["crm"] == "local" and "Book it here" in reply.text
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
    assert all(f"{r.flight.duration_minutes // 60}h{r.flight.duration_minutes % 60:02d} total" in reply.text
               for r in reply.results)
