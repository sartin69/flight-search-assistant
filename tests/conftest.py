import os
from datetime import date

import pytest

os.environ.setdefault("FLIGHT_PROVIDER", "synthetic")
os.environ.setdefault("LLM_PROVIDER", "none")
os.environ.pop("HUBSPOT_TOKEN", None)

TODAY = date(2026, 12, 6)  # a Sunday


@pytest.fixture
def assistant(tmp_path):
    from app.config import build_provider
    from app.crm.base import LocalCRM
    from app.dialog import Assistant
    from app.extraction import Extractor

    return Assistant(Extractor("none"), build_provider("synthetic"), LocalCRM(tmp_path / "leads.jsonl"),
                     today=lambda: TODAY)
