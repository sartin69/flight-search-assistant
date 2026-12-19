import json

from app import telegram


def test_reads_text_and_start():
    u = {"update_id": 7, "message": {"chat": {"id": 42}, "text": "Dubai to Mumbai"}}
    assert telegram.incoming_text(u) == ("7", "42", "Dubai to Mumbai")
    assert telegram.incoming_text({"update_id": 8, "message": {"chat": {"id": 42}, "text": "/start"}})[2] == "hi"
    assert telegram.incoming_text({"update_id": 9, "message": {"chat": {"id": 42}, "sticker": {}}}) is None


def test_bold_and_escaping():
    assert telegram.to_html("*1.* IndiGo <x> & y · *986 AED*") == "<b>1.</b> IndiGo &lt;x&gt; &amp; y · <b>986 AED</b>"
    assert telegram.to_html("https://a.test/x_y*z") == "https://a.test/x_y*z"


def test_webhook_secret_and_dedupe(monkeypatch):
    import app.main as main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s3cret")
    calls = []
    monkeypatch.setattr(main.tg, "respond", lambda chat, text: calls.append((chat, text)))
    c = TestClient(main.app)
    body = json.dumps({"update_id": 99, "message": {"chat": {"id": 5}, "text": "hi"}})
    h = {"Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": "s3cret"}
    assert c.post("/webhook/telegram", content=body, headers={**h, "X-Telegram-Bot-Api-Secret-Token": "no"}).status_code == 403
    for _ in range(2):
        assert c.post("/webhook/telegram", content=body, headers=h).status_code == 200
    assert calls == [("5", "hi")]


def test_send_request(monkeypatch):
    import httpx
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok")
    seen = {}

    def handler(request):
        seen["url"], seen["json"] = str(request.url), json.loads(request.content)
        return httpx.Response(200, json={"ok": True})
    telegram.send_text("5", "*hi*", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert seen["url"].endswith("/bottok/sendMessage") and seen["json"]["text"] == "<b>hi</b>"
