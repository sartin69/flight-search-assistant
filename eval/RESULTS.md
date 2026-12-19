# Extraction accuracy

Main set: 40 hand-labelled messages, reference date 2026-12-06 (Sunday). A field counts as correct only if it matches the label exactly, including null when the message does not mention it. Regenerate with `python -m eval.run_eval`.

The *heldout* set (12 messy messages: typos, Hinglish, negations, vague dates) was written after the parser. The *fresh* set (12 messages: flexible and multiple dates, Hinglish, typos) was written before the flexible-date code, so it is the closest to an unseen test, though the code was written knowing it.

| Field | gemini (gemini-3.5-flash-lite) / queries | gemini-raw (gemini-3.5-flash-lite) / queries | rules / queries | gemini (gemini-3.5-flash-lite) / heldout | gemini-raw (gemini-3.5-flash-lite) / heldout | rules / heldout | gemini (gemini-3.5-flash-lite) / fresh | gemini-raw (gemini-3.5-flash-lite) / fresh | rules / fresh | rules / newfeatures |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| origin | 100% | 100% | 100% | 100% | 100% | 92% | 100% | 100% | 92% | 100% |
| destination | 100% | 100% | 100% | 100% | 100% | 92% | 100% | 100% | 92% | 100% |
| depart_date | 100% | 98% | 98% | 92% | 92% | 83% | 100% | 92% | 100% | 100% |
| max_price | 100% | 100% | 100% | 100% | 100% | 100% | 92% | 92% | 100% | 100% |
| currency | 100% | 100% | 100% | 100% | 100% | 100% | 92% | 92% | 100% | 100% |
| time_of_day | 98% | 98% | 100% | 100% | 100% | 83% | 100% | 100% | 100% | 100% |
| max_stops | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| airline | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| cabin | 100% | 98% | 100% | 100% | 92% | 100% | 100% | 92% | 100% | 100% |
| checked_bags | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| flex_days | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| alt_dates | 100% | 98% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| via | n/a | n/a | 100% | n/a | n/a | 100% | n/a | n/a | 100% | 100% |
| **all fields** | **99.8%** | **99.2%** | **99.8%** | **99.3%** | **98.6%** | **96.2%** | **98.6%** | **97.2%** | **98.7%** | **100.0%** |
| **exact match (whole query)** | **98%** | **92%** | **98%** | **92%** | **83%** | **58%** | **92%** | **83%** | **92%** | **100%** |
| messages scored | 40 | 40 | 40 | 12 | 12 | 12 | 12 | 12 | 12 | 15 |

## Misses: gemini / queries

- #39 “Flight from Doha to Delhi on Friday the 18th, late evening”: time_of_day: expected `evening`, got `night`

## Misses: gemini-raw / queries

- #5 “Sharjah to Kochi this weekend”: depart_date: expected `2026-12-12`, got `2026-12-11`; alt_dates: expected `None`, got `['2026-12-12', '2026-12-13']`
- #8 “DXB to LHR dec 22 premium economy”: cabin: expected `premium_economy`, got `None`
- #39 “Flight from Doha to Delhi on Friday the 18th, late evening”: time_of_day: expected `evening`, got `night`

## Misses: rules / queries

- #34 “bangalore to abu dhabi on Christmas, direct flight under 14000 INR”: depart_date: expected `2026-12-25`, got `None`

## Misses: gemini / heldout

- #105 “Abu Dhabi to Kochi around new year, under 1k AED”: depart_date: expected `2027-01-01`, got `2026-12-31`

## Misses: gemini-raw / heldout

- #105 “Abu Dhabi to Kochi around new year, under 1k AED”: depart_date: expected `2027-01-01`, got `2026-12-31`
- #112 “returning to dubai from london on jan 4th, premium eco”: cabin: expected `premium_economy`, got `None`

## Misses: rules / heldout

- #101 “dxb 2 bom fri mrng direct <900”: time_of_day: expected `morning`, got `None`
- #103 “Dubaii to Mumbay next fri”: origin: expected `DXB`, got `None`; destination: expected `BOM`, got `None`
- #105 “Abu Dhabi to Kochi around new year, under 1k AED”: depart_date: expected `2027-01-01`, got `None`
- #107 “Flight from Hyderabad to Dubai leaving before noon on the 14th”: time_of_day: expected `morning`, got `afternoon`
- #111 “DXB-DEL 15.12 nonstop under 2,000 dirhams”: depart_date: expected `2026-12-15`, got `None`

## Misses: gemini / fresh

- #212 “from Muscat to Kathmandu in a week, around 1200 AED”: max_price: expected `None`, got `1200.0`; currency: expected `None`, got `AED`

## Misses: gemini-raw / fresh

- #205 “London to Dubai on 3/2, premium eco please”: depart_date: expected `2027-02-03`, got `2027-03-02`; cabin: expected `premium_economy`, got `None`
- #212 “from Muscat to Kathmandu in a week, around 1200 AED”: max_price: expected `None`, got `1200.0`; currency: expected `None`, got `AED`

## Misses: rules / fresh

- #209 “Riyadh to Mumbay on the 23rd, cheapest, 2 checked bags”: origin: expected `RUH`, got `None`; destination: expected `BOM`, got `None`

## Misses: rules / newfeatures

None.
