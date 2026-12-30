"""Bounded local log. Do not write to the installation directory."""

import os
import time
from pathlib import Path

STATE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "sys-widget"
LOG_FILE = STATE_DIR / "widget.log"


def log(message: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 256_000:
            LOG_FILE.unlink()
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except Exception:
        pass
