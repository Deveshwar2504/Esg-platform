"""Streamlit + Plotly enterprise dashboard for the 12-agent ESG Sustainability Intelligence Platform."""
import csv
import io
import json
import os
import tempfile
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

import app.agents  # noqa: F401  (registers all 12 modular agents)
from app import calc, db, ingest, llm, orchestrator, questionnaire, retrieval
from app.agents import catalogue
from app.agents.report_generation import build_report_pdf
from eval import make_dataset

st.set_page_config(
    page_title="ESG Sustainability Intelligence Platform",
    page_icon="🌿",
    layout="wide",
    initial_sidebar_state="expanded",
)

ALL_PIPELINE = [
    "orchestrator", "planner", "research", "web_search", "web_scraping",
    "document_extraction", "esg_mapping", "rag", "calculation",
    "compliance", "verification", "report_generation",
]

PRESETS = {
    "Custom / Keep current": ("", ""),
    "OpenAI (gpt-4o-mini)": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "Google Gemini (gemini-2.5-flash)": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"),
    "Groq (llama-3.3-70b-versatile)": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
    "OpenRouter (openai/gpt-4o-mini)": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
    "Ollama Local (llama3.2)": ("http://127.0.0.1:11434/v1", "llama3.2"),
}

COLORS = {
    "answered": "#1f6f4a",
    "disclosed": "#1f6f4a",
    "needs_review": "#4b7f8c",
    "pending_review": "#4b7f8c",
    "insufficient_evidence": "#b8843f",
    "conflict": "#9e4740",
    "non_compliance": "#9e4740",
    "missing": "#a6b2ac",
    "missing_disclosure": "#78909c",
    "not_applicable": "#b8c2bc",
    "not_material": "#b8c2bc",
}


@st.cache_resource
def _init_runtime():
    """Load local .env / Streamlit secrets once and recover interrupted runs on startup."""
    env_file = Path(__file__).resolve().parent / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.split("#", 1)[0].strip().strip('"').strip("'")
            if k and k not in os.environ and v:
                os.environ[k] = v
    try:
        for k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "GEMINI_API_KEY",
                  "OPENAI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY",
                  "TAVILY_API_KEY", "BRAVE_API_KEY"):
            if k in st.secrets and st.secrets[k] and k not in os.environ:
                os.environ[k] = str(st.secrets[k])
    except Exception:
        pass
    now = db.now()
    db.run(
        "UPDATE tasks SET status='failed', finished_at=COALESCE(finished_at, ?), "
        "error=COALESCE(error, 'interrupted by server restart') WHERE status='running'",
        (now,),
    )
    db.run(
        "UPDATE runs SET status='failed', finished_at=COALESCE(finished_at, ?) WHERE status='running'",
        (now,),
    )
    return True


def _load_documents():
    rows = db.query(
        "SELECT d.*, COUNT(f.id) AS facts FROM documents d "
        "LEFT JOIN facts f ON f.document_id=d.id GROUP BY d.id ORDER BY d.id"
    )
    for r in rows:
        r["warnings"] = json.loads(r["warnings"] or "[]")
    return rows


def _load_runs():
    return db.query("SELECT id, objective, status, created_at, finished_at FROM runs ORDER BY id DESC")


def _load_run_detail(run_id):
    run = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
    if not run:
        return None
    run.pop("params", None)
    tasks = db.query("SELECT * FROM tasks WHERE run_id=? ORDER BY seq", (run_id,))
    for t in tasks:
        t["output"] = json.loads(t["output"] or "null")
    answers = db.query("SELECT * FROM answers WHERE run_id=? ORDER BY id", (run_id,))
    conflicts = db.query("SELECT * FROM conflicts WHERE run_id=? ORDER BY id", (run_id,))
    calcs = db.query("SELECT * FROM calculations WHERE run_id=? ORDER BY id", (run_id,))
    events = db.query("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,))
    for a in answers:
        a["evidence"] = json.loads(a["evidence"] or "[]")
    for c in conflicts:
        c["candidates"] = json.loads(c["candidates"] or "[]")
    for c in calcs:
        c["inputs"] = json.loads(c["inputs"] or "[]")
    return {
        "run": run,
        "tasks": tasks,
        "answers": answers,
        "conflicts": conflicts,
        "calculations": calcs,
        "compliance": db.query("SELECT * FROM compliance WHERE run_id=? ORDER BY id", (run_id,)),
        "approvals": db.query("SELECT * FROM approvals WHERE run_id=? ORDER BY id", (run_id,)),
        "events": events,
        "usage": {
            "llm_calls": sum(e["type"] == "llm" for e in events),
            "tool_calls": sum(e["type"] == "tool" for e in events),
            "errors": sum(not e["ok"] for e in events),
            "retries": sum(max((t["attempts"] or 0) - 1, 0) for t in tasks),
            "tokens": sum((e["tokens_in"] or 0) + (e["tokens_out"] or 0) for e in events),
            "cost_usd": round(sum(e["cost_usd"] or 0 for e in events), 6),
            "agent_ms": sum(t["latency_ms"] or 0 for t in tasks),
        },
    }


def _answers_csv_bytes(answers):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["ID", "Question", "Metric", "Year", "Facility", "Status", "Value", "Unit", "Confidence", "Sources", "Note"])
    for a in answers:
        sources = "; ".join(f"{e.get('document', '')} ({e.get('locator', '')})" for e in a["evidence"])
        writer.writerow([
            a["qid"], a["question"], a["metric"], a["year"], a["facility"],
            a["status"], a["value"], a["unit"], a["confidence"], sources, a["note"],
        ])
    return buf.getvalue().encode("utf-8")


def _ingest_uploaded(uploaded_files, source_type):
    messages = []
    for uf in uploaded_files:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / Path(uf.name).name
            target.write_bytes(uf.getvalue())
            res = ingest.ingest(target, source_type=source_type or None)
        if res.get("duplicate"):
            messages.append(f"Duplicate skipped: **{res['name']}** matches doc #{res['duplicate_of']}")
        elif res.get("doc_role") and res["doc_role"] != "company_evidence":
            messages.append(f"**{res['name']}** stored as `{res['doc_role']}` (excluded from company metrics)")
        else:
            messages.append(f"**{res['name']}**: extracted **{res['facts']}** facts")
    return messages


def _render_pipeline_strip(tasks):
    by_name = {t["agent"]: t for t in tasks}
    planned = any(t["seq"] >= 2 for t in tasks)
    cols = st.columns(len(ALL_PIPELINE))
    badges = {"completed": "🟢", "failed": "🔴", "running": "🔵", "pending": "⚪", "skipped": "⏭️"}
    for col, name in zip(cols, ALL_PIPELINE):
        t = by_name.get(name)
        status = t["status"] if t else ("skipped" if planned else "pending")
        col.caption(f"{badges.get(status, '⚪')} **{name.replace('_', ' ')}**\n\n`{status}`")


_init_runtime()

st.title("ESG Sustainability Intelligence Platform")
search_provider = "Tavily" if os.getenv("TAVILY_API_KEY") else ("Brave" if os.getenv("BRAVE_API_KEY") else "URL-only")
llm_state = f"LLM: `{llm.active_model()}`" if llm.configured() else "LLM: `rules-only (deterministic)`"
st.caption(f"Autonomous 12-Agent ESG Reporting & Audit Lineage · {llm_state} · Web Search: `{search_provider}`")

with st.sidebar:
    with st.expander("API Keys (Optional)", expanded=False):
        preset = st.selectbox("Provider preset", list(PRESETS.keys()))
        default_base, default_model = PRESETS[preset]
        cfg = llm.resolve()
        base_url = st.text_input("LLM Base URL", value=default_base or (cfg[1] if cfg else os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")))
        model_name = st.text_input("LLM Model", value=default_model or (cfg[2] if cfg else os.getenv("LLM_MODEL", "")))
        llm_key = st.text_input("LLM API Key", type="password", placeholder="Leave blank for rules-only mode")
        tavily_key = st.text_input("Tavily API Key", type="password")
        brave_key = st.text_input("Brave API Key", type="password")
        if st.button("Apply Keys", width="stretch"):
            for k, v in (("LLM_BASE_URL", base_url), ("LLM_MODEL", model_name),
                         ("LLM_API_KEY", llm_key), ("TAVILY_API_KEY", tavily_key), ("BRAVE_API_KEY", brave_key)):
                if v.strip():
                    os.environ[k] = v.strip()
            st.success("API settings applied for this session.")
            st.rerun()

    st.subheader("1. Upload Evidence")
    uploads = st.file_uploader(
        "Documents (PDF, XLSX, DOCX, CSV, Image, HTML)",
        accept_multiple_files=True,
        type=["pdf", "xlsx", "xlsm", "docx", "csv", "txt", "md", "html", "htm", "png", "jpg", "jpeg", "tif"],
    )
    role_choice = st.selectbox(
        "Document role / source type",
        ["", "primary", "secondary", "framework_guidance", "reference_doc"],
        format_func=lambda x: {
            "": "Auto-detect (evidence / guidance)",
            "primary": "Primary evidence (bills, meters, registers)",
            "secondary": "Secondary evidence (sustainability / BRSR report)",
            "framework_guidance": "Framework guidance manual (excluded)",
            "reference_doc": "Reference documentation (excluded)",
        }[x],
    )
    if st.button("Upload and Extract", type="primary", width="stretch", disabled=not uploads):
        with st.spinner("Extracting tables, text, and OCR..."):
            msgs = _ingest_uploaded(uploads, role_choice)
        for m in msgs:
            st.toast(m)
        st.rerun()

    if st.button("Load Demo Sample (Kaveri Components)", width="stretch"):
        with st.spinner("Generating synthetic multi-format demo files..."):
            with tempfile.TemporaryDirectory() as folder:
                demo_dir = make_dataset.build(Path(folder))
                for p in sorted(demo_dir.iterdir()):
                    if p.suffix in (".pdf", ".xlsx", ".docx"):
                        ingest.ingest(p)
                st.session_state["demo_questions"] = questionnaire.load_questions(demo_dir / "questionnaire.csv")
        st.success("Loaded 4 demo documents and 24-question ESG questionnaire.")
        st.rerun()

    st.divider()
    st.subheader("2. Run 12-Agent Workflow")
    objective = st.text_area("ESG Objective", value="Fill the questionnaire and assess BRSR and GRI disclosures", height=80)
    col_c, col_y = st.columns(2)
    company = col_c.text_input("Company", placeholder="Optional")
    year = col_y.text_input("Year", placeholder="FY2024-25")
    q_file = st.file_uploader("Questionnaire (xlsx, csv, docx, pdf)", type=["xlsx", "xlsm", "csv", "docx", "txt", "pdf"])
    urls_text = st.text_area("Web URLs (one per line)", height=60, placeholder="https://...")
    use_search = st.checkbox("Enable Web Search")
    with st.expander("Compliance & Failure Recovery Options"):
        frameworks = st.multiselect(
            "Frameworks",
            ["BRSR", "GRI", "IFRS S1", "IFRS S2", "ESRS", "GHG Protocol"],
            default=["BRSR", "GRI"],
        )
        listed_in_india = st.checkbox("Listed in India (BRSR s.149)", value=True)
        material_topics = st.text_input("Material topics", value="energy, emissions, water, waste, diversity, safety, governance")
        inject_failure = st.selectbox("Recovery demo: fail one agent once", [""] + ALL_PIPELINE)

    if st.button("Start Run", type="primary", width="stretch"):
        questions = []
        if q_file is not None:
            with tempfile.TemporaryDirectory() as folder:
                q_path = Path(folder) / Path(q_file.name).name
                q_path.write_bytes(q_file.getvalue())
                questions = questionnaire.load_questions(q_path)[:1500]
        elif st.session_state.get("demo_questions"):
            questions = st.session_state["demo_questions"]
        profile = {
            "listed_in_india": listed_in_india,
            "material_topics": [t.strip().lower() for t in material_topics.split(",") if t.strip()],
        }
        rid = orchestrator.create_run(
            objective,
            {
                "company": company.strip(),
                "year": year.strip(),
                "search": use_search,
                "questions": questions,
                "frameworks": frameworks,
                "profile": profile,
                "urls": [u.strip() for u in urls_text.splitlines() if u.strip()],
                "inject_failure": inject_failure,
            },
        )
        with st.spinner(f"Executing 12-agent workflow for Run {rid}..."):
            orchestrator.execute(rid)
        st.session_state["selected_run_id"] = rid
        st.rerun()

    st.divider()
    runs = _load_runs()
    if runs:
        run_map = {r["id"]: f"Run {r['id']} · {r['status']} — {r['objective'][:32]}" for r in runs}
        default_rid = st.session_state.get("selected_run_id")
        if default_rid not in run_map:
            default_rid = runs[0]["id"]
        selected_rid = st.selectbox("Select Run", list(run_map.keys()), index=list(run_map.keys()).index(default_rid), format_func=lambda x: run_map[x])
        st.session_state["selected_run_id"] = selected_rid
        if st.button("Delete Selected Run", width="stretch"):
            for tbl in ("approvals", "compliance", "conflicts", "calculations", "answers", "events", "tasks"):
                db.run(f"DELETE FROM {tbl} WHERE run_id=?", (selected_rid,))
            db.run("DELETE FROM runs WHERE id=?", (selected_rid,))
            st.session_state.pop("selected_run_id", None)
            st.rerun()

docs = _load_documents()
runs = _load_runs()
run_id = st.session_state.get("selected_run_id") or (runs[0]["id"] if runs else None)
data = _load_run_detail(run_id) if run_id else None

tabs = st.tabs([
    "Overview", "Workflow", "Documents", "Answers", "Conflicts",
    "Calculations", "Compliance", "Evidence Search", "Monitoring",
    "Audit", "Report", "Agents",
])

with tabs[0]:
    total_facts = sum(d["facts"] for d in docs)
    company_docs = sum(1 for d in docs if (d.get("doc_role") or "company_evidence") == "company_evidence")
    answers = data["answers"] if data else []
    conflicts = data["conflicts"] if data else []
    calcs = data["calculations"] if data else []
    comp = data["compliance"] if data else []

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Uploaded Docs", len(docs), f"{company_docs} evidence")
    c2.metric("Extracted ESG Facts", total_facts)
    c3.metric("Questionnaire Items", len(answers))
    c4.metric("Verified Answers", sum(a["status"] == "answered" for a in answers))
    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Pending Verification", sum(a["status"] == "needs_review" for a in answers))
    c6.metric("Missing Evidence", sum(a["status"] == "missing" for a in answers))
    c7.metric("Open Conflicts", sum(c["status"] == "open" for c in conflicts))
    c8.metric("Calculations", len(calcs))

    if data:
        st.subheader(f"Pipeline Status — Run {run_id} ({data['run']['status']})")
        _render_pipeline_strip(data["tasks"])
        if comp:
            comp_df = pd.DataFrame([{"Status": c["status"], "Count": 1} for c in comp]).groupby("Status", as_index=False).sum()
            fig = px.bar(comp_df, x="Status", y="Count", color="Status", color_discrete_map=COLORS, title="Compliance Status Distribution")
            fig.update_layout(showlegend=False, height=320)
            st.plotly_chart(fig, width="stretch")
    else:
        st.info("Upload ESG documents (or click **Load Demo Sample** in the sidebar) and click **Start Run**.")

with tabs[1]:
    if not data:
        st.info("No workflow run selected yet.")
    else:
        hdr_l, hdr_r = st.columns([4, 1])
        hdr_l.subheader(f"Run {run_id} — `{data['run']['status']}`")
        if data["run"]["status"] == "failed" and hdr_r.button("Resume from Failed Agent", type="primary"):
            with st.spinner("Resuming workflow..."):
                orchestrator.execute(run_id)
            st.rerun()
        _render_pipeline_strip(data["tasks"])
        task_rows = [
            {
                "#": i + 1,
                "Agent": t["agent"],
                "Status": t["status"],
                "Attempts": t["attempts"],
                "Latency (ms)": t["latency_ms"],
                "Error": t["error"] or "",
                "Output summary": json.dumps(t["output"])[:180] if t["output"] else "",
            }
            for i, t in enumerate(data["tasks"])
        ]
        st.dataframe(pd.DataFrame(task_rows), width="stretch", hide_index=True)

with tabs[2]:
    st.subheader(f"Document Management ({len(docs)})")
    if not docs:
        st.info("No documents uploaded yet.")
    else:
        doc_df = pd.DataFrame([
            {
                "ID": d["id"],
                "Name": d["name"],
                "Kind": d["kind"],
                "Source": d["source_type"],
                "Role": d.get("doc_role") or "company_evidence",
                "Facts": d["facts"],
                "Duplicate Of": d["duplicate_of"] or "-",
                "Warnings": "; ".join(d["warnings"]) or "-",
            }
            for d in docs
        ])
        st.dataframe(doc_df, width="stretch", hide_index=True)
        chosen_doc = st.selectbox("Inspect document", docs, format_func=lambda d: f"#{d['id']} {d['name']} ({d['facts']} facts)")
        if chosen_doc:
            col_info, col_del = st.columns([5, 1])
            col_info.caption(f"SHA-256: `{chosen_doc['sha256']}` · Retrieved: `{chosen_doc['retrieved_at']}`")
            if col_del.button("Delete Doc", key=f"del_doc_{chosen_doc['id']}"):
                db.run("UPDATE documents SET duplicate_of=NULL WHERE duplicate_of=?", (chosen_doc["id"],))
                db.run("DELETE FROM facts WHERE document_id=?", (chosen_doc["id"],))
                db.run("DELETE FROM chunks WHERE document_id=?", (chosen_doc["id"],))
                db.run("DELETE FROM documents WHERE id=?", (chosen_doc["id"],))
                st.rerun()
            doc_facts = db.query("SELECT metric, value, unit, raw_value, raw_unit, year, facility, basis, locator, confidence FROM facts WHERE document_id=? ORDER BY id", (chosen_doc["id"],))
            if doc_facts:
                st.dataframe(pd.DataFrame(doc_facts), width="stretch", hide_index=True)
            else:
                st.warning("No company metrics extracted from this document.")

with tabs[3]:
    if not data or not data["answers"]:
        st.info("Run a workflow with a questionnaire file to view extracted answers and audit lineage.")
    else:
        answers = data["answers"]
        answered = [a for a in answers if a["status"] == "answered"]
        with_ev = sum(bool(a["evidence"]) for a in answered)
        v_task = next((t for t in data["tasks"] if t["agent"] == "verification" and t["output"]), None)
        v_out = v_task["output"] if v_task else {}

        m1, m2, m3, m4, m5, m6 = st.columns(6)
        m1.metric("Answered", len(answered))
        m2.metric("Needs Review", sum(a["status"] == "needs_review" for a in answers))
        m3.metric("Conflict", sum(a["status"] == "conflict" for a in answers))
        m4.metric("Missing", sum(a["status"] == "missing" for a in answers))
        m5.metric("Evidence Coverage", f"{with_ev}/{len(answered)}" if answered else "-")
        m6.metric("Validation Pass", f"{v_out.get('passed', 0)}/{v_out.get('checked', 0)}" if v_out.get("checked") else "-")

        cov_df = pd.DataFrame([{"Status": a["status"], "Count": 1} for a in answers]).groupby("Status", as_index=False).sum()
        fig_ans = px.bar(cov_df, x="Status", y="Count", color="Status", color_discrete_map=COLORS, title="Questionnaire Coverage Breakdown")
        fig_ans.update_layout(showlegend=False, height=280)
        st.plotly_chart(fig_ans, width="stretch")

        f1, f2, f3 = st.columns([2, 3, 1])
        st_filter = f1.selectbox("Filter status", ["all", "answered", "needs_review", "conflict", "missing"])
        q_search = f2.text_input("Search questions / values")
        f3.download_button("Download CSV", _answers_csv_bytes(answers), f"esg-answers-run-{run_id}.csv", "text/csv", width="stretch")

        shown = [
            a for a in answers
            if (st_filter == "all" or a["status"] == st_filter)
            and (not q_search.strip() or q_search.lower() in f"{a['qid']} {a['question']} {a['metric']} {a['value']} {a['facility']}".lower())
        ]
        st.dataframe(
            pd.DataFrame([
                {
                    "ID": a["qid"],
                    "Question": a["question"],
                    "Metric": a["metric"],
                    "Year": a["year"],
                    "Status": a["status"],
                    "Answer": f"{a['value']} {a['unit']}".strip(),
                    "Confidence": a["confidence"],
                    "Sources": "; ".join(f"{e['document']} ({e['locator']})" for e in a["evidence"][:3]),
                    "Note": a["note"],
                }
                for a in shown
            ]),
            width="stretch",
            hide_index=True,
        )

        st.subheader("Human Review & Audit Lineage")
        sel_a = st.selectbox("Select question", shown or answers, format_func=lambda a: f"{a['qid']} · [{a['status']}] {a['question'][:70]}")
        if sel_a:
            col_l, col_r = st.columns([3, 2])
            with col_l:
                for e in sel_a["evidence"]:
                    with st.expander(f"Evidence: {e.get('document')} — {e.get('locator')}"):
                        st.code(e.get("snippet", ""), language=None)
                task_row = db.one("SELECT id, agent, started_at, finished_at FROM tasks WHERE id=?", (sel_a["task_id"],))
                calc_row = db.one("SELECT formula, factor_version FROM calculations WHERE id=?", (sel_a["calculation_id"],)) if sel_a["calculation_id"] else None
                appr_rows = db.query("SELECT action, actor, ts, note FROM approvals WHERE target_type='answer' AND target_id=?", (sel_a["id"],))
                st.json({"agent_task": task_row, "calculation": calc_row, "approvals": appr_rows})
            with col_r:
                with st.form(f"rev_{sel_a['id']}"):
                    actor = st.text_input("Reviewer name", placeholder="e.g. Sustainability Lead")
                    action = st.selectbox("Action", ["approved", "edited", "rejected"])
                    edited_val = st.text_input("Edited value (if action=edited)", value=sel_a["value"])
                    edited_unit = st.text_input("Unit", value=sel_a["unit"])
                    note = st.text_area("Review note")
                    if st.form_submit_button("Submit Review", type="primary"):
                        if not actor.strip():
                            st.error("Reviewer name is required.")
                        elif action == "edited" and not edited_val.strip():
                            st.error("Edited value is required.")
                        else:
                            label = action
                            if action == "edited":
                                db.run(
                                    "UPDATE answers SET value=?, unit=?, status='answered', note=? WHERE id=?",
                                    (edited_val.strip(), edited_unit.strip(), f"human-edited by {actor.strip()}: {note.strip() or 'reviewer update'}", sel_a["id"]),
                                )
                                label = f"edited ({sel_a['value']} -> {edited_val.strip()})"
                            db.insert("approvals", run_id=sel_a["run_id"], target_type="answer", target_id=sel_a["id"], action=label, actor=actor.strip(), note=note.strip(), ts=db.now())
                            st.success("Review recorded.")
                            st.rerun()

with tabs[4]:
    if not data or not data["conflicts"]:
        st.info("No conflicts detected in the selected run.")
    else:
        for c in data["conflicts"]:
            st.markdown(f"### `{c['metric']}` · `{c['year']}` · `{c['facility'] or 'company'}` — `{c['status']}`")
            st.write(f"**Reason:** {c['reason']}  \n**Request:** {c['request']}")
            st.dataframe(pd.DataFrame([
                {"fact_id": x["fact_id"], "Value": f"{x['value']} {x['unit']}", "Raw": f"{x['raw']} ({x['basis']})",
                 "Facility": x.get("facility") or "company", "Source": f"{x['document']}, {x['locator']}", "Type": x["source_type"]}
                for x in c["candidates"]
            ]), width="stretch", hide_index=True)
            if c["status"] == "open":
                same_fac = [x for x in c["candidates"] if x.get("facility", "") == c["facility"]]
                if same_fac:
                    with st.form(f"conflict_{c['id']}"):
                        pick = st.selectbox("Select authoritative fact", same_fac, format_func=lambda x: f"Fact #{x['fact_id']}: {x['value']} {x['unit']} ({x['document']}, {x['locator']})")
                        actor = st.text_input("Reviewer name")
                        note = st.text_input("Justification note")
                        if st.form_submit_button("Resolve & Re-run Downstream Agents", type="primary"):
                            if not actor.strip() or not note.strip():
                                st.error("Reviewer name and justification are required.")
                            else:
                                db.run("UPDATE conflicts SET status='resolved', chosen_fact=? WHERE id=?", (pick["fact_id"], c["id"]))
                                db.insert("approvals", run_id=c["run_id"], target_type="conflict", target_id=c["id"],
                                          action=f"chose fact {pick['fact_id']}", actor=actor.strip(), note=note.strip(), ts=db.now())
                                first = db.one("SELECT agent FROM tasks WHERE run_id=? AND agent IN ('rag','calculation') ORDER BY seq", (c["run_id"],))
                                if first:
                                    orchestrator.rerun_from(c["run_id"], first["agent"])
                                    orchestrator.execute(c["run_id"])
                                st.rerun()

with tabs[5]:
    st.subheader("Deterministic Calculations & Versioned Emission Factors")
    calcs = data["calculations"] if data else []
    if calcs:
        ghg = [c for c in calcs if c["unit"] == "tCO2e"]
        if ghg:
            ghg_df = pd.DataFrame([{"Metric": f"{c['metric']} ({c['year']})", "tCO2e": c["value"]} for c in ghg])
            fig_ghg = px.bar(ghg_df, x="tCO2e", y="Metric", orientation="h", title="Computed GHG Emissions (tCO2e)", color_discrete_sequence=["#1f6f4a"])
            fig_ghg.update_layout(height=300)
            st.plotly_chart(fig_ghg, width="stretch")
        st.dataframe(pd.DataFrame([
            {
                "Metric": c["metric"], "Year": c["year"], "Facility": c["facility"] or "company",
                "Value": f"{c['value']} {c['unit']}", "Formula": c["formula"], "Factor Version": c["factor_version"],
            }
            for c in calcs
        ]), width="stretch", hide_index=True)
    else:
        st.info("No calculations recorded yet for the selected run.")
    fac = calc.factors()
    st.markdown(f"#### Versioned Emission Factors (`{fac['version']}`)")
    st.caption(fac["note"])
    st.dataframe(pd.DataFrame(fac["factors"]), width="stretch", hide_index=True)

with tabs[6]:
    if not data or not data["compliance"]:
        st.info("No compliance findings for the selected run.")
    else:
        comp = data["compliance"]
        comp_df = pd.DataFrame([{"Status": c["status"], "Count": 1} for c in comp]).groupby("Status", as_index=False).sum()
        fig_comp = px.bar(comp_df, x="Status", y="Count", color="Status", color_discrete_map=COLORS, title="Compliance Assessment Breakdown")
        fig_comp.update_layout(showlegend=False, height=280)
        st.plotly_chart(fig_comp, width="stretch")
        st.dataframe(pd.DataFrame([
            {"Framework": c["framework"], "Code": c["code"], "Requirement": c["title"], "Status": c["status"], "Reason": c["reason"]}
            for c in comp
        ]), width="stretch", hide_index=True)

with tabs[7]:
    st.subheader("Hybrid RAG Evidence Search (BM25 + TF-IDF/LSA)")
    with st.form("rag_search"):
        sq = st.text_input("Query", placeholder="e.g. anti-bribery, scope 1, water withdrawal")
        s1, s2, s3, s4 = st.columns([1, 1, 1, 1])
        s_year = s1.text_input("Year filter", placeholder="FY2024-25")
        s_fac = s2.text_input("Facility filter")
        s_comp = s3.text_input("Company filter")
        inc_guid = s4.checkbox("Include guidance")
        submitted = st.form_submit_button("Hybrid Search", type="primary")
    if submitted and sq.strip():
        role_sql = "" if inc_guid else " AND COALESCE(d.doc_role, 'company_evidence')='company_evidence'"
        chunks = db.query(
            "SELECT c.*, d.name AS document, d.source_type, d.doc_role, d.url, d.retrieved_at "
            f"FROM chunks c JOIN documents d ON d.id=c.document_id WHERE d.duplicate_of IS NULL{role_sql}"
        )
        by_chunk = {}
        for f in db.query("SELECT chunk_id, year FROM facts"):
            if f["year"]:
                by_chunk.setdefault(f["chunk_id"], set()).add(f["year"])
        for c in chunks:
            c["years"] = by_chunk.get(c["id"], set())
        hits = retrieval.Index(chunks).search(sq, top=10, year=s_year or None, facility=s_fac or None, company=s_comp or None)
        if hits:
            st.dataframe(pd.DataFrame([
                {"Document": h["document"], "Type": h["source_type"], "Locator": h["locator"],
                 "RRF": h["score"], "Semantic": h["semantic"], "Overlap": h["overlap"], "Excerpt": h["text"][:400]}
                for h in hits
            ]), width="stretch", hide_index=True)
        else:
            st.warning("No matching evidence chunks found.")

with tabs[8]:
    if not data:
        st.info("No monitoring telemetry available yet.")
    else:
        u = data["usage"]
        k1, k2, k3, k4, k5, k6 = st.columns(6)
        k1.metric("Agent Time (ms)", u["agent_ms"])
        k2.metric("Tool Calls", u["tool_calls"])
        k3.metric("LLM Calls", u["llm_calls"])
        k4.metric("Tokens", u["tokens"])
        k5.metric("Cost (USD)", u["cost_usd"])
        k6.metric("Retries / Errors", f"{u['retries']} / {u['errors']}")
        tl_df = pd.DataFrame([{"Agent": t["agent"], "Latency (ms)": t["latency_ms"] or 0, "Status": t["status"]} for t in data["tasks"]])
        fig_tl = px.bar(tl_df, x="Latency (ms)", y="Agent", color="Status", orientation="h", title="Agent Execution Timeline")
        fig_tl.update_layout(height=360)
        st.plotly_chart(fig_tl, width="stretch")
        if data["events"]:
            st.dataframe(pd.DataFrame([
                {"Type": e["type"], "Name": e["name"], "ms": e["latency_ms"],
                 "Tokens": (e["tokens_in"] or 0) + (e["tokens_out"] or 0), "OK": bool(e["ok"]), "Detail": (e["detail"] or "")[:250]}
                for e in data["events"]
            ]), width="stretch", hide_index=True)

with tabs[9]:
    if not data or not data["approvals"]:
        st.info("No human approval or conflict-resolution events recorded for this run yet.")
    else:
        st.dataframe(pd.DataFrame(data["approvals"]), width="stretch", hide_index=True)

with tabs[10]:
    rep_task = db.one("SELECT output FROM tasks WHERE run_id=? AND agent='report_generation' AND status='completed'", (run_id,)) if run_id else None
    if not rep_task:
        st.info("Report is available once a workflow reaches `report_generation`.")
    else:
        md = json.loads(rep_task["output"])["markdown"]
        b1, b2, b3 = st.columns(3)
        b1.download_button("Download PDF Report", build_report_pdf(run_id), f"esg-report-run-{run_id}.pdf", "application/pdf", width="stretch")
        b2.download_button("Download Markdown", md.encode("utf-8"), f"esg-report-run-{run_id}.md", "text/markdown", width="stretch")
        b3.download_button("Download Answers CSV", _answers_csv_bytes(data["answers"]), f"esg-answers-run-{run_id}.csv", "text/csv", width="stretch")
        st.markdown(md)

with tabs[11]:
    st.subheader("Dynamic 12-Agent Registry")
    reg = catalogue()
    st.dataframe(pd.DataFrame([
        {
            "ID": a["agent_id"],
            "Agent": a["name"],
            "Status": a["status"],
            "Description": a["description"],
            "Tools": ", ".join(a["tools"]),
            "Runs": a["stats"].get("runs") or 0,
            "Failures": a["stats"].get("failures") or 0,
            "Avg ms": round(a["stats"]["avg_ms"]) if a["stats"].get("avg_ms") is not None else None,
            "Last Error": a["last_error"] or "",
        }
        for a in reg
    ]), width="stretch", hide_index=True)
