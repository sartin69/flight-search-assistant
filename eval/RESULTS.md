# Extraction accuracy

Main set: 40 hand-labelled messages, reference date 2026-12-06 (Sunday). A field counts as correct only if it matches the label exactly, including null when the message does not mention it. Regenerate with `python -m eval.run_eval`.

The *heldout* set (12 messy messages: typos, Hinglish, negations, vague dates) was written after the parser and is never used to tune it.

| Field | gemini (gemini-3.5-flash-lite) / queries | rules / queries | gemini (gemini-3.5-flash-lite) / heldout | rules / heldout |
|---|---:|---:|---:|---:|
| origin | 100% | 100% | 92% | 92% |
| destination | 95% | 100% | 92% | 92% |
| depart_date | 90% | 95% | 92% | 67% |
| max_price | 100% | 100% | 100% | 100% |
| currency | 100% | 100% | 100% | 100% |
| time_of_day | 98% | 100% | 100% | 83% |
| max_stops | 100% | 100% | 100% | 100% |
| airline | 100% | 100% | 100% | 92% |
| cabin | 98% | 100% | 92% | 92% |
| **all fields** | **97.8%** | **99.4%** | **96.3%** | **90.7%** |
| **exact match (whole query)** | **82%** | **95%** | **75%** | **33%** |
| messages scored | 40 | 40 | 12 | 12 |

## Misses: gemini / queries

- #5 “Sharjah to Kochi this weekend”: depart_date: expected `2026-12-12`, got `2026-12-11`
- #8 “DXB to LHR dec 22 premium economy”: cabin: expected `premium_economy`, got `None`
- #13 “Abu Dhabi - Bengaluru next Tuesday, direct, etihad please”: depart_date: expected `2026-12-08`, got `2026-12-15`
- #14 “Need to reach Karachi from Dubai by tonight”: time_of_day: expected `night`, got `None`
- #19 “Kochi to Abu Dhabi next week, air india express, up to 10k INR”: depart_date: expected `2026-12-13`, got `2026-12-14`
- #31 “Abu Dhabi to London on Sunday, business, 1 stop is fine”: destination: expected `LHR`, got `None`; depart_date: expected `2026-12-13`, got `2026-12-06`
- #38 “dubai to london 2 jan, budget £450, direct”: destination: expected `LHR`, got `None`

## Misses: rules / queries

- #34 “bangalore to abu dhabi on Christmas, direct flight under 14000 INR”: depart_date: expected `2026-12-25`, got `None`
- #39 “Flight from Doha to Delhi on Friday the 18th, late evening”: depart_date: expected `2026-12-18`, got `2026-12-11`

## Misses: gemini / heldout

- #105 “Abu Dhabi to Kochi around new year, under 1k AED”: depart_date: expected `2027-01-01`, got `2026-12-31`
- #106 “not emirates pls, dubai-london 20 dec”: destination: expected `LHR`, got `None`
- #112 “returning to dubai from london on jan 4th, premium eco”: origin: expected `LHR`, got `None`; cabin: expected `premium_economy`, got `None`

## Misses: rules / heldout

- #101 “dxb 2 bom fri mrng direct <900”: time_of_day: expected `morning`, got `None`
- #102 “bhai mumbai se dubai kal ki flight chahiye, sasti wali”: depart_date: expected `2026-12-07`, got `None`
- #103 “Dubaii to Mumbay next fri”: origin: expected `DXB`, got `None`; destination: expected `BOM`, got `None`
- #105 “Abu Dhabi to Kochi around new year, under 1k AED”: depart_date: expected `2027-01-01`, got `None`
- #106 “not emirates pls, dubai-london 20 dec”: airline: expected `None`, got `EK`
- #107 “Flight from Hyderabad to Dubai leaving before noon on the 14th”: depart_date: expected `2026-12-14`, got `None`; time_of_day: expected `morning`, got `afternoon`
- #111 “DXB-DEL 15.12 nonstop under 2,000 dirhams”: depart_date: expected `2026-12-15`, got `None`
- #112 “returning to dubai from london on jan 4th, premium eco”: cabin: expected `premium_economy`, got `None`
