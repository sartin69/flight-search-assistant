"""Source of truth for eval/queries.jsonl. Reference date: Sunday 2026-12-06.

Labels were written by hand from the message text, before running either
extractor. Run `python eval/build_queries.py` to regenerate the JSONL."""
import json
from pathlib import Path

N = None
F = ["origin", "destination", "depart_date", "max_price", "currency", "time_of_day", "max_stops", "airline", "cabin"]
CASES = [
    # message, origin, dest, date, price, cur, tod, stops, airline, cabin
    ("Dubai to Mumbai next Friday, under 900 AED, morning, direct only", "DXB", "BOM", "2026-12-11", 900, "AED", "morning", 0, N, N),
    ("need a flight from bangalore to dubai on 20th dec, business class on emirates", "BLR", "DXB", "2026-12-20", N, N, N, N, "EK", "business"),
    ("cheapest flydubai DXB-BOM tomorrow evening, 1 stop max", "DXB", "BOM", "2026-12-07", N, N, "evening", 1, "FZ", N),
    ("flying to Delhi from Abu Dhabi 12/1, budget ₹15k, red-eye is fine", "AUH", "DEL", "2027-01-12", 15000, "INR", "night", N, N, N),
    ("Sharjah to Kochi this weekend", "SHJ", "COK", "2026-12-12", N, N, N, N, N, N),
    ("Any direct flights Mumbai to Dubai on Thursday afternoon?", "BOM", "DXB", "2026-12-10", N, N, "afternoon", 0, N, N),
    ("I want to go from Hyderabad to Abu Dhabi on 3 January, max 1200 dirhams", "HYD", "AUH", "2027-01-03", 1200, "AED", N, N, N, N),
    ("DXB to LHR dec 22 premium economy", "DXB", "LHR", "2026-12-22", N, N, N, N, N, "premium_economy"),
    ("Doha to Chennai tomorrow morning non-stop", "DOH", "MAA", "2026-12-07", N, N, "morning", 0, N, N),
    ("looking for a cheap flight dubai to calicut in 3 days", "DXB", "CCJ", "2026-12-09", N, N, N, N, N, N),
    ("Delhi to Dubai Monday, IndiGo, under 12000 rupees", "DEL", "DXB", "2026-12-07", 12000, "INR", N, N, "6E", N),
    ("from muscat to mumbai on 2026-12-28 evening", "MCT", "BOM", "2026-12-28", N, N, "evening", N, N, N),
    ("Abu Dhabi - Bengaluru next Tuesday, direct, etihad please", "AUH", "BLR", "2026-12-08", N, N, N, 0, "EY", N),
    ("Need to reach Karachi from Dubai by tonight", "DXB", "KHI", "2026-12-06", N, N, "night", N, N, N),
    ("riyadh to hyderabad day after tomorrow, economy, below 800 SAR", "RUH", "HYD", "2026-12-08", 800, "SAR", N, N, N, "economy"),
    ("Mumbai → Doha on Dec 15th, Qatar Airways business", "BOM", "DOH", "2026-12-15", N, N, N, N, "QR", "business"),
    ("dubai to delhi friday morning max AED 700 nonstop air india", "DXB", "DEL", "2026-12-11", 700, "AED", "morning", 0, "AI", N),
    ("Can you find me something from Chennai to Sharjah on 19/12?", "MAA", "SHJ", "2026-12-19", N, N, N, N, N, N),
    ("Kochi to Abu Dhabi next week, air india express, up to 10k INR", "COK", "AUH", "2026-12-13", 10000, "INR", N, N, "IX", N),
    ("London to Dubai 5th Jan first class", "LHR", "DXB", "2027-01-05", N, N, N, N, N, "first"),
    ("Flights to Mumbai from Dubai on Saturday under $250", "DXB", "BOM", "2026-12-12", 250, "USD", N, N, N, N),
    ("DXB BOM 18 dec", "DXB", "BOM", "2026-12-18", N, N, N, N, N, N),
    ("bombay to dubai wednesday night flight, no layovers", "BOM", "DXB", "2026-12-09", N, N, "night", 0, N, N),
    ("Want to fly Dubai to Bangalore on 24 December after work, one stop ok", "DXB", "BLR", "2026-12-24", N, N, "evening", 1, N, N),
    ("auh to doh tomorrow, budget 600", "AUH", "DOH", "2026-12-07", 600, "AED", N, N, N, N),
    ("I'm in Delhi, need to get to Riyadh on the 30th of December", "DEL", "RUH", "2026-12-30", N, N, N, N, N, N),
    ("Mumbai to Dubai", "BOM", "DXB", N, N, N, N, N, N, N),
    ("Dubai to Chennai next friday early morning, emirates only, not more than 1500 AED", "DXB", "MAA", "2026-12-11", 1500, "AED", "morning", N, "EK", N),
    ("Sharjah → Hyderabad Jan 10 Air Arabia direct", "SHJ", "HYD", "2027-01-10", N, N, N, 0, "G9", N),
    ("going home to cochin from dubai on 21 dec, cheapest possible", "DXB", "COK", "2026-12-21", N, N, N, N, N, N),
    ("Abu Dhabi to London on Sunday, business, 1 stop is fine", "AUH", "LHR", "2026-12-13", N, N, N, 1, N, "business"),
    ("Delhi Dubai thursday evening under 9000 rs", "DEL", "DXB", "2026-12-10", 9000, "INR", "evening", N, N, N),
    ("Hi, I need a ticket from Dubai to Doha in 2 days, afternoon if possible", "DXB", "DOH", "2026-12-08", N, N, "afternoon", N, N, N),
    ("bangalore to abu dhabi on Christmas, direct flight under 14000 INR", "BLR", "AUH", "2026-12-25", 14000, "INR", N, 0, N, N),
    ("Dubai to Mumbai for 2 people on 16 dec", "DXB", "BOM", "2026-12-16", N, N, N, N, N, N),
    ("From Kozhikode to Dubai, Monday, indigo, morning", "CCJ", "DXB", "2026-12-07", N, N, "morning", N, "6E", N),
    ("Muscat-Dubai tomorrow 400 AED max", "MCT", "DXB", "2026-12-07", 400, "AED", N, N, N, N),
    ("dubai to london 2 jan, budget £450, direct", "DXB", "LHR", "2027-01-02", 450, "GBP", N, 0, N, N),
    ("Flight from Doha to Delhi on Friday the 18th, late evening", "DOH", "DEL", "2026-12-18", N, N, "evening", N, N, N),
    ("Karachi to Dubai this Thursday, flydubai, under 1000 dhs, morning", "KHI", "DXB", "2026-12-10", 1000, "AED", "morning", N, "FZ", N),
]
out = Path(__file__).with_name("queries.jsonl")
with out.open("w", encoding="utf-8") as fh:
    for i, row in enumerate(CASES, 1):
        fh.write(json.dumps({"id": i, "message": row[0], "expected": dict(zip(F, row[1:]))}, ensure_ascii=False) + "\n")
print(f"wrote {len(CASES)} cases to {out}")
