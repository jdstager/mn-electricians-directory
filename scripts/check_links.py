#!/usr/bin/env python3
"""Fail the build if the generated site contains a broken internal link.

Static directories rot quietly: a rollup page stops being generated, a slug changes, a breadcrumb
points at a county that has no page, and nothing errors — you just ship 404s that burn crawl budget.

This walks `site/dist`, extracts every relative href/src from every HTML file, resolves it against
the file's own directory, and exits 1 if anything is missing. External, mailto, tel and data URLs are
skipped (checking those would need the network and would make the build flaky).

Usage: python3 scripts/check_links.py [--limit N] [--quiet]
"""

from __future__ import annotations

import argparse
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "site" / "dist"
SKIP_SCHEMES = ("http://", "https://", "mailto:", "tel:", "data:", "javascript:", "//")


class LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ("href", "src") and value:
                self.links.append(value)


def is_internal(link: str) -> bool:
    low = link.strip().lower()
    if not low or low.startswith("#"):
        return False
    return not low.startswith(SKIP_SCHEMES)


def resolve(page: Path, link: str) -> Path:
    clean = link.split("#", 1)[0].split("?", 1)[0]
    target = (page.parent / clean).resolve()
    if clean.endswith("/"):
        return target / "index.html"
    if target.suffix:
        return target
    return target / "index.html"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=40, help="how many broken links to print")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    if not DIST.exists():
        print(f"no build output at {DIST} — run scripts/build_site.py first")
        return 2

    pages = sorted(DIST.rglob("*.html"))
    broken: list[tuple[str, str]] = []
    checked = 0

    for page in pages:
        try:
            parser = LinkParser()
            parser.feed(page.read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:  # noqa: BLE001 - a page that cannot be read is itself a failure
            print(f"could not read {page.relative_to(DIST)}: {exc}")
            return 2
        for link in parser.links:
            if not is_internal(link):
                continue
            checked += 1
            if not resolve(page, link).exists():
                broken.append((page.relative_to(DIST).as_posix(), link))

    if not args.quiet:
        print(f"checked {checked:,} internal links across {len(pages):,} pages")

    if broken:
        print(f"BROKEN: {len(broken)} internal link(s)")
        for page, link in broken[: args.limit]:
            print(f"  {page} -> {link}")
        if len(broken) > args.limit:
            print(f"  … and {len(broken) - args.limit} more")
        return 1

    if not args.quiet:
        print("no broken internal links")
    return 0


if __name__ == "__main__":
    sys.exit(main())
