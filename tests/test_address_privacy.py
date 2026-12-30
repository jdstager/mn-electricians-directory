"""Minnesota variant of the listing-address privacy test.

The Texas repo carries an equivalent test hardcoded to TDLR class names ("Electrical Contractor",
"Master Electrician", badge "EC", county HARRIS, state TX). Minnesota's DLI classes and badges differ,
so this variant derives the class names and badges from the repo's own `config/state.json` and asserts
the privacy invariants without pinning licence-label wording.

Invariants under test:
  * a licence listed in `city_only_licenses` never publishes street, ZIP, map link or structured
    `streetAddress` / `postalCode` — anywhere in the built site;
  * matching is exact on (class, number), so same number / different class, and same class /
    different number both keep their full address;
  * the row still appears, with city + state + phone, on the city page, the county rollup, and the
    listing page, and is still present in the sitemap.
"""

import csv
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STREET = "98765 PRIVACY FIXTURE ROAD"
CITY = "SPRING"
COUNTY = "HENNEPIN"
DETAIL = f"electricians/{CITY.lower()}/example-contractor-" + hashlib.md5(
    f"EXAMPLE CONTRACTOR::{CITY}::{STREET}".encode()
).hexdigest()[:6] + "/index.html"

CFG = json.loads((REPO / "config/state.json").read_text())
STATE = CFG["postal"]
BADGES = CFG["class_badge"]
# Protected licence: first class in the repo's own badge table, with a fixed number.
PROTECTED_CLASS = next(iter(BADGES))
PROTECTED_BADGE = BADGES[PROTECTED_CLASS]
PROTECTED_NO = "40542"
# Same number, different class -> must NOT be protected.
OTHER_CLASS = next(c for c in BADGES if c != PROTECTED_CLASS)
OTHER_BADGE = BADGES[OTHER_CLASS]


def listing(name, street, number, license_class, phone):
    license_row = {"n": number, "class": license_class, "exp": "2099-12-31"}
    return dict(name=name, name_norm=name.upper(), line1=street, city=CITY, zip="12345",
                county=COUNTY, phone=phone, classes=[license_class], lics=[license_row], latlon="")


class AddressPrivacyTestMN(unittest.TestCase):
    def test_city_only_listing_hides_street_everywhere(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for dirname in ("scripts", "config", "data/clean"):
                (root / dirname).mkdir(parents=True)
            for path in ("scripts/build_site.py", "config/state.json"):
                shutil.copy2(REPO / path, root / path)
            # The fixture configures its own protected licence rather than relying on whatever the
            # repo happens to ship, so the test is independent of real client requests.
            tmp_cfg_path = root / "config/state.json"
            tmp_cfg = json.loads(tmp_cfg_path.read_text())
            tmp_cfg["city_only_licenses"] = [{"class": PROTECTED_CLASS, "number": PROTECTED_NO}]
            tmp_cfg_path.write_text(json.dumps(tmp_cfg, indent=2) + "\n")

            protected = listing("Example Contractor", STREET, PROTECTED_NO, PROTECTED_CLASS, "2025550100")
            same_number_other_class = listing("Other Master", "22222 CONTROL ROAD", PROTECTED_NO, OTHER_CLASS, "2025550101")
            other_number = listing("Other Contractor", "33333 CONTROL ROAD", "40543", PROTECTED_CLASS, "2025550102")

            def build(rows):
                clean = root / "data/clean"
                with (clean / "businesses.csv").open("w", newline="") as f:
                    writer = csv.DictWriter(f, fieldnames=protected.keys())
                    writer.writeheader()
                    writer.writerows(rows)
                (clean / "coverage_report.json").write_text(json.dumps({
                    "as_of": "2026-12-21", "cities": 1,
                    "stats": {"rows_read": len(rows), "dropped_no_city": 0},
                }))
                result = subprocess.run([sys.executable, str(root / "scripts/build_site.py")],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return root / "site/dist"

            def verify_detail(dist):
                page = (dist / DETAIL).read_text()
                self.assertIn(f"{CITY.title()}, {STATE}", page)
                self.assertIn("Example Contractor", page)
                self.assertIn("tel:2025550100", page)
                for hidden in ("98765", "12345", "google.com/maps", "streetAddress", "postalCode"):
                    self.assertNotIn(hidden, page)
                ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page)[1])
                self.assertEqual(ld["address"]["addressLocality"], CITY.title())
                self.assertEqual(ld["address"]["addressRegion"], STATE)
                self.assertIn(DETAIL.removesuffix("index.html"), (dist / "sitemap.xml").read_text())
                for output in dist.rglob("*"):
                    if output.is_file():
                        self.assertNotIn(b"PRIVACY FIXTURE ROAD", output.read_bytes(), output.name)

            # Two protected + one control: enough for a real city page (>=3 businesses).
            dist = build([protected, same_number_other_class, other_number])
            verify_detail(dist)
            city_page = (dist / f"electricians/{CITY.lower()}/index.html").read_text()
            protected_row = next(line for line in city_page.splitlines() if "Example Contractor</a>" in line)
            self.assertIn(f"{CITY.title()}, {STATE}", protected_row)
            self.assertIn("(202) 555-0100", protected_row)
            self.assertNotIn("google.com/maps", protected_row)
            self.assertNotIn("PRIVACY FIXTURE ROAD", protected_row)
            # Controls keep their street addresses.
            self.assertIn("22222 CONTROL ROAD", city_page)
            self.assertIn("33333 CONTROL ROAD", city_page)

            # Refresh where the city falls below the rollup threshold -> county page carries the row.
            dist = build([protected, same_number_other_class])
            verify_detail(dist)
            county = (dist / f"county/{COUNTY.lower()}/index.html").read_text()
            self.assertIn(f"{CITY.title()}, {STATE}", county)
            self.assertIn("(202) 555-0100", county)
            self.assertNotIn("PRIVACY FIXTURE ROAD", county)
            self.assertIn("22222 CONTROL ROAD", county)
            self.assertFalse((dist / f"electricians/{CITY.lower()}/index.html").exists())


if __name__ == "__main__":
    unittest.main()
