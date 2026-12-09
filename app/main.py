"""HTTP API and static dashboard."""
import csv
import hmac
import io
import json
import os
import shutil
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import calc, db, ingest, llm, orchestrator, questionnaire, retrieval
from .agents import catalogue
from .agents.report_generation import build_report_pdf


def _load_dotenv():
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if not env_file.is_file():
        return
    for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.split("#", 1)[0].strip().strip('"').strip("'")
        if k and k not in os.environ and v:
            os.environ[k] = v


_load_dotenv()

STATIC = Path(__file__).resolve().parent.parent / "static"
MAX_UPLOAD = int(os.getenv("MAX_UPLOAD_MB", "25")) * 1_000_000
@asynccontextmanager
async def lifespan(_app):
    # Mark any runs/tasks left mid-flight by an earlier crash or restart so they can be resumed.
    now = db.now()
    db.run("UPDATE tasks SET status='failed', finished_at=COALESCE(finished_at, ?), error=COALESCE(error, 'interrupted by server restart') WHERE status='running'", (now,))
    db.run("UPDATE runs SET status='failed', finished_at=COALESCE(finished_at, ?) WHERE status='running'", (now,))
    yield


app = FastAPI(title="ESG Sustainability Intelligence Platform", lifespan=lifespan)


def guard(x_app_token: str = Header(default="")):
    """When APP_TOKEN is set (recommended for public deployments) changes need that token."""
    token = os.getenv("APP_TOKEN")
    if token and not hmac.compare_digest(x_app_token.encode(), token.encode()):
        raise HTTPException(401, "missing or wrong access token")


def save_temp(upload: UploadFile, folder):
    name = Path(upload.filename or "file").name
    path = Path(folder) / name
    data = upload.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, f"{name} is larger than the upload limit")
    path.write_bytes(data)
    return path


@app.get("/api/health")
def health():
    search_provider = "tavily" if os.getenv("TAVILY_API_KEY") else ("brave" if os.getenv("BRAVE_API_KEY") else "")
    return {
        "ok": True,
        "llm": llm.configured(),
        "llm_model": llm.active_model(),
        "search": bool(search_provider),
        "search_provider": search_provider,
        "auth": bool(os.getenv("APP_TOKEN")),
    }


class SettingsPayload(BaseModel):
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""
    llm_price_in_per_m: str = ""
    llm_price_out_per_m: str = ""
    tavily_api_key: str = ""
    brave_api_key: str = ""


@app.get("/api/settings")
def get_settings():
    cfg = llm.resolve()
    return {
        "llm_configured": cfg is not None,
        "llm_base_url": cfg[1] if cfg else os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
        "llm_model": cfg[2] if cfg else os.getenv("LLM_MODEL", ""),
        "llm_price_in_per_m": os.getenv("LLM_PRICE_IN_PER_M", "0"),
        "llm_price_out_per_m": os.getenv("LLM_PRICE_OUT_PER_M", "0"),
        "tavily_configured": bool(os.getenv("TAVILY_API_KEY")),
        "brave_configured": bool(os.getenv("BRAVE_API_KEY")),
    }


@app.post("/api/settings", dependencies=[Depends(guard)])
def save_settings(s: SettingsPayload):
    updates = {
        "LLM_BASE_URL": s.llm_base_url.strip(),
        "LLM_MODEL": s.llm_model.strip(),
        "LLM_PRICE_IN_PER_M": s.llm_price_in_per_m.strip(),
        "LLM_PRICE_OUT_PER_M": s.llm_price_out_per_m.strip(),
    }
    for env_key, val in (("LLM_API_KEY", s.llm_api_key.strip()),
                         ("TAVILY_API_KEY", s.tavily_api_key.strip()),
                         ("BRAVE_API_KEY", s.brave_api_key.strip())):
        if val:
            updates[env_key] = val
    for k, v in updates.items():
        if v:
            os.environ[k] = v
    env_file = Path(__file__).resolve().parent.parent / ".env"
    existing = {}
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                ek, ev = line.split("=", 1)
                existing[ek.strip()] = ev.strip()
    existing.update({k: v for k, v in updates.items() if v})
    env_file.write_text("\n".join(f"{k}={v}" for k, v in existing.items()) + "\n", encoding="utf-8")
    return health()


@app.post("/api/documents", dependencies=[Depends(guard)])
def upload_documents(files: list[UploadFile] = File(...), source_type: str = Form("")):
    results = []
    for upload in files:
        with tempfile.TemporaryDirectory() as folder:
            path = save_temp(upload, folder)
            try:
                results.append(ingest.ingest(path, source_type=source_type or None))
            except Exception as exc:
                results.append({"name": path.name, "error": f"{type(exc).__name__}: {exc}"})
    return results


@app.get("/api/documents")
def documents():
    rows = db.query("SELECT d.*, COUNT(f.id) AS facts FROM documents d LEFT JOIN facts f ON f.document_id=d.id "
                    "GROUP BY d.id ORDER BY d.id")
    for r in rows:
        r["warnings"] = json.loads(r["warnings"] or "[]")
    return rows


@app.get("/api/documents/{doc_id}")
def document_detail(doc_id: int):
    doc = db.one("SELECT * FROM documents WHERE id=?", (doc_id,))
    if not doc:
        raise HTTPException(404, "document not found")
    doc["warnings"] = json.loads(doc["warnings"] or "[]")
    facts = db.query("SELECT * FROM facts WHERE document_id=? ORDER BY id", (doc_id,))
    chunks = db.query("SELECT * FROM chunks WHERE document_id=? ORDER BY id", (doc_id,))
    return {"document": doc, "facts": facts, "chunks": chunks}


@app.delete("/api/documents/{doc_id}", dependencies=[Depends(guard)])
def delete_document(doc_id: int):
    doc = db.one("SELECT id FROM documents WHERE id=?", (doc_id,))
    if not doc:
        raise HTTPException(404, "document not found")
    db.run("UPDATE documents SET duplicate_of=NULL WHERE duplicate_of=?", (doc_id,))
    db.run("DELETE FROM facts WHERE document_id=?", (doc_id,))
    db.run("DELETE FROM chunks WHERE document_id=?", (doc_id,))
    db.run("DELETE FROM documents WHERE id=?", (doc_id,))
    return {"deleted": doc_id}


@app.get("/api/search")
def search_evidence(q: str, year: str = "", facility: str = "", company: str = "",
                    include_guidance: bool = False, limit: int = 10):
    role_sql = "" if include_guidance else " AND COALESCE(d.doc_role, 'company_evidence')='company_evidence'"
    chunks = db.query("SELECT c.*, d.name AS document, d.source_type, d.doc_role, d.url, d.retrieved_at "
                      f"FROM chunks c JOIN documents d ON d.id=c.document_id WHERE d.duplicate_of IS NULL{role_sql}")
    facts = db.query("SELECT chunk_id, year FROM facts")
    by_chunk = {}
    for f in facts:
        if f["year"]:
            by_chunk.setdefault(f["chunk_id"], set()).add(f["year"])
    for c in chunks:
        c["years"] = by_chunk.get(c["id"], set())
    index = retrieval.Index(chunks)
    hits = index.search(q, top=min(max(limit, 1), 30), year=year or None,
                        facility=facility or None, company=company or None)
    for h in hits:
        h["years"] = sorted(h.get("years", []))
    return hits


@app.get("/api/facts")
def facts():
    return db.query("SELECT f.*, d.name AS document FROM facts f JOIN documents d ON d.id=f.document_id ORDER BY f.id")


@app.post("/api/runs", dependencies=[Depends(guard)])
def start_run(objective: str = Form(...), company: str = Form(""), year: str = Form(""), urls: str = Form(""),
              search: bool = Form(False), inject_failure: str = Form(""),
              frameworks: str = Form(""), listed_in_india: bool = Form(True), material_topics: str = Form(""),
              questionnaire_file: UploadFile | None = File(None)):
    questions = []
    if questionnaire_file and questionnaire_file.filename:
        with tempfile.TemporaryDirectory() as folder:
            questions = questionnaire.load_questions(save_temp(questionnaire_file, folder))[:1500]
        if not questions:
            raise HTTPException(400, "no questions found in the questionnaire file")
    fw_list = [f.strip() for f in frameworks.split(",") if f.strip()]
    profile = {"listed_in_india": listed_in_india}
    if material_topics.strip():
        profile["material_topics"] = [t.strip().lower() for t in material_topics.split(",") if t.strip()]
    run_id = orchestrator.create_run(objective, {
        "company": company, "year": year, "search": search, "questions": questions,
        "frameworks": fw_list, "profile": profile,
        "urls": [u.strip() for u in urls.split() if u.strip()], "inject_failure": inject_failure})
    threading.Thread(target=orchestrator.execute, args=(run_id,), daemon=True).start()
    return {"run_id": run_id, "questions": len(questions)}


def need_run(run_id):
    run = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
    if not run:
        raise HTTPException(404, "run not found")
    return run


@app.get("/api/runs")
def runs():
    return db.query("SELECT id, objective, status, created_at, finished_at FROM runs ORDER BY id DESC")


@app.get("/api/runs/{run_id}")
def run_detail(run_id: int):
    run = need_run(run_id)
    run.pop("params")
    rows = lambda table: db.query(f"SELECT * FROM {table} WHERE run_id=? ORDER BY id", (run_id,))
    tasks = db.query("SELECT * FROM tasks WHERE run_id=? ORDER BY seq", (run_id,))
    for t in tasks:
        t["output"] = json.loads(t["output"] or "null")
    answers, conflict_rows, calcs, events = rows("answers"), rows("conflicts"), rows("calculations"), rows("events")
    for a in answers:
        a["evidence"] = json.loads(a["evidence"])
    for c in conflict_rows:
        c["candidates"] = json.loads(c["candidates"])
    for c in calcs:
        c["inputs"] = json.loads(c["inputs"])
    return {"run": run, "tasks": tasks, "answers": answers, "conflicts": conflict_rows, "calculations": calcs,
            "compliance": rows("compliance"), "approvals": rows("approvals"), "events": events,
            "usage": {"llm_calls": sum(e["type"] == "llm" for e in events),
                      "tool_calls": sum(e["type"] == "tool" for e in events),
                      "errors": sum(not e["ok"] for e in events),
                      "retries": sum(max((t["attempts"] or 0) - 1, 0) for t in tasks),
                      "tokens": sum((e["tokens_in"] or 0) + (e["tokens_out"] or 0) for e in events),
                      "cost_usd": round(sum(e["cost_usd"] or 0 for e in events), 6),
                      "agent_ms": sum(t["latency_ms"] or 0 for t in tasks)}}


@app.post("/api/runs/{run_id}/resume", dependencies=[Depends(guard)])
def resume(run_id: int):
    if need_run(run_id)["status"] == "completed":
        raise HTTPException(400, "run already completed")
    threading.Thread(target=orchestrator.execute, args=(run_id,), daemon=True).start()
    return {"resumed": run_id}


@app.delete("/api/runs/{run_id}", dependencies=[Depends(guard)])
def delete_run(run_id: int):
    need_run(run_id)
    for table in ("approvals", "compliance", "conflicts", "calculations", "answers", "events", "tasks"):
        db.run(f"DELETE FROM {table} WHERE run_id=?", (run_id,))
    db.run("DELETE FROM runs WHERE id=?", (run_id,))
    return {"deleted": run_id}


class Decision(BaseModel):
    actor: str
    note: str
    fact_id: int | None = None
    action: str = "approved"
    edited_value: str | None = None
    edited_unit: str | None = None


@app.post("/api/conflicts/{conflict_id}/resolve", dependencies=[Depends(guard)])
def resolve_conflict(conflict_id: int, d: Decision):
    c = db.one("SELECT * FROM conflicts WHERE id=?", (conflict_id,))
    if not c or c["status"] != "open":
        raise HTTPException(404, "open conflict not found")
    allowed = [x["fact_id"] for x in json.loads(c["candidates"]) if x.get("facility", "") == c["facility"]]
    if d.fact_id not in allowed:
        raise HTTPException(400, "choose a candidate with the same boundary as the conflict")
    if not d.actor.strip() or not d.note.strip():
        raise HTTPException(400, "reviewer name and reason are required")
    db.run("UPDATE conflicts SET status='resolved', chosen_fact=? WHERE id=?", (d.fact_id, conflict_id))
    db.insert("approvals", run_id=c["run_id"], target_type="conflict", target_id=conflict_id,
              action=f"chose fact {d.fact_id}", actor=d.actor, note=d.note, ts=db.now())
    first = db.one("SELECT agent FROM tasks WHERE run_id=? AND agent IN ('rag','calculation') ORDER BY seq", (c["run_id"],))
    if first:
        orchestrator.rerun_from(c["run_id"], first["agent"])
        orchestrator.execute(c["run_id"])
    return {"resolved": conflict_id}


@app.post("/api/answers/{answer_id}/review", dependencies=[Depends(guard)])
def review_answer(answer_id: int, d: Decision):
    a = db.one("SELECT * FROM answers WHERE id=?", (answer_id,))
    if not a:
        raise HTTPException(404, "answer not found")
    if d.action not in ("approved", "rejected", "edited") or not d.actor.strip():
        raise HTTPException(400, "action must be approved, rejected, or edited, with a reviewer name")
    action_label = d.action
    if d.action == "edited":
        if d.edited_value is None or not d.edited_value.strip():
            raise HTTPException(400, "edited_value is required when editing an answer")
        new_val = d.edited_value.strip()
        new_unit = (d.edited_unit if d.edited_unit is not None else a["unit"]).strip()
        db.run(
            "UPDATE answers SET value=?, unit=?, status='answered', note=? WHERE id=?",
            (new_val, new_unit, f"human-edited by {d.actor.strip()}: {d.note.strip() or 'reviewer update'}", answer_id),
        )
        action_label = f"edited ({a['value']} -> {new_val})"
    db.insert("approvals", run_id=a["run_id"], target_type="answer", target_id=answer_id, action=action_label,
              actor=d.actor, note=d.note, ts=db.now())
    return {"recorded": True}


@app.get("/api/answers/{answer_id}/lineage")
def lineage(answer_id: int):
    a = db.one("SELECT * FROM answers WHERE id=?", (answer_id,))
    if not a:
        raise HTTPException(404, "answer not found")
    evidence = json.loads(a["evidence"])
    sources = [db.one("SELECT d.id, d.name, d.sha256, d.url, d.retrieved_at, f.locator, f.confidence "
                      "FROM facts f JOIN documents d ON d.id=f.document_id WHERE f.id=?", (e["fact_id"],))
               for e in evidence if "fact_id" in e]
    return {"question": {"qid": a["qid"], "text": a["question"]},
            "agent_task": db.one("SELECT id, agent, started_at, finished_at FROM tasks WHERE id=?", (a["task_id"],)),
            "answer": {"status": a["status"], "value": a["value"], "unit": a["unit"], "note": a["note"]},
            "sources": sources, "evidence": evidence,
            "calculation": db.one("SELECT * FROM calculations WHERE id=?", (a["calculation_id"],)),
            "approvals": db.query("SELECT * FROM approvals WHERE target_type='answer' AND target_id=?", (answer_id,))}


@app.get("/api/runs/{run_id}/report", response_class=PlainTextResponse)
def report(run_id: int):
    task = db.one("SELECT output FROM tasks WHERE run_id=? AND agent='report_generation' AND status='completed'", (run_id,))
    if not task:
        raise HTTPException(404, "report not ready")
    return json.loads(task["output"])["markdown"]


@app.get("/api/runs/{run_id}/report.pdf")
def report_pdf(run_id: int):
    task = db.one("SELECT output FROM tasks WHERE run_id=? AND agent='report_generation' AND status='completed'", (run_id,))
    if not task:
        raise HTTPException(404, "report not ready")
    pdf_bytes = build_report_pdf(run_id)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="esg-report-run-{run_id}.pdf"'},
    )


@app.get("/api/runs/{run_id}/answers.csv")
def export_answers_csv(run_id: int):
    need_run(run_id)
    rows = db.query("SELECT * FROM answers WHERE run_id=? ORDER BY id", (run_id,))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["ID", "Question", "Metric", "Year", "Facility", "Status", "Value", "Unit", "Confidence", "Sources", "Note"])
    for a in rows:
        ev = json.loads(a["evidence"] or "[]")
        sources = "; ".join(f"{e.get('document', '')} ({e.get('locator', '')})" for e in ev)
        writer.writerow([a["qid"], a["question"], a["metric"], a["year"], a["facility"],
                         a["status"], a["value"], a["unit"], a["confidence"], sources, a["note"]])
    return Response(content=buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="esg-answers-run-{run_id}.csv"'})


@app.get("/api/agents")
def agents():
    return catalogue()


@app.get("/api/factors")
def emission_factors():
    return calc.factors()


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
