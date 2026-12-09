"""Check extraction on a real filing against values read by hand from its pages.

Usage: python eval/real_check.py path/to/REC_BRSR_FY2024-25.pdf
Expected values below were read manually from that PDF (REC Limited BRSR FY2024-25, pages 2, 24, 31-34, 37).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import extraction  # noqa: E402

EXPECTED = [  # metric, year, value in canonical unit
    ("total_employees", "FY2024-25", 1153), ("women_employees", "FY2024-25", 157),
    ("revenue", "FY2024-25", 56367), ("fatalities", "FY2024-25", 0), ("fatalities", "FY2023-24", 0),
    ("renewable_electricity", "FY2024-25", 4964 / 3.6), ("nonrenewable_electricity", "FY2024-25", 9292 / 3.6),
    ("electricity_consumption", "FY2024-25", (4964 + 9292) / 3.6), ("electricity_consumption", "FY2023-24", (4965 + 7930) / 3.6),
    ("water_withdrawal", "FY2024-25", 27565.48), ("water_withdrawal", "FY2023-24", 38121.17),
    ("scope1_emissions", "FY2024-25", 306.46), ("scope1_emissions", "FY2023-24", 555.37),
    ("scope2_location_emissions", "FY2024-25", 1876.53), ("scope2_location_emissions", "FY2023-24", 1577.17),
    ("total_waste", "FY2024-25", 42.18), ("total_waste", "FY2023-24", 36.53),
    ("scope3_emissions", "FY2024-25", 10752), ("scope3_emissions", "FY2023-24", 10295.23)]

if __name__ == "__main__":
    _, facts, _ = extraction.extract(sys.argv[1])
    ok = lambda a, b: abs(a - b) <= 0.001 * max(abs(b), 1)
    missed = [e for e in EXPECTED if not any(f["metric"] == e[0] and f["year"] == e[1] and ok(f["value"], e[2]) for f in facts)]
    expected_keys = {(m, y) for m, y, _ in EXPECTED}
    wrong = [(f["metric"], f["year"], f["value"], f["locator"]) for f in facts
             if (f["metric"], f["year"]) in expected_keys
             and not any(f["metric"] == m and f["year"] == y and ok(f["value"], v) for m, y, v in EXPECTED)]
    spurious = [(f["metric"], f["year"], f["value"], f["locator"]) for f in facts if (f["metric"], f["year"]) not in expected_keys]
    print(f"found {len(EXPECTED) - len(missed)}/{len(EXPECTED)} expected values; "
          f"{len(wrong)} wrong values for expected metrics; {len(spurious)} extra facts")
    for label, rows in (("MISSED", missed), ("WRONG", wrong), ("EXTRA (check by hand)", spurious)):
        for r in rows:
            print(" ", label, r)
