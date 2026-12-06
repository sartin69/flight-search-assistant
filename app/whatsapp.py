"""Twilio WhatsApp helpers: TwiML replies and request-signature validation."""
from __future__ import annotations

import base64
import hashlib
import hmac
from xml.sax.saxutils import escape

MAX_LEN = 1500  # Twilio WhatsApp body limit is 1600 characters


def split_message(text: str, limit: int = MAX_LEN) -> list[str]:
    """Split a long reply at line breaks into WhatsApp-sized parts (long booking links
    can push the flight details past Twilio's limit)."""
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:   # a single overlong line: hard split
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            parts.append(current)
            current = line
        else:
            current = candidate
    if current.strip():
        parts.append(current)
    return parts[:5] or [""]   # Twilio sends each <Message> separately


def twiml(text: str) -> str:
    messages = "".join(f"<Message>{escape(part)}</Message>" for part in split_message(text))
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{messages}</Response>'


def valid_signature(auth_token: str, url: str, params: dict[str, str], signature: str) -> bool:
    """Twilio's scheme: HMAC-SHA1 over URL + sorted key/value pairs, base64."""
    payload = url + "".join(k + params[k] for k in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), signature or "")
