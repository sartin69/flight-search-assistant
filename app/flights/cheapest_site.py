"""Optional: find the cheapest booking website for one flight with a hidden browser.

When you pick a flight, this opens Google's page for that exact flight (the
same page the "every website's price" link opens), reads the "Book with ..."
list, and returns the cheapest site with the link its Continue button opens.

It is the same kind of unofficial, light personal use as the search itself.
If Google shows a consent page, a captcha or an unexpected layout, it gives up
and returns None: the reply then just has the comparison link. It never tries
to get past a captcha.

Needs `pip install playwright` and `python -m playwright install chromium`.
Switch it on with CHEAPEST_SITE_BROWSER=on.
"""
from __future__ import annotations

import logging
import os
import re
import threading
from typing import Optional

from app.flights.details import BookingInfo, Seller
from app.flights.links import google_booking_url

log = logging.getLogger(__name__)

# Reads every seller row. Google labels each Continue button
# "Continue to book with <site> for <amount> <currency words> ...", which is the
# most stable thing on the page. Rows without their own Continue (an airline row
# that expands into fares) are read from the row's name and price elements.
_READ_ROWS = r"""
() => {
  const rows = [];
  const seen = new Set();
  const buttons = [...document.querySelectorAll('button[aria-label^="Continue to book with"]')];
  buttons.forEach((btn, i) => {
    const m = btn.getAttribute('aria-label').match(/^Continue to book with (.+?) for ([\d,.]+) /);
    if (!m) return;
    const raw = m[1].trim();
    const name = raw.replace(/ airline$/i, '');   // "Etihad airline" -> "Etihad"
    rows.push({name, price: Number(m[2].replace(/,/g, '')), button: i, airline: name !== raw});
    seen.add(name);
  });
  for (const label of document.querySelectorAll('.ogfYpf')) {
    const text = (label.childNodes[0] && label.childNodes[0].textContent || label.textContent || '').trim();
    if (!/^Book with /.test(text)) continue;
    const name = text.replace(/^Book with /, '').replace(/Airline$/, '').trim();
    const row = label.closest('.GQfMl') || label.parentElement;
    const priceEl = row && row.querySelector('span[aria-label][role="text"]');
    const num = priceEl && (priceEl.getAttribute('aria-label').match(/([\d,.]+)/) || [])[1];
    const isAirline = /Airline/.test(label.textContent || '');
    const known = rows.find(r => r.name === name);
    if (known) { known.airline = known.airline || isAirline; continue; }
    if (!num) continue;
    rows.push({name, price: Number(num.replace(/,/g, '')), button: null, airline: isAirline});
  }
  return rows;
}
"""

_CLICK = r"""
(i) => { const b = document.querySelectorAll('button[aria-label^="Continue to book with"]')[i];
         if (!b) return false; b.click(); return true; }
"""

_BLOCKED = re.compile(r"unusual traffic|not a robot|captcha|consent\.google|Before you continue", re.I)
_lock = threading.Lock()   # one hidden browser at a time keeps memory and Google traffic low


def _seller_link(page, button_index: int, timeout_s: float) -> Optional[str]:
    """Click Continue and return the seller's own deep link. Google's popup first
    POSTs a click token to /travel/clk/f and then redirects to the seller; the
    clk URL alone is a 404, so we wait for the first non-Google address."""
    try:
        with page.context.expect_page(timeout=timeout_s * 1000) as popup_info:
            page.evaluate(_CLICK, button_index)
        popup = popup_info.value
        popup.wait_for_url(lambda u: "google." not in u.split("/")[2] and "/travel/clk" not in u, wait_until="commit",
                           timeout=timeout_s * 1000)
        link = popup.url
        popup.close()
        return link
    except Exception:  # noqa: BLE001 - no usable link: the reply keeps the comparison link
        return None


def enabled() -> bool:
    return os.getenv("CHEAPEST_SITE_BROWSER", "off").lower() in ("1", "on", "true", "yes")


def find_cheapest_site(flight, currency: str = "AED", timeout_s: float = 20,
                       url: Optional[str] = None) -> Optional[BookingInfo]:
    """Cheapest website for this flight, or None if it can't be read."""
    url = url or google_booking_url(flight, currency)
    if not url:
        return None
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.warning("CHEAPEST_SITE_BROWSER is on but playwright isn't installed")
        return None
    with _lock, sync_playwright() as pw:
        kwargs = {}
        if os.getenv("CHROMIUM_PATH"):
            kwargs["executable_path"] = os.environ["CHROMIUM_PATH"]
        browser = pw.chromium.launch(headless=True, **kwargs)
        try:
            page = browser.new_page(locale="en-US")
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_s * 1000)
            if _BLOCKED.search(page.url) or _BLOCKED.search(page.content()[:20000]):
                log.info("cheapest-site lookup stopped: Google showed a consent or captcha page")
                return None
            try:
                page.get_by_text(re.compile(r"^Book with ")).first.wait_for(timeout=timeout_s * 1000)
            except Exception:  # noqa: BLE001 - layout changed or no sellers
                return None
            rows = page.evaluate(_READ_ROWS)
            if not rows:
                return None
            best = min(rows, key=lambda r: r["price"])
            seller = Seller(name=best["name"], price=float(best["price"]), is_airline=bool(best["airline"]))
            if best["button"] is not None:
                seller.url = _seller_link(page, best["button"], timeout_s)
            return BookingInfo(sellers=[seller], page_url=url, sellers_seen=len(rows))
        finally:
            browser.close()
