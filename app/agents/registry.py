"""Dynamic agent registry. An agent is a function plus declared inputs, outputs and tools."""
import time
from dataclasses import dataclass

from .. import db

REGISTRY = {}


def agent(name, description, inputs, outputs, tools):
    def wrap(fn):
        REGISTRY[name] = {"name": name, "description": description, "inputs": inputs,
                          "outputs": outputs, "tools": tools, "run": fn}
        return fn
    return wrap


@dataclass
class Context:
    run_id: int
    task_id: int
    params: dict
    outputs: dict     # outputs of the agents that already completed, by name

    def tool(self, name, fn, *args, **kwargs):
        """Call a tool and record latency and success, so every call shows in the trace."""
        start, ok, detail = time.time(), 1, ""
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            ok, detail = 0, f"{type(exc).__name__}: {exc}"
            raise
        finally:
            db.insert("events", run_id=self.run_id, task_id=self.task_id, ts=db.now(), type="tool", name=name,
                      latency_ms=int((time.time() - start) * 1000), tokens_in=0, tokens_out=0, cost_usd=0,
                      ok=ok, detail=detail)


def catalogue():
    stats = {r["agent"]: r for r in db.query(
        "SELECT agent, COUNT(*) AS runs, SUM(status='failed') AS failures, AVG(latency_ms) AS avg_ms "
        "FROM tasks WHERE status IN ('completed','failed') GROUP BY agent")}
    latest = {r["agent"]: r for r in db.query(
        "SELECT agent, status, attempts, run_id, finished_at, started_at, error FROM tasks "
        "WHERE id IN (SELECT MAX(id) FROM tasks GROUP BY agent)")}
    open_conflicts = {r["run_id"] for r in db.query("SELECT DISTINCT run_id FROM conflicts WHERE status='open'")}

    def agent_status(name):
        row = latest.get(name)
        if not row:
            return "ready"
        st = row["status"]
        if st == "running" and (row["attempts"] or 0) > 1:
            return "retrying"
        if name in ("rag", "verification") and st == "completed" and row["run_id"] in open_conflicts:
            return "waiting_for_approval"
        return st

    return [
        {
            "agent_id": f"AGT-{idx:02d}",
            **{k: v for k, v in a.items() if k != "run"},
            "status": agent_status(a["name"]),
            "last_run_at": latest.get(a["name"], {}).get("finished_at") or latest.get(a["name"], {}).get("started_at"),
            "last_error": latest.get(a["name"], {}).get("error"),
            "stats": stats.get(a["name"], {}),
        }
        for idx, a in enumerate(REGISTRY.values(), 1)
    ]


def check_schema(spec, data, label):
    types = {"str": str, "int": int, "list": list, "dict": dict, "bool": bool}
    for key, kind in spec.items():
        if key not in data or not isinstance(data[key], types[kind]):
            raise ValueError(f"{label}: '{key}' must be a {kind}")
