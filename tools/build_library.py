"""One-time builder for assets/library/: downloads CC0 / public-domain PHOTOS from Openverse (no key).

  python tools/build_library.py candidates          download ~8 candidates per topic into assets/_candidates/
  python tools/build_library.py sheet               make contact sheets to review (assets/_candidates/sheet_*.png)
  python tools/build_library.py keep <topic> 1 3 5  copy chosen candidates into assets/library/<topic>/
  python tools/build_library.py status              photos per topic

Licences are recorded in assets/library/credits.json. Re-run any time to add topics.
"""

import json
import sys
import time
from pathlib import Path

import requests
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kn.topics import TOPICS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CAND = ROOT / "assets" / "_candidates"
LIB = ROOT / "assets" / "library"
H = {"User-Agent": "khabar-ek-nazar-library-builder/0.1"}
PER_TOPIC = 8


def candidates(only=None):
    info_path = CAND / "info.json"
    info = json.loads(info_path.read_text(encoding="utf-8")) if info_path.exists() else {}
    for key, (_, queries, _) in TOPICS.items():
        if only and key not in only:
            continue
        d = CAND / key
        d.mkdir(parents=True, exist_ok=True)
        have = len(list(d.glob("*.jpg")))
        if have >= PER_TOPIC:
            continue
        per_q = max(2, PER_TOPIC // len(queries) + 1)
        for q in queries:
            if have >= PER_TOPIC:
                break
            try:
                res = requests.get("https://api.openverse.org/v1/images/", headers=H, timeout=60, params={
                    "q": q, "license": "cc0,pdm", "category": "photograph", "aspect_ratio": "wide",
                    "size": "large", "page_size": 10, "mature": "false"}).json().get("results", [])
            except Exception as e:
                print("  search failed", q, e)
                res = []
            got = 0
            for it in res:
                if got >= per_q or have >= PER_TOPIC:
                    break
                try:
                    r = requests.get(it["url"], headers=H, timeout=60)
                    r.raise_for_status()
                    if len(r.content) < 60_000:
                        continue
                    fn = d / f"{have + 1:02d}.jpg"
                    im = Image.open(__import__("io").BytesIO(r.content)).convert("RGB")
                    if im.width < 1000:
                        continue
                    im.thumbnail((1600, 1600))
                    im.save(fn, quality=85)
                except Exception:
                    continue
                info[f"{key}/{fn.name}"] = {"title": it.get("title"), "license": it.get("license"),
                                            "creator": it.get("creator"), "source": it.get("foreign_landing_url"), "q": q}
                have += 1
                got += 1
            time.sleep(1.2)
        print(f"{key:22s} {have}")
        info_path.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")


def sheet():
    keys = [k for k in TOPICS if (CAND / k).exists()]
    W, Hh, per_sheet = 260, 150, 10
    for s in range(0, len(keys), per_sheet):
        chunk = keys[s:s + per_sheet]
        img = Image.new("RGB", (W * PER_TOPIC + 200, (Hh + 8) * len(chunk)), "white")
        d = ImageDraw.Draw(img)
        for r, k in enumerate(chunk):
            y = r * (Hh + 8)
            d.text((4, y + Hh // 2), k, fill="black")
            for f in sorted((CAND / k).glob("*.jpg")):
                i = int(f.stem) - 1
                t = Image.open(f).convert("RGB")
                t.thumbnail((W - 6, Hh))
                img.paste(t, (200 + i * W, y))
                d.rectangle((200 + i * W, y, 200 + i * W + 22, y + 16), fill="yellow")
                d.text((200 + i * W + 3, y + 2), f.stem, fill="black")
        out = CAND / f"sheet_{s // per_sheet + 1}.png"
        img.save(out)
        print(out)


def keep(topic, nums):
    info = json.loads((CAND / "info.json").read_text(encoding="utf-8"))
    credits_path = LIB / "credits.json"
    credits = json.loads(credits_path.read_text(encoding="utf-8")) if credits_path.exists() else {}
    d = LIB / topic
    d.mkdir(parents=True, exist_ok=True)
    n = len(list(d.glob("*.jpg")))
    for num in nums:
        src = CAND / topic / f"{int(num):02d}.jpg"
        n += 1
        dst = d / f"{topic}_{n}.jpg"
        dst.write_bytes(src.read_bytes())
        credits[f"{topic}/{dst.name}"] = info.get(f"{topic}/{src.name}", {})
    credits_path.write_text(json.dumps(credits, ensure_ascii=False, indent=1), encoding="utf-8")


def status():
    for k in TOPICS:
        print(f"{k:22s} {len(list((LIB / k).glob('*.jpg')))}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "candidates":
        candidates(sys.argv[2:] or None)
    elif cmd == "sheet":
        sheet()
    elif cmd == "keep":
        keep(sys.argv[2], sys.argv[3:])
    elif cmd == "status":
        status()
    else:
        print(__doc__)
