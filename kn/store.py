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


# queue item statuses: pending -> approved / rejected -> posted / failed / expired
# The post job only writes posts_log.json (never queue.json), so it can run at the same time as the
# generate/tips jobs without git conflicts. Its results are overlaid on the queue here.
def queue():
    q = load("queue", [])
    log = load("posts_log", {})
    for e in q:
        if e["id"] in log:
            e.update(log[e["id"]])
    return q


def log_post(item_id, **fields):
    log = load("posts_log", {})
    log.setdefault(item_id, {}).update(fields)
    save("posts_log", log)
    try:   # owner 2026-12-28: every posting result goes into the health log (kn/health.py)
        from . import health
        health.from_log(item_id, fields)
    except Exception as e:
        print(f"    health log: {e}")


def save_queue(q):
    save("queue", q)
