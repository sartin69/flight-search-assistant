# What the bot understands, with examples

The bot turns a chat message into a search with up to 10 filters, then searches flights. Two engines read the message:

- **Gemini** (when `LLM_PROVIDER=gemini` and the key works): handles loose, messy language.
- **Offline rule parser** (always available, free): pattern rules. Used when there is no key or Gemini fails.

Examples below assume today is **Sunday 6 Dec 2026**. "Rules" results were produced by running the parser. "Gemini" results come from the [eval run](../eval/RESULTS.md) (Gemini 3.5 Flash-Lite).

## 1. The filters

| Filter | Rule | Example → result |
|---|---|---|
| **From / To** (required) | ~7,600 airports by city, airport name or code. "X to Y", "from X to Y", "to Y from X", "X - Y". Multi-airport cities use the main airport. | "flying to Delhi from Abu Dhabi" → AUH → DEL<br>"Heathrow to Dubai" → LHR → DXB<br>"JFK to LAX" → JFK → LAX<br>"Dubai to Paris" → DXB → CDG |
| **Date** (required) | today, tonight, tomorrow, day after tomorrow; weekday ("Friday" = "next Friday" = first Friday after today); "this weekend" = Saturday; "in 3 days"; "next week" = +7 days; "in 3 days", "after 2 days", "3 days from now"; "next week" = +7 days; "20 Dec", "Dec 20th", "20/12" (day/month), "2026-12-20", "on the 23rd" (this month or next); Hinglish "kal" (tomorrow), "parso" (day after tomorrow). Past dates roll to next year. | "next Friday" → 11 Dec<br>"after 2 days" → 8 Dec<br>"5th jan" → 5 Jan 2027<br>"this weekend" → 12 Dec |
| **Several dates** | "12 jan ± 2 days", "+/- 2 days", "up to 2 days before or after", "flexible by a day" (max ±3); ranges "20-22 dec", "5th to 7th feb", "5th january till 7th january", "30 dec to 2 jan", "5th jan till the 9th"; lists "12, 14 or 16 jan", "friday or saturday"; "any day next week". At most 7 dates; past days are skipped. The bot searches each date and shows the best options across them, each with its date and its own booking link. | "12 jan ± 2 days" → 10–14 Jan<br>"12, 14 or 16 jan" → 3 dates |
| **Budget + currency** | "under / below / max / up to / within / budget / not more than X", "X or less", "15k". AED, INR, USD, EUR, GBP, SAR, QAR, OMR, KWD, BHD (words and symbols ₹ $ £ €). No currency → AED. | "under 900 AED" → ≤ 900 AED<br>"up to 10k INR" → ≤ ₹10,000<br>"under 500 euros" → ≤ €500 (≈ 2,100 AED) |
| **Time of day** | morning 05–12, afternoon 12–17, evening 17–21 ("after work"), night 21–05 ("red-eye", "overnight", "tonight") | "wednesday red-eye" → night<br>"after work" → evening |
| **Stops** | "direct", "non-stop", "no layovers" → 0; "one stop ok" → ≤ 1; "two stops" → ≤ 2 | "no layovers" → direct only |
| **Airline** | Emirates, flydubai, Etihad, Air Arabia, IndiGo, Air India, Air India Express, Qatar Airways | "air india express" → IX only |
| **Leave airlines out** | "no indigo, air india", "not emirates pls", "avoid flydubai or air arabia", "indigo not allowed", "anything but Air India" | Hides every trip with a flight on those airlines, on any leg. "no air india" does not hide Air India Express. Follow-ups add up ("no indigo", then "no air india either") |
| **Cabin** | economy, premium economy, business, first class | "business class" → business |
| **Layover city** | "via Mumbai", "through Delhi", "layover in Mumbai", "Mumbai layover", "stop in Muscat", "Doha stopover", or three cities in a row: "Dubai to Mumbai to Jodhpur" (the middle one is the layover). Only trips that connect in that city are shown (any of its airports counts). If none do, the bot says so and offers separate tickets through that city. | "Dubai to Mumbai to Jodhpur" → DXB → JDH via BOM |
| **Checked bag** | "checked / check-in bag", "with luggage", "20kg" | "with a checkin bag" → 1 bag (reply warns if Google can't confirm the bag fee) |

**Full example:** "Jaipur to Dubai 5th jan below 2000aed with a checkin bag, direct" → JAI → DXB, 5 Jan 2027, ≤ 2,000 AED, direct, 1 checked bag. Both engines get this right.

## 2. Follow-up messages

The bot remembers each person's search, so a follow-up only changes what it mentions.

| You send | What happens |
|---|---|
| "cheaper" | Only flights cheaper than the ones shown, sorted by price. If none: "that's already the cheapest". |
| "faster" | Sorted by journey time |
| "evening instead", "under 700", "on Saturday" | Changes just that filter |
| "earlier" / "later" | Moves the time-of-day band |
| "day after" / "day before" | Every searched date moves by 1 day |
| "after 2 days", "3 days later", "2 days earlier" (as a follow-up) | Counts from the date you asked for: "26 dec" → "day after" → "after 2 days" gives 28 Dec (a new request like "Dubai to Mumbai after 2 days" still counts from today) |
| "till 7th january", "until the 9th", "up to 10 jan" | Searches every day from the date already asked for up to that day (at most 7). "change to 12 jan" still means just 12 Jan. |
| "via Delhi" | Adds a layover city. "any route" removes it; "direct only" replaces it. |
| "any time", "stops are fine", "any airline", "no budget" | Removes that filter ("any airline" also brings back airlines you left out) |
| "Doha to Delhi tomorrow" (a full route, new or the same one again) | Starts a fresh search: filters from the earlier search don't carry over |
| "show filters" or the **Filters** button | Lists the filters in use with tap buttons: − removes one, + adds one (morning/afternoon/evening/night, direct only, business class, checked bag), and *Clear all filters* removes them all. Each tap searches again. Telegram and the browser chat show the buttons. |
| "remove the afternoon filter" | Removes just that filter |
| "clear filters", "drop all filters", "reset filters", "no filters" | Removes every filter (time, stops, layover city, airline, airlines left out, budget, cabin, bags) and searches the same route and date again |
| "1", "option 2", "second one", "book 3" | Picks a flight, saves a lead, sends the booking link |
| "separate tickets", "self transfer" | Also looks for two separate tickets through a hub (one date only) |
| "new search", "reset" | Clears everything |

Every result list ends with the filters in use, e.g. *"Filters applied: afternoon departures (12:00–17:00), direct only"*, so a leftover filter is never hidden.

If something is missing, it asks: "I want to fly to Delhi" → *"Where are you flying from?"* → "Abu Dhabi" → *"What date?"* → "tomorrow" → results. If nothing matches, it says which filter to drop ("Dropping the time of day filter gives 4 options. Reply *any time*").

## Open-ended requests (flight deals)

| You send | What happens |
|---|---|
| "beach weekend from Dubai in February", "anywhere in Europe under 1500 AED", "somewhere warm in january" | Checks 6 fitting places and shows the cheapest trip to each, with the usual price |
| "Dubai to Tokyo in March", "cheapest time to fly Dubai to Delhi" | Checks up to 6 departure dates spread over the period |
| "Dubai to London 5 feb returning 12 feb for 2 adults" | Round-trip prices for both travellers |
| "one way", "3 passengers", "business class", "1 stop max", "no indigo", "under 1200", "flight under 6 hours", "any price" | Changes one limit and keeps the rest |
| "in March", "for 5 days", "mountains instead", "from Delhi" | Changes the dates, the trip length, the idea or the departure city |
| "more", "cheapest first", "shortest first", "show filters", "clear filters" | Next places or dates, another order, the filter panel |
| "2" | Opens that deal, with buttons for other dates and for all flights that day |

Trips are round trip unless you say "one way", and a week long unless you give a length. "Eid" and "Diwali" aren't known dates: the bot says so and looks at the next few weeks.

## 3. Where Gemini helps (rules fail, Gemini gets it right)

| Message | Rules | Gemini |
|---|---|---|
| "Dubaii to Mumbay next fri" (typos) | misses both cities | ✓ |
| "Hyderabad to Dubai before noon on the 14th" | ✗ wrong time band | ✓ morning |
| "dxb 2 bom fri mrng direct <900" | ✗ misses "mrng" | ✓ morning |
| "DXB-DEL 15.12 nonstop" | ✗ no date | ✓ 15 Dec |

Misspelt months next to a day number or after "in / till / from" ("5th febrari", "in febrari", "till janury", "5 aprl") are corrected before either engine reads the message. When a word looks like a month but is too garbled to correct safely ("on the 5th fbrri"), the rules stop overriding the date and Gemini's reading wins.

## 4. Where it fails

**Rules override Gemini where the wording is unambiguous.** A written date ("3/2", "12 jan"), a date list or range, "± N days", a named weekday or "next week", a plain time-of-day word ("tonight", "late evening"; not "before noon"), a layover city, a named cabin ("premium eco"), a currency ("SAR", "€") and a bag count come from the rule parser even when Gemini is on. That fixed Gemini's misses on "premium economy" (3 messages), "3/2" read as 2 March, and "this weekend" read as Friday.

**Remaining misses with Gemini + overrides:** see [Where it still fails, and why](../README.md#where-it-still-fails-and-why) in the README (19 Dec evaluation, 79 messages, current prompt).

**Seen in live checks on 6 Dec (outside the eval):**

| Message | Expected | What happened |
|---|---|---|
| "frm dubaii to bangalor 20 dec" while Gemini was busy (503) | DXB → BLR | rule fallback found only the date, so the bot asked for the route |

**Rule parser only (no key, or Gemini down):** typos ("Mumbay"), holidays ("Christmas", "new year"), "15.12", "before noon".

**Neither engine (no filter exists for it):**

| Message | What happens |
|---|---|
| "Dubai to Mumbai after 6pm friday" | Exact times aren't supported; no time filter applied (use "evening") |
| "Dubai to Mumbai on Lufthansa" | Airlines outside the 8 above are ignored, so all airlines are shown |
| "under 500 yen" | Unsupported currency: budget not applied, and the reply says so |
