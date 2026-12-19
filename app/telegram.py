"""Telegram bot channel: free, no phone verification, same assistant as WhatsApp.

Setup: create a bot with @BotFather, put TELEGRAM_BOT_TOKEN and a made-up
TELEGRAM_WEBHOOK_SECRET in .env, then run scripts/set_telegram_webhook.py with your
public address. Replies go out through the Bot API in the background, with a
"Searching..." message first when a live search takes a moment.
"""
from __future__ import annotations

import hmac
import html
import logging
import os
import re

import httpx

log = logging.getLogger(__name__)

MAX_LEN = 4096


def configured() -> bool:
    return bool(os.getenv("TELEGRAM_BOT_TOKEN"))


def valid_secret(header: str | None) -> bool:
    expected = os.getenv("TELEGRAM_WEBHOOK_SECRET")
    return not expected or hmac.compare_digest(header or "", expected)


def incoming_text(update: dict) -> tuple[str, str, str] | None:
    """(update id, chat id, text) for a text message, else None."""
    msg = update.get("message") or update.get("edited_message") or {}
    text, chat = msg.get("text"), (msg.get("chat") or {}).get("id")
    if not text or chat is None:
        return None
    if text.strip() == "/start":
        text = "hi"
    return str(update.get("update_id", "")), str(chat), text


def incoming_tap(update: dict) -> tuple[str, str, str, str] | None:
    """(callback id, chat id, message the button sends) when someone taps one of our buttons."""
    cb = update.get("callback_query") or {}
    data, chat = cb.get("data"), ((cb.get("message") or {}).get("chat") or {}).get("id")
    if not data or chat is None or not cb.get("id"):
        return None
    return f"cb:{cb['id']}", str(chat), data, cb["id"]


def keyboard(buttons: list) -> dict:
    """Rows of (label, message) -> Telegram inline keyboard. callback_data is capped at 64 bytes."""
    return {"inline_keyboard": [[{"text": label, "callback_data": data[:64]} for label, data in row]
                                for row in buttons if row]}


def answer_tap(callback_id: str, client: httpx.Client | None = None) -> None:
    """Stop the button's loading spinner."""
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/answerCallbackQuery"
    http = client or httpx.Client(timeout=10)
    try:
        http.post(url, json={"callback_query_id": callback_id})
    except httpx.HTTPError as exc:
        log.warning("Telegram answerCallbackQuery failed: %s", exc)
    finally:
        if client is None:
            http.close()


def to_html(text: str) -> str:
    """The assistant writes WhatsApp-style *bold*; Telegram wants HTML."""
    escaped = html.escape(text, quote=False)
    return re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<b>\1</b>", escaped)


def send_text(chat_id: str, body: str, client: httpx.Client | None = None, buttons: list | None = None) -> None:
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage"
    payload = {"chat_id": chat_id, "text": to_html(body), "parse_mode": "HTML",
               "link_preview_options": {"is_disabled": True}}
    if buttons:
        payload["reply_markup"] = keyboard(buttons)
    http = client or httpx.Client(timeout=15)
    try:
        r = http.post(url, json=payload)
        if r.status_code >= 400:
            log.warning("Telegram send failed (%s): %s", r.status_code, r.text[:300])
    finally:
        if client is None:
            http.close()
