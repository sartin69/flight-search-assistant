"""Fallback for routes Google doesn't put in the page straight away.

For small airports (e.g. Jodhpur to Dublin) the results page arrives with an
empty result list and Google's site fills it in a few seconds later. When that
happens, and the hidden browser is switched on (CHEAPEST_SITE_BROWSER=on),
this opens the same public search page, waits for the rows and reads each
row's accessible description, e.g.:

  "From 7080 UAE dirhams. 2 stops flight with Air India and Etihad. Leaves
   Jodhpur Airport at 12:05 PM on Monday, January 11 and arrives at Dublin
   Airport at 6:30 AM on Tuesday, January 12. Total duration 23 hr 55 min.
   Layover (1 of 2) is a 2 hr 45 min layover at Indira Gandhi International
   Airport in New Delhi. ..."

Those rows carry no flight numbers, so their details view has no per-leg
breakdown. Same rules as the cheapest-site lookup: give up on consent or
captcha pages, never try to get past them.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import date, datetime
from typing import Optional

from app.airports import city_index, fold
from app.models import Cabin, Flight

log = logging.getLogger(__name__)

_MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                        "September", "October", "November", "December"], 1)}
_ROW = re.compile(
    r"^From (?P<price>[\d,]+) .*?\. (?:(?P<nonstop>Nonstop)|(?P<stops>\d+) stops?) flight with (?P<airlines>.+?)\. "
    r"Leaves (?P<from>.+?) at (?P<dep>\d{1,2}:\d{2}\s?[AP]M) on \w+, (?P<dep_day>\w+ \d{1,2}) and arrives at "
    r"(?P<to>.+?) at (?P<arr>\d{1,2}:\d{2}\s?[AP]M) on \w+, (?P<arr_day>\w+ \d{1,2})\.")
_LAYOVER = re.compile(r"Layover \(\d+ of \d+\) is a (?:(?P<h>\d+) hr)?\s?(?:(?P<m>\d+) min)? layover at "
                      r"(?P<airport>.+?) in (?P<city>.+?)\.")


def _when(day_text: str, clock: str, ref: date) -> datetime:
    month_name, day = day_text.split()
    month = _MONTHS[month_name]
    year = ref.year + (1 if month < ref.month - 6 else 0)
    return datetime.strptime(f"{year}-{month:02d}-{int(day):02d} {clock.replace(' ', ' ')}", "%Y-%m-%d %I:%M %p")


def _airport_code(airport: str, city: str) -> Optional[str]:
    index = city_index()
    for name in (airport, re.sub(r"\s+(International\s+)?Airport.*$", "", airport), city):
        code = index.get(fold(name))
        if code:
            return code
    return None


def parse_row_label(label: str, origin: str, destination: str, day: date, cabin: Cabin, index: int
                    ) -> Optional[Flight]:
    from app.flights.google import _airline_code
    m = _ROW.match(label.strip())
    if not m:
        return None
    layovers = []
    for lay in _LAYOVER.finditer(label):
        minutes = int(lay["h"] or 0) * 60 + int(lay["m"] or 0)
        code = _airport_code(lay["airport"], lay["city"]) or lay["city"]
        layovers.append((code, minutes))
    names = re.split(r"\.\s*Operated by\b", m["airlines"])[0]   # "Air India and Air France. Operated by HOP!"
    airlines = [a.strip() for a in re.split(r",\s*|\s+and\s+", names) if a.strip()]
    stops = 0 if m["nonstop"] else int(m["stops"])
    return Flight(
        flight_id=f"GB-{origin}{destination}-{day:%Y%m%d}-{index:02d}",
        airline=_airline_code(airlines[0]) if airlines else "??",
        airline_name=" + ".join(airlines) or "Unknown", flight_number="",
        origin=origin, destination=destination,
        depart=_when(m["dep_day"], m["dep"], day), arrive=_when(m["arr_day"], m["arr"], day),
        stops=stops, via=", ".join(c for c, _ in layovers) or None, cabin=cabin,
        price_aed=float(m["price"].replace(",", "")), stated_layovers=layovers,
    )


def fetch_rendered(url: str, origin: str, destination: str, day: date, cabin: Cabin,
                   timeout_s: float = 20) -> list[Flight]:
    """Rows from the fully loaded Google Flights search page, or [] if unreadable.

    Google sometimes leaves a fresh browser with an empty page, so try twice."""
    flights = _fetch_rendered_once(url, origin, destination, day, cabin, timeout_s)
    if not flights:
        log.info("results fallback found no rows, trying once more")
        flights = _fetch_rendered_once(url, origin, destination, day, cabin, timeout_s)
    return flights


def _fetch_rendered_once(url: str, origin: str, destination: str, day: date, cabin: Cabin,
                         timeout_s: float) -> list[Flight]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return []
    from app.flights.cheapest_site import _BLOCKED, _lock
    with _lock, sync_playwright() as pw:
        kwargs = {"executable_path": os.environ["CHROMIUM_PATH"]} if os.getenv("CHROMIUM_PATH") else {}
        browser = pw.chromium.launch(headless=True, **kwargs)
        try:
            page = browser.new_page(locale="en-US")
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_s * 1000)
            if _BLOCKED.search(page.url) or _BLOCKED.search(page.content()[:20000]):
                log.info("results fallback stopped: Google showed a consent or captcha page")
                return []   # a retry wouldn't help, but it also won't get past the page
            try:
                page.locator('[aria-label^="From "]').first.wait_for(timeout=timeout_s * 1000)
                page.wait_for_timeout(1500)   # let the rest of the rows arrive
            except Exception:  # noqa: BLE001 - genuinely no flights, or layout changed
                return []
            labels = page.eval_on_selector_all('[aria-label^="From "]', "els => els.map(e => e.getAttribute('aria-label'))")
        finally:
            browser.close()
    flights, seen = [], set()
    for label in labels:
        if label in seen:
            continue   # every row appears twice in the page
        seen.add(label)
        flight = parse_row_label(label, origin, destination, day, cabin, len(flights))
        if flight:
            flights.append(flight)
    return flights
