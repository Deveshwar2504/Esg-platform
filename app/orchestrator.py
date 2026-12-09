"""Run agents one after another with every step saved, so a failed run resumes where it stopped.

A small hand-written state machine over SQLite is used in place of LangGraph: the flow is linear,
and the checkpoint table is the audit trail itself.
"""
import json
import threading
import time
import traceback

from . import db
from .agents.registry import REGISTRY, Context, check_schema

MAX_ATTEMPTS = 2
_locks = {}


def create_run(objective, params):
    params = {**params, "objective": objective}
    run_id = db.insert("runs", objective=objective, params=params, status="queued", created_at=db.now())
    for seq, name in enumerate(("orchestrator", "planner")):
        db.insert("tasks", run_id=run_id, seq=seq, agent=name, status="pending")
    return run_id


def execute(run_id):
    """Run or resume. Completed tasks are never run again."""
    lock = _locks.setdefault(run_id, threading.Lock())
    if not lock.acquire(blocking=False):
        return
    try:
        run = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
        params = json.loads(run["params"])
        db.run("UPDATE runs SET status='running', finished_at=NULL WHERE id=?", (run_id,))
        while True:
            task = db.one("SELECT * FROM tasks WHERE run_id=? AND status!='completed' ORDER BY seq LIMIT 1", (run_id,))
            if task is None:
                status = "completed"
                break
            if not run_task(run_id, task, params):
                status = "failed"
                break
        db.run("UPDATE runs SET status=?, finished_at=? WHERE id=?", (status, db.now(), run_id))
    finally:
        lock.release()


def run_task(run_id, task, params):
    spec = REGISTRY[task["agent"]]
    outputs = {t["agent"]: json.loads(t["output"]) for t in
               db.query("SELECT agent, output FROM tasks WHERE run_id=? AND status='completed'", (run_id,))}
    for attempt in range(1, MAX_ATTEMPTS + 1):
        start = time.time()
        total = task["attempts"] + attempt
        db.run("UPDATE tasks SET status='running', attempts=?, started_at=?, error=NULL WHERE id=?",
               (total, db.now(), task["id"]))
        try:
            # test hook used to demonstrate recovery: fails the first execution of one agent
            if params.get("inject_failure") == task["agent"] and total <= MAX_ATTEMPTS:
                raise RuntimeError("injected failure (demonstration of recovery)")
            check_schema(spec["inputs"], {**outputs.get("research", {}), "urls": [], **params}, "input")
            result = spec["run"](Context(run_id, task["id"], params, outputs))
            check_schema(spec["outputs"], result, "output")
        except Exception as exc:
            db.run("UPDATE tasks SET status='failed', finished_at=?, latency_ms=?, error=? WHERE id=?",
                   (db.now(), int((time.time() - start) * 1000), f"{type(exc).__name__}: {exc}", task["id"]))
            db.insert("events", run_id=run_id, task_id=task["id"], ts=db.now(), type="error", name=task["agent"],
                      latency_ms=0, tokens_in=0, tokens_out=0, cost_usd=0, ok=0, detail=traceback.format_exc()[-1500:])
            continue
        db.run("UPDATE tasks SET status='completed', finished_at=?, latency_ms=?, input=?, output=? WHERE id=?",
               (db.now(), int((time.time() - start) * 1000), json.dumps({"after": list(outputs)}),
                json.dumps(result), task["id"]))
        if task["agent"] == "planner":
            db.run("DELETE FROM tasks WHERE run_id=? AND seq>=2", (run_id,))
            for seq, name in enumerate(result["plan"], 2):
                db.insert("tasks", run_id=run_id, seq=seq, agent=name, status="pending")
        return True
    return False


def rerun_from(run_id, agent_name):
    """Mark an agent and everything after it as pending (used after a reviewer decision)."""
    task = db.one("SELECT seq FROM tasks WHERE run_id=? AND agent=?", (run_id, agent_name))
    if task:
        db.run("UPDATE tasks SET status='pending' WHERE run_id=? AND seq>=?", (run_id, task["seq"]))
