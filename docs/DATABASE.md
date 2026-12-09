# Database schema (SQLite)

Lineage: `runs → tasks → answers → facts → chunks → documents`, with `calculations`, `conflicts` and `approvals` beside them.

```mermaid
erDiagram
  documents ||--o{ chunks : has
  documents ||--o{ facts : yields
  chunks ||--o{ facts : cites
  runs ||--o{ tasks : executes
  tasks ||--o{ events : logs
  tasks ||--o{ answers : produces
  runs ||--o{ calculations : computes
  runs ||--o{ conflicts : raises
  runs ||--o{ compliance : assesses
  runs ||--o{ approvals : records
  calculations ||--o{ answers : supports
```

```sql
CREATE TABLE IF NOT EXISTS documents(
  id INTEGER PRIMARY KEY, name TEXT, kind TEXT, sha256 TEXT, source_type TEXT, -- primary | secondary
  doc_role TEXT DEFAULT 'company_evidence', -- company_evidence | framework_guidance | reference_doc
  url TEXT, published TEXT, retrieved_at TEXT, duplicate_of INTEGER, warnings TEXT);
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY, document_id INTEGER, locator TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS facts(
  id INTEGER PRIMARY KEY, document_id INTEGER, chunk_id INTEGER, metric TEXT, value REAL, unit TEXT,
  raw_value TEXT, raw_unit TEXT, year TEXT, facility TEXT, basis TEXT, boundary TEXT,
  locator TEXT, confidence REAL);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY, objective TEXT, params TEXT, status TEXT, created_at TEXT, finished_at TEXT);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, run_id INTEGER, seq INTEGER, agent TEXT, status TEXT, attempts INTEGER DEFAULT 0,
  started_at TEXT, finished_at TEXT, latency_ms INTEGER, input TEXT, output TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, run_id INTEGER, task_id INTEGER, ts TEXT, type TEXT, name TEXT,
  latency_ms INTEGER, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL, ok INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS answers(
  id INTEGER PRIMARY KEY, run_id INTEGER, task_id INTEGER, qid TEXT, question TEXT, metric TEXT,
  year TEXT, facility TEXT, status TEXT, value TEXT, unit TEXT, confidence REAL,
  evidence TEXT, calculation_id INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS calculations(
  id INTEGER PRIMARY KEY, run_id INTEGER, metric TEXT, year TEXT, facility TEXT, value REAL, unit TEXT,
  formula TEXT, inputs TEXT, factor_version TEXT);
CREATE TABLE IF NOT EXISTS conflicts(
  id INTEGER PRIMARY KEY, run_id INTEGER, metric TEXT, year TEXT, facility TEXT, reason TEXT,
  candidates TEXT, status TEXT, chosen_fact INTEGER, request TEXT);
CREATE TABLE IF NOT EXISTS compliance(
  id INTEGER PRIMARY KEY, run_id INTEGER, framework TEXT, code TEXT, title TEXT, status TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS approvals(
  id INTEGER PRIMARY KEY, run_id INTEGER, target_type TEXT, target_id INTEGER, action TEXT,
  actor TEXT, note TEXT, ts TEXT);
```
