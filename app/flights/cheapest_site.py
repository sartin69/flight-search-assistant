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

# Reads every "Book with <site>" row: its name, the first price in the row
# (in the page currency) and whether Google tags it as the airline.
_READ_ROWS = r"""
() => {
  const rows = [];
  const labels = [...document.querySelectorAll('*')].filter(e =>
      e.childElementCount === 0 && /^Book with /.test((e.textContent || '').trim()));
  for (const label of labels) {
    let row = label;
    for (let i = 0; i < 8 && row; i++) {
      row = row.parentElement;
      if (row && [...row.querySelectorAll('button, a, [role=button]')].some(b => /Continue/.test(b.textContent || ''))) break;
    }
    if (!row) continue;
    const price = (row.innerText.match(/(?:AED|INR|USD|EUR|GBP|SAR|QAR|OMR|KWD|BHD|₹|\$|€|£)\s?([\d,]+)/) || [])[1];
    if (!price) continue;
    rows.push({name: label.textContent.trim().replace(/^Book with /, ''),
               price: Number(price.replace(/,/g, '')),
               airline: /\bAirline\b/.test(row.innerText)});
  }
  return rows;
}
"""

_CLICK_ROW = r"""
(index) => {
  const labels = [...document.querySelectorAll('*')].filter(e =>
      e.childElementCount === 0 && /^Book with /.test((e.textContent || '').trim()));
  let row = labels[index];
  for (let i = 0; i < 8 && row; i++) {
    row = row.parentElement;
    const btn = row && [...row.querySelectorAll('button, a, [role=button]')].find(b => /Continue/.test(b.textContent || ''));
    if (btn) { btn.click(); return true; }
  }
  return false;
}
"""

_BLOCKED = re.compile(r"unusual traffic|not a robot|captcha|consent\.google|Before you continue", re.I)
_lock = threading.Lock()   # one hidden browser at a time keeps memory and Google traffic low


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
            sellers = [Seller(name=r["name"], price=float(r["price"]), is_airline=bool(r["airline"])) for r in rows]
            best_i = min(range(len(sellers)), key=lambda i: sellers[i].price)
            try:
                with page.context.expect_page(timeout=timeout_s * 1000) as popup:
                    page.evaluate(_CLICK_ROW, best_i)
                new = popup.value
                new.wait_for_load_state("domcontentloaded", timeout=timeout_s * 1000)
                sellers[best_i].url = new.url
            except Exception:  # noqa: BLE001 - some sellers open in the same tab
                if page.url != url:
                    sellers[best_i].url = page.url
            return BookingInfo(sellers=[sellers[best_i]], page_url=url)
        finally:
            browser.close()
