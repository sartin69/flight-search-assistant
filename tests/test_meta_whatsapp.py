import hashlib
import hmac
import json
import time

from app import meta_whatsapp as mw


def payload(msg_id="wamid.1", sender="971500000003", text="Dubai to Mumbai next Friday"):
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "messages": [
            {"from": sender, "id": msg_id, "type": "text", "text": {"body": text}}]}}]}]}


def test_verify_challenge(monkeypatch):
    monkeypatch.setenv("META_VERIFY_TOKEN", "my phrase")
    ok = {"hub.mode": "subscribe", "hub.verify_token": "my phrase", "hub.challenge": "123"}
    assert mw.verify_challenge(ok) == "123"
    assert mw.verify_challenge({**ok, "hub.verify_token": "wrong"}) is None


def test_signature():
    body = b'{"a":1}'
    sig = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert mw.valid_signature("secret", body, sig) and not mw.valid_signature("secret", body, "sha256=bad")


def test_only_text_messages_are_read():
    p = payload()
    p["entry"][0]["changes"][0]["value"]["statuses"] = [{"id": "x", "status": "delivered"}]
    p["entry"][0]["changes"][0]["value"]["messages"].append({"from": "1", "id": "img", "type": "image"})
    assert mw.incoming_texts(p) == [("wamid.1", "971500000003", "Dubai to Mumbai next Friday")]


def test_slow_answer_sends_searching_first():
    sent = []
    slow = mw.MetaResponder(lambda u, t: (time.sleep(0.3), "results")[1], lambda to, b: sent.append(b),
                            searching_after_s=0.05)
    slow.respond("u", "dubai to mumbai")
    assert sent == [mw.SEARCHING, "results"]
    sent.clear()
    fast = mw.MetaResponder(lambda u, t: "hi", lambda to, b: sent.append(b), searching_after_s=1)
    fast.respond("u", "hi")
    assert sent == ["hi"]


def test_webhook_answers_at_once_and_ignores_repeats(monkeypatch):
    import app.main as main
    from fastapi.testclient import TestClient
    from tests.conftest import fake_provider
    main.assistant.provider = main.provider = fake_provider()
    monkeypatch.setenv("META_ACCESS_TOKEN", "test-token")
    monkeypatch.setenv("META_PHONE_NUMBER_ID", "123")
    monkeypatch.delenv("META_APP_SECRET", raising=False)
    calls = []
    monkeypatch.setattr(main.meta, "respond", lambda sender, text: calls.append((sender, text)))
    c = TestClient(main.app)
    body = json.dumps(payload(msg_id="wamid.dup"))
    for _ in range(2):   # Meta retries: the same message id twice
        r = c.post("/webhook/meta", content=body, headers={"Content-Type": "application/json"})
        assert r.status_code == 200
    assert calls == [("971500000003", "Dubai to Mumbai next Friday")]


def test_webhook_rejects_bad_signature(monkeypatch):
    import app.main as main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("META_APP_SECRET", "secret")
    r = TestClient(main.app).post("/webhook/meta", content=b"{}", headers={"X-Hub-Signature-256": "sha256=nope"})
    assert r.status_code == 403


def test_send_text_request(monkeypatch):
    import httpx
    monkeypatch.setenv("META_ACCESS_TOKEN", "test-token")
    monkeypatch.setenv("META_PHONE_NUMBER_ID", "555")
    seen = {}

    def handler(request):
        seen["url"], seen["auth"], seen["json"] = str(request.url), request.headers["Authorization"], json.loads(request.content)
        return httpx.Response(200, json={"messages": [{"id": "wamid.x"}]})
    mw.send_text("971500000003", "hello", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert seen["url"].endswith("/555/messages") and seen["auth"] == "Bearer test-token"
    assert seen["json"]["to"] == "971500000003" and seen["json"]["text"]["body"] == "hello"
