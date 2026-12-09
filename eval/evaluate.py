"""Run the whole pipeline on the ground-truth set and print the four accuracy scores."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import db, ingest, orchestrator, questionnaire  # noqa: E402
import app.agents  # noqa: E402,F401
from eval.make_dataset import build  # noqa: E402

FILES = ["sustainability_report.pdf", "operations_register.xlsx", "environment_memo.docx", "scanned_effluent_statement.pdf"]


def close(a, b):
    return abs(a - b) <= 0.001 * max(abs(b), 1)


def evaluate():
    with tempfile.TemporaryDirectory() as folder:
        db.reset()
        db.DATA_DIR = Path(folder) / "var"
        data = build(Path(folder) / "dataset")
        truth = json.loads((data / "ground_truth.json").read_text())
        start = time.time()
        for name in FILES:
            ingest.ingest(data / name)
        questions = questionnaire.load_questions(data / "questionnaire.csv")
        run_id = orchestrator.create_run("Fill the questionnaire and assess BRSR and GRI", {"questions": questions, "urls": []})
        orchestrator.execute(run_id)
        seconds = time.time() - start
        status = db.one("SELECT status FROM runs WHERE id=?", (run_id,))["status"]

        facts = db.query("SELECT * FROM facts")
        expected = [(m, truth["year"], v) for m, v in truth["facts"].items()]
        expected += [(m, "FY2023-24", v) for m, v in truth["previous_year"].items()]
        wrong_extraction = [(m, y, v) for m, y, v in expected
                            if not any(f["metric"] == m and f["year"] == y and close(f["value"], v) for f in facts)]

        answers = {a["qid"]: a for a in db.query("SELECT * FROM answers WHERE run_id=?", (run_id,))}
        wrong_answers = []
        for qid, want in truth["questions"].items():
            got = answers.get(qid)
            ok = got is not None and got["status"] == want["status"]
            if ok and want["value"] is not None:
                ok = close(float(got["value"]), want["value"])
            if not ok:
                wrong_answers.append({"qid": qid, "question": got["question"] if got else "", "expected": want,
                                      "got": [got["status"], got["value"][:60]] if got else None})
        answered = [a for a in answers.values() if a["status"] == "answered"]
        with_evidence = [a for a in answered if json.loads(a["evidence"])]
        task = db.one("SELECT output FROM tasks WHERE run_id=? AND agent='verification'", (run_id,))
        check = json.loads(task["output"]) if task else {"checked": 0, "passed": 0}
        found_conflicts = {c["metric"] for c in db.query("SELECT * FROM conflicts WHERE run_id=?", (run_id,))}
        ratio = lambda a, b: {"passed": a, "total": b, "percent": round(100 * a / b, 1) if b else 0.0}
        result = {
            "run_status": status, "seconds": round(seconds, 1),
            "extraction_accuracy": ratio(len(expected) - len(wrong_extraction), len(expected)),
            "autofill_accuracy": ratio(len(truth["questions"]) - len(wrong_answers), len(truth["questions"])),
            "evidence_coverage": ratio(len(with_evidence), len(answered)),
            "validation_pass_rate": ratio(check["passed"], check["checked"]),
            "conflicts_expected": truth["conflicts"], "conflicts_found": sorted(found_conflicts),
            "missed_facts": wrong_extraction, "wrong_answers": wrong_answers,
        }
        db.reset()
        return result


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
