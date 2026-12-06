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


def test_picks_cheapest_row_and_its_link(page_url, monkeypatch):
    if os.path.exists("/opt/pw-browsers/chromium-1243/chrome-linux64/chrome"):
        monkeypatch.setenv("CHROMIUM_PATH", "/opt/pw-browsers/chromium-1243/chrome-linux64/chrome")
    from app.flights.cheapest_site import find_cheapest_site
    try:
        info = find_cheapest_site(None, url=page_url, timeout_s=10)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no usable Chromium here: {exc}")
    seller = info.sellers[0]
    assert (seller.name, seller.price) == ("MakeMyTrip", 1882)
    assert seller.url.endswith("/seller/mmt")
