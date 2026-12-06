import os
from datetime import date

import pytest

os.environ.setdefault("LLM_PROVIDER", "none")
os.environ.pop("HUBSPOT_TOKEN", None)

TODAY = date(2026, 12, 6)  # a Sunday


@pytest.fixture
def assistant(tmp_path):
    from app.crm.base import LocalCRM
    from app.dialog import Assistant
    from app.extraction import Extractor

    return Assistant(Extractor("none"), fake_provider(), LocalCRM(tmp_path / "leads.jsonl"),
                     today=lambda: TODAY)


def fake_provider():
    from app.flights.provider import ChainProvider
    from tests.fake_flights import FakeFlights
    return ChainProvider([FakeFlights()])
