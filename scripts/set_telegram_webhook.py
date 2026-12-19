"""Point your Telegram bot at the bot's public address (run once, or when the address changes).

    .venv\Scripts\python scripts\set_telegram_webhook.py https://<your-domain>
Reads TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET from .env; prints Telegram's answer, never the token.
"""
import os
import sys

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.env import load_dotenv  # noqa: E402

load_dotenv()
base = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "https://" + os.environ["NGROK_DOMAIN"]
data = {"url": f"{base}/webhook/telegram", "allowed_updates": '["message", "callback_query"]', "drop_pending_updates": "true"}
if os.getenv("TELEGRAM_WEBHOOK_SECRET"):
    data["secret_token"] = os.environ["TELEGRAM_WEBHOOK_SECRET"]
r = httpx.post(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/setWebhook", data=data, timeout=20)
print(r.json())
