# WhatsApp Flight Search Assistant

Type the flight you want in plain English on WhatsApp, for example *"Dubai to Mumbai next Friday, under 900 AED, morning, direct only"*. The assistant pulls out your requirements, searches flights, applies your filters and replies with the best matches plus links to book them on Google Flights or Skyscanner. You can refine with messages like *"cheaper"*, *"evening instead"* or *"day after"*. When you pick an option it shows that flight's details (each leg, aircraft, layovers, baggage and fare-rule links, and with a SerpApi key the price on every booking website) and saves a lead in a CRM.

> **Scope:** this is a **search and filtering assistant**. It does not take payments or book tickets. Every result links to a real booking site.

## How it works

```mermaid
flowchart LR
    subgraph Users
        TG[Telegram app<br/>@Skyhunt_beta_bot]
        B[Any web browser<br/>no login needed]
    end
    TG -->|message| TGS[Telegram servers]
    TGS -->|webhook + secret header| N
    B -->|public link| N[ngrok tunnel<br/>fixed free domain]
    subgraph Laptop["Windows laptop (auto-starts at logon)"]
        WD[Scheduled task FlightBot<br/>watchdog: restarts bot + ngrok<br/>within 30 s if either stops]
        WD -.-> N
        WD -.-> API
        N --> API[FastAPI app<br/>uvicorn :8000]
        API -->|/webhook/telegram| D
        API -->|/ web chat, /chat| D[Dialog manager<br/>session state, follow-ups,<br/>refinements]
        D --> X{Extractor}
        X --> L[Gemini<br/>JSON output, validated]
        X --> R[Rule parser<br/>regex + gazetteer, typo fixes]
        L --> M[Merge: rule values win<br/>where wording is unambiguous]
        R --> M
        L -. on error .-> R
        M --> S[Search: filter + rank<br/>price, stops, duration, layovers]
        S --> P{Provider chain}
        P --> G[Google Flights page<br/>fetched twice, merged]
        P --> SA[SerpApi<br/>optional key]
        S --> K[Deep links<br/>Google Flights / Skyscanner]
        S -. no live results .-> NB[Links + nearby<br/>bigger airports]
        D -->|pick 1-3| DT[Flight details<br/>legs, baggage, fare rules]
        D -->|pick| C{CRM}
        C --> HS[HubSpot contact + deal]
        C --> LF[Local leads.jsonl]
    end
```

Telegram and the browser chat are the live channels. The code also has WhatsApp webhooks (Twilio sandbox at `/webhook/twilio`, Meta Cloud API at `/webhook/meta`), but they aren't in use: Meta requires business verification, and Twilio's sandbox is trial-only.

1. **Extract.** The message becomes a `FlightQuery` with origin, destination, date (or several: "12 jan ± 2 days", "20-22 dec", "12, 14 or 16 jan"), budget and currency, time of day, stops, airline, cabin and checked bags. Places can be any of about 7,600 airports worldwide, named by city ("São Paulo"), airport ("Heathrow") or code ("JFK"). The default extractor is an offline rule parser that needs no key and no cost. An LLM extractor can be switched on, and the rule parser takes over whenever the LLM call fails.
2. **Ask.** If origin, destination or date is missing, the bot asks one follow-up question at a time.
3. **Search.** The provider chain tries live Google Flights results first, then SerpApi if you've configured a key. **The bot only ever shows live results.** If no live source answers, it says so and never makes up flights. Filters and ranking are the same whichever source answers. With flexible dates it searches each date (up to 7, several at once) and ranks them together. A 3-date and a 5-date search each took about 6 seconds on live Google Flights.
4. **Reply and refine.** The bot sends the top 3 matches and accepts follow-ups: *cheaper*, *faster*, *evening instead*, *earlier/later*, *any time*, *direct only*, *1 stop is fine*, *day after/before*, *no indigo*, *any airline*, *separate tickets*, or a new route. If nothing matches, it says which filter to drop. Results show total trip time and each layover ("Layover 3h30 in London Heathrow (LHR)").
   *Separate tickets* (off by default, one date at a time) also searches origin → hub and hub → destination for up to 3 hubs on the way and shows a pair of separate tickets only when it beats the cheapest normal ticket, with a warning that a missed connection isn't protected.
5. **Details and capture.** Replying `1`-`3` shows that flight: each leg with times, aircraft and legroom, layovers, total trip and time in the air, a link to Google's page for that exact flight (every website's price), the airline's official baggage page (from Google) and fare/refund page (hand-checked list for 8 airlines). With `SERPAPI_API_KEY` set it adds the cheapest website with its link, bags on that fare, refund notes and Google's low/typical/high price check (2 SerpApi searches per pick). It also saves a lead: a HubSpot contact and deal, or a local JSON line if HubSpot isn't set up.

## Flight deals for open-ended requests

Like [Google Flight Deals](https://www.google.com/travel/flights/deals), the bot also takes a request with no fixed destination or date: *"beach weekend from Dubai in February"*, *"anywhere in Europe under 1500 AED in March"*, *"Dubai to Tokyo in March"*, *"Dubai to London 5 Feb returning 12 Feb for 2 adults"*.

1. `app/deal_chat.py` spots these requests and reads the limits: one way or round trip, travellers, cabin, stops, airlines, price, time of day and flight time. Follow-ups such as *nonstop only*, *under 800*, *in March* or *mountains instead* change one thing and keep the rest. Exact one-way searches still go through the normal flow.
2. `app/flights/places.py` turns the idea into places. A built-in list of about 90 places with themes, regions and seasons is combined with airports suggested by the LLM, when Gemini, Groq or another OpenAI-compatible one is configured. Weekends keep to flights of about 5 hours or less, and a budget puts nearby places first.
3. `app/flights/deals.py` looks up live Google Flights prices for 6 places on one date, or for up to 6 dates when the destination is fixed. If nothing fits, it checks the next 6 and shows the cheapest trip over budget. *More* checks further ones. Each price is shown with the usual price range Google gives for that trip, and a fare below that range is marked.

It checks far fewer places and dates than Google does, so it can miss a better fare, and each reply says what it checked. When Google shows its "Verifying" page, the bot stops asking, shows what it has and says so, which can leave a reply with fewer places. Google's own Flight Deals page isn't read, because Google answers the bot's browser with its "unusual traffic" page and the bot doesn't try to get past that. With a `SERPAPI_API_KEY`, the bot uses Google's real Flight Deals results through SerpApi instead (1 search per request).

## Results

Extraction accuracy is measured on four hand-labelled sets, 13 fields per message (the 13th, the layover city, was added on 19 Dec) ([eval/RESULTS.md](eval/RESULTS.md) has the full table and every miss):

- **Main (40):** tidy requests, written alongside the parser.
- **Held-out (12):** messy input (typos, Hinglish, negations, vague dates), written after the parser.
- **Fresh (12):** flexible and multiple dates, Hinglish, a typo. Written *before* the flexible-date code. The code was written knowing these messages, so the set isn't fully blind.
- **New features (15):** date ranges ("5th january till 7th january", "30 dec to 2 jan"), misspelt months ("febrari", "janury", "aprl") and layover cities ("via Delhi", "Dubai to Mumbai to Jodhpur", "with a Mumbai layover"). Written the same day as that code, by the same person, so it checks the features work rather than how well they generalise. Its first run found one real bug ("in febrari, on the 12th" was read as 12 Dec), fixed before the score below.

Whole message exactly right (field accuracy in brackets):

| Extractor | Main (40) | Held-out (12) | Fresh (12) | New features (15) |
|---|---:|---:|---:|---:|
| Rule parser (offline, free) | 98% (99.8%) | 58% (96.2%) | 92% (98.7%) | 100% (100%) |
| Gemini 3.5 Flash-Lite alone | 85% (98.5%) | 83% (98.1%) | 83% (97.4%) | 87% (98.5%) |
| **Gemini + rule overrides (what the bot runs)** | **100% (100%)**\* | **92% (98.7%)** | **92% (98.7%)** | **100% (100%)** |

Measured on 19 Dec, 13 fields, with the current prompt (which also asks for layover cities and date ranges). These are the numbers from one complete run, published as a whole. They aren't the best cell from several runs.

**Gemini varies between runs.** Main and held-out were run twice from scratch with the same prompt. Main went from 37/40 to 36/40 ("next week" was read as a range of dates in the second run only). Held-out went from 10/12 to 11/12 ("not emirates" was read as Emirates in the first run only). So a difference of one message on these small sets is noise. With the earlier, shorter prompt (12 fields), the bot scored 98% / 92% / 92%. The main set has two misses that run didn't have: "by tonight" (no time read) and "on Sunday" said on a Sunday (read as today rather than next Sunday). They appeared in both runs, so they're probably real, though this doesn't show whether the prompt change caused them.

\*Main set re-scored on 20 Dec from the same saved Gemini answers after those fixes (no new Gemini calls): 36/40 became 40/40. The fixes were written with these four misses in view, so expect less than 100% on new wording. Before the fix: 90% (99.0%).

The first run of the new-features set showed 13/15 because of a bug in the evaluation script. It applied rule overrides before fixing month typos, while the bot fixes typos first. The script now calls the bot's own code, and the same cached Gemini answers score 15/15.

What this shows: the rule parser is precise on wording it knows but brittle on typos and slang. Gemini reads messy chat well but slips on conventions: it misses "premium eco", reads "3/2" as 2 March and "this weekend" as Friday. So the bot uses both. Gemini fills every field, and wherever the rules read the wording unambiguously (a written date, a date list or range, ± N days, a named weekday or "next week", a plain time-of-day word, a named cabin, a currency, a bag count, a layover city) the rule value wins. The combination is as good as or better than either engine alone on every set. Three misses remain: "late evening" (read as night), "around new year" (31 Dec instead of 1 Jan) and "around 1200 AED", where Gemini sets a hard budget and the label says not to. That last label is debatable.

All Gemini scores are real LLM answers (64 calls, 0 errors). Timed-out calls are retried and are never replaced by rule-parser output. The "alone" row comes from the same cached answers with overrides switched off (`--no-overrides`).

An earlier version of the prompt pasted all 7,600 airports into every request (~28k tokens). It scored 82% / 75% and hit the free tier's tokens-per-minute limit. Asking Gemini for a code *or* a city name and resolving it locally cut each request to ~400 tokens and fixed every place-name miss ("London" → LHR).

Caveat: the same person wrote the parser and all the labels, so these numbers are optimistic. Some general fixes added with flexible dates ("kal", "on the 14th", "not Emirates") also raised the rule parser's held-out score from 33% to 58%. A truly blind test needs messages written by someone else.

See **[what the bot understands, with examples](docs/what-the-bot-understands.md)** for every supported phrase and the known failure cases.

## Where it still fails, and why

**Understanding the message** (misses from the 19 Dec evaluation, Gemini + rule overrides, current prompt):

| Message | Expected | Bot gives | Why |
|---|---|---|---|
| "Abu Dhabi to Kochi around new year" | 1 Jan | 31 Dec + 1 Jan | "Around" is vague, and no rule covers holidays. |
| "Muscat to Kathmandu in a week, around 1200 AED" | no hard budget | max 1,200 AED | Debatable label: "around" isn't a limit, but the bot only has a maximum price. |

Added on 20 Dec: leaving airlines out. "no indigo, air india" or "not emirates pls" hides every trip with a flight on those airlines (any leg counts). The rule parser decides this, because Gemini sometimes read "not emirates" as wanting Emirates. Gemini's saved answers predate this field, so the Gemini columns show n/a for it.

Fixed on 20 Dec: "by tonight" (no time read), "on Sunday" said on a Sunday (read as today), "late evening" (read as night) and "next week" (read as a range). For a plain time-of-day word, a named weekday or "next week", the rule parser's value now replaces Gemini's, because it follows the labelled convention. Wording that needs judgement, like "before noon", stays with Gemini.

Gemini doesn't give the same answer every time, so on these small sets a score can move by one message between identical runs. Messages written by someone other than the author would probably score lower, because the author wrote both the parser and the labels.

**Not supported at all:** children and infants, multi-city trips, exact times ("after 6pm"), airlines outside the 8 known ones, and currencies without a rate (yen).

**Live flight results:**

- **Connecting routes to small airports vary.** For routes with no direct flight, such as Dubai → Jodhpur, the bot can show a different top 3 than Google's site, and two identical searches a minute apart can differ. Google builds those results in stages and gives automated tools only the first, shorter batch, which changes between requests. Prices on these combinations also move by the minute. The bot fetches twice and merges the lists, and it always links to Google Flights and Skyscanner. It never disguises itself as a person. A SerpApi key returns Google's full list.
- **Google limits rapid searches.** After a few searches close together, Google shows a "Verifying your request" page instead of results. The bot recognises it and asks the user to wait about a minute. Google doesn't publish the limit.
- **Layover-city searches can come back empty.** "Via Mumbai" keeps only trips that stop there. If Google's short list has none, the bot says so and offers separate tickets through that city.
- **Prices can change before booking.** The bot shows what Google listed at search time. The booking site's price is the one that counts.

**Running:** the bot runs on a laptop, so it answers only while the laptop is on, awake and logged in. Telegram keeps messages for up to 24 hours while it's off. Conversations are kept in memory, so a restart forgets them.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env            # optional: everything works without editing it
uvicorn app.main:app --reload
```

Open http://localhost:8000 for a WhatsApp-style web chat, or http://localhost:8000/docs for the API.

```bash
pytest -q                                   # 29 tests, offline
python -m eval.run_eval                     # main set, rule parser
python -m eval.run_eval --set heldout       # held-out set
```

The tests use a fake flight generator (`tests/fake_flights.py`) and the offline parser, so they need no network and give the same results every run. The bot itself can't use the fake generator.

## Configuration

All settings are environment variables. See [.env.example](.env.example).

### Flight data (`FLIGHT_PROVIDER`)

| Value | What it does | Cost / caveats |
|---|---|---|
| `auto` (default) | Google Flights → SerpApi (if key) | Live data only. If both fail, the bot replies that live data is unavailable. |
| `google_flights` | Fetches the public Google Flights results page with [fast-flights](https://pypi.org/project/fast-flights/) and parses it with our own parser, which reads both Google's "top flights" and "other flights" sections and skips rows without a price | Free, no key. **Automated access is against Google's Terms of Service.** Keep it to light personal or demo use. The provider caches results for 15 minutes and starts at most one request per second. It can break when Google changes the page. |
| `serpapi` | Google Flights results through [SerpApi](https://serpapi.com/pricing) | Free plan: 250 searches/month. The cleaner option if you share the bot. With a key set, picking a flight also fetches its booking options (sellers, bags, refund notes, price insight). |

Why not an official flight API? Amadeus closed its free self-service APIs in 2026. Duffel's free test mode only returns a fictional airline. Kaggle flight datasets cover Indian domestic routes without dates, so they can't answer "Dubai to Mumbai next Friday". Skyscanner and Kayak are deliberately not scraped because of their bot protection and terms. They appear only as links.

### Requirement extraction (`LLM_PROVIDER`)

| Value | Notes |
|---|---|
| `none` (default) | Offline rule parser. Free and instant. |
| `groq` | OpenAI-compatible, free tier with no card ([console.groq.com](https://console.groq.com)). Set `GROQ_API_KEY`. Default model `openai/gpt-oss-20b`. |
| `gemini` | Free tier through Google AI Studio. Set `GEMINI_API_KEY`. Default model `gemini-3.5-flash` (3.8 Flash was overloaded and slow on the free tier in Dec 2026). |
| `claude` | Anthropic API with strict JSON-schema output. Set `ANTHROPIC_API_KEY`. |
| `openai` / custom | Any OpenAI-compatible endpoint (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`). |

Free-tier limits change often, so check the provider's console. The LLM only turns text into fields. It never sees flight data, so it can't invent flights or prices, and its output is checked against the airport and airline lists before use.

### WhatsApp (Meta Cloud API, not in use)

Meta now asks for business verification (a registered business's documents) before even the free test number can send messages, so this route is kept in the code but not used.

1. On developers.facebook.com create an app with the WhatsApp use case. **WhatsApp → API Setup** gives a free test number, its **Phone number ID** and a temporary access token. Add your own phone under **To** (up to 5 test recipients).
2. Expose your local server, e.g. `cloudflared tunnel --url http://localhost:8000`.
3. Put `META_ACCESS_TOKEN`, `META_PHONE_NUMBER_ID`, `META_VERIFY_TOKEN` (any phrase) and optionally `META_APP_SECRET` in `.env`, then restart.
4. In **WhatsApp → Configuration → Webhook** set the callback URL to `https://<tunnel>/webhook/meta`, the same verify token, and subscribe to **messages**.

The webhook answers Meta at once and replies through the Graph API in the background, so a slow live search first sends "Searching live flights…". Messages from Meta's test number are free.

### Keep it running (Windows)

`scripts/start-bot.ps1` starts the bot plus an ngrok tunnel on your free, fixed ngrok domain (`NGROK_DOMAIN` in `.env`) and restarts either if it stops; logs go to `data/logs/`. `scripts/install-autostart.ps1` registers it as a scheduled task that runs at every logon. The laptop still has to be on and awake.

What that means in practice:
- **Laptop off or asleep:** Telegram keeps messages for up to 24 hours and the bot answers them when it comes back, so replies are late, not lost. The web chat link doesn't open at all.
- **The watchdog itself isn't watched.** If the PowerShell loop stops, nothing restarts it until the next logon. Run `Start-ScheduledTask -TaskName FlightBot`, or sign out and back in.
- **ngrok's free plan** shows visitors a one-time "You are about to visit…" page; they click *Visit Site* to reach the chat.
- **Why not a cloud server:** it would run 24/7, but Google may be stricter with searches from cloud data centres than from a home connection. That hasn't been tested yet.

### WhatsApp (Twilio sandbox)

1. Create a free Twilio account, then go to **Messaging → Try it out → Send a WhatsApp message** and join the sandbox from your phone (`join <code>`).
2. Expose your local server, for example `ngrok http 8000` or `cloudflared tunnel --url http://localhost:8000`.
3. In the sandbox settings, set **When a message comes in** to `https://<tunnel>/webhook/twilio` (POST).
4. Optional: set `TWILIO_AUTH_TOKEN` and `PUBLIC_WEBHOOK_URL` to reject requests that don't come from Twilio.

Limits: the sandbox is for testing. Each phone must join first, and joins expire after 3 days. The bot only replies inside the 24-hour window that the customer's message opens, so it never needs approved templates. Meta's WhatsApp Cloud API would also work, but it needs a Meta business app and webhook verification.

### CRM (HubSpot)

Without `HUBSPOT_TOKEN`, leads are written to `data/leads.jsonl`. To use HubSpot:

1. Sign up for the free [HubSpot CRM](https://www.hubspot.com/products/crm).
2. Go to **Settings → Integrations → Private Apps → Create**, with scopes `crm.objects.contacts.read/write`, `crm.objects.deals.read/write` and `crm.schemas.deals.write`. Copy the token into `HUBSPOT_TOKEN`.
3. Run `python scripts/setup_hubspot_pipeline.py`. It creates a **Flight Leads** pipeline (New enquiry → Option selected → Contact requested → Booked externally / Lost) and prints the IDs to put in `.env`.

Each lead is a contact, found or created by WhatsApp number, plus a deal in that pipeline. The deal's description holds the route, date, budget, filters and the selected flight link.

## Project layout

```
app/
  main.py               FastAPI: /webhook/twilio, /chat, /extract, /search, web chat
  dialog.py             conversation state, follow-ups, refinements, lead capture
  extraction/rules.py   offline parser
  extraction/llm.py     Groq / Gemini / OpenAI-compatible and Claude extractors
  flights/google.py     Google Flights (fast-flights) and SerpApi providers
  deal_chat.py          open-ended requests: limits, follow-ups, deal replies
  flights/deals.py      deal sources (own search, SerpApi) and the usual-price comparison
  flights/places.py     trip ideas to airports, loose dates to days
  flights/search.py     filtering, ranking, currency conversion, links
  crm/                  local JSONL and HubSpot lead capture
eval/                   labelled queries, runner, RESULTS.md
scripts/                HubSpot pipeline setup
tests/                  pytest suite (offline, fake flights in fake_flights.py)
```

## Limitations

- Currency conversion uses fixed demo rates.
- Return trips and passenger counts work in the deals flow only. They show the cheapest outbound flights with the round-trip price; you choose the return flight on Google. "for 2 people" with a layover city or checked bags is still priced for one adult.
- Sessions are kept in memory, so run a single worker or move them to Redis.
- Airports come from the MIT-licensed [airportsdata](https://pypi.org/project/airportsdata/) package: about 7,600 airports worldwide with IATA codes, searchable by city name, airport name or code. When a city has several airports, the main one is picked from a curated list (London → LHR, New York → JFK) or by name. One-word city names that are also English words, such as Nice, Page or Orange, are only matched when capitalised or after "from" or "to".
- Checked bags: the request is passed to Google Flights, but Google doesn't show bag fees for every airline. When it can't confirm, the reply tells the user to check the airline's fare options.
- **Routes to or from small airports with no direct flight** (e.g. Dubai → Jodhpur) can show a different top 3 than Google's own site, and the list can change between two identical searches. Google builds these results in stages: the page the bot reads holds only the first batch of airline combinations, which varies from request to request, and Google shows automated tools a shorter list than it shows people (a real headless browser got the same cut-down list). Prices on these combinations also move by the minute. The bot softens this by fetching twice and merging the lists, and for small airports it always includes the full Google Flights and Skyscanner links. It does not try to disguise itself as a person. The reliable fix is a `SERPAPI_API_KEY`, which returns Google's full result list through a licensed API. Big routes with direct flights (Dubai → Delhi) are stable.
