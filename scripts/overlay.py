#!/usr/bin/env python3
"""Owner overlays for the directory: claims and enhanced listings.

Overlays live in data/overlays/<entity-slug>.json and are merged at build time.
Ranking never reads them: they only add owner-submitted fields and a verified badge.

Usage:
  python3 scripts/overlay.py list
  python3 scripts/overlay.py claim   <slug> --name "Business" [--on 2026-12-05] [--via email]
  python3 scripts/overlay.py enhance <slug> --description "..." [--services "panel,ev"] \
                                     [--hours "Mon-Fri 7-5"] [--website https://x] [--phone 555...]
  python3 scripts/overlay.py show    <slug>
  python3 scripts/overlay.py remove  <slug>
"""
import argparse, csv, json, sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OVL = ROOT / "data/overlays"
BUS = ROOT / "data/clean/businesses.csv"


def known_slugs():
    """Entity slugs are computed at build time: read them from the built site."""
    ent = ROOT / "site/dist/electricians"
    if not ent.exists():
        return None
    out = set()
    for p in ent.glob("*/*/index.html"):
        out.add(p.parent.name)
    return out or None


def path_for(slug):
    return OVL / f"{slug}.json"


def load(slug):
    p = path_for(slug)
    return json.load(open(p)) if p.exists() else {"slug": slug}


def save(data):
    OVL.mkdir(parents=True, exist_ok=True)
    json.dump(data, open(path_for(data["slug"]), "w"), indent=2, ensure_ascii=False)
    print("wrote", path_for(data["slug"]))


def need_valid(slug):
    known = known_slugs()
    if known is not None and slug not in known:
        sys.exit(f"error: no entity with slug {slug!r} in the built site (run build_site.py first)")
    return slug


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list")
    s = sub.add_parser("claim")
    s.add_argument("slug"); s.add_argument("--name", default=""); s.add_argument("--on", default=str(date.today()))
    s.add_argument("--via", default="email")
    s = sub.add_parser("enhance")
    s.add_argument("slug")
    for f in ("description", "hours", "website", "phone"):
        s.add_argument(f"--{f}", default=None)
    s.add_argument("--services", default=None)
    s = sub.add_parser("show"); s.add_argument("slug")
    s = sub.add_parser("remove"); s.add_argument("slug")

    a = ap.parse_args()

    if a.cmd == "list":
        if not OVL.exists():
            print("no overlays yet"); return
        for f in sorted(OVL.glob("*.json")):
            d = json.load(open(f))
            flags = ",".join(k for k in ("claimed", "enhanced") if d.get(k)) or "-"
            print(f"{d['slug']:44s} {flags:18s} {d.get('claimed_on','')}")
        return

    if a.cmd == "show":
        print(json.dumps(load(need_valid(a.slug)), indent=2)); return

    if a.cmd == "remove":
        p = path_for(need_valid(a.slug))
        if p.exists():
            p.unlink(); print("removed", p)
        else:
            print("nothing at", p)
        return

    if a.cmd == "claim":
        d = load(need_valid(a.slug))
        d["claimed"] = True
        d["claimed_on"] = a.on
        d["verified_via"] = a.via
        if a.name:
            d["claimed_name"] = a.name
        save(d); return

    if a.cmd == "enhance":
        d = load(need_valid(a.slug))
        # HONESTY GUARD, added 2026-12-31: build_site.py never reads `enhanced` — verified by setting it
        # on a listing and rebuilding, which produced a page with zero occurrences of the word. A paid
        # enhanced listing therefore renders exactly like a free claim, and the /advertise/ benefits
        # (badge, description, services, hours, website) are already what claiming gives for nothing.
        # Do not accept payment for it until the renderer honours the flag.
        print("WARNING: `enhanced` is recorded but NOT rendered. Nothing on the page changes, and the")
        print("         free claim already provides the same benefits. Do not take payment for it.")
        d["enhanced"] = True
        for f in ("description", "hours", "website", "phone"):
            v = getattr(a, f)
            if v:
                d["phone_public" if f == "phone" else f] = v
        if a.services:
            d["services"] = [x.strip() for x in a.services.split(",") if x.strip()]
        save(d); return


if __name__ == "__main__":
    main()
