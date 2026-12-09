"""SQLite storage. One file, plain SQL, so the whole lineage can be inspected by hand."""
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent.parent / "var"))
SCHEMA = Path(__file__).with_name("schema.sql")
_lock = threading.RLock()
_conn = None


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conn():
    global _conn
    if _conn is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(DATA_DIR / "esg.db", check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.executescript(SCHEMA.read_text())
        cols = {r["name"] for r in _conn.execute("PRAGMA table_info(documents)").fetchall()}
        if "doc_role" not in cols:
            _conn.execute("ALTER TABLE documents ADD COLUMN doc_role TEXT DEFAULT 'company_evidence'")
            _conn.commit()
    return _conn


def run(sql, args=()):
    with _lock:
        cur = conn().execute(sql, args)
        conn().commit()
        return cur.lastrowid


def query(sql, args=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql, args=()):
    rows = query(sql, args)
    return rows[0] if rows else None


def insert(table, **values):
    # table and column names only ever come from our own code, values are bound
    cols = ",".join(values)
    marks = ",".join("?" * len(values))
    vals = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in values.values()]
    return run(f"INSERT INTO {table} ({cols}) VALUES ({marks})", vals)


def reset():
    """Used by tests: drop the connection so a new DATA_DIR takes effect."""
    global _conn
    if _conn is not None:
        _conn.close()
        _conn = None
