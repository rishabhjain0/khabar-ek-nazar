"""Tiny JSON-file storage (committed back to the repo by GitHub Actions)."""

import json
from datetime import datetime, timezone, timedelta

from .config import DATA

IST = timezone(timedelta(hours=5, minutes=30))


def now_ist() -> datetime:
    return datetime.now(IST)


def _path(name):
    DATA.mkdir(parents=True, exist_ok=True)
    return DATA / f"{name}.json"


def load(name, default):
    p = _path(name)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return default


def save(name, value):
    _path(name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


# queue item statuses: pending -> approved / rejected -> posted / failed
def queue():
    return load("queue", [])


def save_queue(q):
    save("queue", q)
