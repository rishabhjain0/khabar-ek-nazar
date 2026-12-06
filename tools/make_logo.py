"""Profile picture / logo options for the page (1080x1080, safe inside Facebook's circle crop).

  python tools/make_logo.py      -> assets/brand/profile_v1.png ... profile_v4.png
"""

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kn.render import _chrome  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FONTS = (ROOT / "fonts").resolve().as_uri()
OUT = ROOT / "assets" / "brand"
S = 1080

BASE = f"""
@font-face {{ font-family: Mukta; font-weight: 800; src: url('{FONTS}/Mukta-ExtraBold.ttf'); }}
@font-face {{ font-family: Mukta; font-weight: 600; src: url('{FONTS}/Mukta-SemiBold.ttf'); }}
* {{ margin:0; padding:0; box-sizing:border-box; }}
html,body {{ width:{S}px; height:{S}px; overflow:hidden; font-family:Mukta; }}
.c {{ position:absolute; inset:0; display:flex; flex-direction:column; align-items:center; justify-content:center; }}
"""

DESIGNS = {
    # 1. Red circle, white two-line wordmark + eye-shaped underline (the "nazar")
    "v1": """
body { background:#e11d2a; }
.t1 { color:#fff; font-size:250px; font-weight:800; line-height:1; }
.t2 { color:#fff; font-size:150px; font-weight:800; line-height:1.1; }
.eye { margin-top:26px; width:300px; height:70px; border:12px solid #ffd400; border-radius:50%; position:relative; }
.eye:after { content:''; position:absolute; left:50%; top:50%; width:44px; height:44px; margin:-22px; background:#ffd400; border-radius:50%; }
""",
    # 2. Same split-pill logo as on the post cards, on dark background
    "v2": """
body { background:#0b0b0b; }
.pill { display:flex; border-radius:28px; overflow:hidden; box-shadow:0 10px 40px rgba(225,29,42,.35); }
.a { background:#e11d2a; color:#fff; padding:40px 44px 22px; font-size:150px; font-weight:800; line-height:1; }
.b { background:#fff; color:#e11d2a; padding:40px 44px 22px; font-size:150px; font-weight:800; line-height:1; }
.tag { margin-top:46px; color:#ffd400; font-size:62px; font-weight:600; }
""",
    # 3. Monogram: big "ख़" in white on red with yellow ring
    "v3": """
body { background:#fff; }
.ring { width:880px; height:880px; border-radius:50%; background:#e11d2a; border:28px solid #ffd400;
        display:flex; flex-direction:column; align-items:center; justify-content:center; }
.m { color:#fff; font-size:470px; font-weight:800; line-height:.9; margin-top:40px; }
.n { color:#fff; font-size:96px; font-weight:800; margin-top:10px; }
""",
    # 4. Newspaper style: dark, yellow highlight bar behind "एक नज़र"
    "v4": """
body { background:#111; }
.t1 { color:#fff; font-size:240px; font-weight:800; line-height:1; }
.hl { margin-top:18px; background:#ffd400; color:#111; font-size:160px; font-weight:800; line-height:1; padding:30px 40px 6px; border-radius:16px; }
.bar { margin-top:40px; width:200px; height:18px; background:#e11d2a; border-radius:10px; }
""",
}

BODIES = {
    "v1": '<div class="c"><div class="t1">ख़बर</div><div class="t2">एक नज़र</div><div class="eye"></div></div>',
    "v2": '<div class="c"><div class="pill"><div class="a">ख़बर</div><div class="b">एक नज़र</div></div>'
          '<div class="tag">सरल हिंदी में</div></div>',
    "v3": '<div class="c"><div class="ring"><div class="m">ख़</div><div class="n">एक नज़र</div></div></div>',
    "v4": '<div class="c"><div class="t1">ख़बर</div><div class="hl">एक नज़र</div><div class="bar"></div></div>',
}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for k, css in DESIGNS.items():
        page = f"<!doctype html><html><head><meta charset='utf-8'><style>{BASE}{css}</style></head><body>{BODIES[k]}</body></html>"
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "p.html"
            f.write_text(page, encoding="utf-8")
            out = OUT / f"profile_{k}.png"
            subprocess.run([_chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                            "--force-device-scale-factor=1", f"--window-size={S},{S}",
                            f"--user-data-dir={Path(tmp) / 'prof'}", f"--screenshot={out.resolve()}",
                            f.resolve().as_uri()], check=True, capture_output=True, timeout=120)
            print(out)


if __name__ == "__main__":
    main()
