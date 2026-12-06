"""Twilio WhatsApp helpers: TwiML replies and request-signature validation."""
from __future__ import annotations

import base64
import hashlib
import hmac
from xml.sax.saxutils import escape

MAX_LEN = 1500  # Twilio WhatsApp body limit is 1600 characters


def twiml(text: str) -> str:
    body = text if len(text) <= MAX_LEN else text[: MAX_LEN - 1] + "…"
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(body)}</Message></Response>'


def valid_signature(auth_token: str, url: str, params: dict[str, str], signature: str) -> bool:
    """Twilio's scheme: HMAC-SHA1 over URL + sorted key/value pairs, base64."""
    payload = url + "".join(k + params[k] for k in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), signature or "")
