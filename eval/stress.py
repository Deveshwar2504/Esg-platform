"""Stress test: a 1,000-question questionnaire over 60 documents."""
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import db, ingest, orchestrator  # noqa: E402
import app.agents  # noqa: E402,F401
from eval.make_dataset import build  # noqa: E402


def main(n_questions=1000, n_documents=60):
    with tempfile.TemporaryDirectory() as folder:
        db.reset()
        db.DATA_DIR = Path(folder) / "var"
        data = build(Path(folder) / "data")
        for name in ("sustainability_report.pdf", "operations_register.xlsx"):
            ingest.ingest(data / name)
        start = time.time()
        for i in range(n_documents - 2):
            path = Path(folder) / f"site{i}.csv"
            path.write_text(f"Metric,Unit,Facility,FY2024-25\nTotal water withdrawal,KL,Site{chr(65 + i % 26)}{'x' * (i // 26)},{1000 + i}\n")
            ingest.ingest(path)
        ingest_seconds = time.time() - start
        base = (data / "questionnaire.csv").read_text().splitlines()[1:]
        questions = [{"qid": f"S{i}", "question": base[i % len(base)].split(",", 1)[1].strip('"')}
                     for i in range(n_questions)]
        run = orchestrator.create_run("Fill the questionnaire and assess BRSR", {"questions": questions, "urls": []})
        start = time.time()
        orchestrator.execute(run)
        result = {"questions": n_questions, "documents": n_documents, "ingest_seconds": round(ingest_seconds, 1),
                  "run_seconds": round(time.time() - start, 1),
                  "status": db.one("SELECT status FROM runs WHERE id=?", (run,))["status"],
                  "answers": db.one("SELECT COUNT(*) AS n FROM answers WHERE run_id=?", (run,))["n"]}
        db.reset()
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
