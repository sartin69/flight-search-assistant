"""HubSpot lead capture via the CRM v3 REST API (private app token).

Needs scopes: crm.objects.contacts.read/write, crm.objects.deals.read/write
(and crm.schemas.deals.write for scripts/setup_hubspot_pipeline.py).
"""
from __future__ import annotations

import os

import httpx

from app.crm.base import Lead

API = "https://api.hubapi.com"
DEAL_TO_CONTACT = 3  # HubSpot-defined association type id


class HubSpotCRM:
    name = "hubspot"

    def __init__(self, token: str, client: httpx.Client | None = None):
        self.http = client or httpx.Client(base_url=API, timeout=20,
                                           headers={"Authorization": f"Bearer {token}"})
        self.pipeline = os.getenv("HUBSPOT_PIPELINE", "default")
        self.stages = {
            "option_selected": os.getenv("HUBSPOT_STAGE_SELECTED", "appointmentscheduled"),
            "contact_requested": os.getenv("HUBSPOT_STAGE_CONTACT", "qualifiedtobuy"),
        }

    def _find_contact(self, phone: str) -> str | None:
        body = {"filterGroups": [{"filters": [{"propertyName": "phone", "operator": "EQ",
                                               "value": phone}]}], "limit": 1}
        r = self.http.post("/crm/v3/objects/contacts/search", json=body)
        r.raise_for_status()
        results = r.json().get("results", [])
        return results[0]["id"] if results else None

    def _upsert_contact(self, lead: Lead) -> str:
        if contact_id := self._find_contact(lead.phone):
            return contact_id
        props = {"phone": lead.phone, "lifecyclestage": "lead",
                 "firstname": lead.name or "WhatsApp lead"}
        r = self.http.post("/crm/v3/objects/contacts", json={"properties": props})
        r.raise_for_status()
        return r.json()["id"]

    def capture(self, lead: Lead) -> dict:
        contact_id = self._upsert_contact(lead)
        props = {
            "dealname": lead.title,
            "pipeline": self.pipeline,
            "dealstage": self.stages.get(lead.stage, self.stages["option_selected"]),
            "description": lead.preferences_text(),
        }
        if lead.selected:
            props["amount"] = str(lead.selected.price)
        body = {"properties": props, "associations": [{
            "to": {"id": contact_id},
            "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": DEAL_TO_CONTACT}],
        }]}
        r = self.http.post("/crm/v3/objects/deals", json=body)
        r.raise_for_status()
        return {"crm": self.name, "contact_id": contact_id, "deal_id": r.json()["id"]}
