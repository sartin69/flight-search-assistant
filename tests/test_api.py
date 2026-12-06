import base64
import hashlib
import hmac

import httpx
from fastapi.testclient import TestClient

from app.crm.base import Lead
from app.crm.hubspot import HubSpotCRM
from app.models import FlightQuery
from app.whatsapp import valid_signature


def client():
    import app.main as main
    from tests.conftest import fake_provider
    main.assistant.provider = main.provider = fake_provider()   # tests never hit Google
    return TestClient(main.app)


def test_chat_endpoint():
    r = client().post("/chat", json={"user_id": "t1", "message": "Dubai to Mumbai next Friday"})
    assert r.status_code == 200 and r.json()["reply"]


def test_twilio_webhook_returns_twiml():
    r = client().post("/webhook/twilio", data={"From": "whatsapp:+971500000002", "Body": "hi"})
    assert r.status_code == 200 and r.text.startswith("<?xml") and "<Message>" in r.text


def test_twilio_signature():
    params = {"Body": "hi", "From": "whatsapp:+1"}
    url = "https://example.ngrok.app/webhook/twilio"
    payload = url + "".join(k + params[k] for k in sorted(params))
    sig = base64.b64encode(hmac.new(b"secret", payload.encode(), hashlib.sha1).digest()).decode()
    assert valid_signature("secret", url, params, sig)
    assert not valid_signature("secret", url, params, "bad")


def test_hubspot_contact_and_deal_requests():
    calls = []

    def handler(request: httpx.Request):
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/contacts/search"):
            return httpx.Response(200, json={"results": []})
        if request.url.path.endswith("/contacts"):
            return httpx.Response(201, json={"id": "c1"})
        return httpx.Response(201, json={"id": "d1"})

    http = httpx.Client(base_url="https://api.hubapi.com", transport=httpx.MockTransport(handler))
    crm = HubSpotCRM("token", client=http)
    out = crm.capture(Lead(phone="+971500000003", stage="contact_requested",
                           query=FlightQuery(origin="DXB", destination="BOM")))
    assert out == {"crm": "hubspot", "contact_id": "c1", "deal_id": "d1"}
    assert [p for _, p in calls] == ["/crm/v3/objects/contacts/search", "/crm/v3/objects/contacts",
                                     "/crm/v3/objects/deals"]


def test_long_whatsapp_reply_is_split_not_cut():
    from app.whatsapp import MAX_LEN, split_message, twiml
    text = "\n".join(["header"] + [f"line {i} " + "x" * 80 for i in range(30)] + ["Book: https://x.test/" + "a" * 1200])
    parts = split_message(text)
    assert len(parts) > 1 and all(len(p) <= MAX_LEN for p in parts)
    assert "".join(parts).replace("\n", "") == text.replace("\n", "")
    assert twiml(text).count("<Message>") == len(parts)
