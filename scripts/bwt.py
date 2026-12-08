#!/usr/bin/env python3
"""Bing Webmaster Tools: report + priority URL submission.

Key resolution order: $BWT_API_KEY, ~/.config/directory-portfolio/bwt.key
Never prints the key. Quota-aware: 100 URLs/day, 3000/month per site.

  python3 scripts/bwt.py report
  python3 scripts/bwt.py submit --limit 100
"""
import argparse, json, os, pathlib, urllib.error, urllib.parse, urllib.request
from xml.etree import ElementTree

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = json.load(open(ROOT / "config/state.json"))
SITE = CONFIG["canonical_base"].rstrip("/") + "/"
BASE = "https://ssl.bing.com/webmaster/api.svc/json/"
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def key():
    k = os.environ.get("BWT_API_KEY", "").strip()
    if k:
        return k
    p = pathlib.Path.home() / ".config/directory-portfolio/bwt.key"
    if p.exists():
        return p.read_text().strip()
    raise SystemExit("no BWT key: set BWT_API_KEY or place it in ~/.config/directory-portfolio/bwt.key")


def get(method, **params):
    q = urllib.parse.urlencode({"apikey": key(), **params})
    try:
        with urllib.request.urlopen(BASE + method + "?" + q, timeout=60) as r:
            raw = r.read().decode()
            return 200, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:200]


def post(method, payload):
    url = BASE + method + "?" + urllib.parse.urlencode({"apikey": key()})
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, r.read().decode()[:200]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


def report():
    st, d = get("GetUserSites")
    sites = d.get("d", []) if st == 200 else []
    print(f"sites known to this key: {len(sites)}")
    for s in sites:
        print(f"  {s.get('Url')} verified={s.get('IsVerified')}")
    print(f"\nthis repo's site: {SITE}")
    for name in ("GetUrlSubmissionQuota",):
        st, d = get(name, siteUrl=SITE)
        if st == 200:
            q = d.get("d", {})
            print(f"  quota: {q.get('DailyQuota')}/day, {q.get('MonthlyQuota')}/month")
        else:
            print(f"  {name}: HTTP {st} {d}")
    for name in ("GetRankAndTrafficStats", "GetQueryStats", "GetCrawlIssues", "GetCrawlStats"):
        st, d = get(name, siteUrl=SITE)
        rows = d.get("d", []) if st == 200 else None
        if st != 200:
            print(f"  {name}: HTTP {st}")
        else:
            print(f"  {name}: {len(rows)} rows" + (f"  latest={rows[-1]}" if rows else "  (no data yet)"))


def priority_urls(limit):
    with urllib.request.urlopen(SITE + "sitemap.xml", timeout=90) as r:
        root = ElementTree.fromstring(r.read())
    locs = [e.text for e in root.findall(".//s:loc", NS)]
    must = [u for u in locs if u.rstrip("/") == SITE.rstrip("/")
            or u.endswith(("/electricians/", "/methodology/", "/claim/", "/advertise/"))]
    counties = [u for u in locs if "/county/" in u]
    cities = [u for u in locs if "/electricians/" in u and u.count("/") == 5 and u not in must]
    ents = [u for u in locs if "/electricians/" in u and u.count("/") == 6]
    ordered, seen = [], set()
    for group in (must, counties, cities, ents):
        for u in group:
            if u not in seen:
                seen.add(u)
                ordered.append(u)
    return ordered[:limit]


def submit_cities(limit):
    """Submit the largest city pages (by business count) that exist in the sitemap."""
    import csv as _csv, re as _re
    with urllib.request.urlopen(SITE + "sitemap.xml", timeout=90) as r:
        root = ElementTree.fromstring(r.read())
    have = {e.text.rstrip("/") for e in root.findall(".//s:loc", NS)}
    counts = list(_csv.DictReader(open(ROOT / "data/clean/city_counts.csv", encoding="utf-8")))
    counts.sort(key=lambda r: -int(r["businesses"]))
    out = []
    for r in counts:
        slug = _re.sub(r"[^A-Z0-9]+", "-", r["city"].strip().upper()).strip("-").lower()
        u = SITE + "electricians/" + slug
        if u in have:
            out.append(u)
        if len(out) >= limit:
            break
    if not out:
        raise SystemExit("no matching city pages in sitemap")
    print(f"submitting {len(out)} city pages for {SITE}")
    ok = 0
    for i in range(0, len(out), 100):
        batch = out[i:i + 100]
        st, body = post("SubmitUrlBatch", {"siteUrl": SITE, "urlList": batch})
        print(f"  batch {i // 100}: {len(batch)} -> HTTP {st} {body if st >= 400 else ''}")
        if st == 200:
            ok += len(batch)
    print(f"accepted={ok}/{len(out)}")
    try:
        import json as _json, datetime as _dt
        led = ROOT / "data/bwt_submitted.json"
        prev = _json.load(open(led)) if led.exists() else {}
        day = _dt.date.today().isoformat()
        prev.setdefault(day, [])
        prev[day] = sorted(set(prev[day]) | set(out))
        _json.dump(prev, open(led, "w"), indent=1)
        print("logged to data/bwt_submitted.json")
    except Exception as e:
        print("ledger skip:", e)


def submit(limit):
    urls = priority_urls(limit)
    if not urls:
        raise SystemExit("no urls found in sitemap")
    print(f"submitting {len(urls)} urls for {SITE}")
    ok = 0
    for i in range(0, len(urls), 100):
        batch = urls[i:i + 100]
        st, body = post("SubmitUrlBatch", {"siteUrl": SITE, "urlList": batch})
        print(f"  batch {i // 100}: {len(batch)} urls -> HTTP {st} {body if st >= 400 else ''}")
        if st == 200:
            ok += len(batch)
    print(f"accepted={ok}/{len(urls)}")


def feeds():
    st, d = get("GetFeeds", siteUrl=SITE)
    if st != 200:
        print("GetFeeds HTTP", st, d); return
    rows = d.get("d", [])
    if not rows:
        print("no sitemap registered with BWT for", SITE); return
    for f in rows:
        print(f"sitemap: {f.get('Url')} | status={f.get('Status')} | urls={f.get('UrlCount')} | lastCrawled={f.get('LastCrawled')}")


def submit_feed():
    feed = SITE + "sitemap.xml"
    st, body = post("SubmitFeed", {"siteUrl": SITE, "feedUrl": feed})
    print(f"SubmitFeed {feed} -> HTTP {st} {body if st >= 400 else '(accepted)'}")
    feeds()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("report")
    sub.add_parser("feeds")
    sub.add_parser("submit-feed")
    s = sub.add_parser("submit"); s.add_argument("--limit", type=int, default=100)
    sc = sub.add_parser("submit-cities"); sc.add_argument("--limit", type=int, default=100)
    a = ap.parse_args()
    if a.cmd == "submit-cities":
        submit_cities(a.limit)
    else:
        {"report": report, "feeds": feeds, "submit-feed": submit_feed}.get(a.cmd, lambda: submit(a.limit))()
