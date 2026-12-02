#!/usr/bin/env python3
"""Generate per-metro outreach one-pagers from config/metros.json.

Each brief carries the metro's own counted numbers, the exact page URLs to cite,
and a ready-to-send email with the recipient-specific facts already in it.

  python3 scripts/metro_brief.py            # all metros in config/metros.json
  python3 scripts/metro_brief.py houston    # one
"""
import ast, csv, glob, gzip, json, re, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.load(open(ROOT / "config/state.json"))
CLEAN = ROOT / "data/clean"
BRIEFS = ROOT / "briefs"
BASE = CONFIG["canonical_base"].rstrip("/")


def slugify(s):
    s = re.sub(r"[^A-Z0-9]+", "-", (s or "").strip().upper())
    return s.strip("-").lower() or "x"


def load_entities():
    rows = list(csv.DictReader(open(CLEAN / "businesses.csv", encoding="utf-8")))
    def f(v):
        if isinstance(v, list):
            return v
        try:
            return ast.literal_eval(v)
        except Exception:
            return []
    for r in rows:
        r["_lics"] = f(r.get("lics") or "[]")
    return rows


def load_licenses():
    f = glob.glob(str(CLEAN / "licenses_active_*.csv.gz")) + glob.glob(str(CLEAN / "licenses_active_*.csv"))
    if not f:
        return []
    op = gzip.open if f[0].endswith(".gz") else open
    with op(f[0], "rt", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def as_of():
    p = CLEAN / "coverage_report.json"
    if p.exists():
        try:
            return json.load(open(p)).get("as_of") or "recent extract"
        except Exception:
            pass
    return "recent extract"


def brief(metro, ents, lics, date, state_total):
    counties = set(metro["counties"])
    cities = {c.upper() for c in metro.get("cities", [])}
    in_metro = [e for e in ents if (e.get("county") in counties) or (e.get("city", "").upper() in cities)]
    metro_cities = Counter(e["city"] for e in in_metro if e.get("city"))
    single = [c for c, n in metro_cities.items() if n == 1]
    m_lics = [l for l in lics if l.get("county") in counties]
    cls = Counter(l.get("license_type", "") for l in m_lics) or Counter(
        c for e in in_metro for c in (e.get("classes") if isinstance(e.get("classes"), list) else []))
    n_lic = sum(cls.values()) or len(in_metro)
    top_cities = metro_cities.most_common(5)
    primary_county = metro["counties"][0]
    county_url = f"{BASE}/county/{slugify(primary_county)}/"
    city_url = f"{BASE}/electricians/{slugify(metro.get('primary_city') or metro.get('cities', [''])[0])}/"
    stats_url = f"{BASE}/statistics/"

    L = []
    a = L.append
    a(f"# {metro['name']} — outreach one-pager")
    a("")
    a(f"Registry extract: {date} · source: {CONFIG['source_name']}")
    a("")
    a("## The numbers for this metro")
    a("")
    a(f"- **{len(in_metro):,}** licensed electrical businesses across {len(counties)} counties")
    a(f"- **{len(metro_cities):,}** cities and towns with at least one; **{len(single):,}** of them have exactly one")
    a(f"- **{n_lic:,}** licenses behind those businesses")
    if cls:
        j = cls.most_common(1)[0]
        a(f"- Largest class: **{j[0]}** ({j[1]:,})")
    a("")
    a("Top cities in the metro:")
    a("")
    for c, n in top_cities:
        a(f"- {c.title()} — {n:,} businesses · {BASE}/electricians/{slugify(c)}/")
    a("")
    a("## Pages to cite in the email")
    a("")
    a(f"- County page: {county_url}")
    a(f"- City page: {city_url}")
    a(f"- Statewide statistics + citation line: {stats_url}")
    a("")
    share = len(in_metro) / state_total if state_total else 0
    a("## The angle that fits this metro")
    a("")
    if len(single) >= 15:
        angle = (f"{len(single):,} towns in {metro['name']} have exactly one licensed electrical business. "
                 "If that owner retires, the town has no licensed electrician on the registry.")
        hook_line = (f"The local detail that surprised me: {len(single)} of those towns have exactly one licensed\n"
                     "electrical business. If that owner retires, the town has no licensed electrician on the registry.")
        subject = f"{metro['name']} has {len(in_metro):,} licensed electrician businesses — and {len(single)} towns with exactly one"
    else:
        angle = (f"{share:.0%} of every licensed electrical business in the state sits in these {len(counties)} counties. "
                 f"The rest of the state shares the remainder, which is the story.")
        hook_line = (f"What stands out is concentration: {share:.0%} of every licensed electrical business in the\n"
                     f"state sits in these {len(counties)} counties, while the rest of the state shares the remainder.")
        subject = f"{share:.0%} of {CONFIG['state_name']}'s licensed electricians work in {metro['name']}"
    a(angle)
    a("")
    a("## Ready-to-send email")
    a("")
    a("Subject options:")
    a("")
    a(f"1. {subject}")
    a(f"2. How concentrated is electrical contracting in {metro['name']}?")
    a("")
    a("```")
    a(f"Hi {{{{first name}}}},")
    a("")
    a(f"I maintain a directory built directly from the {CONFIG['agency_name']} license registry, and I pulled")
    a(f"the numbers for {metro['name']}: {len(in_metro):,} licensed electrical businesses across")
    a(f"{len(counties)} counties, in {len(metro_cities):,} cities and towns.")
    a("")
    for ln in hook_line.split("\n"):
        a(ln)
    a("")
    a(f"Breakdown by city and county, with the extraction date and a citable source line:")
    a(f"{metro_url_line(metro, county_url)}")
    a("")
    a("Happy to send the underlying CSV or a custom cut for your coverage area. No cost — and I'm not")
    a("asking for a link. If the numbers are useful, use them.")
    a("")
    a(f"{CONFIG.get('owner_name', '{{your name}}')}")
    a(f"{CONFIG.get('contact_email') or '{{your email}}'}")
    a("")
    a("(Send from the mailbox at that address if it exists; otherwise send from your own address and")
    a(" add: Reply-To: " + (CONFIG.get('contact_email') or 'claims@your-domain') + ")")
    a("```")
    a("")
    a("## Who to send it to (find, don't guess)")
    a("")
    a(f"- `{metro['name']} business journal` — the business desk, not the newsroom")
    a(f"- `{metro['name']} chamber of commerce` — ask whether they keep a consumer resource list")
    a(f"- `{primary_county.title()} county economic development` — business-resources pages")
    a("- Local property-management association — vendor-list audience")
    a("")
    a("Rules: one email per outlet, real first name in the greeting, no second message before 10 days.")
    a("")
    BRIEFS.mkdir(exist_ok=True)
    out = BRIEFS / f"{metro['slug']}.md"
    out.write_text("\n".join(L) + "\n")
    print(f"wrote {out.relative_to(ROOT)} ({len(in_metro):,} businesses, {len(single)} single-business towns)")


def metro_url_line(metro, county_url):
    return county_url


def main():
    cfg = json.load(open(ROOT / "config/metros.json"))
    only = sys.argv[1] if len(sys.argv) > 1 else None
    ents, lics, date = load_entities(), load_licenses(), as_of()
    for m in cfg["metros"]:
        if only and m["slug"] != only:
            continue
        brief(m, ents, lics, date, len(ents))


if __name__ == "__main__":
    main()
