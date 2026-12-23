"""One-time YouTube login: opens Google sign-in in the browser, saves a long-lasting refresh token in .env.

    python tools/youtube_login.py

Choose the 'ख़बर एक नज़र' channel; at "Google hasn't verified this app" click Advanced -> Go to ... -> Allow.
Needs client_secret.json (Desktop OAuth client from Google Cloud) in the project folder.
"""

import http.server
import json
import re
import secrets
import socketserver
import sys
import urllib.parse
import webbrowser
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # Hindi channel name on a Windows terminal
SCOPES = ("https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly "
          "https://www.googleapis.com/auth/yt-analytics.readonly")   # owner 2026-12-23: retention data for reports
client = json.loads((ROOT / "client_secret.json").read_text())["installed"]
state = secrets.token_urlsafe(16)
got = {}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        got.update({k: v[0] for k, v in q.items()})
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("<h2>✅ हो गया — अब यह टैब बंद कर दें।</h2>".encode())

    def log_message(self, *a):
        pass


with socketserver.TCPServer(("127.0.0.1", 0), Handler) as srv:
    redirect = f"http://localhost:{srv.server_address[1]}"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
        "access_type": "offline", "prompt": "consent select_account", "state": state})
    print("Opening the Google sign-in page… if it doesn't open, visit:\n" + url, flush=True)
    webbrowser.open(url)
    while "code" not in got and "error" not in got:
        srv.handle_request()

if got.get("state") != state or "code" not in got:
    sys.exit(f"Login failed: {got.get('error', 'state mismatch')}")
tok = requests.post("https://oauth2.googleapis.com/token", data={
    "code": got["code"], "client_id": client["client_id"], "client_secret": client["client_secret"],
    "redirect_uri": redirect, "grant_type": "authorization_code"}).json()
if "refresh_token" not in tok:
    sys.exit(f"No refresh token: {tok}")
ch = requests.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet", "mine": "true"},
                  headers={"Authorization": f"Bearer {tok['access_token']}"}).json()
items = ch.get("items") or []
print("Channel:", items[0]["snippet"]["title"] if items else f"(none found: {ch})")

env = ROOT / ".env"
s = env.read_text(encoding="utf-8")
for k, v in {"YT_CLIENT_ID": client["client_id"], "YT_CLIENT_SECRET": client["client_secret"],
             "YT_REFRESH_TOKEN": tok["refresh_token"]}.items():
    s = re.sub(rf"(?m)^{k}=.*\n?", "", s)
    s = s.rstrip("\n") + f"\n{k}={v}\n"
env.write_text(s, encoding="utf-8")
print("Saved YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN in .env")
