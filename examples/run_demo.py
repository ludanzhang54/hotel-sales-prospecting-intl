"""Generate a synthetic example offline using the shipped integration fixture."""
import argparse
import csv
from datetime import date
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_v3_integration import IntegratedRunTests, validate_run

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New output directory (must not exist)")
    args = parser.parse_args()
    target = args.output.resolve()
    if target.exists():
        parser.error("Choose a new output directory; existing files will not be overwritten.")
    private_root = ROOT / "_data"
    private_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="h06-offline-demo-", dir=private_root) as tmp:
        t = IntegratedRunTests()
        t.root = Path(tmp)
        t.anchor = (1.2825, 103.86)
        t.today = date.today().isoformat()
        t.premises = t.root / "premises.csv"
        with t.premises.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["source_id", "name", "lat", "lon", "address", "category", "source_url", "provider", "collected_on"])
            w.writeheader()
            for name, distance in [("Near Firm", 50), ("Middle Firm", 600), ("Far Firm", 950)]:
                w.writerow(dict(source_id=name.replace(" ", "-"), name=name, lat=t.anchor[0]+distance/111320,
                                lon=t.anchor[1], address=f"{distance} Example Road, Singapore", category="professional_service",
                                source_url=f"https://directory.example/{name.replace(' ', '-')}", provider="Local Business Directory", collected_on=t.today))
        original = t._result_json
        def synthetic_without_phone(run):
            result = original(run)
            result["phone"] = "Not found"
            result["preferred_contact_route"] = "Verified company email"
            for record in result["source_records"]:
                if record["field"] == "phone":
                    record["value"] = "Not found after checking the official contact page"
            return result
        t._result_json = synthetic_without_phone
        run = t._complete_run_for_validator_tamper()
        result = validate_run.validate_run(run)
        if result["status"] != "COMPLETE":
            raise RuntimeError(f"Synthetic run failed acceptance: {result}")
        files = sorted([*run.glob("*.xlsx"), *run.glob("*.docx")])
        if len(files) != 2:
            raise RuntimeError("Expected an Excel workbook and Word guide.")
        target.mkdir(parents=True)
        for path in files:
            shutil.copy2(path, target / ("sample_prospects.xlsx" if path.suffix == ".xlsx" else "sample_visit_guide.docx"))
        (target / "README.md").write_text(
            "# Synthetic example only\n\n"
            "Hotel, companies, premises, findings and .example sources are fictional. "
            "This offline fixture is not market research, and its contacts must not be used. "
            "Three mock candidates, cap one, one deep-check. The fixture passes the structural acceptance gate only.\n",
            encoding="utf-8")
        print(f"COMPLETE (synthetic fixture only): {target}")

if __name__ == "__main__":
    main()
