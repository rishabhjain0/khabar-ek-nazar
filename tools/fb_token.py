"""Turn a short-lived Facebook USER token into a never-expiring PAGE token and save it to .env.

Needs in .env:  FB_APP_ID, FB_APP_SECRET, FB_USER_TOKEN (from Graph API Explorer)
Writes to .env: FB_PAGE_ID, FB_PAGE_TOKEN   (and clears FB_USER_TOKEN)

  python tools/fb_token.py            # if you manage one page it is picked automatically
  python tools/fb_token.py "Page name"
"""

import re
import sys
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
G = "https://graph.facebook.com"


def env():
    vals = {}
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"')
    return vals


def set_env(updates):
    text = ENV.read_text(encoding="utf-8")
    for k, v in updates.items():
        if re.search(rf"^{k}=.*$", text, flags=re.M):
            text = re.sub(rf"^{k}=.*$", f"{k}={v}", text, flags=re.M)
        else:
            text += f"\n{k}={v}"
    ENV.write_text(text, encoding="utf-8")


def main():
    e = env()
    missing = [k for k in ("FB_APP_ID", "FB_APP_SECRET", "FB_USER_TOKEN") if not e.get(k)]
    if missing:
        sys.exit(f"Add these to .env first: {', '.join(missing)}")

    # 1) short-lived user token -> long-lived user token (~60 days)
    r = requests.get(f"{G}/oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": e["FB_APP_ID"],
        "client_secret": e["FB_APP_SECRET"], "fb_exchange_token": e["FB_USER_TOKEN"]}, timeout=30)
    if r.status_code != 200:
        sys.exit(f"Token exchange failed: {r.text}")
    long_user = r.json()["access_token"]

    # 2) page tokens obtained from a long-lived user token do not expire
    pages = requests.get(f"{G}/me/accounts", params={"access_token": long_user,
                         "fields": "id,name,access_token,tasks"}, timeout=30).json().get("data", [])
    if not pages:
        sys.exit("No pages found. In Graph API Explorer, make sure you ticked your page when logging in.")
    want = sys.argv[1].lower() if len(sys.argv) > 1 else None
    if want:
        pages = [p for p in pages if want in p["name"].lower()]
    if len(pages) != 1:
        sys.exit("Several pages found, run again with the page name:\n" + "\n".join(f"  {p['name']}" for p in pages))
    page = pages[0]

    # 3) confirm it never expires
    dbg = requests.get(f"{G}/debug_token", params={"input_token": page["access_token"],
                       "access_token": f"{e['FB_APP_ID']}|{e['FB_APP_SECRET']}"}, timeout=30).json().get("data", {})
    expires = dbg.get("expires_at", "?")
    scopes = dbg.get("scopes", [])

    set_env({"FB_PAGE_ID": page["id"], "FB_PAGE_TOKEN": page["access_token"], "FB_USER_TOKEN": ""})
    print(f"Page: {page['name']} ({page['id']})")
    print(f"Token expires: {'never' if expires == 0 else expires}")
    print(f"Permissions: {', '.join(scopes)}")
    if "pages_manage_posts" not in scopes:
        print("WARNING: pages_manage_posts missing — posting will fail. Re-generate the token with it ticked.")
    print("Saved FB_PAGE_ID and FB_PAGE_TOKEN to .env")


if __name__ == "__main__":
    main()
