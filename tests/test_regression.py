#!/usr/bin/env python3
"""Regression tests for scripts/prospects.py, with fictional companies only.

Run from the skill folder:  python tests/test_regression.py
Every case here is a bug that was found once; keep it passing after any change.
"""
import csv
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

import openpyxl

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "prospects.py")
HEAD = ["type", "company", "category", "address", "phone", "website", "distance_m", "place_link"]
CORP, TRAVEL, WED = "Corporate accounts", "Travel agencies and groups", "Weddings"
HOTEL = "Fictional Harbour Hotel"
PROGRESS = ("places: north=North Plaza; east=East Point; south=South Quay; west=West Gate\n"
            "types: Corporate accounts\n")


class Run:
    """One temporary run folder outside the skill folder."""

    def __init__(self, rows, registry=None, progress=PROGRESS):
        self.dir = tempfile.mkdtemp(prefix="h06test_")
        with open(os.path.join(self.dir, "companies.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(HEAD)
            w.writerows(rows)
        with open(os.path.join(self.dir, "_progress.txt"), "w", encoding="utf-8") as f:
            f.write(progress)
        self.reg = []
        if registry is not None:
            folder = os.path.join(self.dir + "_registry")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "registry.csv"), "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["reg_no", "name", "status_live", "foreign_branch", "incorporated", "postal_code", "former_names"])
                w.writerows([list(x) + [""] * (7 - len(x)) for x in registry])
            self.reg = ["--registry", folder]

    def cmd(self, *args, ok=True):
        out = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True)
        if ok and out.returncode:
            raise AssertionError(f"{args[0]} failed: {out.stderr}")
        return out

    def select(self, radius="1 km"):
        return self.cmd("select", self.dir, "--radius", radius, *self.reg)

    def add(self, *args, ok=True):
        if "--web-searches" not in args:
            args = (*args, "--web-searches", "0")
        return self.cmd("add", self.dir, *args, ok=ok)

    def append(self, rows):
        """Add Google Maps rows found later (e.g. a search that was missed) to companies.csv."""
        path = os.path.join(self.dir, "companies.csv")
        with open(path, encoding="utf-8-sig", newline="") as f:
            rd = csv.DictReader(f)
            fields, old = rd.fieldnames, list(rd)
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(old)
            for r in rows:
                w.writerow(dict(zip(HEAD, r)))

    def write_registry_cache(self, rows):
        with open(os.path.join(self.dir, "registry_match.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    def todo(self):
        return [x for x in self.cmd("todo", self.dir).stdout.splitlines()[1:] if x and not x.startswith("This batch")]

    def write_deep(self, rows):
        cols = ["company", "email", "email_source", "contact", "contact_source", "website_reg_no",
                "website_address_matches", "website", "phone", "sources", "web_searches", "collected",
                "website_checked", "maps_site_not_own", "website_identity_checked"]
        with open(os.path.join(self.dir, "deep.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow(r)

    def build(self, radius="1 km", ok=True, hotel=HOTEL):
        self.out = os.path.join(self.dir, "out.xlsx")
        return self.cmd("build", self.dir, "--hotel", hotel, "--radius", radius, "--out", self.out, *self.reg, ok=ok)

    def rows(self):
        ws = openpyxl.load_workbook(self.out)["Prospects"]
        head = [c.value for c in ws[1]]
        return [dict(zip(head, (c.value for c in r))) for r in ws.iter_rows(min_row=2)]

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        shutil.rmtree(self.dir + "_registry", ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.runs = []

    def tearDown(self):
        for r in self.runs:
            r.close()

    def run_of(self, *a, **k):
        r = Run(*a, **k)
        self.runs.append(r)
        return r


class Tests(Base):
    # 1. no postal code (e.g. Hong Kong): the same Google Maps place found twice is one company
    def test_same_place_without_postal_code_is_one_company(self):
        link = "https://www.google.com/maps/place/Fictional+Advisory/@22.28,114.15,17z/data=!4m6!3m5!1s0x3404:0xabc1!8m2"
        link2 = "https://www.google.com/maps/place/Fictional+Advisory/@22.281,114.151,18z/data=!4m6!3m5!1s0x3404:0xabc1!8m2"
        addr = "Unit 5, 10 Fictional Road Central, Central, Hong Kong"
        r = self.run_of([[CORP, "Fictional Advisory HK", "Consultant", addr, "", "", "300", link],
                         [TRAVEL, "Fictional Advisory HK", "Consultant", addr, "", "", "300", link2]])
        r.select()
        r.build()
        rows = r.rows()
        self.assertEqual(len(rows), 1)
        self.assertIn("also: Travel agencies and groups", rows[0]["Customer type"])
        self.assertIn("Also listed: " + link2, rows[0]["Sources"])  # the merged listing's map link is kept

    # 2. a shared group switchboard does not merge two different companies
    def test_shared_phone_does_not_merge_different_companies(self):
        r = self.run_of([[CORP, "Fictional Group Alpha Pte Ltd", "Consultant", "1 Alpha Road, Singapore 111111",
                          "+65 6000 0000", "", "300", "https://maps.example/a"],
                         [CORP, "Fictional Group Beta Pte Ltd", "Consultant", "2 Beta Road, Singapore 222222",
                          "+65 6000 0000", "", "400", "https://maps.example/b"]])
        r.select()
        r.build()
        self.assertEqual(sorted(x["Company"] for x in r.rows()),
                         ["Fictional Group Alpha Pte Ltd", "Fictional Group Beta Pte Ltd"])

    def test_same_name_different_offices_stay_apart(self):
        r = self.run_of([[CORP, "Fictional Logistics", "Logistics", "1 Alpha Road, Singapore 111111",
                          "+65 6000 0001", "", "300", "https://maps.example/c"],
                         [CORP, "Fictional Logistics", "Logistics", "9 Gamma Road, Singapore 999999",
                          "+65 6000 0001", "", "500", "https://maps.example/d"]])
        r.select()
        r.build()
        self.assertEqual(len(r.rows()), 2)

    def test_same_name_same_postal_code_is_one_company(self):
        r = self.run_of([[CORP, "Fictional Trading Pte Ltd", "Trading", "1 Alpha Road, Singapore 111111",
                          "+65 6000 0002", "", "300", "https://maps.example/e"],
                         [TRAVEL, "Fictional Trading", "Trading", "1 Alpha Rd, #02-01, Singapore 111111",
                          "", "", "300", "https://maps.example/f"]])
        r.select()
        r.build()
        self.assertEqual(len(r.rows()), 1)

    # 3. a name-only registry match with a different postal code is not used for the grade
    def test_registry_name_match_with_other_postal_code_is_unconfirmed(self):
        r = self.run_of([[CORP, "Fictional Widgets Pte Ltd", "Consultant", "1 Alpha Road, Singapore 111111",
                          "+65 6000 0003", "https://fw.example", "300", "https://maps.example/g"]],
                        registry=[["T00TEST01A", "FICTIONAL WIDGETS PTE. LTD.", "yes", "yes", "2015-01-01", "999999"]])
        r.select()
        r.add("--company", "Fictional Widgets Pte Ltd", "--website", "https://fw.example", "--email", "info@fw.example", "--contact", "Jane Tan (Director)")
        r.build()
        row = r.rows()[0]
        self.assertNotEqual(row["Grade"], "A")
        self.assertEqual(row["Foreign company"], "Unconfirmed")
        self.assertNotEqual(row["Reliable"], "Yes: registry")
        self.assertIn("not confirmed", row["Sources"])

    def test_two_registry_entries_with_the_same_name_are_unconfirmed(self):
        r = self.run_of([[CORP, "Fictional Partners", "Consultant", "Fictional Tower, Singapore",
                          "+65 6000 0004", "https://fp.example", "300", "https://maps.example/h"]],
                        registry=[["T00TEST02A", "FICTIONAL PARTNERS", "yes", "yes", "2015-01-01", "111111"],
                                  ["T00TEST03A", "FICTIONAL PARTNERS", "yes", "no", "2010-01-01", "222222"]])
        r.select()
        r.build()
        self.assertEqual(r.rows()[0]["Foreign company"], "Unconfirmed")

    def test_registry_name_and_postal_code_match_is_confirmed(self):
        r = self.run_of([[CORP, "Fictional Widgets Pte Ltd", "Consultant", "1 Alpha Road, Singapore 111111",
                          "+65 6000 0005", "https://fw.example", "300", "https://maps.example/i"]],
                        registry=[["T00TEST04A", "FICTIONAL WIDGETS PTE. LTD.", "yes", "yes", "2015-01-01", "111111"]])
        r.select()
        r.add("--company", "Fictional Widgets Pte Ltd", "--website", "https://fw.example", "--email", "info@fw.example", "--contact", "Jane Tan (Director)")
        r.build()
        row = r.rows()[0]
        self.assertEqual((row["Grade"], row["Reliable"], row["Foreign company"]), ("A", "Yes: registry", "Yes: registry"))

    def test_website_registration_number_confirms_a_name_match(self):
        r = self.run_of([[CORP, "Fictional Widgets Pte Ltd", "Consultant", "1 Alpha Road, Singapore 111111",
                          "+65 6000 0006", "https://fw.example", "300", "https://maps.example/j"]],
                        registry=[["T00TEST05A", "FICTIONAL WIDGETS PTE. LTD.", "yes", "yes", "2015-01-01", "999999"]])
        r.select()
        r.add("--company", "Fictional Widgets Pte Ltd", "--website", "https://fw.example", "--email", "info@fw.example", "--contact", "Jane Tan (Director)",
              "--website-reg-no", "T00TEST05A")
        r.build()
        self.assertEqual(r.rows()[0]["Grade"], "A")

    # 4. text from outside sources is never written as a formula
    def test_text_is_never_a_formula(self):
        r = self.run_of([[CORP, "=HYPERLINK(\"x\")", "Consultant", "=1+1", "+65 6000 0007", "", "300", "@maps"]])
        r.select()
        r.build()
        with zipfile.ZipFile(r.out) as z:
            for name in z.namelist():
                if name.startswith("xl/worksheets/"):
                    self.assertNotIn(b"<f>", z.read(name))
        self.assertEqual(r.rows()[0]["Address"], "=1+1")

    # 5. categories that are never customers
    def test_universities_restaurants_and_schools_are_not_listed(self):
        r = self.run_of([[CORP, "Fictional University", "University", "3 Uni Road, Singapore 333333", "", "", "350", "u1"],
                         [WED, "Fictional Bistro", "Restaurant", "4 Food Road, Singapore 444444", "", "", "350", "u2"],
                         [WED, "Fictional School", "School", "5 School Road, Singapore 555555", "", "", "350", "u3"],
                         [WED, "Fictional Bridal Studio", "Bridal shop", "6 Gown Road, Singapore 666666", "", "", "350", "u4"],
                         [WED, "Fictional Wedding Planner", "Wedding planner", "7 Vow Road, Singapore 777777", "", "", "350", "u5"],
                         [CORP, "Fictional College of Management", "Private college", "8 Learn Road, Singapore 888888", "", "", "350", "u6"]])
        r.select()
        r.build()
        self.assertEqual(sorted(x["Company"] for x in r.rows()),
                         ["Fictional Bridal Studio", "Fictional College of Management", "Fictional Wedding Planner"])

    # 6. at most 2 web searches per company
    def test_more_than_two_web_searches_is_refused(self):
        r = self.run_of([[CORP, "Fictional Co", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0008",
                          "https://fc.example", "300", "k1"]])
        r.select()
        self.assertNotEqual(r.add("--company", "Fictional Co", "--web-searches", "3", ok=False).returncode, 0)
        self.assertNotEqual(r.add("--company", "Fictional Co", "--web-searches", "", ok=False).returncode, 0)
        r.write_deep([{"company": "Fictional Co", "web_searches": "3"}])
        self.assertNotEqual(r.build(ok=False).returncode, 0)
        self.assertFalse(os.path.exists(r.out))

    # 7. an email or contact with no source page is shown but not scored
    def test_email_without_source_is_refused_and_not_scored(self):
        r = self.run_of([[CORP, "Fictional Co", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0009",
                          "", "300", "k2"]])
        r.select()
        self.assertNotEqual(r.add("--company", "Fictional Co", "--email", "sales@fc.example", ok=False).returncode, 0)
        r.write_deep([{"company": "Fictional Co", "email": "sales@fc.example", "contact": "Jane Tan (Director)",
                       "website_address_matches": "yes", "web_searches": "2"}])
        r.build()
        row = r.rows()[0]
        self.assertEqual(row["Grade"], "C")  # only the phone counts
        self.assertIn("not scored", row["Sources"])
        self.assertIn("source not recorded", row["Why"])

    def test_email_with_source_is_scored(self):
        r = self.run_of([[CORP, "Fictional Co", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0010",
                          "", "300", "k3"]])
        r.select()
        r.add("--company", "Fictional Co", "--email", "sales@fc.example", "--email-source", "https://dir.example/fc",
              "--contact", "Jane Tan (Director)", "--contact-source", "https://dir.example/fc", "--web-searches", "2")
        r.build()
        self.assertEqual(r.rows()[0]["Grade"], "B")  # reach 3, reliable unverified

    # radius edge: 1000 m in, 1001 m and unknown out
    def test_radius_edge(self):
        r = self.run_of([[CORP, "Fictional In", "Consultant", "1 Alpha Road, Singapore 111111", "", "", "1000", "r1"],
                         [CORP, "Fictional Out", "Consultant", "2 Beta Road, Singapore 222222", "", "", "1001", "r2"],
                         [CORP, "Fictional Unknown", "Consultant", "3 Gamma Road, Singapore 333333", "", "", "", "r3"]])
        r.select()
        r.build()
        self.assertEqual([x["Company"] for x in r.rows()], ["Fictional In"])
        notes = {row[0].value: row[1].value for row in openpyxl.load_workbook(r.out)["Delivery notes"].iter_rows(min_row=2)}
        self.assertIn("do not rank how many room nights", notes["What the grades mean"])


class TestsRound2(Base):
    """Cases from the second outside check (R01-R05)."""

    # R01: map links without a place ID do not merge two offices at different addresses
    def test_links_without_place_id_do_not_merge_offices(self):
        r = self.run_of([[CORP, "Fictional Advisory", "Consultant", "10 Alpha Road, Hong Kong", "", "", "300",
                          "https://www.google.com/maps/place/Fictional+Advisory/@22.28,114.15,17z"],
                         [CORP, "Fictional Advisory", "Consultant", "20 Beta Road, Hong Kong", "", "", "500",
                          "https://www.google.com/maps/place/Fictional+Advisory/@22.29,114.16,17z"]])
        r.select()
        r.build()
        self.assertEqual(sorted(x["Address"] for x in r.rows()), ["10 Alpha Road, Hong Kong", "20 Beta Road, Hong Kong"])

    def test_same_link_without_place_id_same_address_is_one_company(self):
        link = "https://maps.app.goo.gl/AbCdEf123"
        r = self.run_of([[CORP, "Fictional Advisory", "Consultant", "10 Alpha Road, Hong Kong", "", "", "300", link],
                         [TRAVEL, "Fictional Advisory", "Consultant", "Unit 3, 10 Alpha Rd, Hong Kong", "", "", "300", link]])
        r.select()
        r.build()
        self.assertEqual(len(r.rows()), 1)

    def test_same_place_id_different_links_is_one_company_with_both_sources(self):
        a = "https://www.google.com/maps/place/Fictional+Advisory/data=!4m2!3m1!1s0x3404:0xbeef1"
        b = "https://www.google.com/maps/place/Fictional+Advisory+HK/@22.2,114.1,17z/data=!4m2!3m1!1s0x3404:0xbeef1"
        r = self.run_of([[CORP, "Fictional Advisory", "Consultant", "10 Alpha Road, Hong Kong", "", "", "300", a],
                         [TRAVEL, "Fictional Advisory HK", "Consultant", "10 Alpha Road, Hong Kong", "", "", "300", b]])
        r.select()
        r.build()
        rows = r.rows()
        self.assertEqual(len(rows), 1)
        self.assertIn(a, rows[0]["Sources"])
        self.assertIn(b, rows[0]["Sources"])

    # R02: a listing found under several customer types keeps the type it qualifies for, in either order
    def test_bridal_shop_found_under_corporate_first_stays_under_weddings(self):
        link = "https://www.google.com/maps/place/x/data=!1s0x1:0xb1"
        for first, second in ((CORP, WED), (WED, CORP)):
            r = self.run_of([[first, "Fictional Bridal", "Bridal shop", "6 Gown Road, Singapore 666666", "", "", "300", link],
                             [second, "Fictional Bridal", "Bridal shop", "6 Gown Road, Singapore 666666", "", "", "300", link]])
            r.select()
            r.build()
            self.assertEqual([x["Customer type"] for x in r.rows()], [WED], (first, second))

    def test_bridal_shop_only_under_corporate_and_venues_are_not_listed(self):
        r = self.run_of([[CORP, "Fictional Bridal", "Bridal shop", "6 Gown Road, Singapore 666666", "", "", "300", "v1"],
                         [WED, "Fictional Ballroom", "Wedding venue", "7 Hall Road, Singapore 777777", "", "", "300", "v2"],
                         [CORP, "Fictional Ballroom", "Wedding venue", "7 Hall Road, Singapore 777777", "", "", "300", "v2"]])
        r.select()
        r.build()
        self.assertEqual(r.rows(), [])

    def test_listing_wrongly_excluded_by_an_older_version_comes_back(self):
        r = self.run_of([[CORP, "Fictional Co", "Consultant", "1 Alpha Road, Singapore 111111", "", "", "300", "e0"]])
        with open(os.path.join(r.dir, "excluded.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(HEAD + ["also_types", "map_name", "collected"])
            w.writerow([CORP, "Fictional Bridal", "Bridal shop", "6 Gown Road, Singapore 666666", "", "", "300", "e1",
                        WED, "Fictional Bridal", "2026-12-01"])
            w.writerow([CORP, "Fictional Hotel Suites", "Hotel", "8 Inn Road, Singapore 888888", "", "", "300", "e2",
                        "", "Fictional Hotel Suites", "2026-12-01"])
        r.select()
        r.build()
        self.assertEqual(sorted((x["Company"], x["Customer type"]) for x in r.rows()),
                         [("Fictional Bridal", WED), ("Fictional Co", CORP)])
        with open(os.path.join(r.dir, "excluded.csv"), encoding="utf-8-sig") as f:
            self.assertEqual([x["company"] for x in csv.DictReader(f)], ["Fictional Hotel Suites"])

    # R03: text such as "None" or "Not found" is not a source
    def test_placeholder_sources_are_refused_and_not_scored(self):
        r = self.run_of([[CORP, "Fictional Company", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0011",
                          "", "300", "s1"]])
        r.select()
        self.assertNotEqual(r.add("--company", "Fictional Company", "--email", "sales@fc.example", "--email-source", "None",
                                  "--contact", "Jane Tan (Director)", "--contact-source", "Not found",
                                  "--web-searches", "1", ok=False).returncode, 0)
        self.assertNotEqual(r.add("--company", "Fictional Company", "--website", "Not found", ok=False).returncode, 0)
        r.write_deep([{"company": "Fictional Company", "email": "sales@fc.example", "email_source": "None",
                       "contact": "Jane Tan (Director)", "contact_source": "Not found", "web_searches": "1"}])
        r.build()
        row = r.rows()[0]
        self.assertEqual(row["Grade"], "C")
        self.assertIn("source not recorded", row["Why"])

    def test_source_labelled_email_does_not_count_for_contact(self):
        r = self.run_of([[CORP, "Fictional Company", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0012",
                          "", "300", "s2"]])
        r.select()
        r.write_deep([{"company": "Fictional Company", "email": "sales@fc.example", "contact": "Jane Tan (Director)",
                       "sources": "Email: https://dir.example/fc", "web_searches": "1"}])
        r.build()
        row = r.rows()[0]
        self.assertEqual(row["Grade"], "B")  # phone + email; the contact is not scored
        self.assertIn("contact source not recorded", row["Why"])

    # R04: a registry_match.csv from an older version cannot make an unconfirmed match count
    def test_old_registry_cache_is_checked_again(self):
        reg = [["T00TEST01A", "FICTIONAL WIDGETS PTE. LTD.", "yes", "yes", "2015-01-01", "999999"]]
        r = self.run_of([[CORP, "Fictional Widgets Pte Ltd", "Consultant", "1 Alpha Road, Singapore 111111",
                          "+65 6000 0013", "https://fw.example", "300", "g1"]], registry=reg)
        r.select()
        r.add("--company", "Fictional Widgets Pte Ltd", "--website", "https://fw.example", "--email", "info@fw.example", "--contact", "Jane Tan (Director)")
        old = {"company": "Fictional Widgets Pte Ltd", "matched": "yes", "reg_no": "T00TEST01A",
               "registry_name": "FICTIONAL WIDGETS PTE. LTD.", "live": "yes", "status_text": "Live",
               "foreign_branch": "yes", "incorporated": "2015-01-01", "older_since": "", "method": "name"}
        r.write_registry_cache([old])
        r.build()
        row = r.rows()[0]
        self.assertEqual((row["Grade"], row["Foreign company"]), ("B", "Unconfirmed"))
        # without the registry, build refuses the old cache instead of trusting it
        r.reg = []
        self.assertNotEqual(r.build(ok=False).returncode, 0)

    # R05: adding listings later never renames a company that was already picked or deep-checked
    def test_existing_names_and_deep_checks_survive_a_later_select(self):
        r = self.run_of([[CORP, "Fictional Advisory", "Consultant", "10 Alpha Road, Hong Kong", "+852 2000 0001",
                          "https://fa.example", "300", "https://maps.example/fa1"]])
        r.select()
        r.add("--company", "Fictional Advisory", "--website", "https://fa.example", "--email", "hk@fa.example")
        r.append([[CORP, "Fictional Advisory", "Consultant", "20 Beta Road, Hong Kong", "", "", "500",
                   "https://maps.example/fa2"]])
        r.select()
        self.assertEqual(r.todo(), ["Fictional Advisory (20 Beta Road)"])
        r.select()  # running select again changes nothing
        self.assertEqual(r.todo(), ["Fictional Advisory (20 Beta Road)"])
        r.build()
        grades = {x["Address"]: (x["Grade"], x["Email"]) for x in r.rows()}
        self.assertNotEqual(grades["10 Alpha Road, Hong Kong"][0], "Not deep-checked")
        self.assertEqual(grades["10 Alpha Road, Hong Kong"][1], "hk@fa.example")
        self.assertEqual(grades["20 Beta Road, Hong Kong"], ("Not deep-checked", "Not deep-checked"))

    # R02, continued: merging a listing that already carries other types and links keeps all of them
    def test_second_merge_keeps_every_type_and_link(self):
        addr = "10 Alpha Road, Singapore 111111"
        r = self.run_of([[CORP, "Fictional Advisory", "Consultant", addr, "", "", "300", "https://maps.example/a"],
                         [TRAVEL, "Fictional Travel", "Travel agency", addr, "", "", "400", "https://maps.example/b"],
                         [WED, "Fictional Travel", "Travel agency", addr, "", "", "400", "https://maps.example/c"]],
                        registry=[["REG1", "Fictional Advisory", "yes", "yes", "2015-01-01", "111111", "Fictional Travel"]])
        r.select()
        r.build()
        rows = r.rows()
        self.assertEqual(len(rows), 1)
        for t in (CORP, TRAVEL, WED):
            self.assertIn(t, rows[0]["Customer type"])
        for u in ("https://maps.example/a", "https://maps.example/b", "https://maps.example/c"):
            self.assertEqual(rows[0]["Sources"].count(u), 1, u)

    def test_select_merge_of_a_listing_with_other_types(self):
        r = self.run_of([[TRAVEL, "Fictional Travel", "Travel agency", "1 Alpha Road, Singapore 111111", "", "", "300", "t1"]])
        r.select()  # now the saved row exists; add the same place found by two more searches
        r.append([[WED, "Fictional Travel", "Travel agency", "1 Alpha Road, Singapore 111111", "", "", "300", "t2"],
                  [CORP, "Fictional Travel", "Travel agency", "1 Alpha Rd, Singapore 111111", "", "", "300", "t3"]])
        r.select()
        r.build()
        rows = r.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Customer type"], f"{TRAVEL} (also: {WED}; {CORP})")

    # R05, continued: several offices with one name, added over several runs, never share a name or a deep-check
    def test_many_same_name_offices_added_later_keep_their_own_deep_checks(self):
        def office(n):
            return [CORP, "Fictional Advisory", "Consultant", f"Fictional Tower, Unit {n}, Hong Kong", "",
                    f"https://f{'abcd'[n - 1]}.example", str(200 + 100 * n), f"https://maps.example/{'abcd'[n - 1]}"]
        r = self.run_of([office(1), office(2)])
        r.select()
        names = r.todo()
        self.assertEqual(len(set(names)), 2)
        unit2 = [n for n in names if n.endswith("[2]")][0]
        r.add("--company", unit2, "--website", "https://fb.example", "--email", "unit2@fb.example")
        r.append([office(3)])
        r.select()
        for n in r.todo():
            r.add("--company", n, "--maps-site-not-own")
        r.append([office(4)])
        r.select()
        with open(os.path.join(r.dir, "companies.csv"), encoding="utf-8-sig") as f:
            keys = [x["company"] for x in csv.DictReader(f)]
        self.assertEqual(len(keys), 4)
        self.assertEqual(len(set(keys)), 4)
        left = r.todo()  # Unit 3 arrived while a batch was open, so it is picked now with Unit 4
        self.assertEqual(len(left), 2)
        self.assertNotIn(unit2, left)
        r.build()
        got = {x["Address"]: (x["Grade"], x["Email"]) for x in r.rows()}
        self.assertEqual(got["Fictional Tower, Unit 2, Hong Kong"][1], "unit2@fb.example")
        self.assertEqual(got["Fictional Tower, Unit 4, Hong Kong"], ("Not deep-checked", "Not deep-checked"))
        r.select()  # running select again changes no name
        with open(os.path.join(r.dir, "companies.csv"), encoding="utf-8-sig") as f:
            self.assertEqual([x["company"] for x in csv.DictReader(f)], keys)

    def test_run_from_an_older_version_keeps_names_and_deep_checks(self):
        r = self.run_of([[CORP, "Fictional Advisory (111111)", "Consultant", "1 Alpha Road, Singapore 111111", "",
                          "https://fa.example", "300", "o1"],
                         [CORP, "Fictional Advisory (222222)", "Consultant", "2 Beta Road, Singapore 222222", "",
                          "https://fb.example", "400", "o2"],
                         [CORP, "Fictional Logistics", "Logistics", "3 Gamma Road, Singapore 333333", "",
                          "https://fl.example", "500", "o3"]])
        with open(os.path.join(r.dir, "to_deepcheck.csv"), "w", newline="", encoding="utf-8") as f:
            f.write("type,company,website\n" + "".join(f"{CORP},{n},\n" for n in
                    ("Fictional Advisory (111111)", "Fictional Advisory (222222)", "Fictional Logistics")))
        r.write_deep([{"company": "Fictional Advisory (222222)", "email": "b@fb.example", "web_searches": "0"},
                      {"company": "Fictional Logistics", "email": "l@fl.example", "web_searches": "0"}])
        r.select()
        with open(os.path.join(r.dir, "companies.csv"), encoding="utf-8-sig") as f:
            self.assertEqual(sorted(x["company"] for x in csv.DictReader(f)),
                             ["Fictional Advisory (111111)", "Fictional Advisory (222222)", "Fictional Logistics"])
        self.assertEqual(r.todo(), ["Fictional Advisory (111111)"])
        r.build()
        self.assertEqual({x["Company"]: x["Email"] for x in r.rows() if x["Grade"] != "Not deep-checked"},
                         {"Fictional Advisory (222222)": "b@fb.example", "Fictional Logistics": "l@fl.example"})
        # a listing found later with the same Maps name as a saved older-format row gets its own name
        r.append([[CORP, "Fictional Logistics", "Logistics", "9 Delta Road, Singapore 999999", "", "", "600", "o4"]])
        r.select()
        with open(os.path.join(r.dir, "companies.csv"), encoding="utf-8-sig") as f:
            keys = [x["company"] for x in csv.DictReader(f)]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn("Fictional Logistics", keys)
        r.build()
        got = {x["Address"]: x["Email"] for x in r.rows()}
        self.assertEqual(got["3 Gamma Road, Singapore 333333"], "l@fl.example")
        self.assertEqual(got["9 Delta Road, Singapore 999999"], "Not deep-checked")

    def test_old_run_with_two_offices_under_one_name_stops(self):
        r = self.run_of([[CORP, "Fictional Advisory [2]", "Consultant", "Unit 2, Hong Kong", "", "", "300", "d1"],
                         [CORP, "Fictional Advisory [2]", "Consultant", "Unit 4, Hong Kong", "", "", "400", "d2"]])
        path = os.path.join(r.dir, "companies.csv")
        with open(path, encoding="utf-8") as f:
            text = f.read().splitlines()
        text[0] += ",map_name"
        text[1:] = [x + ",Fictional Advisory" for x in text[1:]]
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(text) + "\n")
        self.assertNotEqual(r.cmd("select", r.dir, ok=False).returncode, 0)
        self.assertNotEqual(r.build(ok=False).returncode, 0)

    # minor: web searches not recorded are reported as such, not as 0
    def test_web_searches_not_recorded_are_reported(self):
        r = self.run_of([[CORP, "Fictional Co", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0014",
                          "https://fc.example", "300", "w1"]])
        r.select()
        r.write_deep([{"company": "Fictional Co", "web_searches": ""}])
        r.build()
        notes = {row[0].value: row[1].value for row in openpyxl.load_workbook(r.out)["Delivery notes"].iter_rows(min_row=2)}
        self.assertEqual(notes["Web searches"], "0; not recorded for 1 companies")


class TestsFieldRun(Base):
    """Cases from the Pan Pacific Orchard field test (5 Dec 2026)."""

    def test_medical_specialists_and_tuition_centres_are_not_listed(self):
        rows = [[CORP, f"Fictional {n}", cat, f"{i} Alpha Road, Singapore 1111{i:02d}", "", "", "300", f"m{i}"]
                for i, (n, cat) in enumerate([("Physio", "Physical therapist"), ("Rehab", "Physical rehabilitation center"),
                                              ("Women", "Obstetrician-gynecologist"), ("Eyes", "Ophthalmologist"),
                                              ("Tuition", "State office of education"), ("Tutors", "Tutoring service"),
                                              ("Pharma", "Pharmaceutical company"), ("Med Supply", "Medical supply company")])]
        rows.append([CORP, "Fictional Spine Clinic", "", "9 Alpha Road, Singapore 111199", "", "", "300", "m9"])
        r = self.run_of(rows)
        r.select()
        r.build()
        self.assertEqual(sorted(x["Company"] for x in r.rows()), ["Fictional Med Supply", "Fictional Pharma"])

    def test_category_that_is_page_text_or_an_address_is_cleared(self):
        r = self.run_of([[CORP, "Fictional Institute", "(opacity: 0) Photo of Fictional Institute", "1 Alpha Road, Singapore 111111",
                          "", "", "300", "c1"],
                         [CORP, "Fictional Tours", "400 Orchard Rd", "400 Orchard Rd, Singapore 238875", "", "", "300", "c2"],
                         [CORP, "Fictional Star", "5-star hotel", "2 Beta Road, Singapore 222222", "", "", "300", "c3"],
                         [CORP, "Fictional Chamber of Commerce", "Chamber of Commerce",
                          "3 Gamma Road, Fictional Chamber of Commerce, Singapore 333333", "", "", "300", "c4"],
                         [CORP, "Fictional Hall", "Unit 5, Fictional Hall", "Unit 5, Fictional Hall, Singapore 444444", "", "", "300", "c5"]])
        out = r.select()
        self.assertIn("category was page text", out.stdout)
        r.build()
        self.assertEqual({x["Company"]: x["Industry"] for x in r.rows()},
                         {"Fictional Institute": "None", "Fictional Tours": "None",
                          "Fictional Chamber of Commerce": "Chamber of Commerce", "Fictional Hall": "None"})

    def test_missing_postal_codes_are_reported(self):
        r = self.run_of([[CORP, "Fictional A", "Consultant", "1 Alpha Road, Singapore 111111", "", "", "300", "p1"],
                         [CORP, "Fictional B", "Consultant", "2 Beta Rd", "", "", "300", "p2"],
                         [CORP, "Fictional C", "Consultant", "3 Gamma Rd, #03-01", "", "", "300", "p3"]])
        self.assertIn("2 of 3 addresses have no postal code", r.select().stdout)
        r.build()
        notes = {row[0].value: row[1].value for row in openpyxl.load_workbook(r.out)["Delivery notes"].iter_rows(min_row=2)}
        self.assertTrue(notes["Addresses without postal code"].startswith("2 of 3"))

    def test_directory_page_is_not_the_company_website(self):
        r = self.run_of([[CORP, "Fictional Air Travel & Tours", "Travel agency", "1 Alpha Road, Singapore 111111", "+65 6000 0020",
                          "http://www.citytours.example/101176.page", "300", "w1"],
                         [CORP, "International Event Planners", "Event planner", "2 Beta Road, Singapore 222222", "+65 6000 0021",
                          "https://www.iep.example/company/about-us", "300", "w2"],
                         [CORP, "Fictional Logistics", "Logistics", "3 Gamma Road, Singapore 333333", "+65 6000 0022",
                          "https://www.fictionallogistics.example/sg/contact", "300", "w3"],
                         [CORP, "Fictional Brand", "Consultant", "4 Delta Road, Singapore 444444", "+65 6000 0023",
                          "https://www.otherbrand.example/", "300", "w4"],
                         [CORP, "Pelican National Bank Fictional Main Branch", "Bank", "5 Echo Road, Singapore 555555",
                          "+65 6000 0024", "https://www.pnb.example/singapore/", "300", "w5"],
                         [CORP, "Fictional Chamber of Commerce", "Chamber of Commerce", "6 Fox Road, Singapore 666666",
                          "+65 6000 0025", "https://ficham.example/about/", "300", "w6"],
                         [CORP, "Fictional Movers", "Moving company", "7 Golf Road, Singapore 777777",
                          "+65 6000 0026", "https://www.bizlist.example/company/fictional-movers-sg", "300", "w7"]])
        r.select()
        self.assertNotEqual(r.add("--company", "Fictional Air Travel & Tours",
                                  "--website", "http://www.citytours.example/101176.page", ok=False).returncode, 0)
        r.write_deep([{"company": "Fictional Air Travel & Tours", "email": "fa@mail.example",
                       "website_address_matches": "yes", "web_searches": "1"}])
        r.build()
        got = {x["Company"]: x for x in r.rows()}
        row = got["Fictional Air Travel & Tours"]
        self.assertEqual(row["Website"], "None")
        self.assertNotEqual(row["Reliable"], "Yes: website")
        # deep-checked by an older version: the Google Maps website stays in Sources, marked not confirmed
        self.assertIn("Google Maps website, not confirmed: http://www.citytours.example/101176.page", row["Sources"])
        self.assertIn("not scored", row["Sources"])  # the email had no source page and no own website
        self.assertEqual(got["International Event Planners"]["Website"], "https://www.iep.example/company/about-us")
        self.assertEqual(got["Fictional Logistics"]["Website"], "https://www.fictionallogistics.example/sg/contact")
        self.assertEqual(got["Fictional Brand"]["Website"], "https://www.otherbrand.example/")
        self.assertEqual(got["Pelican National Bank Fictional Main Branch"]["Website"], "https://www.pnb.example/singapore/")
        self.assertEqual(got["Fictional Chamber of Commerce"]["Website"], "https://ficham.example/about/")
        self.assertEqual(got["Fictional Movers"]["Website"], "None")


class TestsWebsiteEvidence(Base):
    """A website counts only when the deep-check confirms it is the company's own (second v2.13 check, R01-R02)."""

    def test_directory_cannot_become_the_website_or_make_a(self):
        directory = "https://bizlist.example/company/12345"
        r = self.run_of([[CORP, "International Business Services", "Consultant", "2 Beta Road, Singapore 222222",
                          "+65 6000 0021", directory, "400", "x1"],
                         [CORP, "Fictional Air Travel & Tours", "Travel agency", "3 Gamma Road, Singapore 333333",
                          "+65 6000 0022", "https://directory.example/agency/fictional-air", "450", "x2"]])
        r.select()
        # no decision about the Google Maps website: refused
        self.assertNotEqual(r.add("--company", "International Business Services", "--email", "sales@bizlist.example",
                                  "--website-address-matches", "yes", ok=False).returncode, 0)
        # the directory itself given as the website: refused
        self.assertNotEqual(r.add("--company", "International Business Services", "--website", directory,
                                  ok=False).returncode, 0)
        # with the directory rejected, an email with no source page is refused too
        self.assertNotEqual(r.add("--company", "International Business Services", "--maps-site-not-own", "--email",
                                  "sales@bizlist.example", ok=False).returncode, 0)
        r.add("--company", "International Business Services", "--maps-site-not-own", "--website-address-matches", "yes")
        r.build()
        got = {x["Company"]: x for x in r.rows()}
        row = got["International Business Services"]
        self.assertEqual((row["Website"], row["Reliable"]), ("None", "Unverified"))
        self.assertNotEqual(row["Grade"], "A")
        self.assertIn("Google Maps website, not the company's own: " + directory, row["Sources"])
        self.assertEqual(got["Fictional Air Travel & Tours"]["Website"], "None")

    def test_older_deep_record_with_a_directory_website_is_not_verified(self):
        r = self.run_of([[CORP, "International Business Services", "Consultant", "2 Beta Road, Singapore 222222",
                          "+65 6000 0021", "https://bizlist.example/company/12345", "400", "x3"]])
        r.select()
        r.write_deep([{"company": "International Business Services", "email": "sales@bizlist.example",
                       "website_address_matches": "yes", "web_searches": "0"}])
        r.build()
        row = r.rows()[0]
        self.assertEqual((row["Website"], row["Reliable"]), ("None", "Unverified"))
        self.assertNotEqual(row["Grade"], "A")
        self.assertIn("Email: URL not recorded (not scored)", row["Sources"])

    def test_confirmed_official_sites_count(self):
        r = self.run_of([[CORP, "Fictional Holdings Pte Ltd", "Consultant", "4 Delta Road, Singapore 444444",
                          "+65 6000 0023", "https://www.brandname.example/", "300", "x4"],
                         [CORP, "Fictional Logistics", "Logistics", "5 Echo Road, Singapore 555555",
                          "+65 6000 0024", "https://www.fictionallogistics.example/company/about", "300", "x5"]])
        r.select()
        r.add("--company", "Fictional Holdings Pte Ltd", "--website", "https://www.brandname.example/",
              "--website-address-matches", "yes", "--email", "info@brandname.example")
        r.add("--company", "Fictional Logistics", "--website", "https://www.fictionallogistics.example/company/about",
              "--website-address-matches", "yes", "--email", "info@fictionallogistics.example")
        r.build()
        got = {x["Company"]: x for x in r.rows()}
        self.assertEqual((got["Fictional Holdings Pte Ltd"]["Website"], got["Fictional Holdings Pte Ltd"]["Reliable"]),
                         ("https://www.brandname.example/", "Yes: website"))
        self.assertEqual(got["Fictional Logistics"]["Website"], "https://www.fictionallogistics.example/company/about")
        for row in got.values():
            self.assertEqual(row["Grade"], "A")  # website, phone, email; website OK; no registry used

    def test_rejected_maps_site_then_official_site_found_and_kept_on_resume(self):
        directory = "https://bizlist.example/company/777"
        r = self.run_of([[CORP, "Fictional Co", "Consultant", "6 Fox Road, Singapore 666666", "+65 6000 0025",
                          directory, "300", "x6"]])
        r.select()
        self.assertNotEqual(r.add("--company", "Fictional Co", "--maps-site-not-own", "--website", directory,
                                  ok=False).returncode, 0)
        r.add("--company", "Fictional Co", "--maps-site-not-own", "--website", "https://www.fictionalco.example/",
              "--website-address-matches", "yes", "--email", "info@fictionalco.example", "--web-searches", "1")
        for _ in range(2):  # build, then select again (a resumed run) and build: the decision stays
            r.build()
            row = r.rows()[0]
            self.assertEqual((row["Website"], row["Reliable"], row["Grade"]),
                             ("https://www.fictionalco.example/", "Yes: website", "A"))
            self.assertIn("Website: https://www.fictionalco.example/", row["Sources"])
            self.assertIn("Google Maps website, not the company's own: " + directory, row["Sources"])
            r.select()


class TestsWebsiteEvidence2(Base):
    """Third v2.13 check: confirmation never comes from a web address alone or from another listing."""

    def test_older_deep_records_never_get_website_credit(self):
        for site in ("https://directory.example/fictional-advisory", "https://advisorylist.example/company/12345"):
            r = self.run_of([[CORP, "Fictional Advisory", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0001",
                              site, "300", "l1"]])
            r.select()
            r.write_deep([{"company": "Fictional Advisory", "email": "info@directory.example",
                           "contact": "Jane Tan (Director)", "contact_source": "https://news.example/fa-director",
                           "website_address_matches": "yes", "web_searches": "0"}])
            r.build()
            row = r.rows()[0]
            self.assertEqual((row["Website"], row["Reliable"]), ("None", "Unverified"), site)
            self.assertNotEqual(row["Grade"], "A")
            self.assertIn("Google Maps website, not confirmed: " + site, row["Sources"])
            self.assertIn("Email: URL not recorded (not scored)", row["Sources"])
            self.assertIn("Contact: https://news.example/fa-director", row["Sources"])  # its own source still counts

    def test_older_record_with_registry_keeps_registry_credit(self):
        r = self.run_of([[CORP, "Fictional Widgets Pte Ltd", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0002",
                          "https://fw.example", "300", "l2"]],
                        registry=[["T00TEST09A", "FICTIONAL WIDGETS PTE. LTD.", "yes", "yes", "2015-01-01", "111111"]])
        r.select()
        r.write_deep([{"company": "Fictional Widgets Pte Ltd", "email": "info@fw.example", "email_source": "https://fw.example/contact",
                       "contact": "Jane Tan (Director)", "contact_source": "https://fw.example/team", "web_searches": "0"}])
        r.build()
        row = r.rows()[0]
        self.assertEqual((row["Reliable"], row["Foreign company"], row["Website"]), ("Yes: registry", "Yes: registry", "None"))
        self.assertEqual(row["Grade"], "A")  # phone, email, contact (each with its own source); registry; foreign branch

    def test_merge_never_moves_a_confirmation_to_another_website(self):
        directory = "https://directory.example/fictional-beta"
        for alpha_near in (True, False):
            r = self.run_of([[CORP, "Fictional Alpha", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0003", "",
                              "300" if alpha_near else "500", "g1"],
                             [CORP, "Fictional Beta", "Consultant", "1 Alpha Road, #02-01, Singapore 111111", "+65 6000 0004",
                              directory, "500" if alpha_near else "300", "g2"]],
                            registry=[["R1", "Fictional Alpha", "yes", "yes", "2015-01-01", "111111", "Fictional Beta"]])
            r.select()
            r.write_deep([{"company": "Fictional Alpha", "web_searches": "1", "website_checked": "yes"},
                          {"company": "Fictional Beta", "website": directory, "website_address_matches": "yes",
                           "email": "info@directory.example", "web_searches": "0"}])
            r.build()
            rows = r.rows()
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["Website"], "None", alpha_near)
            self.assertNotEqual(row["Grade"], "A", alpha_near)
            self.assertIn("Email: URL not recorded (not scored)", row["Sources"])

    def test_merge_takes_a_confirmed_website_as_a_whole(self):
        r = self.run_of([[CORP, "Fictional Alpha", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0005", "", "300", "g3"],
                         [CORP, "Fictional Beta", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0006",
                          "https://fictionalbeta.example/", "500", "g4"]],
                        registry=[["R2", "Fictional Alpha", "yes", "yes", "2015-01-01", "111111", "Fictional Beta"]])
        r.select()
        r.write_deep([{"company": "Fictional Alpha", "web_searches": "1", "website_checked": "yes"},
                      {"company": "Fictional Beta", "website": "https://fictionalbeta.example/", "website_checked": "yes",
                       "website_address_matches": "yes", "email": "info@fictionalbeta.example", "web_searches": "0"}])
        r.build()
        row = r.rows()[0]
        self.assertEqual(row["Website"], "https://fictionalbeta.example/")
        self.assertIn("Email: https://fictionalbeta.example/", row["Sources"])

    def _merge_run(self, alpha_deep, beta_deep, alpha_site="https://directory.example/alpha", beta_site="", alpha_near=True):
        r = self.run_of([[CORP, "Fictional Alpha", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0011",
                          alpha_site, "300" if alpha_near else "500", "h1"],
                         [CORP, "Fictional Beta", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0012",
                          beta_site, "500" if alpha_near else "300", "h2"]],
                        registry=[["R1", "Fictional Alpha", "yes", "yes", "2015-01-01", "111111", "Fictional Beta"]])
        r.select()
        r.write_deep([dict(company="Fictional Alpha", **alpha_deep), dict(company="Fictional Beta", **beta_deep)])
        r.build()
        rows = r.rows()
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_merge_does_not_give_a_kept_email_the_new_website_as_source(self):
        for col, value, arg in (("Email", "old@directory.example", "email"), ("Contact", "Jane Tan (Director)", "contact")):
            row = self._merge_run({arg: value, "web_searches": "0"},
                                  {"website": "https://beta.example/", "website_checked": "yes",
                                   "website_address_matches": "yes", "web_searches": "0"})
            self.assertEqual(row["Website"], "https://beta.example/")
            self.assertIn(f"{col}: URL not recorded (not scored)", row["Sources"])
            self.assertNotIn(f"{col}: https://beta.example/", row["Sources"])
            self.assertEqual(row["Grade"], "B", col)  # phone + website; registry verified

    def test_merge_keeps_the_moved_email_source(self):
        for col, value, arg in (("Email", "sales@beta.example", "email"), ("Contact", "Jane Tan (Director)", "contact")):
            row = self._merge_run({"website_checked": "yes", "maps_site_not_own": "yes", "web_searches": "0"},
                                  {arg: value, "sources": "https://news.example/beta", "web_searches": "1"})
            self.assertEqual(row["Website"], "None")
            self.assertIn(f"{col}: https://news.example/beta", row["Sources"])
            self.assertEqual(row["Grade"], "B", col)  # phone + the moved field; registry verified

    def test_merge_keeps_a_label_for_the_email_only(self):
        row = self._merge_run({"website_checked": "yes", "maps_site_not_own": "yes", "web_searches": "0"},
                              {"email": "sales@beta.example", "contact": "Jane Tan (Director)",
                               "sources": "Email: https://news.example/beta", "web_searches": "1"})
        self.assertIn("Email: https://news.example/beta", row["Sources"])
        self.assertIn("Contact: URL not recorded (not scored)", row["Sources"])

    def test_confirmed_parent_brand_page_with_a_listing_like_address(self):
        page = "https://parentbrand.example/company/about"
        r = self.run_of([[CORP, "Fictional Advisory", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0007",
                          "", "300", "p1"]])
        r.select()
        self.assertNotEqual(r.add("--company", "Fictional Advisory", "--website", page, ok=False).returncode, 0)
        r.add("--company", "Fictional Advisory", "--website", page, "--website-is-own", "--website-address-matches", "yes",
              "--email", "info@parentbrand.example", "--web-searches", "1")
        r.build()
        row = r.rows()[0]
        self.assertEqual((row["Website"], row["Reliable"], row["Grade"]), (page, "Yes: website", "A"))
        # known directories, social and government pages are never accepted, even with --website-is-own
        self.assertNotEqual(r.add("--company", "Fictional Advisory", "--website", "https://www.yellowpages.example/fa",
                                  "--website-is-own", ok=False).returncode, 0)

    def test_rejected_known_directory_stays_in_sources(self):
        listing = "https://yellowpages.example/company/fictional-advisory"
        r = self.run_of([[CORP, "Fictional Advisory", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0008",
                          listing, "300", "y1"]])
        r.select()
        r.add("--company", "Fictional Advisory", "--maps-site-not-own", "--website", "https://fa.example/",
              "--website-address-matches", "yes", "--email", "info@fa.example", "--web-searches", "1")
        for _ in range(2):
            r.build()
            row = r.rows()[0]
            self.assertEqual(row["Website"], "https://fa.example/")
            self.assertIn("Google Maps website, not the company's own: " + listing, row["Sources"])
            r.select()

    def test_moved_email_and_contact_use_the_donors_own_confirmed_site_even_without_https(self):
        # R01-2a: the source of a moved email or contact is its own record's website, written as a valid web address
        for beta_site, shown in (("beta.example", "https://beta.example"), ("https://beta.example/", "https://beta.example/")):
            for alpha_near in (True, False):
                holder = {"website": beta_site, "website_checked": "yes", "website_address_matches": "yes",
                          "email": "sales@beta.example", "contact": "Jane Tan (Director)", "web_searches": "0"}
                bare = {"website": "https://alpha.example/", "website_checked": "yes", "website_address_matches": "yes",
                        "web_searches": "0"}
                # Beta holds the contact details: it is the donor when Alpha is nearer, the kept row when it is not
                row = self._merge_run(bare, holder, alpha_near=alpha_near)
                site = "https://alpha.example/" if alpha_near else beta_site
                self.assertEqual(row["Website"], site, (beta_site, alpha_near))
                self.assertIn(f"Email: {shown}", row["Sources"])
                self.assertIn(f"Contact: {shown}", row["Sources"])
                if alpha_near:  # Alpha's site must not be named as where Beta's email was found
                    self.assertNotIn("Email: https://alpha.example/", row["Sources"])
                    self.assertNotIn("Contact: https://alpha.example/", row["Sources"])
                self.assertEqual(row["Grade"], "A", (beta_site, alpha_near))

    def test_moved_field_with_an_invalid_original_source_stays_unsourced(self):
        # a frozen "not recorded" is kept, never replaced by the other record's website
        row = self._merge_run({"website": "https://alpha.example/", "website_checked": "yes", "web_searches": "0"},
                              {"email": "sales@beta.example", "contact": "Jane Tan (Director)",
                               "email_source": "Not found", "contact_source": "None", "web_searches": "0"})
        self.assertIn("Email: URL not recorded (not scored)", row["Sources"])
        self.assertNotIn("Email: https://alpha.example/", row["Sources"])
        self.assertEqual(row["Grade"], "B")

    def test_missing_placeholders_do_not_block_a_valid_moved_contact(self):
        # R01-2b: "Not found", "None", a role mailbox and a bare job title all mean "nothing here"
        nothing = ({"email": "Not found", "contact": "Not found"}, {"email": "None", "contact": "None"},
                   {"email": "careers@alpha.example", "contact": "Sales Manager"})
        for placeholder in nothing:
            for alpha_near in (True, False):
                kept_side = dict(placeholder, web_searches="0")
                donor = {"email": "sales@beta.example", "contact": "Jane Tan (Director)",
                         "sources": "https://news.example/beta", "web_searches": "1"}
                alpha, beta = (kept_side, donor) if alpha_near else (donor, kept_side)
                row = self._merge_run(alpha, beta, alpha_near=alpha_near)
                self.assertEqual((row["Email"], row["Contact"]), ("sales@beta.example", "Jane Tan (Director)"), (placeholder, alpha_near))
                self.assertIn("Email: https://news.example/beta", row["Sources"])
                self.assertIn("Contact: https://news.example/beta", row["Sources"])
                self.assertEqual(row["Grade"], "A", (placeholder, alpha_near))  # phone, email, contact; foreign branch

    def test_a_real_kept_email_without_a_source_is_not_replaced_by_the_donors(self):
        row = self._merge_run({"email": "old@alpha.example", "contact": "Amy Lee (Manager)", "web_searches": "0"},
                              {"email": "sales@beta.example", "contact": "Jane Tan (Director)",
                               "sources": "https://news.example/beta", "web_searches": "1"})
        self.assertEqual((row["Email"], row["Contact"]), ("old@alpha.example", "Amy Lee (Manager)"))
        self.assertIn("Email: URL not recorded (not scored)", row["Sources"])
        self.assertNotIn("news.example/beta", row["Sources"])
        self.assertEqual(row["Grade"], "C")  # only the phone is scored

    def test_unsourced_marker_survives_a_third_merge(self):
        r = self.run_of([[CORP, "Fictional Alpha", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0021", "", "300", "t1"],
                         [CORP, "Fictional Beta", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0022", "", "400", "t2"],
                         [CORP, "Fictional Gamma", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0023", "", "500", "t3"]],
                        registry=[["R1", "Fictional Alpha", "yes", "yes", "2015-01-01", "111111", "Fictional Beta|Fictional Gamma"]])
        r.select()
        r.write_deep([{"company": "Fictional Alpha", "email": "old@alpha.example", "web_searches": "0"},
                      {"company": "Fictional Beta", "web_searches": "0"},
                      {"company": "Fictional Gamma", "website": "gamma.example", "website_checked": "yes",
                       "website_address_matches": "yes", "web_searches": "0"}])
        r.build()
        rows = r.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Website"], "gamma.example")
        self.assertIn("Email: URL not recorded (not scored)", rows[0]["Sources"])
        self.assertNotIn("Email: https://gamma.example", rows[0]["Sources"])
        self.assertEqual(rows[0]["Grade"], "B")  # phone + website; the email is not scored


def _load_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("prospects_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestsFieldRun2(Base):
    """Regression for localized categories."""

    def test_exhibition_centres_and_theatres_are_listed_but_a_hotels_own_chinese_category_is_not(self):
        cats = [("Expo", "Exhibition and trade center"), ("Show", "Dinner theater"), ("Hotel", "香港示例酒店"),
                ("Inn", "海景旅館"), ("Firm", "Consulting"), ("Law", "律師事務所"), ("Hall", "Convention center")]
        r = self.run_of([[CORP, f"Fictional {n}", cat, f"{i} Alpha Road, Singapore 1111{i:02d}", "", "", "300", f"v{i}"]
                         for i, (n, cat) in enumerate(cats, 1)])
        r.select()
        r.build()
        self.assertEqual(sorted(x["Company"] for x in r.rows()),
                         ["Fictional Expo", "Fictional Firm", "Fictional Hall", "Fictional Law", "Fictional Show"])

    def test_opening_status_text_is_not_a_category(self):
        rows = [[CORP, f"Fictional {n}", cat, f"{i} Alpha Road, Singapore 1111{i:02d}", "", "", "300", f"s{i}"]
                for i, (n, cat) in enumerate([("One", "Open"), ("Two", "Closes soon"), ("Three", "Opens 9 AM"),
                                              ("Four", "Closed"), ("Five", "Consultant")], 1)]
        r = self.run_of(rows)
        self.assertIn("category was page text", r.select().stdout)
        r.build()
        self.assertEqual({x["Company"]: x["Industry"] for x in r.rows()},
                         {"Fictional One": "None", "Fictional Two": "None", "Fictional Three": "None",
                          "Fictional Four": "None", "Fictional Five": "Consultant"})

    def test_another_page_of_the_same_website_is_not_listed_as_unconfirmed(self):
        for maps_site, page in (("https://firm.example/", "https://firm.example/contact-us/"),
                                ("http://www.firm.example", "https://firm.example/contact")):
            r = self.run_of([[CORP, "Fictional Firm", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0001",
                              maps_site, "300", "w1"]])
            r.select()
            r.add("--company", "Fictional Firm", "--website", page, "--website-address-matches", "yes",
                  "--email", "info@firm.example", "--web-searches", "1")
            r.build()
            sources = r.rows()[0]["Sources"]
            self.assertIn(f"Website: {page}", sources)
            self.assertNotIn("not confirmed", sources, maps_site)
        # a different website is still named
        r = self.run_of([[CORP, "Fictional Firm", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0001",
                          "https://other.example/", "300", "w2"]])
        r.select()
        r.add("--company", "Fictional Firm", "--maps-site-not-own", "--website", "https://firm.example/contact",
              "--website-address-matches", "yes", "--web-searches", "1")
        r.build()
        self.assertIn("Google Maps website, not the company's own: https://other.example/", r.rows()[0]["Sources"])

    def test_searches_stopped_by_a_verification_page_are_not_reported_as_checked(self):
        mod = _load_script()
        keywords = mod.MAP_KEYWORDS["Corporate accounts"].split(", ")
        head = "places: north=North Plaza; east=East Point; south=South Quay; west=West Gate\ntypes: Corporate accounts\n"
        done = "".join(f"1, {k}, {HOTEL}, 10\n" for k in keywords)
        self.assertEqual(mod.maps_check(head + done, HOTEL), "OK")
        blocked = "".join(f"1, {k}, {HOTEL}, {'blocked' if i == 0 else 10}\n" for i, k in enumerate(keywords))
        result = mod.maps_check(head + blocked, HOTEL)
        self.assertTrue(result.startswith("NOT CONFIRMED: 1 search(es)"), result)
        # a blocked search in round 2 is named too
        first = keywords[0]
        round2 = "".join(f"2, {first}, {p}, {'blocked' if p == 'West Gate' else 12}\n"
                         for p in ("North Plaza", "East Point", "South Quay", "West Gate"))
        rest = "".join(f"1, {k}, {HOTEL}, 10\n" for k in keywords[1:])
        result = mod.maps_check(head + f"1, {first}, {HOTEL}, 60\n" + rest + round2, HOTEL)
        self.assertIn("round 2 " + first + " near west gate", result.casefold())

    def test_a_blocked_search_repeated_later_counts_as_done(self):
        mod = _load_script()
        keywords = mod.MAP_KEYWORDS["Corporate accounts"].split(", ")
        head = "places: north=North Plaza; east=East Point; south=South Quay; west=West Gate\ntypes: Corporate accounts\n"
        blocked = "".join(f"1, {k}, {HOTEL}, {'blocked' if i < 2 else 10}\n" for i, k in enumerate(keywords))
        self.assertTrue(mod.maps_check(head + blocked, HOTEL).startswith("NOT CONFIRMED: 2 search(es)"))
        again = "".join(f"1, {k}, {HOTEL}, 9\n" for k in keywords[:2])
        self.assertEqual(mod.maps_check(head + blocked + again, HOTEL), "OK")
        # only one of the two was repeated: one is still not confirmed
        self.assertTrue(mod.maps_check(head + blocked + again.splitlines()[0] + "\n", HOTEL).startswith("NOT CONFIRMED: 1 search(es)"))
        # two finished lines for one search are still a duplicate
        self.assertIn("duplicate", mod.maps_check(head + blocked + again + again, HOTEL))

    def test_a_blocked_first_round_search_needs_its_round_two_once_repeated(self):
        mod = _load_script()
        keywords = mod.MAP_KEYWORDS["Corporate accounts"].split(", ")
        head = "places: north=North Plaza; east=East Point; south=South Quay; west=West Gate\ntypes: Corporate accounts\n"
        first, others = keywords[0], keywords[1:]
        rest = "".join(f"1, {k}, {HOTEL}, 10\n" for k in others)
        round2 = "".join(f"2, {first}, {p}, 12\n" for p in ("North Plaza", "East Point", "South Quay", "West Gate"))
        blocked = f"1, {first}, {HOTEL}, blocked\n"
        result = mod.maps_check(head + blocked + rest, HOTEL)
        self.assertTrue(result.startswith("NOT CONFIRMED"), result)
        self.assertIn("round 2", result)
        # repeated with 50 or more results: without the four round 2 searches the check is not OK
        again = f"1, {first}, {HOTEL}, 60\n"
        self.assertNotEqual(mod.maps_check(head + blocked + rest + again, HOTEL), "OK")
        self.assertIn("wrong round 2", mod.maps_check(head + blocked + rest + again, HOTEL))
        self.assertEqual(mod.maps_check(head + blocked + rest + again + round2, HOTEL), "OK")
        # repeated with fewer than 50: no round 2 needed; a real 0 is a finished search, a block is not
        self.assertEqual(mod.maps_check(head + blocked + rest + f"1, {first}, {HOTEL}, 0\n", HOTEL), "OK")
        self.assertTrue(mod.maps_check(head + blocked + blocked + rest, HOTEL).startswith("NOT CONFIRMED: 1 search(es)"))

    def test_a_map_website_marked_not_own_stays_marked_when_the_confirmed_site_has_the_same_domain(self):
        r = self.run_of([[CORP, "Fictional Sub Co", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0001",
                          "https://group.example/sister-company", "300", "g1"]])
        r.select()
        r.add("--company", "Fictional Sub Co", "--maps-site-not-own", "--website", "https://group.example/sub-co",
              "--website-address-matches", "yes", "--web-searches", "1")
        r.build()
        sources = r.rows()[0]["Sources"]
        self.assertIn("Google Maps website, not the company's own: https://group.example/sister-company", sources)
        self.assertIn("Website: https://group.example/sub-co", sources)

    def test_a_listing_without_an_address_is_kept_and_counted_but_one_without_a_distance_is_not(self):
        r = self.run_of([[CORP, "Fictional Noaddr", "Consultant", "", "", "", "300", "a1"],
                         [CORP, "Fictional Nodist", "Consultant", "", "", "", "", "a2"],
                         [CORP, "Fictional Whole", "Consultant", "2 Alpha Road, Singapore 111112", "", "", "400", "a3"]])
        out = r.select()
        self.assertIn("1 of 2 listings have no address", out.stdout)
        r.build()
        rows = {x["Company"]: x["Address"] for x in r.rows()}
        self.assertEqual(rows, {"Fictional Noaddr": "Not found", "Fictional Whole": "2 Alpha Road, Singapore 111112"})
        notes = dict(row[:2] for row in openpyxl.load_workbook(r.out)["Delivery notes"].iter_rows(values_only=True))
        self.assertTrue(notes["Addresses not found"].startswith("1 of 2"), notes)

    def test_the_hotel_itself_is_found_by_its_map_place_not_only_by_its_category(self):
        hotel_link = "https://www.google.com/maps/place/Hotel/data=!4m2!3m1!1s0x31da:0xabc123"
        other_link = "https://www.google.com/maps/place/Other/data=!4m2!3m1!1s0x31da:0xdef456"
        progress = PROGRESS + "hotel_link: " + hotel_link + "\n"
        rows = [[CORP, "Fictional Harbour Hotel Tower A", "Open", "1 Alpha Road, Singapore 111111", "", "", "5", hotel_link],
                [CORP, "Fictional Harbour Hotel", "", "1 Alpha Road, Singapore 111111", "", "", "20", "second-place"],
                [CORP, "Fictional Harbour Hotel", "Consultant", "9 Far Road, Singapore 111119", "", "", "500", "far"],
                [CORP, "Fictional Firm", "Consultant", "3 Alpha Road, Singapore 111113", "", "", "300", other_link]]
        r = self.run_of(rows, progress=progress)
        r.select()
        r.build()
        self.assertEqual(sorted(x["Company"] for x in r.rows()), ["Fictional Firm", "Fictional Harbour Hotel"])
        self.assertEqual({x["Distance (m)"] for x in r.rows()}, {300, 500})

    def test_add_says_when_an_email_or_contact_will_not_be_listed(self):
        r = self.run_of([[CORP, "Fictional Firm", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0001",
                          "", "300", "n1"]])
        r.select()
        out = r.add("--company", "Fictional Firm", "--email", "careers@firm.example", "--contact", "Sales Manager",
                    "--email-source", "https://firm.example/contact", "--contact-source", "https://firm.example/contact")
        self.assertIn("NOTE the email is a role mailbox", out.stdout)
        self.assertIn("NOTE the contact is not a named person", out.stdout)
        out = r.add("--company", "Fictional Firm", "--email", "sales@firm.example", "--contact", "Jane Tan (Director)",
                    "--email-source", "https://firm.example/contact", "--contact-source", "https://firm.example/contact")
        self.assertNotIn("NOTE", out.stdout)


class TestsRound11(Base):
    """Round 11 review: blocked searches, rejected websites in merges, offices without an address, the hotel itself."""

    HEADP = "places: north=North Plaza; east=East Point; south=South Quay; west=West Gate\ntypes: Corporate accounts\n"

    def test_a_blocked_search_is_still_reported_when_another_search_is_missing(self):
        mod = _load_script()
        keywords = mod.MAP_KEYWORDS["Corporate accounts"].split(", ")
        lines = [f"1, {k}, {HOTEL}, 10\n" for k in keywords]
        lines[0] = f"1, {keywords[0]}, {HOTEL}, blocked\n"
        text = self.HEADP + "".join(lines[:-1])  # the last search is not recorded at all
        result = mod.maps_check(text, HOTEL)
        self.assertIn("NOT CONFIRMED: 1 search(es)", result)
        self.assertIn(keywords[0].casefold(), result.casefold())
        self.assertIn("missing round 1: " + keywords[-1], result)
        # the delivery note keeps both too
        self.assertTrue(result.startswith("NOT CONFIRMED"), result)

    def _rejected_site_run(self, rejected_on_alpha, alpha_near):
        sister, beta = "https://group.example/sister", "https://group.example/beta"
        alpha_site, beta_site = (sister, beta) if rejected_on_alpha else (beta, sister)
        r = self.run_of([[CORP, "Fictional Alpha", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0021",
                          alpha_site, "300" if alpha_near else "500", "m1"],
                         [CORP, "Fictional Beta", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0022",
                          beta_site, "500" if alpha_near else "300", "m2"]],
                        registry=[["R7", "Fictional Alpha", "yes", "yes", "2015-01-01", "111111", "Fictional Beta"]])
        r.select()
        rejected = {"maps_site_not_own": "yes", "web_searches": "1"}
        confirmed = {"website": beta, "website_checked": "yes", "website_address_matches": "yes", "web_searches": "1"}
        r.write_deep([dict(company="Fictional Alpha", **(rejected if rejected_on_alpha else confirmed)),
                      dict(company="Fictional Beta", **(confirmed if rejected_on_alpha else rejected))])
        r.build()
        rows = r.rows()
        self.assertEqual(len(rows), 1)
        return rows[0], sister, beta

    def test_a_rejected_map_website_survives_a_merge_in_both_directions(self):
        for rejected_on_alpha in (True, False):
            for alpha_near in (True, False):  # which listing is kept
                row, sister, beta = self._rejected_site_run(rejected_on_alpha, alpha_near)
                case = (rejected_on_alpha, alpha_near)
                self.assertEqual(row["Website"], beta, case)
                self.assertIn("Google Maps website, not the company's own: " + sister, row["Sources"], case)
                self.assertIn("Website: " + beta, row["Sources"], case)

    def test_offices_without_an_address_are_not_merged_by_name_and_phone(self):
        def link(n):
            return f"https://www.google.com/maps/place/Fictional+Desk/data=!4m2!3m1!1s0x31da:0x{n}"
        for address in ("", "None"):
            r = self.run_of([[CORP, "Fictional Desk", "Consultant", address, "+65 6000 0031", "", "300", link("aaa1")],
                             [CORP, "Fictional Desk", "Consultant", address, "+65 6000 0031", "", "400", link("bbb2")]])
            r.select()
            r.build()
            self.assertEqual(len(r.rows()), 2, repr(address))
        # the same name and phone with real addresses at the same place is still one company
        r = self.run_of([[CORP, "Fictional Desk", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0031", "", "300", link("aaa1")],
                         [TRAVEL, "Fictional Desk", "Consultant", "Unit 2, 1 Alpha Rd, Singapore 111111", "+65 6000 0031", "", "300", link("bbb2")]])
        r.select()
        r.build()
        self.assertEqual(len(r.rows()), 1)

    def test_none_as_an_address_counts_as_missing_in_select_and_in_the_export(self):
        r = self.run_of([[CORP, "Fictional Old Co", "Consultant", "None", "+65 6000 0032", "", "300", "o1"],
                         [CORP, "Fictional Whole", "Consultant", "2 Alpha Road, Singapore 111112", "", "", "400", "o2"]])
        out = r.select()
        self.assertIn("1 of 2 listings have no address", out.stdout)
        r.build()
        rows = {x["Company"]: x["Address"] for x in r.rows()}
        self.assertEqual(rows["Fictional Old Co"], "Not found")
        notes = dict(row[:2] for row in openpyxl.load_workbook(r.out)["Delivery notes"].iter_rows(values_only=True))
        self.assertTrue(notes["Addresses not found"].startswith("1 of 2"), notes)
        # two listings whose address is "None" are not one company only because of that
        r = self.run_of([[CORP, "Fictional Tagged", "Consultant", "None", "+65 6000 0035", "", "300", "t1"],
                         [CORP, "Fictional Tagged", "Consultant", "7 Alpha Road, Singapore 111117", "+65 6000 0036", "", "400", "t2"]])
        r.select()
        with open(os.path.join(r.dir, "companies.csv"), encoding="utf-8-sig", newline="") as f:
            self.assertFalse([x for x in csv.DictReader(f) if "(None)" in x["company"]])
        r = self.run_of([[CORP, "Fictional Same Name", "Consultant", "None", "+65 6000 0033", "", "300", "p1"],
                         [CORP, "Fictional Same Name", "Consultant", "None", "+65 6000 0034", "", "400", "p2"]])
        r.select()
        r.build()
        self.assertEqual(len(r.rows()), 2)

    def test_one_registration_number_without_any_address_does_not_merge_two_offices(self):
        r = self.run_of([[CORP, "Fictional Alpha", "Consultant", "None", "+65 6000 0041", "", "300", "q1"],
                         [CORP, "Fictional Beta", "Consultant", "None", "+65 6000 0042", "", "400", "q2"]],
                        registry=[["R9", "Fictional Alpha", "yes", "yes", "2015-01-01", "", "Fictional Beta"]])
        r.select()
        r.build()
        self.assertEqual(len(r.rows()), 2)

    def test_build_alone_leaves_the_hotel_itself_out(self):
        name = "Fictional Harbour Crest"
        hotel_link = "https://www.google.com/maps/place/Crest/data=!4m2!3m1!1s0x31da:0xabc123"
        progress = PROGRESS + f"hotel_link: {hotel_link}\n"
        rows = [[CORP, name, "Consultant", "1 Alpha Road, Singapore 111111", "", "", "100", "b100"],
                [CORP, name, "Consultant", "2 Beta Road, Singapore 222222", "", "", "101", "b101"],
                [CORP, name + " Limited", "Consultant", "3 Gamma Road, Singapore 333333", "", "", "50", "b50"],
                [CORP, "Fictional Other Firm", "Consultant", "4 Delta Road, Singapore 444444", "", "", "300", hotel_link]]
        r = self.run_of(rows, progress=progress)  # no select: build reads companies.csv as it is
        r.build(hotel=name)
        self.assertEqual(sorted((x["Company"], x["Distance (m)"]) for x in r.rows()),
                         [(name, 101), (name + " Limited", 50)])

    def test_a_merged_rejection_does_not_mark_the_kept_listings_other_map_website(self):
        r = self.run_of([[CORP, "Fictional Alpha", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0051",
                          "https://x.example/a", "300", "k1"],
                         [CORP, "Fictional Beta", "Consultant", "1 Alpha Road, Singapore 111111", "+65 6000 0052",
                          "https://x.example/b", "500", "k2"]],
                        registry=[["R8", "Fictional Alpha", "yes", "yes", "2015-01-01", "111111", "Fictional Beta"]])
        r.select()
        r.write_deep([{"company": "Fictional Alpha", "web_searches": "0"},
                      {"company": "Fictional Beta", "website": "https://real.example/", "website_checked": "yes",
                       "website_address_matches": "yes", "maps_site_not_own": "yes", "web_searches": "1"}])
        r.build()
        src = r.rows()[0]["Sources"]
        self.assertIn("Google Maps website, not the company's own: https://x.example/b", src)
        self.assertNotIn("not the company's own: https://x.example/a", src)

    def test_the_hotel_itself_is_left_out_only_by_its_place_or_its_exact_name_within_100_m(self):
        name = "Fictional Harbour Crest"  # no lodging word: the category and name rules cannot exclude it by themselves
        hotel_link = "https://www.google.com/maps/place/Crest/data=!4m2!3m1!1s0x31da:0xabc123"
        other_link = "https://www.google.com/maps/place/Other/data=!4m2!3m1!1s0x31da:0xdef456"
        progress = PROGRESS + f"1, consultant, {name}, 10\nhotel_link: {hotel_link}\n"
        rows = [[CORP, name, "Consultant", "1 Alpha Road, Singapore 111111", "", "", "100", "n100"],          # same name, 100 m
                [CORP, name, "Consultant", "2 Beta Road, Singapore 222222", "", "", "101", "n101"],          # same name, 101 m
                [CORP, name + " Limited", "Consultant", "3 Gamma Road, Singapore 333333", "", "", "50", "n50"],  # not the same name
                [CORP, "Fictional Other Firm", "Consultant", "4 Delta Road, Singapore 444444", "", "", "300", hotel_link],  # the hotel's place
                [CORP, "Fictional Normal Firm", "Consultant", "5 Echo Road, Singapore 555555", "", "", "400", other_link]]
        r = self.run_of(rows, progress=progress)
        r.select()
        with open(os.path.join(r.dir, "excluded.csv"), encoding="utf-8-sig", newline="") as f:
            gone = sorted((x["map_name"], x["distance_m"]) for x in csv.DictReader(f))
        with open(os.path.join(r.dir, "companies.csv"), encoding="utf-8-sig", newline="") as f:
            kept = sorted((x["map_name"], x["distance_m"]) for x in csv.DictReader(f))
        self.assertEqual(gone, [(name, "100"), ("Fictional Other Firm", "300")])
        self.assertEqual(kept, [(name, "101"), (name + " Limited", "50"), ("Fictional Normal Firm", "400")])
        r.build(hotel=name)
        self.assertEqual(sorted((x["Company"], x["Distance (m)"]) for x in r.rows()),
                         [(name, 101), (name + " Limited", 50), ("Fictional Normal Firm", 400)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
