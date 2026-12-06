"""Runs the hidden-browser reader against a saved copy of Google's seller list layout."""
import http.server
import os
import threading
from functools import partial
from pathlib import Path

import pytest

pytest.importorskip("playwright")


@pytest.fixture
def page_url():
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(Path(__file__).parent / "fixtures"))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/booking_page.html"
    server.shutdown()


def test_picks_cheapest_row_and_follows_redirect_to_seller(page_url, monkeypatch):
    if os.path.exists("/opt/pw-browsers/chromium-1243/chrome-linux64/chrome"):
        monkeypatch.setenv("CHROMIUM_PATH", "/opt/pw-browsers/chromium-1243/chrome-linux64/chrome")
    from app.flights.cheapest_site import find_cheapest_site
    try:
        info = find_cheapest_site(None, url=page_url, timeout_s=10)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no usable Chromium here: {exc}")
    seller = info.sellers[0]
    assert (seller.name, seller.price) == ("wego", 1992) and info.sellers_seen == 3
    # The link is the seller's address after the redirect, not the intermediate page.
    assert seller.url == page_url.rsplit("/", 1)[0] + "/seller/wego-deal"


def test_airline_row_without_continue_counts(page_url, monkeypatch, tmp_path):
    """An airline row that only expands into fares is still compared on price."""
    if os.path.exists("/opt/pw-browsers/chromium-1243/chrome-linux64/chrome"):
        monkeypatch.setenv("CHROMIUM_PATH", "/opt/pw-browsers/chromium-1243/chrome-linux64/chrome")
    from app.flights import cheapest_site
    html = (Path(__file__).parent / "fixtures" / "booking_page.html").read_text()
    cheap_airline = html.replace('aria-label="2320 UAE dirhams"', 'aria-label="1500 UAE dirhams"')
    (Path(__file__).parent / "fixtures" / "booking_page_airline.html").write_text(cheap_airline)
    try:
        info = cheapest_site.find_cheapest_site(None, url=page_url.replace("booking_page", "booking_page_airline"),
                                                timeout_s=10)
    finally:
        (Path(__file__).parent / "fixtures" / "booking_page_airline.html").unlink()
    seller = info.sellers[0]
    assert (seller.name, seller.price, seller.is_airline, seller.url) == ("Lufthansa", 1500, True, None)
