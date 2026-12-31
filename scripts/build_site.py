#!/usr/bin/env python3
"""Build the flat static directory site from data/clean/*.

Design rules (from the adopted play):
- Flat HTML/CSS, no images required, no JS, no build deps (stdlib only).
- Concrete slugs, one page per city with >=3 entities; 1-2 entity towns
  roll up onto their county page (anti-thin-pages rule).
- Schema.org JSON-LD on listings (Electrician = LocalBusiness subtype),
  ItemList on city pages, BreadcrumbList everywhere.
- Every listing links to the state licensing agency's public search for verification.
- No "best" overclaim in headings: pages say what the data is.

Output: site/dist/
"""
import csv, hashlib, html, json, re
from collections import Counter, defaultdict
from datetime import date, timedelta
from urllib.parse import quote
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.load(open(ROOT / "config/state.json"))
STATE = CONFIG["postal"]          # "TX"
STATE_NAME = CONFIG["state_name"] # "Texas"
TRADE = CONFIG["trade_noun"]      # "Electricians"
CLEAN = ROOT / "data/clean"
DIST = ROOT / "site/dist"

SITE_NAME = CONFIG["site_name"]
TDLR_SEARCH = CONFIG["verify_url"]
TDLR_LABEL = CONFIG["verify_label"]
AS_OF = None      # set from coverage_report
LASTMOD = None    # sitemap <lastmod>: the data snapshot date, never the build clock
ESCAPE = html.escape
CITY_ONLY_LICENSES = {(r["class"], r["number"]) for r in CONFIG.get("city_only_licenses", [])}

# ---------------------------------------------------------------- helpers

def proper_case(city):
    c = city.title()
    for a, b in [("Mckinney", "McKinney"), ("Mcallen", "McAllen"), ("Mccamey", "McCamey"),
                 ("Mclennan", "McLennan"), ("Mcallen", "McAllen"), ("Mcallen", "McAllen"),
                 ("Mcallen", "McAllen"), ("Mcallen", "McAllen"), ("Mcallen", "McAllen")]:
        c = c.replace(a, b)
    for pref in ("Mc", "Mac", "O'"):
        for word in c.split():
            if word.startswith(pref) and len(word) > len(pref):
                c = c.replace(word, pref + word[len(pref)].upper() + word[len(pref)+1:])
    return c


def slugify(s):
    s = re.sub(r"[^A-Z0-9]+", "-", (s or "").strip().upper())
    s = s.strip("-").lower()
    return s or "x"


# depth-aware relative links: pass depth int, compute prefix
def up(depth):
    return "" if depth == 0 else "../" * depth


def fmt_phone(p):
    p = (p or "").strip()
    if len(p) == 10 and p.isdigit():
        return f"({p[:3]}) {p[3:6]}-{p[6:]}"
    return p


def maps_link(e):
    # Address-string links: the dataset's own geocode column falls back to
    # city centroids on rows whose street geocode failed, which would print
    # a fake-precise pin. Google Maps geocodes the full address at click time.
    q = "+".join([e["line1"], proper_case(e["city"]).replace(" ", "+"), STATE, e["zip"]])
    return f"https://www.google.com/maps/search/?api=1&query={q}"


def city_only(e):
    return any((lic["class"], lic["n"]) in CITY_ONLY_LICENSES for lic in e["lics"])


def public_location(e, display_city):
    if city_only(e):
        return f"{display_city}, {STATE}"
    return f'{e["line1"]}, {display_city} {STATE} {e["zip"]}'


PAGE_HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<link rel="icon" href="data:,">
<link rel="canonical" href="{canonical}">
<link rel="stylesheet" href="{css}">
{jsonld}
</head>
<body>
<header class="site">
  <a class="brand" href="{home}">{site_name}</a>
  <nav><a href="{state_href}">All cities</a> · <a href="{meth_href}">Methodology</a>{ads_nav}{claim_nav}</nav>
</header>
<main>
{body}
</main>
<footer>
<p>Sources: {source_name}, as of {as_of}. Not affiliated with or endorsed by the licensing agency. License details listed here are public record; verify any license at <a href="{tdlr}" rel="nofollow">{verify_label}</a>.</p>
<p><a href="{meth_href}">Ranking methodology</a> · <a href="{stats_href}">Statistics</a></p>
</footer>
</body>
</html>"""


CHANNEL_FORM = (CONFIG.get("contact_form_action") or "").strip()
CHANNEL_EMAIL = (CONFIG.get("contact_email") or "").strip()
CHANNEL_READY = bool(CHANNEL_FORM or CHANNEL_EMAIL)
CLAIMS = bool(CONFIG.get("claims_enabled")) and CHANNEL_READY
ADS = bool(CONFIG.get("ads_enabled")) and CHANNEL_READY
CLAIM_NAV = ' · <a href="{href}">Claim a listing</a>'
ADS_NAV = ' · <a href="{href}">For businesses</a>'

CANON = CONFIG.get("canonical_base", "").rstrip("/")

OVERLAY_DIR = ROOT / "data/overlays"


# Populated by main(): cities that have a page of their own, grouped by county.
COUNTY_PAGES = set()
CITIES_BY_COUNTY = defaultdict(list)
ENTITY_COUNT = {}


def load_overlays():
    out = {}
    if OVERLAY_DIR.exists():
        for f in sorted(OVERLAY_DIR.glob("*.json")):
            try:
                d = json.load(open(f))
            except Exception:
                continue
            if d.get("slug"):
                out[d["slug"]] = d
    return out


OVERLAYS = load_overlays()



_INDEX_HREF = re.compile(r'href="((?!https?://)[^"]*)/index\.html"')
_BARE_INDEX = re.compile(r'href="index\.html"')


def clean_internal_hrefs(html):
    """Point internal links at the canonical directory URL, not the /index.html duplicate.

    Every page is served both at /x/ and at /x/index.html, and the canonical tags name the directory
    form — so an internal link to /x/index.html asks Google to crawl a URL that can never be indexed.
    Measured 2026-12-31: 90% of internal hrefs used the /index.html form, and Search Console reported
    2,349 Minnesota pages as "Alternate page with proper canonical tag". External links are untouched.
    """
    html = _INDEX_HREF.sub(r'href="\1/"', html)
    return _BARE_INDEX.sub('href="./"', html)


def page(title, desc, depth, body, jsonld="", path=""):
    d = up(depth)
    html = PAGE_HEAD.format(
        title=ESCAPE(title), desc=ESCAPE(desc), css=d + "static/site.css",
        home=d + "index.html",
        state_href=d + "electricians/index.html", meth_href=d + "methodology/index.html",
        claim_nav=(CLAIM_NAV.format(href=d + "claim/index.html") if CLAIMS else ""),
        ads_nav=(ADS_NAV.format(href=d + "advertise/index.html") if ADS else ""),
        stats_href=d + "statistics/index.html",
        canonical=((CANON + "/" + path) if path else (CANON + "/")),
        tdlr=TDLR_SEARCH, verify_label=TDLR_LABEL, as_of=AS_OF,
        source_name=CONFIG["source_name"], site_name=SITE_NAME, body=body, jsonld=jsonld)
    return clean_internal_hrefs(html)


MICRO_CSS = """:root{--ink:#16181d;--mut:#5a5f6b;--line:#e6e8ec;--bg:#fff;--accent:#0b5cad}
*{box-sizing:border-box}body{margin:0;font:16px/1.55 -apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:var(--ink);background:var(--bg)}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
header.site{display:flex;gap:1.5rem;align-items:baseline;justify-content:space-between;padding:.9rem 1.2rem;border-bottom:1px solid var(--line)}
.brand{font-weight:700;font-size:1.05rem;color:var(--ink)}
main{max-width:44rem;margin:0 auto;padding:1.2rem}
.facts{width:100%;border-collapse:collapse;margin:.6rem 0;font-size:.95rem}
.facts th,.facts td{text-align:left;padding:.4rem .5rem;border-bottom:1px solid var(--line)}
.facts th{font-size:.8rem;text-transform:uppercase;letter-spacing:.03em;color:var(--mut)}
.cite{background:#f6f8fa;border:1px solid var(--line);border-radius:4px;padding:.7rem;white-space:pre-wrap;font-size:.88rem}
.intake label{display:block;margin:.65rem 0;font-weight:600;font-size:.92rem}
.intake input,.intake textarea,.intake select{display:block;width:100%;margin-top:.25rem;padding:.45rem .5rem;border:1px solid var(--line);border-radius:4px;font:inherit;font-weight:400}
.cta{display:inline-block;padding:.6rem 1rem;border-radius:4px;background:var(--accent);color:#fff;font-weight:600}
.intake button{margin-top:.5rem;padding:.6rem 1rem;border:0;border-radius:4px;background:var(--accent);color:#fff;font:inherit;font-weight:600;cursor:pointer}
h1{font-size:1.45rem;margin:.4rem 0 .3rem}h2{font-size:1.05rem;margin:1.2rem 0 .4rem;color:var(--ink)}
p.lede{color:var(--mut);margin:.2rem 0 1rem}
ul.plain{list-style:none;margin:0;padding:0}
ul.plain li{padding:.55rem 0;border-bottom:1px solid var(--line)}
ul.plain li:last-child{border-bottom:0}
.name{font-weight:600}
.cls{display:inline-block;font-size:.72rem;border:1px solid var(--line);border-radius:4px;padding:.05rem .35rem;margin-left:.35rem;color:var(--mut)}
.meta{color:var(--mut);font-size:.85rem}
.crumbs{font-size:.8rem;color:var(--mut);margin-bottom:.6rem}
ul.cities{columns:3 10rem;margin:0;padding-left:1.1rem}
ul.cities li{margin:.15rem 0}
table{border-collapse:collapse;width:100%}
footer{max-width:44rem;margin:0 auto;padding:1rem 1.2rem 2rem;color:var(--mut);font-size:.8rem;border-top:1px solid var(--line);margin-top:2rem}
.bigtiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(11rem,1fr));gap:.5rem;margin:1rem 0}
.bigtiles a{border:1px solid var(--line);border-radius:8px;padding:.55rem .7rem;display:flex;justify-content:space-between;color:var(--ink)}
.bigtiles a span.n{color:var(--mut)}"""

# ---------------------------------------------------------------- loaders

def load():
    global AS_OF, LASTMOD
    entities = list(csv.DictReader(open(CLEAN / "businesses.csv")))
    import ast as _ast
    for e in entities:
        e["classes"] = _ast.literal_eval(e["classes"])
        e["lics"] = _ast.literal_eval(e["lics"])
        e["latlon"] = _ast.literal_eval(e["latlon"]) if e["latlon"] else None
        e["tenure_years"] = float(e.get("tenure_years") or 0)
        e["enf"] = 1 if str(e.get("enf") or "0").strip() in ("1", "True", "true") else 0
        e["email"] = (e.get("email") or "").strip()
        e["entity_key"] = (
            e["name_norm"] + "::" + e["city"] + "::" + e["line1"]
        )
        slug_seed = slugify(e["name_norm"]) + "-" + e["lics"][0]["n"] if e["lics"] else slugify(e["name_norm"])
        # stable slug: name + city-short-hash to avoid collisions
        h = hashlib.md5(e["entity_key"].encode()).hexdigest()[:6]
        e["slug"] = f"{slugify(e['name_norm'])[:60]}-{h}"
    rep = json.load(open(CLEAN / "coverage_report.json"))
    AS_OF = rep["as_of"]
    # <lastmod> must describe when the page content changed, not when this build ran. Every page
    # embeds the registry date and its licence counts, so the honest value is the data snapshot —
    # optionally overridden by `content_updated` in config when templates change without new data.
    # Before 2026-12-31 this was str(date.today()), so all ~11.5k URLs claimed to change daily.
    LASTMOD = max(str(AS_OF), str(CONFIG.get("content_updated") or ""))
    return entities, rep


def rank_key(e):
    more = max([CLASS_RANK.get(l["class"], 0) for l in e["lics"]], default=0)
    return (-more, -e["tenure_years"], e["enf"], -(len(e["lics"])), 0 if e["phone"] else 1, e["name_norm"])


CLASS_RANK = CONFIG["class_rank"]

CLS_BADGE = CONFIG["class_badge"]


def lic_line(l):
    exp = l["exp"]
    return f"{CLS_BADGE.get(l['class'], l['class'])} #{l['n']} · valid through {exp}"


# ---------------------------------------------------------------- pages

def city_body(entities, city, disp, county, depth=2):
    ents = sorted(entities, key=rank_key)
    count = len(ents)
    body = [f'<div class="crumbs"><a href="{up(depth)}index.html">Home</a> › <a href="index.html">All cities</a> › {ESCAPE(disp)}</div>']
    body.append(f"<h1>{TRADE} in {ESCAPE(disp)}, {STATE}</h1>")
    body.append(f'<p class="lede">{count} state-licensed businesses with an address in {ESCAPE(disp)}, {STATE_NAME}, from the {CONFIG["agency_name"]} public registry as of {AS_OF}. Licensed by class: {",".join(sorted({CLS_BADGE[l["class"]] for e in ents for l in e["lics"]}))}.</p>')

    _masters = sum(1 for e in ents if str(e.get("has_master", "0")).strip() in ("1", "True", "true"))
    _cutoff = (date.fromisoformat(AS_OF) + timedelta(days=120)).isoformat() if AS_OF else ""
    _soon = sum(1 for e in ents for l in e["lics"] if _cutoff and l.get("exp") and l["exp"] <= _cutoff)
    _facts = []
    if _masters:
        _facts.append(f"{_masters} of the {count} hold a master licence")
    if _soon:
        _facts.append(f"{_soon} licence{'s' if _soon != 1 else ''} expire within 120 days")
    if _facts:
        body.append(f'<p class="meta">Also in {ESCAPE(disp)}: {'; '.join(_facts)}.</p>')
    items = []
    if CONFIG.get("quote_enabled") and CONFIG.get("quote_email"):
        _subj = f"Quote request: {disp}, {STATE}"
        _msg = (f"Hi,\n\nI need an electrician in {disp}, {STATE}.\n\n"
                "Work needed:\nWhen:\nProperty address or area:\nBest way to reach me:\n")
        _href = (f"mailto:{CONFIG['quote_email']}?subject={quote(_subj)}&body={quote(_msg)}")
        body.append('<p class="cta"><a class="button" href="' + _href + '">Request a quote in '
                    + ESCAPE(disp) + '</a> <span class="meta">Tell us what you need and we forward it to '
                    'licensed businesses in this city. No fee to you.</span></p>')

    _by_class = Counter(l["class"] for e in ents for l in e["lics"])
    if len(_by_class) > 1:
        _rows = "".join(
            f'<tr><td>{ESCAPE(cls)}</td><td><strong>{n:,}</strong></td></tr>'
            for cls, n in _by_class.most_common())
        body.append('<h2>Licences on record in ' + ESCAPE(disp) + '</h2>')
        body.append('<p class="meta">Counted from the same registry extract, ' + ESCAPE(AS_OF)
                    + '. A business can hold more than one class, so the rows sum above the business '
                    'count.</p>')
        body.append('<table class="plain"><tr><th>Licence class</th><th>Licences</th></tr>'
                    + _rows + '</table>')
    body.append('<ul class="plain">')
    for e in ents:
        href = f"{e['slug']}/index.html"
        classes = "".join(f'<span class="cls">{CLS_BADGE.get(l["class"], l["class"])}</span>' for l in e["lics"][:4])
        _quote = ""
        if CONFIG.get("quote_enabled") and CONFIG.get("quote_email"):
            _qs = f"Quote request: {e['name']} ({disp}, {STATE})"
            _qm = (f"Hi,\n\nI would like a quote from {e['name']} in {disp}, {STATE}.\n\n"
                   "Work needed:\nWhen:\nProperty address or area:\nBest way to reach me:\n")
            _quote = (f' · <a href="mailto:{CONFIG["quote_email"]}?subject={quote(_qs)}'
                      f'&body={quote(_qm)}">request a quote</a>')
        body.append(
            f'<li><a class="name" href="{href}">{ESCAPE(proper_case(e["name"].title() if e["name"].isupper() else e["name"]))}</a>{classes}'
            f'<br><span class="meta">{ESCAPE(public_location(e, disp))}'
            + (f' · <a href="{maps_link(e)}" rel="nofollow">map</a>' if not city_only(e) else "")
            + (f' · {fmt_phone(e["phone"])}' if e["phone"] else "")
            + f' · {ESCAPE(lic_line(e["lics"][0]))}' + _quote + '</span></li>')
        items.append({"@type": "ListItem", "position": len(items) + 1,
                      "name": e["name"].title() if e["name"].isupper() else e["name"],
                      "url": f"electricians/{slugify(city)}/{e['slug']}/"})
    body.append("</ul>")
    _sib = [x for x in CITIES_BY_COUNTY.get(county or "Other towns", []) if x.upper() != city.upper()][:12]
    if _sib:
        body.append(f'<h2>More electricians in {ESCAPE(county or "the area")} County</h2>')
        body.append('<ul class="plain">' + "".join(
            f'<li><a class="name" href="../{slugify(x)}/index.html">{ESCAPE(proper_case(x))}</a>'
            f'<span class="meta">{ENTITY_COUNT.get(x, 0)} licensed businesses</span></li>'
            for x in _sib) + "</ul>")
    if county and county in COUNTY_PAGES:
        body.append(f'<p class="meta">Browse the whole <a href="../../county/{slugify(county)}/index.html">'
                    f'{ESCAPE(county)} County</a> page, or <a href="../index.html">all cities</a> in {STATE_NAME}.</p>')
    else:
        body.append(f'<p class="meta">Browse <a href="../index.html">all {STATE_NAME} cities</a>.</p>')

    body.append(f'<p class="meta">Every licensed electrical business in {ESCAPE(disp)} with an on-file address appears above. See <a href="{up(depth)}methodology/index.html">how this list is built</a>.</p>')
    ld = {"@context": "https://schema.org", "@type": "ItemList", "name": f"{TRADE} in {disp}, {STATE}", "numberOfItems": count, "itemListElement": items}
    return "\n".join(body), json.dumps(ld)


def main():
    global DIST
    import shutil
    # staged build + swap: never rm via shell, never serve a half-written tree
    staged = ROOT / "site/dist.staged"
    if staged.exists():
        shutil.rmtree(staged)
    staged.mkdir(parents=True, exist_ok=True)
    DIST = staged
    entities, rep = load()
    DIST.mkdir(parents=True, exist_ok=True)
    (DIST / "static").mkdir(exist_ok=True)
    (DIST / "static/site.css").write_text(MICRO_CSS)

    # index by city / county
    by_city = defaultdict(list)
    for e in entities:
        if e["city"]:
            by_city[e["city"]].append(e)
    county_of = {e["city"]: e["county"] for e in entities}
    cities_ge3 = [c for c, es in by_city.items() if len(es) >= 3]
    for _c, _es in by_city.items():
        ENTITY_COUNT[_c] = len(_es)
        if len(_es) >= 3:
            CITIES_BY_COUNTY[county_of.get(_c, "") or "Other towns"].append(_c)
    for _cty in CITIES_BY_COUNTY:
        CITIES_BY_COUNTY[_cty] = sorted(CITIES_BY_COUNTY[_cty], key=lambda x: -ENTITY_COUNT[x])
    small = [c for c, es in by_city.items() if 0 < len(es) < 3]
    county_small = defaultdict(list)
    COUNTY_PAGES.clear()
    for c in small:
        county_small[county_of.get(c, "") or "Other towns"].append((c, by_city[c]))
    COUNTY_PAGES.update(cn for cn in county_small if cn != "Other towns")

    total_entities = len(entities)
    n_city_pages = len(cities_ge3)
    n_counties_rollup = len(county_small)

    # ---------------- homepage
    top = sorted(by_city.items(), key=lambda kv: -len(kv[1]))[:60]
    tiles = "".join(f'<a href="electricians/{slugify(c)}/index.html">{proper_case(c.title())}<span class="n">{len(es)}</span></a>'
                    for c, es in top)
    home_body = f"""
<h1>{ESCAPE(SITE_NAME)}</h1>
<p class="lede">Every {STATE_NAME}-licensed business with an on-file business address —
{total_entities:,} verified listings across {rep['cities']:,} {STATE_NAME} cities, from the
{CONFIG["agency_name"]} public registry as of {AS_OF}. No paid placement, no fake reviews;
ranked by verifiable license signals only.</p>
<div class="bigtiles">{tiles}</div>
<p><a href="electricians/index.html">Browse all {rep['cities']:,} cities →</a> ·
<a href="methodology/index.html">How this directory is built →</a></p>
"""
    (DIST / "index.html").write_text(page(
        f"{SITE_NAME} — licensed electricians in {rep['cities']:,} {STATE_NAME} cities",
        f"Verified directory of {total_entities:,} state-licensed electrical businesses in {STATE_NAME}, from the {CONFIG['agency_name']} registry as of {AS_OF}.",
        0, home_body, path=""))

    # ---------------- state page (all cities by county)
    county_cities = defaultdict(list)
    for c in sorted(by_city, key=lambda x: -len(by_city[x])):
        d = proper_case(c)
        n = len(by_city[c])
        county = county_of.get(c, "") or "Other towns"
        if n >= 3:
            link = f'<a href="{slugify(c)}/index.html">{d}</a>'
        else:
            link = (f'<a href="../county/{slugify(county)}/index.html">{d}</a>'
                    f' <span class="meta">({n}, county page)</span>')
        county_cities[county].append((n, c, d, link))
    sc = [f"<h2>{ESCAPE(proper_case(cn))} County</h2><ul class='cities'>" +
          "".join(f"<li>{link}</li>" for _, _, _, link in sorted(lst, reverse=True)) + "</ul>"
          for cn, lst in sorted(county_cities.items())]
    state_body = f"""
<div class="crumbs"><a href="{up(1)}index.html">Home</a> › All cities</div>
<h1>All covered {STATE_NAME} cities</h1>
<p class="lede">{rep['cities']:,} cities / census-designated places appear in the registry as of {AS_OF}.
Cities with three or more licensed businesses have their own page; smaller towns are grouped on their county page.</p>
{''.join(sc)}
"""
    (DIST / "electricians").mkdir(parents=True, exist_ok=True)
    (DIST / "electricians/index.html").write_text(
        page(f"All cities — {SITE_NAME}",
             f"Complete city index: licensed electrical businesses by {STATE_NAME} city, from the {CONFIG['agency_name']} registry ({AS_OF}).",
             1, state_body, path="electricians/"))

    # ---------------- county rollups for small towns
    county_urls = []
    for cn, lst in sorted(county_small.items()):
        cslug = slugify(cn)
        rows = []
        for c, es in sorted(lst):
            rows.append(f'<li><strong>{proper_case(c)}</strong><ul class="plain">')
            for e in sorted(es, key=rank_key):
                href = up(2) + f"electricians/{slugify(c)}/{e['slug']}/index.html"
                location = public_location(e, proper_case(c)) if city_only(e) else e["line1"]
                rows.append(f'<li><span class="name">{ESCAPE(e["name"])}</span>'
                            f'<span class="meta"> · {ESCAPE(location)} · {fmt_phone(e["phone"]) or "no phone on file"} · {ESCAPE(lic_line(e["lics"][0]))}'
                            f' · <a href="{href}">details</a></span></li>')
            rows.append("</ul></li>")
        body = (f'<div class="crumbs"><a href="{up(2)}index.html">Home</a> › '
                f'<a href="{up(2)}electricians/index.html">All cities</a></div>'
                f"<h1>{ESCAPE(proper_case(cn))} County — small towns</h1>"
                f'<p class="lede">Cities in {ESCAPE(proper_case(cn))} County with fewer than three licensed electrical '
                f"businesses, from the {CONFIG['agency_name']} registry as of {AS_OF}.</p><ul class='plain'>{''.join(rows)}</ul>")
        out = DIST / "county" / cslug / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page(f"{proper_case(cn.title())} County — {SITE_NAME}",
                            f"Licensed electrical businesses in small-town {proper_case(cn.title())} County, {STATE} ({AS_OF}).",
                            2, body, "", path=f"county/{cslug}/"))
        county_urls.append(f"county/{cslug}/index.html")

    # ---------------- city pages + listing pages
    urls = [("index.html", 1.0, "daily"), ("methodology/index.html", 0.7, "monthly"),
            ("electricians/index.html", 0.9, "weekly")]

    def entity_url(cslug, e):
        return f"electricians/{cslug}/{e['slug']}/index.html"

    def write_entity_page(e, cslug, disp, city_page_exists=True, county=""):
        ov = OVERLAYS.get(e["slug"], {})
        if not CLAIMS:
            claim_d3 = ""
        elif ov.get("claimed"):
            claim_d3 = ('<p class="meta">This listing has been claimed and verified'
                        + (f" ({ESCAPE(str(ov.get('claimed_on')))})" if ov.get("claimed_on") else "")
                        + ". To change anything on it, "
                        + (f'<a href="mailto:{CHANNEL_EMAIL}?subject={quote("Update listing: " + e["name"] + " (" + disp + ", " + STATE + ")")}">email us</a>.'
                           if CHANNEL_EMAIL else 'see the methodology page.')
                        + "</p>")
        else:
            # An owner reading this page is already on their own listing, so a generic "claim" link that
            # lands them on a form asking them to retype their name, licence and city is pure friction.
            # Prefill the message with what we already know: one click, press send.
            _lic = (e["lics"][0]["n"] if e.get("lics") else "")
            _csubj = f"Claim: {e['name']} ({disp}, {STATE})"
            _cbody = (f"I am claiming this listing.\n\n"
                      f"Business: {e['name']}\n"
                      f"Licence:  {_lic}\n"
                      f"City:     {disp}, {STATE}\n"
                      f"Listing:  {(CONFIG.get('canonical_base') or '').rstrip('/')}"
                      f"/electricians/{slugify(disp)}/{e['slug']}/\n\n"
                      f"My name: \n"
                      f"My role (owner / authorised to act): \n"
                      f"What I would like to add (services, hours, website): \n")
            claim_d3 = ('<p class="meta">This is your business? '
                        + (f'<a href="mailto:{CHANNEL_EMAIL}?subject={quote(_csubj)}&body={quote(_cbody)}">'
                           f'Claim it</a> ' if CHANNEL_EMAIL else "")
                        + '&mdash; add your services, hours and website; verification is free and it never '
                          'changes your rank. '
                        + f'<a href="{up(3)}claim/index.html">How claiming works</a>.</p>')
        quote_block = ""
        if CONFIG.get("quote_enabled") and CONFIG.get("quote_email"):
            _base = (CONFIG.get("canonical_base") or "").rstrip("/")
            _list_url = f"{_base}/electricians/{slugify(disp)}/{e['slug']}/"
            _subj = f"Quote request: {e['name']} ({disp}, {STATE})"
            _msg = (f"Hi,\n\nI would like a quote for electrical work in {disp}, {STATE}.\n\n"
                    f"Listing: {_list_url}\n\n"
                    "Work needed:\nWhen:\nProperty address or area:\nBest way to reach me:\n")
            _href = (f"mailto:{CONFIG['quote_email']}?subject={quote(_subj)}&body={quote(_msg)}")
            quote_block = ('<p class="cta"><a class="button" href="' + _href + '">Request a quote from this business</a> '
                           '<span class="meta">Your request goes to the directory and we forward it to the '
                           'business. No fee to you.</span></p>')
        owner_block = ""
        if ov:
            parts = []
            if ov.get("claimed"):
                parts.append('<p class="lede">Verified claim on file'
                             + (' (since ' + ESCAPE(str(ov.get("claimed_on"))) + ')' if ov.get("claimed_on") else "")
                             + ' &mdash; contact confirmed against the registry, ranking unchanged.</p>')
            if ov.get("description"):
                parts.append("<p>" + ESCAPE(ov["description"]) + "</p>")
            rows = []
            if ov.get("services"):
                rows.append('<li><span class="name">Services</span><span class="meta">'
                            + ESCAPE(", ".join(ov["services"])) + "</span></li>")
            if ov.get("hours"):
                rows.append('<li><span class="name">Hours</span><span class="meta">'
                            + ESCAPE(ov["hours"]) + "</span></li>")
            if ov.get("website"):
                rows.append('<li><span class="name">Website</span><span class="meta"><a href="'
                            + ESCAPE(ov["website"]) + '" rel="nofollow noopener">'
                            + ESCAPE(ov["website"]) + "</a></span></li>")
            if ov.get("phone_public"):
                rows.append('<li><span class="name">Phone</span><span class="meta">'
                            + ESCAPE(ov["phone_public"]) + "</span></li>")
            if rows:
                parts.append('<h2>Business details</h2><p class="meta">Owner-submitted, '
                             'verified against the registry. This section never changes the '
                             'order of any list.</p><ul class="plain">' + "".join(rows) + "</ul>")
            owner_block = "".join(parts)
        licbits = ""
        for l in sorted(e["lics"], key=lambda x: -CLASS_RANK.get(x["class"], 0)):
            licbits += f"<li>{ESCAPE(l['class'])} — license #{ESCAPE(l['n'])}, valid through {ESCAPE(l['exp'])}</li>"
        if city_only(e):
            addr = {"@type": "PostalAddress", "addressLocality": disp, "addressRegion": STATE, "addressCountry": "US"}
            location_row = f'<li><span class="name">Location</span><span class="meta">{ESCAPE(public_location(e, disp))}</span></li>'
            search_location = f'in {disp}, {STATE}'
            registry_context = "this business"
        else:
            addr = {"@type": "PostalAddress", "streetAddress": e["line1"], "addressLocality": disp,
                    "addressRegion": STATE, "postalCode": e["zip"], "addressCountry": "US"}
            location_row = (f'<li><span class="name">Address</span><span class="meta">{ESCAPE(public_location(e, disp))}'
                            f' · {ESCAPE(e["county"]) if e["county"] else ""} County\n'
                            f' · <a href="{maps_link(e)}" rel="nofollow">open in Google Maps</a></span></li>')
            search_location = f'at {e["line1"]}, {disp} {STATE}'
            registry_context = "this address"
        tenure = (f'<li><span class="name">Licensed since</span><span class="meta">{e["first_issued"]}</span></li>'
                  if e.get("first_issued") else "")
        enf = ('<li><span class="name">Registry enforcement</span><span class="meta">This license is flagged with an enforcement action in the registry — review the record before hiring. The flag is shown for every flagged listing; it is not hidden.</span></li>' if e.get("enf") else "")
        eb_body = f"""
<div class="crumbs"><a href="{up(3)}index.html">Home</a> ›
<a href="{up(3)}electricians/index.html">Cities</a> ›
<a href="{'../../index.html' if city_page_exists else (up(3) + f'county/{slugify(county)}/index.html' if county else up(3) + 'electricians/index.html')}">{ESCAPE(disp)}</a> › {ESCAPE(e["name"])}</div>
<h1>{ESCAPE(e["name"])}</h1>
<p class="lede">{ESCAPE(disp)}, {STATE} — {' · '.join(e["classes"])} — {CONFIG['agency_name']} registry as of {AS_OF}.</p>
{claim_d3}
{owner_block}
{quote_block}
<ul class="plain">
{location_row}
<li><span class="name">Phone</span><span class="meta">{(fmt_phone(e["phone"]) and f'<a href="tel:{e["phone"]}">{fmt_phone(e["phone"])}</a>') or "none on file — verify with the business directly"}</span></li>
{f'<li><span class="name">Registry email</span><span class="meta">{ESCAPE(e["email"])}</span></li>' if CONFIG.get("show_email") and e.get("email") else ""}
{tenure}{enf}
<li><span class="name">Licenses on file ({len(e['lics'])})</span><span class="meta"></span><ul>{licbits}</ul></li>
</ul>
<p>What this listing is: an extract of the public {CONFIG['agency_name']} license registry for {registry_context}
(license class, number, and current validity). It is not a review, ranking endorsement, or
recommendation. Before hiring any electrician, you can independently verify each license at
<a href="{TDLR_SEARCH}" rel="nofollow">{TDLR_LABEL}</a> and confirm the permit history with your city.</p>
<p class="meta">Listing changes, corrections, or removal requests: see <a href="{up(3)}methodology/index.html">methodology</a>.</p>
"""
        ld2 = {"@context": "https://schema.org", "@type": "Electrician",
               "name": e["name"], "address": addr,
               "telephone": e["phone"] or None}
        out2 = DIST / "electricians" / cslug / e["slug"] / "index.html"
        out2.parent.mkdir(parents=True, exist_ok=True)
        out2.write_text(page(f'{e["name"]} — electrician in {disp} {STATE} — license {e["lics"][0]["n"]}',
                             f'{e["name"]}: {", ".join(e["classes"])} — licensed electrician {search_location}. {STATE_NAME} license info as of {AS_OF}.',
                             3, eb_body,
                             f'<script type="application/ld+json">{json.dumps({k: v for k, v in ld2.items() if v}, ensure_ascii=False)}</script>',
                             path=f"electricians/{cslug}/{e['slug']}/"))
        urls.append((entity_url(cslug, e), 0.4, "monthly"))

    done = set()
    for c in cities_ge3:
        ents = by_city[c]
        cslug = slugify(c)
        disp = proper_case(c)
        body, ld = city_body(ents, c, disp, county_of.get(c, ""))
        out = DIST / "electricians" / cslug / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page(f"{TRADE} in {disp}, {STATE} ({len(ents)}) — {SITE_NAME}",
                            f"{len(ents)} state-licensed electrical businesses in {disp}, {STATE}, from the {CONFIG['agency_name']} registry as of {AS_OF}.",
                            2, body,
                            f'<script type="application/ld+json">{ld}</script>',
                            path=f"electricians/{cslug}/"))
        urls.append((f"electricians/{cslug}/index.html", 0.8, "weekly"))
        for e in ents:
            write_entity_page(e, cslug, disp, True, county_of.get(c, ""))
            done.add(e["entity_key"])

    # entities in small towns (<3 per city): listing pages live under the same
    # city path, reached from their county rollup page
    for e in entities:
        if e["city"] and e["entity_key"] not in done:
            write_entity_page(e, slugify(e["city"]), proper_case(e["city"]), False, e["county"])
            done.add(e["entity_key"])
    for u in county_urls:
        urls.append((u, 0.5, "monthly"))
    print("city pages:", n_city_pages, "county rollups:", n_counties_rollup, "entities:", total_entities)

    # ---------------- methodology page
    # config HTML chunks may carry {as_of} {rows} {dropped_no_city} {agency}
    # placeholders — the single .format() below fills them.
    meth = f"""
<div class="crumbs"><a href="{up(1)}index.html">Home</a> › Methodology</div>
<h1>How this directory is built</h1>
{CONFIG["methodology_source_html"]}
<h2>Inclusion rules</h2>
<ul>
<li>License must be <strong>currently valid</strong> — expiration date on or after {AS_OF} (expired, terminated, revoked, or suspended licenses are excluded from listings).</li>
<li>Business address must be in {STATE_NAME} and parseable to a city. The registry is a state record;
we list every qualifying business — there is no application, payment, or opt-in to appear.</li>
<li>Entities: one listing per business (same name + address with several license holders merges, showing every license number).</li>
{CONFIG["methodology_inclusion_extra_html"]}
</ul>
<h2>Ordering (no pay, no reviews)</h2>
<ol>
{CONFIG["ordering_html"]}
</ol>
<p>There is <strong>no paid placement</strong>, no affiliate links, and no user reviews (which would be
unverifiable on a registry-derived directory). Rankings reflect registry facts only.</p>
<h2>What this directory is not</h2>
<p>No endorsement: a listing means “holds an active {STATE_NAME} electrical license at this address,”
nothing more. Confirm licensing at <a href="{TDLR_SEARCH}" rel="nofollow">{TDLR_LABEL}</a>
and permit history with your city building department before hiring.</p>
<h2>Corrections &amp; removal</h2>
<p>Registry data is updated on {CONFIG["agency_name"]}'s cycle, so listings can lag reality. If a listing is wrong,
or you are a business that wants out, email the contact address on the homepage — corrections and
removal requests are honored promptly, no conditions.</p>
"""
    meth = meth.format(
        as_of=AS_OF,
        rows=f"{rep['stats']['rows_read']:,}",
        dropped_no_city=f"{rep['stats']['dropped_no_city']:,}",
        agency=CONFIG["agency_name"])
    (DIST / "methodology").mkdir(parents=True, exist_ok=True)
    (DIST / "methodology/index.html").write_text(page(
        f"Methodology — {SITE_NAME}",
        "Data source, inclusion rules, ranking signals, and removal policy.",
        1, meth, path="methodology/"))

    # claim + advertise pages (published once a contact channel exists)
    if CHANNEL_READY:
        ce = CHANNEL_EMAIL
        if CHANNEL_FORM:
            intake = (
                '<form class="intake" method="POST" action="' + ESCAPE(CHANNEL_FORM) + '">'
                '<input type="hidden" name="_subject" value="Directory claim request">'
                '<label>Business name<input name="business" required></label>'
                '<label>License number<input name="license" required></label>'
                '<label>City<input name="city" required></label>'
                '<label>Email to reply to<input type="email" name="email" required></label>'
                '<label>What should change (optional)<textarea name="message" rows="4"></textarea></label>'
                '<button type="submit">Send claim request</button>'
                '</form>'
            )
        else:
            _sn = SITE_NAME.replace(" ", "%20").replace("&", "and")
            intake = ('<p><a class="cta" href="mailto:' + ESCAPE(ce)
                      + '?subject=Claim%20request%20-%20' + _sn
                      + '&body=Business%20name%3A%0ALicense%20number%3A%0ACity%3A%0AWhat%20should%20change%3A%0A">'
                      + 'Email ' + ESCAPE(ce) + ' to claim this listing</a></p>'
                      '<p class="meta">Include your business name, license number and city. Send from the '
                      'address on file in the ' + ESCAPE(CONFIG["agency_name"]) + ' registry, or from your '
                      'business domain, so we can confirm you act for the business.</p>')
        claim = (
            '<div class="crumbs"><a href="' + up(1) + 'index.html">Home</a> &rsaquo; Claim a listing</div>'
            "<h1>Claim your listing</h1>"
            '<p class="lede">Claiming is free and never changes your position in any list.</p>'
            "<h2>How it works</h2><ol>"
            "<li>Send your business name, license number and city.</li>"
            "<li>We verify the license against the " + ESCAPE(CONFIG["agency_name"])
            + " registry and confirm you can act for the business.</li>"
            "<li>Your listing gains owner details and a verified badge, usually within a few business days.</li>"
            "</ol><h2>Send the claim</h2>" + intake +
            "<h2>What claiming unlocks</h2><ul>"
            "<li>Description, services, hours and website on your listing, labelled owner-submitted.</li>"
            "<li>A verified badge once contact is confirmed.</li>"
            "</ul><h2>What claiming does not do</h2>"
            "<p>No position changes, no paid placement and no removal of other listings. Ranking is "
            "registry facts only, identical for every business.</p>"
        )
        (DIST / "claim").mkdir(parents=True, exist_ok=True)
        (DIST / "claim/index.html").write_text(page(
            "Claim your listing - " + SITE_NAME,
            "Free verified claim for your directory listing: owner details and a verified badge, with ranking unchanged.",
            1, claim, path="claim/"))
        urls.append(("claim/index.html", 0.4, "monthly"))
        thanks = (
            '<div class="crumbs"><a href="' + up(1) + 'index.html">Home</a> &rsaquo; Claim</div>'
            "<h1>Claim request received</h1>"
            "<p>We reply within a few business days. If the license cannot be verified, or the "
            "sender cannot be confirmed as acting for the business, the listing stays exactly as it is.</p>"
            '<p><a href="' + up(1) + 'index.html">Back to the directory</a></p>'
        )
        (DIST / "claim/thanks.html").write_text(page(
            "Claim request received - " + SITE_NAME,
            "Your claim request was received; we verify against the license registry before changing anything.",
            1, thanks, path="claim/thanks.html"))

        if ADS:
            if CHANNEL_FORM:
                order = (
                    '<form class="intake" method="POST" action="' + ESCAPE(CHANNEL_FORM) + '">'
                    '<input type="hidden" name="_subject" value="Enhanced listing order">'
                    '<label>Business name<input name="business" required></label>'
                    '<label>License number<input name="license" required></label>'
                    '<label>Plan<select name="plan"><option>$29 / month</option><option>$290 / year (2 months free)</option></select></label>'
                    '<label>Email<input type="email" name="email" required></label>'
                    '<label>Website (optional)<input name="website"></label>'
                    '</form>'
                )
            else:
                _sn2 = SITE_NAME.replace(" ", "%20").replace("&", "and")
                order = ('<p><a class="cta" href="mailto:' + ESCAPE(ce)
                         + '?subject=Enhanced%20listing%20order%20-%20' + _sn2
                         + '&body=Business%20name%3A%0ALicense%20number%3A%0APlan%20(month%20or%20year)%3A%0AWebsite%3A%0A">'
                         + 'Order the enhanced listing</a></p>'
                         '<p class="meta">Include your business name, license number and plan. We send a '
                         'payment link and publish after the first payment clears.</p>')
            ad = (
                '<div class="crumbs"><a href="' + up(1) + 'index.html">Home</a> &rsaquo; For businesses</div>'
                "<h1>Enhanced listing for your business</h1>"
                '<p class="lede">You are already listed for free, because your license is public '
                'record. This page is about the paid option, and about what it deliberately does not buy.</p>'
                "<h2>What you get</h2><ul>"
                "<li>A verified badge on your listing, confirmed against the registry.</li>"
                "<li>Your description, services, hours, website and public phone, labelled owner-submitted.</li>"
                "<li>Corrections applied quickly when details change.</li>"
                "</ul>"
                "<h2>Price</h2>"
                "<p><strong>$29 per month</strong>, or <strong>$290 per year</strong> (two months free). "
                "Cancel any time; the listing reverts to its free state, it does not disappear.</p>"
                "<h2>What it does not buy</h2>"
                "<p>No position in any ranking, no &ldquo;featured&rdquo; placement above other licensed "
                "businesses, and no removal of a competitor&rsquo;s listing. Ordering is registry facts "
                "only and is identical for every business, which is why the list can be trusted at all.</p>"
                "<h2>Why the badge is worth something</h2>"
                "<p>Every entry here is a real license from the " + ESCAPE(CONFIG["agency_name"])
                + " registry. A verified badge says a human confirmed the business owns the listing, "
                "which is more than most directories can say.</p>"
                "<h2>Start</h2>" + order
            )
            (DIST / "advertise").mkdir(parents=True, exist_ok=True)
            (DIST / "advertise/index.html").write_text(page(
                "Enhanced listing for " + TRADE.lower() + " - " + SITE_NAME,
                "Verified badge, owner details and corrections for $29/month or $290/year. Ranking is never for sale.",
                1, ad, path="advertise/"))
            urls.append(("advertise/index.html", 0.5, "monthly"))
        else:
            # Paused 2026-12-31. The paid tier duplicated what claiming gives for free, and build_site
            # never rendered the `enhanced` flag at all (see docs/REVENUE-OPS.md). With ads_enabled off
            # this branch keeps the URL alive so existing links and index entries do not 404, and says
            # plainly that there is nothing to buy.
            ad_off = (
                '<div class="crumbs"><a href="' + up(1) + 'index.html">Home</a> &rsaquo; For businesses</div>'
                "<h1>For businesses</h1>"
                '<p class="lede">Enhanced listings are not currently offered.</p>'
                "<p>Every licensed business in this directory is listed free, because the licence is public "
                "record, and claiming your listing is free too &mdash; it adds a verified badge and lets you "
                "correct your details. <strong>There is nothing to buy.</strong></p>"
                '<p class="meta"><a href="' + up(1) + 'claim/index.html">Claim your listing</a> &middot; '
                '<a href="' + up(1) + 'methodology/index.html">how this list is built</a></p>'
            )
            (DIST / "advertise").mkdir(parents=True, exist_ok=True)
            (DIST / "advertise/index.html").write_text(page(
                "For businesses - " + SITE_NAME,
                "Every licensed business is listed free and claiming is free. Enhanced listings are not "
                "currently offered.", 1, ad_off, path="advertise/"))


    # ---------------- statistics page
    import ast as _ast, glob as _glob, gzip as _gzip
    from collections import Counter as _Counter

    def _lics(e):
        v = e["lics"]
        if isinstance(v, list):
            return v
        try:
            return _ast.literal_eval(v)
        except Exception:
            return []

    _lic_rows = []
    _lf = _glob.glob(str(CLEAN / "licenses_active_*.csv.gz")) + _glob.glob(str(CLEAN / "licenses_active_*.csv"))
    if _lf:
        _op = _gzip.open if _lf[0].endswith(".gz") else open
        with _op(_lf[0], "rt", newline="", encoding="utf-8") as _fh:
            _lic_rows = list(csv.DictReader(_fh))

    _n_ent = len(entities)
    _n_lic = len(_lic_rows)
    _n_ctr = sum(1 for e in entities if any(CLASS_RANK.get(c, 0) >= 3 for c in e["classes"]))
    _n_multi = sum(1 for e in entities if len(_lics(e)) >= 2)
    _counties = {e["county"] for e in entities if e.get("county")}
    _cls = _Counter(r.get("license_type", "") for r in _lic_rows)
    _phone_lic = sum(1 for r in _lic_rows if (r.get("phone") or "").strip())
    _top_c = _Counter(e["county"] for e in entities if e.get("county")).most_common(10)
    _top_city = sorted(((len(v), k) for k, v in by_city.items()), reverse=True)[:10]

    def _row(k, v, note=""):
        return ('<tr><td>' + ESCAPE(k) + '</td><td><strong>' + ESCAPE(str(v)) + '</strong></td>'
                '<td class="meta">' + ESCAPE(note) + '</td></tr>')

    _cls_rows = "".join(
        _row(k, "{:,}".format(v), "{:.0%} of registry licenses".format(v / _n_lic if _n_lic else 0))
        for k, v in _cls.most_common(8))
    _topc_rows = "".join(_row(proper_case(k.title()), "{:,}".format(v), "businesses") for k, v in _top_c)
    _topcity_rows = "".join(
        _row(proper_case(k.title()), "{:,}".format(n),
             "businesses" + ("" if n >= 3 else " (rolled up to its county page)")) for n, k in _top_city)

    _facts = (
        _row("Active licenses in the state registry", "{:,}".format(_n_lic), "every active license of this trade")
        + _row("Active businesses listed here", "{:,}".format(_n_ent), "deduplicated by business and address")
        + _row("Businesses holding 2+ licenses", "{:,}".format(_n_multi), "multiple classes on one business")
        + _row("Cities with a listing", "{:,}".format(len(by_city)), "")
        + _row("Cities with 3+ businesses", "{:,}".format(len(cities_ge3)), "below this, listings roll up to the county")
        + _row("Cities with exactly one business", "{:,}".format(sum(1 for v in by_city.values() if len(v) == 1)), "a single licensed business, and no other on the registry")
        + _row("Counties represented", "{:,}".format(len(_counties)), "")
        + _row("Licenses with a phone on record", "{:.0%}".format(_phone_lic / _n_lic if _n_lic else 0), "as published in the registry")
    )

    _cite = (ESCAPE(SITE_NAME) + '. "' + ESCAPE(STATE_NAME) + ' electrician licensing statistics." '
             "Retrieved " + ESCAPE(AS_OF) + ", from " + CANON + "/statistics/")

    _stats_body = (
        '<div class="crumbs"><a href="' + up(1) + 'index.html">Home</a> &rsaquo; Statistics</div>'
        "<h1>" + ESCAPE(STATE_NAME) + " electrician licensing: the numbers</h1>"
        '<p class="lede">Every figure below is counted from the same public extract of the '
        + ESCAPE(CONFIG["agency_name"]) + " license registry this directory is built from, as of "
        + ESCAPE(AS_OF) + ". Nothing here is estimated, sampled or modelled.</p>"
        "<h2>At a glance</h2>"
        '<table class="facts"><thead><tr><th>Measure</th><th>Value</th><th>Note</th></tr></thead><tbody>'
        + _facts + "</tbody></table>"
        "<h2>Licenses by class</h2>"
        '<table class="facts"><thead><tr><th>Class</th><th>Count</th><th>Share</th></tr></thead><tbody>'
        + _cls_rows + "</tbody></table>"
        "<h2>Counties with the most listed businesses</h2>"
        '<table class="facts"><thead><tr><th>County</th><th>Businesses</th><th></th></tr></thead><tbody>'
        + _topc_rows + "</tbody></table>"
        "<h2>Cities with the most listed businesses</h2>"
        '<table class="facts"><thead><tr><th>City</th><th>Businesses</th><th></th></tr></thead><tbody>'
        + _topcity_rows + "</tbody></table>"
        "<h2>Cite this page</h2>"
        '<p class="meta">If you quote these figures, this form stays accurate:</p>'
        '<pre class="cite">' + _cite + "</pre>"
        '<p class="meta">Source record: ' + ESCAPE(CONFIG["source_name"]) + ", extracted " + ESCAPE(AS_OF)
        + '. Verify any individual license at <a href="' + TDLR_SEARCH + '" rel="nofollow">' + TDLR_LABEL
        + "</a>. Counts move as the registry moves; the retrieval date is part of the claim.</p>"
        '<p><a href="' + up(1) + 'electricians/index.html">Browse all cities</a> · '
        '<a href="' + up(1) + 'methodology/index.html">How the list is ordered</a></p>'
    )
    (DIST / "statistics").mkdir(parents=True, exist_ok=True)
    (DIST / "statistics/index.html").write_text(page(
        STATE_NAME + " electrician licensing statistics - " + SITE_NAME,
        "{:,}".format(_n_lic) + " active " + STATE_NAME + " electrician licenses by class, county and city, "
        "with a citable source line. Counted from the " + CONFIG["agency_name"] + " registry.",
        1, _stats_body, path="statistics/"))
    urls.append(("statistics/index.html", 0.7, "weekly"))

    # ---------------- sitemap + robots
    sm = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    def _clean(u):
        if u == "index.html":
            return CANON + "/"
        if u.endswith("/index.html"):
            return CANON + "/" + u[:-len("index.html")]
        return CANON + "/" + u
    sm += [f"<url><loc>{_clean(u)}</loc><lastmod>{LASTMOD}</lastmod><changefreq>{f}</changefreq><priority>{p}</priority></url>" for u, p, f in urls]
    sm.append("</urlset>")
    (DIST / "sitemap.xml").write_text("\n".join(sm))
    (DIST / "robots.txt").write_text("User-agent: *\nAllow: /\nSitemap: " + CANON + "/sitemap.xml\n")
    if CONFIG.get("custom_domain"):
        (DIST / "CNAME").write_text(CONFIG["custom_domain"] + "\n")
    if CONFIG.get("indexnow_key"):
        (DIST / (CONFIG["indexnow_key"] + ".txt")).write_text(CONFIG["indexnow_key"])
    for _site_file in ("BingSiteAuth.xml",):
        _p = ROOT / _site_file
        if _p.exists():
            (DIST / _site_file).write_text(_p.read_text())

    n_files = sum(1 for _ in DIST.rglob("index.html"))
    print("total pages:", n_files, "sitemap urls:", len(urls))
    # atomic-ish swap: prev -> dist
    final = ROOT / "site/dist"
    prev = ROOT / "site/dist.prev"
    if final.exists():
        if prev.exists():
            shutil.rmtree(prev)
        final.rename(prev)
    DIST.rename(final)
    shutil.rmtree(prev, ignore_errors=True)
    print("done ->", final)


if __name__ == "__main__":
    main()
