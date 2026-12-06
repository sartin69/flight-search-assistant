"""Minimal .env loader (no extra dependency). Real environment variables win."""
import os
from pathlib import Path


def load_dotenv(path: str | Path = Path(__file__).resolve().parents[1] / ".env") -> None:
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)
