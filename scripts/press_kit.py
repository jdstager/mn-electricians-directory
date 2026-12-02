#!/usr/bin/env python3
"""Generate press-kit.md from the same registry extract the site is built from.

Everything here is counted, never estimated. Re-run after each Thursday refresh so the
numbers in any pitch email are current.
"""
import ast, csv, glob, gzip, json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.load(open(ROOT / "config/state.json"))
CLEAN = ROOT / "data/clean"
OUT = ROOT / "press-kit.md"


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
        r["_classes"] = f(r.get("classes") or "[]")
        r["_lics"] = f(r.get("lics") or "[]")
    return rows


def load_licenses():
    f = glob.glob(str(CLEAN / "licenses_active_*.csv.gz")) + glob.glob(str(CLEAN / "licenses_active_*.csv"))
    if not f:
        return []
    op = gzip.open if f[0].endswith(".gz") else open
    with op(f[0], "rt", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def main():
    as_of = "see verdict-log (latest CI run)"
    cov = CLEAN / "coverage_report.json"
    if cov.exists():
        try:
            as_of = json.load(open(cov)).get("as_of") or as_of
        except Exception:
            pass

    ents = load_entities()
    lics = load_licenses()
    n_ent, n_lic = len(ents), len(lics)

    cls = Counter(r.get("license_type", "") for r in lics)
    counties = Counter(e["county"] for e in ents if e.get("county"))
    cities = Counter(e["city"] for e in ents if e.get("city"))
    single = [c for c, n in cities.items() if n == 1]
    top5_share = sum(n for _, n in counties.most_common(5)) / n_ent if n_ent else 0
    multi = sum(1 for e in ents if len(e["_lics"]) >= 2)
    phone_lic = sum(1 for r in lics if (r.get("phone") or "").strip())

    L = []
    a = L.append
    a(f"# Press kit — {CONFIG['site_name']}")
    a("")
    a(f"Registry source: {CONFIG['source_name']} · extract date: {as_of}")
    a(f"Public page for citation: {CONFIG['canonical_base'].rstrip('/')}/statistics/")
    a("")
    a("All figures counted from the extract above. No estimates, samples or projections.")
    a("")
    a("> Numbers move as the registry moves. If the live /statistics/ page shows different values, "
      "the live page is current — re-run this script after `pull_data.py` + `prep.py`.")
    a("")
    a("## Headline numbers")
    a("")
    a(f"- **{n_lic:,}** active {CONFIG['state_name']} electrician licenses in the registry")
    a(f"- **{n_ent:,}** distinct licensed electrical businesses (deduplicated by name + address)")
    a(f"- **{len(counties)}** counties represented; **{len(cities):,}** cities and towns with at least one")
    a(f"- **{len(single):,}** towns in the state have exactly **one** licensed electrical business")
    a(f"- The **top 5 counties hold {top5_share:.0%}** of all licensed businesses")
    a(f"- **{multi:,}** businesses hold two or more licenses")
    a(f"- **{phone_lic / n_lic:.0%}** of registry license records carry a phone number")
    a("")
    a("## Licenses by class")
    a("")
    a("| Class | Licenses | Share |")
    a("|---|---|---|")
    for k, v in cls.most_common(8):
        a(f"| {k} | {v:,} | {v / n_lic:.0%} |")
    a("")
    a("## Counties with the most licensed businesses")
    a("")
    a("| County | Businesses |")
    a("|---|---|")
    for k, v in counties.most_common(10):
        a(f"| {k.title()} | {v:,} |")
    a("")
    a("## Cities with the most licensed businesses")
    a("")
    a("| City | Businesses |")
    a("|---|---|")
    for k, v in cities.most_common(10):
        a(f"| {k.title()} | {v:,} |")
    a("")
    a("## Three angles that carry a story")
    a("")
    a(f"1. **Concentration.** {top5_share:.0%} of licensed electrical businesses sit in five counties — "
      "the rest of the state is thin. Compare the map of licenses against where people actually live.")
    a(f"2. **The one-electrician town.** {len(single):,} towns have a single licensed business. "
      "If that business closes or retires, the town has no licensed electrical contractor on the registry.")
    a(f"3. **The licensing pipeline.** {cls.most_common(1)[0][1]:,} of {n_lic:,} licenses "
      f"({cls.most_common(1)[0][1] / n_lic:.0%}) are journeyman-level, against "
      f"{cls.get('Electrical Contractor', cls.get('Electrical Contractor (Class A)', 0)):,} contractor licenses — "
      "the ratio that determines how much supervised work the state can absorb.")
    a("")
    a("## Suggested citation")
    a("")
    a("```")
    a(f"{CONFIG['site_name']}. \"{CONFIG['state_name']} electrician licensing statistics.\" "
      f"Retrieved {as_of}, from {CONFIG['canonical_base'].rstrip('/')}/statistics/")
    a("```")
    a("")
    a("## Method note (paste if asked)")
    a("")
    a(f"Compiled from {CONFIG['source_name']}, downloaded and deduplicated by script; every individual "
      f"license can be verified at {CONFIG['verify_url']}. The directory publishes its ordering rules at "
      f"{CONFIG['canonical_base'].rstrip('/')}/methodology/ and takes no paid placement.")
    a("")
    OUT.write_text("\n".join(L) + "\n")
    print(f"wrote {OUT} ({n_lic:,} licenses, {n_ent:,} businesses, {len(single):,} single-business towns)")


if __name__ == "__main__":
    main()
