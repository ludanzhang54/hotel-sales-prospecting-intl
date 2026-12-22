#!/usr/bin/env python3
"""Website, email and contact check over a bounded matrix of combinations (fictional companies only).

Run from the skill folder:  python tests/test_website_sweep.py   (several minutes; exit code 1 if any case breaks)
Set H06_SCRIPT to point at another copy of prospects.py (used to prove that a deliberately wrong copy is caught).
To run part of it: python tests/test_website_sweep.py <group> [<part>/<parts>], e.g.  base 2/4  (group: base, contact, triple).

It runs the real select and build steps and compares the Excel with expectations written out here from the rules in
SKILL.md, without calling any helper from prospects.py. Three groups of cases:
  1. BASE (525 cases): one listing, or two listings merged by registration number. Five website states of a record
     (not deep-checked, older deep-check, confirmed, Google Maps website rejected, checked with no website) x five
     ways an email source can be recorded x which listing holds the email x which one is nearer.
  2. CONTACT (400 cases): two listings merged. The kept listing's email and contact are each nothing, a missing-value
     placeholder (Not found, None, a role mailbox or a job title alone) or a real value with or without its own source;
     the other listing's are each nothing or a value with its own source, a plain --source line, a line labelled for
     that field, or no source. Website of each: confirmed with https, confirmed as a bare domain, or none; which one
     is nearer. Website sites and the placeholder wording rotate through the cases (not every product is run).
  3. TRIPLE (4 cases): three listings merged, to show that a "source not recorded" marker is not overwritten by a
     later merge.
For every case it checks: select and build exit codes, the row count, the Website column, Reliable, the Email and
Contact values, the exact Email and Contact source lines (no extra source), Grade and Why (so a field that is not
scored really is left out of grading). An un-deep-checked row is only checked for its row count, as SKILL.md allows
its Maps website to be shown without a grade. It prints every broken case and the total.
"""
import csv, itertools, os, shutil, subprocess, sys, tempfile, openpyxl, concurrent.futures as cf

SCRIPT = os.environ.get("H06_SCRIPT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "prospects.py")
HEAD = ["type", "company", "category", "address", "phone", "website", "distance_m", "place_link"]
DEEP = ["company", "email", "email_source", "contact", "contact_source", "website_reg_no", "website_address_matches",
        "website", "phone", "sources", "web_searches", "collected", "website_checked", "maps_site_not_own",
        "website_identity_checked"]
UNS = "URL not recorded (not scored)"
VALUE = {"email": "{t}@{t}mail.example", "contact": "Pat {T} (Director)"}
SITE_TEXT = {"confirmed": "https://{t}.example/", "bare": "{t}.example"}


class Meta:
    """What one deep record holds, as the test wrote it."""
    def __init__(self, tag, site, email, contact):
        self.tag, self.site_state = tag, site
        self.fields, self.explicit, self.lines = {}, {}, []   # lines: (label or None, url) in the order written
        self.row = None
        if site == "nodeep":
            return
        t = tag.lower()
        d = {"company": f"Fictional {tag}", "web_searches": "0", "website_address_matches": "yes"}
        self.site = None
        if site == "legacy":
            d["website"] = f"https://{t}.example/"
        elif site in ("confirmed", "bare"):
            self.site = SITE_TEXT[site].format(t=t)
            d.update(website=self.site, website_checked="yes")
        elif site == "rejected":
            d.update(website_checked="yes", maps_site_not_own="yes")
        elif site == "checked_none":
            d.update(website_checked="yes")
        for col, mode in (("email", email), ("contact", contact)):
            if not mode:
                continue
            if mode.startswith("ph:"):          # a placeholder: the field holds nothing
                d[col] = mode[3:]
                continue
            d[col] = VALUE[col].format(t=t, T=tag)
            self.fields[col] = d[col]
            if mode == "explicit":
                d[col + "_source"] = self.explicit[col] = f"https://news.example/{t}-{col}-own"
            elif mode == "plain":
                self.lines.append((None, f"https://news.example/{t}-{col}-plain"))
            elif mode == "label":
                self.lines.append((col, f"https://news.example/{t}-{col}-labelled"))
            elif mode == "other_label":         # a line labelled for the other field only
                other = "contact" if col == "email" else "email"
                self.lines.append((other, f"https://news.example/{t}-{col}-other"))
        if self.lines:
            d["sources"] = "\n".join((f"{l.capitalize()}: " if l else "") + u for l, u in self.lines)
        self.row = d

    def shared(self, col):
        return [u for lab, u in self.lines if lab in (None, col)]

    def source_lines(self, col, first_only):
        """Expected source lines of this record's own email or contact (SKILL.md section 5, step 4)."""
        if col in self.explicit:
            return [self.explicit[col]]
        sh = self.shared(col)
        if sh:
            return sh[:1] if first_only else sh
        site = self.site if self.site_state in ("confirmed", "bare") else None
        if site:
            return [site if site.startswith("http") else "https://" + site]
        return [UNS]


def expected(kind, metas):
    """Expected workbook cells for listings in nearness order (the first is the kept one)."""
    deep = [m for m in metas if m.row]
    if not deep:
        return None
    site, fields, src = None, {}, {}
    state_ready = False
    for m in metas:
        if not m.row:
            continue
        if not state_ready:                       # first deep record: taken as it is
            site = m.site if m.site_state in ("confirmed", "bare") else None
            for col, v in m.fields.items():
                fields[col], src[col] = v, m.source_lines(col, False)
            state_ready = True
            continue
        for col in fields:                        # a merge fixes the kept values' own source first
            src[col] = src[col][:1]
        if not site and m.site_state in ("confirmed", "bare"):
            site = m.site
        for col, v in m.fields.items():
            if col not in fields:
                fields[col], src[col] = v, m.source_lines(col, True)
    merged = kind != "single"
    reach = ["Website"] if site else []
    reach.append("Phone")
    unsourced = []
    for col, name in (("email", "Email"), ("contact", "Contact")):
        if col in fields:
            if src[col] == [UNS]:
                unsourced.append(name)
            else:
                reach.append(name)
    rel_ok = merged or bool(site)
    grade = "C" if len(reach) <= 1 else ("A" if len(reach) >= 3 and rel_ok else "B")
    why = ", ".join(reach) + ("; registry OK; foreign branch" if merged else ("; website OK" if site else "; unverified"))
    if unsourced:
        why += "; " + " and ".join(sorted(x.lower() for x in unsourced)) + " source not recorded"
    return {"site": site, "fields": fields, "src": src, "grade": grade, "why": why,
            "reliable": "Yes: registry" if merged else ("Yes: website" if site else "Unverified")}


def run(case):
    kind, specs = case[0], case[1]   # specs: [(tag, site, email_mode, contact_mode)] nearest first
    tmp = tempfile.mkdtemp(prefix="sw_")
    reg_dir = tmp + "_reg"
    wb = None
    try:
        metas = [Meta(*s) for s in specs]
        rows = []
        for i, (tag, *_rest) in enumerate(specs):
            rows.append(["Corporate accounts", f"Fictional {tag}", "Consultant", "1 Alpha Road, Singapore 111111",
                         f"+65 6000 000{i + 1}", f"https://directory.example/{tag.lower()}-entry", str(300 + 100 * i), f"p{tag}"])
        reg = []
        if kind != "single":
            os.makedirs(reg_dir)
            with open(reg_dir + "/r.csv", "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["reg_no", "name", "status_live", "foreign_branch", "incorporated", "postal_code", "former_names"])
                w.writerow(["R1", f"Fictional {specs[0][0]}", "yes", "yes", "2015-01-01", "111111",
                            "|".join(f"Fictional {s[0]}" for s in specs[1:])])
            reg = ["--registry", reg_dir]
        with open(tmp + "/companies.csv", "w", newline="") as f:
            w = csv.writer(f); w.writerow(HEAD); w.writerows(rows)
        open(tmp + "/_progress.txt", "w").write("places: north=a; east=b; south=c; west=d\n")
        p = subprocess.run([sys.executable, SCRIPT, "select", tmp, *reg], capture_output=True, text=True)
        if p.returncode:
            return case, ["select failed: " + p.stderr[-200:]]
        with open(tmp + "/deep.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=DEEP); w.writeheader(); w.writerows(m.row for m in metas if m.row)
        out = subprocess.run([sys.executable, SCRIPT, "build", tmp, "--hotel", "X", "--out", tmp + "/o.xlsx", *reg],
                             capture_output=True, text=True)
        if out.returncode:
            return case, ["build failed: " + out.stderr[-200:]]
        wb = openpyxl.load_workbook(tmp + "/o.xlsx")
        ws = wb["Prospects"]
        h = [c.value for c in ws[1]]
        got = [dict(zip(h, [c.value for c in r])) for r in ws.iter_rows(min_row=2)]
        if len(got) != 1:
            return case, [f"rows {len(got)} expected 1"]
        row, exp, errs = got[0], expected(kind, metas), []
        if exp is None:          # nothing deep-checked: Maps website may be shown, ungraded (SKILL.md section 10)
            return case, errs
        sources = (row["Sources"] or "").split("\n")
        for key, want in (("Website", exp["site"] or "None"), ("Reliable", exp["reliable"]), ("Grade", exp["grade"]),
                          ("Why", exp["why"])):
            if row[key] != want:
                errs.append(f"{key} {row[key]!r} expected {want!r}")
        if exp["site"] and f"Website: {exp['site']}" not in sources:
            errs.append(f"missing source line Website: {exp['site']}")
        for col, name in (("email", "Email"), ("contact", "Contact")):
            got_lines = [x[len(name) + 2:] for x in sources if x.startswith(name + ": ")]
            if col in exp["fields"]:
                if row[name] != exp["fields"][col]:
                    errs.append(f"{name} {row[name]!r} expected {exp['fields'][col]!r}")
                if got_lines != exp["src"][col]:
                    errs.append(f"{name} source {got_lines} expected {exp['src'][col]}")
            else:
                if row[name] != "None":
                    errs.append(f"{name} {row[name]!r} expected None")
                if got_lines:
                    errs.append(f"{name} source lines {got_lines} for an empty field")
        return case, errs
    except Exception as e:  # a crash is a broken case, not a stopped run
        return case, [f"error {e!r}"]
    finally:
        if wb:
            wb.close()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(reg_dir, ignore_errors=True)


def base_cases():
    sites = ["nodeep", "legacy", "confirmed", "rejected", "checked_none"]
    modes = ["nosrc", "explicit", "plain", "label", "other_label"]
    cases = [("single", [("A", s, m, None)], f"base single {s} {m}") for s in sites for m in modes]
    for a, b, m, on, near in itertools.product(sites, sites, modes, ("A", "B"), (True, False)):
        spec = {"A": ("A", a, m if on == "A" else None, None), "B": ("B", b, m if on == "B" else None, None)}
        order = ["A", "B"] if near else ["B", "A"]
        cases.append(("merge", [spec[x] for x in order], f"base merge {a}/{b} {m} email on {on} near {order[0]}"))
    return cases


def contact_cases():
    kept_modes = ["none", "ph", "explicit", "nosrc"]
    donor_modes = ["none", "explicit", "plain", "label", "nosrc"]
    sites = [("confirmed", "bare"), ("confirmed", "confirmed"), ("confirmed", "checked_none"),
             ("checked_none", "bare"), ("checked_none", "confirmed"), ("checked_none", "checked_none")]
    ph_email = ["ph:Not found", "ph:None", "ph:careers@kept.example"]
    ph_contact = ["ph:Not found", "ph:None", "ph:Sales Manager"]
    cases = []
    for i, (ke, kc, de, dc) in enumerate(itertools.product(kept_modes, kept_modes, donor_modes, donor_modes)):
        ks, ds = sites[i % 6]
        near_a = (i // 6) % 2 == 0
        k_email = {"none": None, "ph": ph_email[i % 3]}.get(ke, ke)
        k_contact = {"none": None, "ph": ph_contact[(i // 3) % 3]}.get(kc, kc)
        kept, donor = ("A", ks, k_email, k_contact), ("B", ds, None if de == "none" else de, None if dc == "none" else dc)
        if not near_a:
            kept, donor = ("B", ks, k_email, k_contact), ("A", ds, None if de == "none" else de, None if dc == "none" else dc)
        cases.append(("merge", [kept, donor], f"contact #{i} kept {ke}/{kc} donor {de}/{dc} sites {ks}/{ds} near {kept[0]}"))
    return cases


def triple_cases():
    return [("merge3", [("A", "checked_none", "nosrc", None), ("B", "checked_none", None, None), ("C", "confirmed", None, None)], "triple 1"),
            ("merge3", [("A", "checked_none", "nosrc", None), ("B", "checked_none", None, None), ("C", "bare", None, None)], "triple 2"),
            ("merge3", [("A", "checked_none", None, None), ("B", "checked_none", "nosrc", None), ("C", "bare", None, "explicit")], "triple 3"),
            ("merge3", [("A", "checked_none", "explicit", "nosrc"), ("B", "confirmed", "plain", "plain"), ("C", "bare", "label", "label")], "triple 4")]


def main():
    groups = [("base", base_cases()), ("contact", contact_cases()), ("triple", triple_cases())]
    if len(sys.argv) > 1:
        groups = [g for g in groups if g[0] == sys.argv[1]]
        if len(sys.argv) > 2:
            part, parts = (int(x) for x in sys.argv[2].split("/"))
            groups = [(f"{n} {part}/{parts}", c[part - 1::parts]) for n, c in groups]
    total = bad = 0
    with cf.ThreadPoolExecutor(8) as ex:
        for name, cases in groups:
            n_bad = 0
            for case, errs in ex.map(run, cases):
                if errs:
                    n_bad += 1
                    print(case[2], errs, flush=True)
            print(f"{name}: cases {len(cases)} broken {n_bad}", flush=True)
            total, bad = total + len(cases), bad + n_bad
    print("cases", total, "broken", bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
