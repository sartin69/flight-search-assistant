"""WhatsApp through Meta's own Cloud API (no Twilio in between).

Meta calls GET /webhook/meta once to verify the URL, then POSTs every incoming
message. We answer the POST at once (Meta retries slow webhooks) and reply in
the background through the Graph API. If the answer takes more than a couple
of seconds (a live search), the customer first gets a short "Searching..." message.

Settings (.env): META_ACCESS_TOKEN, META_PHONE_NUMBER_ID, META_VERIFY_TOKEN
(any phrase you also type into Meta's webhook form), optional META_APP_SECRET
(enables signature checks) and META_GRAPH_VERSION.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Callable, Optional

import httpx

from app.whatsapp import split_message

log = logging.getLogger(__name__)

MAX_LEN = 4096            # Meta's limit for a text message body
SEARCHING_AFTER_S = 2.0   # send "Searching..." if the answer isn't ready by then
SEARCHING = "🔎 Searching live flights, one moment…"


def configured() -> bool:
    return bool(os.getenv("META_ACCESS_TOKEN") and os.getenv("META_PHONE_NUMBER_ID"))


def verify_challenge(params: dict[str, str]) -> str | None:
    """The hub.challenge to echo back, or None if the verify token doesn't match."""
    expected = os.getenv("META_VERIFY_TOKEN")
    if (expected and params.get("hub.mode") == "subscribe"
            and hmac.compare_digest(params.get("hub.verify_token", ""), expected)):
        return params.get("hub.challenge", "")
    return None


def valid_signature(app_secret: str, body: bytes, header: str) -> bool:
    digest = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}", header or "")


def incoming_texts(payload: dict) -> list[tuple[str, str, str]]:
    """(message id, sender wa_id, text) for each text message; statuses etc. are ignored."""
    out = []
    for entry in payload.get("entry", []) or []:
        for change in entry.get("changes", []) or []:
            value = change.get("value", {}) or {}
            for msg in value.get("messages", []) or []:
                if msg.get("type") == "text" and msg.get("from"):
                    out.append((msg.get("id", ""), msg["from"], msg.get("text", {}).get("body", "")))
    return out


def send_text(to: str, body: str, client: httpx.Client | None = None) -> None:
    version = os.getenv("META_GRAPH_VERSION", "v26.0")
    url = f"https://graph.facebook.com/{version}/{os.environ['META_PHONE_NUMBER_ID']}/messages"
    payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
               "type": "text", "text": {"body": body, "preview_url": False}}
    headers = {"Authorization": f"Bearer {os.environ['META_ACCESS_TOKEN']}"}
    http = client or httpx.Client(timeout=15)
    try:
        r = http.post(url, json=payload, headers=headers)
        if r.status_code >= 400:
            # Meta's error text, never the token
            log.warning("Meta send failed (%s): %s", r.status_code, r.text[:300])
    finally:
        if client is None:
            http.close()


class MetaResponder:
    """Answers each message once, in order per customer, off the request thread."""

    def __init__(self, handle: Callable[[str, str], object], send: Callable[[str, str], None] = send_text,
                 searching_after_s: float = SEARCHING_AFTER_S,
                 send_buttons: Optional[Callable[[str, str, list], None]] = None):
        """`handle` returns the reply text, or an object with .text and .buttons; buttons go on the
        last part through `send_buttons` when the channel has them (Telegram)."""
        self.handle, self.send, self.searching_after_s = handle, send, searching_after_s
        self.send_buttons = send_buttons
        self._seen: OrderedDict[str, None] = OrderedDict()   # Meta may deliver a message twice
        self._seen_lock = threading.Lock()
        self._user_locks: dict[str, threading.Lock] = {}
        self._pool = ThreadPoolExecutor(max_workers=4)

    def first_time(self, message_id: str) -> bool:
        with self._seen_lock:
            if message_id in self._seen:
                return False
            self._seen[message_id] = None
            if len(self._seen) > 2000:
                self._seen.popitem(last=False)
            return True

    def respond(self, sender: str, text: str) -> None:
        lock = self._user_locks.setdefault(sender, threading.Lock())
        with lock:   # one conversation step at a time per customer
            future = self._pool.submit(self.handle, sender, text)
            try:
                reply = future.result(timeout=self.searching_after_s)
            except FutureTimeout:
                self.send(sender, SEARCHING)
                reply = future.result()
            except Exception:  # noqa: BLE001
                log.exception("assistant failed")
                reply = "Sorry, something went wrong on my side. Please try again."
            buttons = None
            if not isinstance(reply, str):
                reply, buttons = reply.text, getattr(reply, "buttons", None)
            parts = split_message(reply, MAX_LEN)
            for i, part in enumerate(parts):
                if i:
                    time.sleep(1)   # keep split parts in order
                if buttons and self.send_buttons and i == len(parts) - 1:
                    self.send_buttons(sender, part, buttons)
                else:
                    self.send(sender, part)
