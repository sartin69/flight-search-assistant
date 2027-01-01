"""FastAPI service: WhatsApp webhook, JSON chat API, and a small web chat page."""
from __future__ import annotations

import logging
import os
from datetime import date
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel

from app.env import load_dotenv

load_dotenv()

from app.config import build_provider
from app.flights.provider import ProviderError
from app.crm.base import get_crm
from app.dialog import Assistant
from app.extraction import Extractor
from app.flights.deals import Deal
from app.flights.search import search
from app.models import FlightQuery, FlightResult
from app import meta_whatsapp, telegram
from app.whatsapp import twiml, valid_signature

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
# httpx logs every request URL at INFO, and Telegram's URLs contain the bot token.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)
log = logging.getLogger(__name__)

app = FastAPI(title="Flight Search Assistant",
              description="Search and filtering assistant. It links to booking sites; it does not book.")
extractor = Extractor()
provider = build_provider()
assistant = Assistant(extractor, provider, get_crm())
meta = meta_whatsapp.MetaResponder(lambda user, text: assistant.handle(user, text).text)
tg = meta_whatsapp.MetaResponder(lambda user, text: assistant.handle(f"tg:{user}", text),
                                 send=lambda chat, body: telegram.send_text(chat, body),
                                 send_buttons=lambda chat, body, buttons: telegram.send_text(chat, body, buttons=buttons))


class ChatIn(BaseModel):
    user_id: str = "web-demo"
    message: str


class ChatOut(BaseModel):
    reply: str
    query: FlightQuery | None = None
    results: list[FlightResult] = []
    lead: dict | None = None
    extractor: str | None = None
    provider: str | None = None
    buttons: list[list[tuple[str, str]]] = []
    deals: list[Deal] = []


class ExtractIn(BaseModel):
    message: str
    today: date | None = None


@app.get("/health")
def health():
    return {"status": "ok", "extractor": extractor.provider, "providers": [
        p.name for p in getattr(provider, "providers", [provider])]}


@app.post("/chat", response_model=ChatOut)
def chat(body: ChatIn):
    r = assistant.handle(body.user_id, body.message)
    return ChatOut(reply=r.text, query=r.query, results=r.results, lead=r.lead,
                   extractor=r.extractor, provider=r.provider, buttons=r.buttons, deals=r.deals)


@app.post("/extract")
def extract(body: ExtractIn):
    query, unassigned = extractor.extract(body.message, body.today or date.today())
    return {"query": query, "unassigned_cities": unassigned, "extractor": extractor.last_used}


@app.post("/search", response_model=list[FlightResult])
def search_flights(query: FlightQuery, limit: int = 5, sort: str = "best"):
    if query.missing():
        raise HTTPException(422, f"missing fields: {query.missing()}")
    try:
        results, _ = search(provider, query, limit=limit, sort=sort)
    except ProviderError as exc:
        raise HTTPException(503, f"live flight data unavailable: {exc}")
    return results


@app.post("/webhook/twilio")
async def twilio_webhook(request: Request):
    form = {k: str(v) for k, v in (await request.form()).items()}
    token = os.getenv("TWILIO_AUTH_TOKEN")
    if token:
        url = os.getenv("PUBLIC_WEBHOOK_URL") or str(request.url)
        if not valid_signature(token, url, form, request.headers.get("X-Twilio-Signature", "")):
            raise HTTPException(403, "invalid Twilio signature")
    sender = form.get("From", "unknown").removeprefix("whatsapp:")
    reply = assistant.handle(sender, form.get("Body", ""))
    return Response(twiml(reply.text), media_type="application/xml")


@app.get("/webhook/meta")
async def meta_verify(request: Request):
    challenge = meta_whatsapp.verify_challenge(dict(request.query_params))
    if challenge is None:
        raise HTTPException(403, "verify token mismatch")
    return PlainTextResponse(challenge)


@app.post("/webhook/meta")
async def meta_webhook(request: Request, background: BackgroundTasks):
    body = await request.body()
    secret = os.getenv("META_APP_SECRET")
    if secret and not meta_whatsapp.valid_signature(secret, body, request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(403, "invalid Meta signature")
    if not meta_whatsapp.configured():
        log.warning("Meta message received but META_ACCESS_TOKEN / META_PHONE_NUMBER_ID are not set")
        return {"status": "not configured"}
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(400, "bad JSON")
    for message_id, sender, text in meta_whatsapp.incoming_texts(payload):
        if meta.first_time(message_id):
            background.add_task(meta.respond, sender, text)
    return {"status": "ok"}   # answer at once; the reply goes out through Meta's API


@app.post("/webhook/telegram")
async def telegram_webhook(request: Request, background: BackgroundTasks):
    if not telegram.valid_secret(request.headers.get("X-Telegram-Bot-Api-Secret-Token")):
        raise HTTPException(403, "invalid Telegram secret")
    if not telegram.configured():
        log.warning("Telegram update received but TELEGRAM_BOT_TOKEN is not set")
        return {"ok": True}
    try:
        update = await request.json()
    except ValueError:
        raise HTTPException(400, "bad JSON")
    msg = telegram.incoming_text(update)
    if msg and tg.first_time(msg[0]):
        background.add_task(tg.respond, msg[1], msg[2])
    tap = telegram.incoming_tap(update)   # a +/− filter button or Filters
    if tap and tg.first_time(tap[0]):
        background.add_task(telegram.answer_tap, tap[3])
        background.add_task(tg.respond, tap[1], tap[2])
    return {"ok": True}   # Telegram only needs a quick 200


@app.get("/", response_class=HTMLResponse)
def web_chat():
    return (Path(__file__).parent / "static" / "chat.html").read_text(encoding="utf-8")
