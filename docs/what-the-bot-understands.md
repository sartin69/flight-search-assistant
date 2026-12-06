# What the bot understands, with examples

The bot turns a chat message into a search with up to 10 filters, then searches flights. Two engines read the message:

- **Gemini** (when `LLM_PROVIDER=gemini` and the key works): handles loose, messy language.
- **Offline rule parser** (always available, free): pattern rules. Used when there is no key or Gemini fails.

Examples below assume today is **Sunday 6 Dec 2026**. "Rules" results were produced by running the parser. "Gemini" results come from the [eval run](../eval/RESULTS.md) (Gemini 3.5 Flash-Lite).

## 1. The filters

| Filter | Rule | Example → result |
|---|---|---|
| **From / To** (required) | ~7,600 airports by city, airport name or code. "X to Y", "from X to Y", "to Y from X", "X - Y". Multi-airport cities use the main airport. | "flying to Delhi from Abu Dhabi" → AUH → DEL<br>"Heathrow to Dubai" → LHR → DXB<br>"JFK to LAX" → JFK → LAX<br>"Dubai to Paris" → DXB → CDG |
| **Date** (required) | today, tonight, tomorrow, day after tomorrow; weekday ("Friday" = "next Friday" = first Friday after today); "this weekend" = Saturday; "in 3 days"; "next week" = +7 days; "20 Dec", "Dec 20th", "20/12" (day/month), "2026-12-20". Past dates roll to next year. | "next Friday" → 11 Dec<br>"in 3 days" → 9 Dec<br>"5th jan" → 5 Jan 2027<br>"this weekend" → 12 Dec |
| **Budget + currency** | "under / below / max / up to / within / budget / not more than X", "X or less", "15k". AED, INR, USD, EUR, GBP, SAR, QAR, OMR, KWD, BHD (words and symbols ₹ $ £ €). No currency → AED. | "under 900 AED" → ≤ 900 AED<br>"up to 10k INR" → ≤ ₹10,000<br>"under 500 euros" → ≤ €500 (≈ 2,100 AED) |
| **Time of day** | morning 05–12, afternoon 12–17, evening 17–21 ("after work"), night 21–05 ("red-eye", "overnight", "tonight") | "wednesday red-eye" → night<br>"after work" → evening |
| **Stops** | "direct", "non-stop", "no layovers" → 0; "one stop ok" → ≤ 1; "two stops" → ≤ 2 | "no layovers" → direct only |
| **Airline** | Emirates, flydubai, Etihad, Air Arabia, IndiGo, Air India, Air India Express, Qatar Airways | "air india express" → IX only |
| **Cabin** | economy, premium economy, business, first class | "business class" → business |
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
| "day after" / "day before" | Date ± 1 |
| "any time", "stops are fine", "any airline", "no budget" | Removes that filter |
| "Doha to Delhi tomorrow" (a new route) | Starts a fresh search |
| "1", "option 2", "second one", "book 3" | Picks a flight, saves a lead, sends the booking link |
| "contact me", "call me", "agent" | Saves a lead for a callback |
| "new search", "reset" | Clears everything |

If something is missing, it asks: "I want to fly to Delhi" → *"Where are you flying from?"* → "Abu Dhabi" → *"What date?"* → "tomorrow" → results. If nothing matches, it says which filter to drop ("Dropping the time of day filter gives 4 options. Reply *any time*").

## 3. Where Gemini helps (rules fail, Gemini gets it right)

| Message | Rules | Gemini |
|---|---|---|
| "bhai mumbai se dubai kal ki flight chahiye" (Hinglish) | route only, misses "kal" (tomorrow) | ✓ BOM → DXB, 7 Dec |
| "Dubaii to Mumbay next fri" (typos) | misses both cities | ✓ |
| "not emirates pls, dubai-london 20 dec" | ✗ picks Emirates | ✓ no airline filter |
| "Hyderabad to Dubai before noon on the 14th" | ✗ no date, wrong time band | ✓ 14 Dec, morning |
| "DXB-DEL 15.12 nonstop" | ✗ no date | ✓ 15 Dec |

## 4. Where it fails

**Gemini's remaining misses (6 of 468 fields in the eval):**

| Message | Expected | Gemini gave |
|---|---|---|
| "DXB to LHR dec 22 premium economy" | premium economy | blank |
| "…from london on jan 4th, premium eco" | premium economy | blank |
| "Sharjah to Kochi this weekend" | Sat 12 Dec | Fri 11 Dec |
| "Abu Dhabi to Kochi around new year" | 1 Jan | 31 Dec |
| "Need to reach Karachi from Dubai by tonight" | night | blank |
| "…Friday the 18th, late evening" | evening | night |

**Seen in live checks on 6 Dec (outside the eval):**

| Message | Expected | Gemini gave |
|---|---|---|
| "New York to Paris on 12/1" | 12 Jan (day/month) | 1 Dec 2027 |
| "somewhere warm in january" | (no destination) | a month, not a date; the bot asks where you're flying from |
| "frm dubaii to bangalor 20 dec" while Gemini was busy (503) | DXB → BLR | rule fallback found only the date, so the bot asked for the route |

**Rule parser only:** typos, Hinglish words for dates ("kal"), holidays ("Christmas", "new year"), "the 14th" without a month, "15.12", "before noon", negations ("not Emirates" → Emirates).

**Neither engine (no filter exists for it):**

| Message | What happens |
|---|---|
| "dubai to london and back, 2 adults" | Searches one-way for 1 adult; return and passengers ignored |
| "Dubai to Mumbai after 6pm friday" | Exact times aren't supported; no time filter applied (use "evening") |
| "Dubai to Mumbai on Lufthansa" | Airlines outside the 8 above are ignored, so all airlines are shown |
| "any day next week, cheapest" | One date only; picks a single day |
| "under 500 yen" | Unsupported currency: budget not applied, and the reply says so |

Return trips, passenger count and excluding an airline are the most useful features to add next.
