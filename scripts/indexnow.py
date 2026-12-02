#!/usr/bin/env python3
"""Ping IndexNow (Bing/Yandex/Seznam) with every live sitemap URL.

Key file lives at <host>/<key>.txt (root repo jdstager.github.io).
202 = accepted. Batches capped at 100 with 1.5s spacing — larger batches
from residential/datacenter IPs draw 403s. Per-batch failures are logged,
not raised. Safe to re-run (engines dedupe).
"""
import json, re, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.load(open(ROOT / "config/state.json"))
HOST = CONFIG["indexnow_host"]
KEY = CONFIG["indexnow_key"]
KEYLOC = CONFIG["indexnow_key_location"]
BASE = CONFIG["canonical_base"].rstrip("/")

# Bing Webmaster Tools explicitly warns: "Avoid IndexNow Batch Mode to prevent excessive
# server load and potential indexing delays." Full-sitemap pings are therefore opt-in.
import sys as _sys
if "--force" not in _sys.argv:
    print("IndexNow batch mode is disabled by default (BWT warns it delays indexing).")
    print("Use:  python3 scripts/bwt.py submit-feed      # register/refresh the sitemap")
    print("      python3 scripts/bwt.py submit --limit 100  # new/changed URLs only")
    print("Override with --force if you really need a full ping.")
    raise SystemExit(0)

with urllib.request.urlopen(f"{BASE}/sitemap.xml", timeout=120) as r:
    sm = r.read().decode()
paths = re.findall(r"<loc>([^<]+)</loc>", sm)
urls = [p if p.startswith("http") else f"{BASE}/{p.lstrip('/')}" for p in paths]
if not urls:
    raise SystemExit("no urls in live sitemap")
print(f"{CONFIG['site_name']}: submitting {len(urls)} urls, host={HOST}")
ok = err = 0
for i in range(0, len(urls), 100):
    batch = urls[i:i+100]
    body = json.dumps({"host": HOST, "key": KEY, "keyLocation": KEYLOC, "urlList": batch}).encode()
    req = urllib.request.Request("https://api.indexnow.org/indexnow", data=body,
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            code = resp.status
        ok += len(batch)
        print(f"  batch {i//100}: {len(batch)} urls -> HTTP {code}")
    except Exception as e:
        err += len(batch)
        print(f"  batch {i//100}: {len(batch)} urls -> FAIL {e}")
    time.sleep(1.5)
print(f"indexnow done: accepted={ok}, rejected={err}")
