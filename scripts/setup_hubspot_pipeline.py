"""Create a "Flight Leads" deal pipeline in HubSpot and print the env vars to use.

    HUBSPOT_TOKEN=... python scripts/setup_hubspot_pipeline.py
"""
import os
import sys

import httpx

STAGES = [("New enquiry", 0.1), ("Option selected", 0.4), ("Contact requested", 0.5),
          ("Booked externally", 1.0), ("Lost", 0.0)]


def main() -> None:
    token = os.getenv("HUBSPOT_TOKEN") or sys.exit("Set HUBSPOT_TOKEN first")
    body = {"label": "Flight Leads", "displayOrder": 1, "stages": [
        {"label": label, "displayOrder": i,
         "metadata": {"probability": str(p), **({"isClosed": "true"} if p in (0.0, 1.0) else {})}}
        for i, (label, p) in enumerate(STAGES)]}
    r = httpx.post("https://api.hubapi.com/crm/v3/pipelines/deals", json=body,
                   headers={"Authorization": f"Bearer {token}"}, timeout=20)
    r.raise_for_status()
    data = r.json()
    ids = {s["label"]: s["id"] for s in data["stages"]}
    print(f"HUBSPOT_PIPELINE={data['id']}")
    print(f"HUBSPOT_STAGE_SELECTED={ids['Option selected']}")
    print(f"HUBSPOT_STAGE_CONTACT={ids['Contact requested']}")


if __name__ == "__main__":
    main()
