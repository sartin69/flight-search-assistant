"""Lead capture. LocalCRM writes JSON lines (default, no account needed);
HubSpotCRM creates a real contact + deal when HUBSPOT_TOKEN is set."""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Protocol

from app.airports import city_name
from app.models import FlightQuery, FlightResult


@dataclass
class Lead:
    phone: str
    query: FlightQuery
    stage: str                      # "option_selected" or "contact_requested"
    selected: Optional[FlightResult] = None
    name: Optional[str] = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def title(self) -> str:
        q = self.query
        return f"{city_name(q.origin)} → {city_name(q.destination)} {q.depart_date or ''}".strip()

    def preferences_text(self) -> str:
        q = self.query
        lines = [f"Route: {q.origin} → {q.destination}", f"Date: {q.depart_date}"]
        if q.max_price:
            lines.append(f"Budget: under {q.max_price:g} {q.currency or 'AED'}")
        for label, value in (("Time of day", q.time_of_day), ("Max stops", q.max_stops),
                             ("Airline", q.airline), ("Cabin", q.cabin),
                             ("Checked bags", q.checked_bags)):
            if value is not None:
                lines.append(f"{label}: {getattr(value, 'value', value)}")
        if self.selected:
            f = self.selected.flight
            lines.append(f"Selected: {f.airline_name} {f.flight_number} {f.depart:%d %b %H:%M}, "
                         f"{self.selected.price:g} {self.selected.currency}")
            lines.append(f"Link: {self.selected.booking_url}")
        return "\n".join(lines)


class CRM(Protocol):
    name: str

    def capture(self, lead: Lead) -> dict: ...


class LocalCRM:
    name = "local"

    def __init__(self, path: str | Path = "data/leads.jsonl"):
        self.path = Path(path)

    def capture(self, lead: Lead) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = {"id": str(uuid.uuid4()), "title": lead.title, "stage": lead.stage,
                  "phone": lead.phone, "preferences": lead.preferences_text(),
                  "query": json.loads(lead.query.model_dump_json()), "created_at": lead.created_at}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
        return {"crm": self.name, "deal_id": record["id"]}


def get_crm() -> CRM:
    if os.getenv("HUBSPOT_TOKEN"):
        from app.crm.hubspot import HubSpotCRM
        return HubSpotCRM(os.environ["HUBSPOT_TOKEN"])
    return LocalCRM(os.getenv("LEADS_FILE", "data/leads.jsonl"))
