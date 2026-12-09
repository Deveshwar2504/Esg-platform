"""Real-world evaluation against a genuine public filing: BSE Limited BRSR FY2023-24.

Expected metrics and page references were manually read from pages 4, 29, 30, 31, and 32 of
BSE_20062024151526_BRSR2324.pdf. The extractor was NOT tuned on pages 4 or 32, so missed items
are reported honestly alongside passing items.
"""
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import db, ingest, orchestrator  # noqa: E402
import app.agents  # noqa: E402,F401

DEFAULT_PDF = Path(__file__).resolve().parent / "dataset" / "BSE_20062024151526_BRSR2324.pdf"

# Manually labelled ground-truth facts from BSE_20062024151526_BRSR2324.pdf:
# (metric, year, expected_value_in_canonical_unit, source_page)
EXPECTED_FACTS = [
    ("renewable_electricity", "FY2023-24", 0.0, "page 29"),
    ("renewable_electricity", "FY2022-23", 0.0, "page 29"),
    ("nonrenewable_electricity", "FY2023-24", 58701326.4 / 3600, "page 29"),
    ("nonrenewable_electricity", "FY2022-23", 48343489.2 / 3600, "page 29"),
    ("electricity_consumption", "FY2023-24", 58701326.4 / 3600, "page 29"),
    ("electricity_consumption", "FY2022-23", 48343489.2 / 3600, "page 29"),
    ("water_withdrawal", "FY2023-24", 28665.0, "page 30"),
    ("water_withdrawal", "FY2022-23", 23000.0, "page 30"),
    ("wastewater_discharge", "FY2023-24", 22956.0, "page 30"),
    ("wastewater_discharge", "FY2022-23", 18400.0, "page 30"),
    ("scope1_emissions", "FY2023-24", 124.27, "page 31"),
    ("scope2_location_emissions", "FY2023-24", 13207.8, "page 31"),
    ("scope2_location_emissions", "FY2022-23", 10877.29, "page 31"),
    ("total_waste", "FY2023-24", 10.07, "page 32"),
    ("total_waste", "FY2022-23", 0.66, "page 32"),
    ("total_employees", "FY2023-24", 1078.0, "page 4"),
    ("women_employees", "FY2023-24", 264.0, "page 4"),
    ("board_size", "FY2023-24", 9.0, "page 4"),
    ("women_on_board", "FY2023-24", 2.0, "page 4"),
]

# Real BRSR questionnaire items covering disclosed, derived, and missing metrics for FY2023-24
QUESTIONS = [
    ("R1", "What was the total electricity consumption in FY2023-24?", "answered", 58701326.4 / 3600),
    ("R2", "Report renewable electricity consumed in FY2023-24.", "answered", 0.0),
    ("R3", "Total water withdrawal in FY2023-24", "answered", 28665.0),
    ("R4", "Volume of wastewater discharged in FY2023-24", "answered", 22956.0),
    ("R5", "Please disclose Scope 1 GHG emissions for FY2023-24.", "answered", 124.27),
    ("R6", "Scope 2 emissions (location-based) in FY2023-24", "answered", 13207.8),
    ("R7", "What was the total electricity consumption in FY2022-23?", "answered", 48343489.2 / 3600),
    ("R8", "Total water withdrawal in FY2022-23", "answered", 23000.0),
    ("R9", "Scope 2 emissions (location-based) in FY2022-23", "answered", 10877.29),
    ("R10", "State the total waste generated in FY2023-24.", "answered", 10.07),
    ("R11", "How many people were employed in FY2023-24?", "answered", 1078.0),
    ("R12", "Number of lady directors on the board in FY2023-24", "answered", 2.0),
    ("R13", "Please disclose Scope 3 GHG emissions for FY2023-24.", "missing", None),
]


def close(a, b):
    return abs(a - b) <= 0.005 * max(abs(b), 1)


def evaluate_real(pdf_path=DEFAULT_PDF):
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        return {"error": f"Real BRSR PDF not found at {pdf_path}"}
    with tempfile.TemporaryDirectory() as folder:
        db.reset()
        db.DATA_DIR = Path(folder) / "var"
        start = time.time()
        ing = ingest.ingest(pdf_path)
        q_list = [{"qid": qid, "question": q} for qid, q, _, _ in QUESTIONS]
        run_id = orchestrator.create_run(
            "Fill the BRSR questionnaire for BSE Limited FY2023-24",
            {"company": "BSE Limited", "year": "FY2023-24", "questions": q_list, "urls": []},
        )
        orchestrator.execute(run_id)
        seconds = time.time() - start
        status = db.one("SELECT status FROM runs WHERE id=?", (run_id,))["status"]

        facts = db.query("SELECT * FROM facts")
        missed_facts = [
            (m, y, round(v, 3), pg)
            for m, y, v, pg in EXPECTED_FACTS
            if not any(f["metric"] == m and f["year"] == y and close(f["value"], v) for f in facts)
        ]

        answers = {a["qid"]: a for a in db.query("SELECT * FROM answers WHERE run_id=?", (run_id,))}
        wrong_answers = []
        for qid, qtext, want_status, want_val in QUESTIONS:
            got = answers.get(qid)
            ok = got is not None and got["status"] == want_status
            if ok and want_val is not None:
                try:
                    ok = close(float(got["value"]), want_val)
                except (TypeError, ValueError):
                    ok = False
            if not ok:
                wrong_answers.append({
                    "qid": qid,
                    "question": qtext,
                    "expected": [want_status, round(want_val, 3) if want_val is not None else None],
                    "got": [got["status"], got["value"][:60]] if got else None,
                })

        answered = [a for a in answers.values() if a["status"] == "answered"]
        with_evidence = [a for a in answered if json.loads(a["evidence"])]
        vtask = db.one("SELECT output FROM tasks WHERE run_id=? AND agent='verification'", (run_id,))
        vcheck = json.loads(vtask["output"]) if vtask else {"checked": 0, "passed": 0}
        ratio = lambda a, b: {"passed": a, "total": b, "percent": round(100 * a / b, 1) if b else 0.0}
        result = {
            "document": pdf_path.name,
            "doc_role": ing.get("doc_role"),
            "run_status": status,
            "seconds": round(seconds, 1),
            "extracted_facts_count": len(facts),
            "extraction_accuracy": ratio(len(EXPECTED_FACTS) - len(missed_facts), len(EXPECTED_FACTS)),
            "autofill_accuracy": ratio(len(QUESTIONS) - len(wrong_answers), len(QUESTIONS)),
            "evidence_coverage": ratio(len(with_evidence), len(answered)),
            "validation_pass_rate": ratio(vcheck["passed"], vcheck["checked"]),
            "missed_facts": missed_facts,
            "wrong_answers": wrong_answers,
        }
        db.reset()
        return result


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PDF
    print(json.dumps(evaluate_real(target), indent=2))
