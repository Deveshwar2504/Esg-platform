import json

import pytest

from app import calc, compliance, conflicts, db, extraction, orchestrator, units, web
import app.agents  # noqa: F401


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    db.reset()
    monkeypatch.setattr(db, "DATA_DIR", tmp_path / "var")
    yield tmp_path
    db.reset()


def fact(i, value, facility="", basis="actual", metric="water_withdrawal", doc=None):
    return {"id": i, "metric": metric, "value": value, "year": "FY2024-25", "facility": facility, "basis": basis,
            "confidence": 0.9, "source_type": "secondary", "document_id": doc or i}


def test_units_convert_and_reject_unknown():
    assert units.convert(1, "GWh", "MWh") == 1000
    assert units.convert(5, "KL", "m3") == 5
    assert units.convert(3.6, "GJ", "MWh") == pytest.approx(1)
    assert units.convert(1, "barrels", "litre") is None
    assert units.convert(1, "kg", "MWh") is None


def test_years_and_numbers():
    assert extraction.parse_year("FY 2023-24") == "FY2023-24"
    assert extraction.parse_year("FY24") == "FY2023-24"
    assert extraction.parse_year("2024") == "CY2024"
    assert extraction.parse_number("1,25,000") == 125000
    assert extraction.parse_number("about 5") is None


def test_scope2_uses_the_year_factor_and_refuses_other_years():
    result = calc.calculate("FY2024-25", {"electricity_consumption": (1000, [1])})
    assert result[0]["value"] == 710
    assert calc.calculate("FY2010-11", {"electricity_consumption": (1000, [1])}) == []


def test_conflict_is_never_silently_resolved():
    values, found = conflicts.resolve([fact(1, 100), fact(2, 120, basis="estimated")])
    assert not values and found[0]["reason"].startswith("actual vs estimated")
    values, found = conflicts.resolve([fact(1, 100), fact(2, 120)], {("water_withdrawal", "FY2024-25", ""): 2})
    assert values[("water_withdrawal", "FY2024-25", "")]["value"] == 120 and not found


def test_facility_sum_mismatch_is_a_boundary_conflict():
    values, found = conflicts.resolve([fact(1, 500), fact(2, 100, "Pune"), fact(3, 200, "Chennai")])
    assert ("water_withdrawal", "FY2024-25", "") not in values
    assert found[0]["reason"].startswith("boundary mismatch")


def test_missing_is_not_non_compliance():
    status = {r["code"]: r["status"] for r in compliance.assess({"fatalities": 1}, set(), ["BRSR"])}
    assert status["P3-E11"] == "non_compliance"
    assert status["P6-E3"] == "missing_disclosure"


def test_private_addresses_are_blocked():
    assert not web.safe_url("http://127.0.0.1:8000/")
    assert not web.safe_url("http://169.254.169.254/latest/meta-data")
    assert not web.safe_url("file:///etc/passwd")


def test_resume_after_agent_failure(fresh):
    doc = fresh / "memo.txt"
    doc.write_text("Total electricity consumption in FY2024-25 was 100 MWh.")
    from app import ingest
    ingest.ingest(doc)
    run = orchestrator.create_run("assess", {"questions": [], "urls": [], "inject_failure": "calculation"})
    orchestrator.execute(run)
    assert db.one("SELECT status FROM runs WHERE id=?", (run,))["status"] == "failed"
    before = db.query("SELECT agent, attempts FROM tasks WHERE run_id=? AND status='completed'", (run,))
    orchestrator.execute(run)
    assert db.one("SELECT status FROM runs WHERE id=?", (run,))["status"] == "completed"
    after = {t["agent"]: t["attempts"] for t in db.query("SELECT * FROM tasks WHERE run_id=?", (run,))}
    assert all(after[t["agent"]] == t["attempts"] for t in before)   # finished work was not repeated
    assert after["calculation"] == 3


def test_end_to_end_pipeline(fresh):
    from eval.evaluate import evaluate
    result = evaluate()
    assert result["run_status"] == "completed"
    assert result["conflicts_found"] == ["water_withdrawal"]
    assert result["extraction_accuracy"]["percent"] == 100.0
    assert result["autofill_accuracy"]["percent"] == 100.0
    assert result["evidence_coverage"]["percent"] == 100.0
    assert result["validation_pass_rate"]["percent"] == 100.0


def test_api_conflict_review(fresh):
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    files = [("files", ("a.txt", b"Total water withdrawal in FY2024-25 was 100 KL.")),
             ("files", ("b.txt", b"Total water withdrawal in FY2024-25 was 140 KL."))]
    assert client.post("/api/documents", files=files).status_code == 200
    run = orchestrator.create_run("assess", {"urls": [], "questions": [
        {"qid": "1", "question": "Total water withdrawal in FY2024-25"}]})
    orchestrator.execute(run)
    detail = client.get(f"/api/runs/{run}").json()
    assert detail["answers"][0]["status"] == "conflict"
    conflict = detail["conflicts"][0]
    body = {"actor": "Reviewer", "note": "meter record", "fact_id": conflict["candidates"][1]["fact_id"]}
    assert client.post(f"/api/conflicts/{conflict['id']}/resolve", json=body).status_code == 200
    detail = client.get(f"/api/runs/{run}").json()
    assert detail["answers"][0]["value"] == "140" and detail["approvals"][0]["actor"] == "Reviewer"
    assert client.get(f"/api/answers/{detail['answers'][0]['id']}/lineage").json()["sources"]
    assert "Total water withdrawal" in client.get(f"/api/runs/{run}/answers.csv").text


def test_document_inspect_search_and_delete(fresh):
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    res = client.post("/api/documents", files=[
        ("files", ("memo.txt", b"Turnover for FY2024-25 rose to Rs. 215 crore.\nScope 1 emissions were 1,240 tCO2e in FY2024-25, against 1,310 tCO2e in FY2023-24."))
    ])
    assert res.status_code == 200
    doc_id = res.json()[0]["document_id"]
    doc_detail = client.get(f"/api/documents/{doc_id}").json()
    facts = {(f["metric"], f["year"]): f["value"] for f in doc_detail["facts"]}
    assert facts[("revenue", "FY2024-25")] == 215
    assert facts[("scope1_emissions", "FY2024-25")] == 1240
    assert facts[("scope1_emissions", "FY2023-24")] == 1310
    hits = client.get("/api/search", params={"q": "turnover", "year": "FY2024-25"}).json()
    assert hits and "215 crore" in hits[0]["text"]
    assert client.delete(f"/api/documents/{doc_id}").status_code == 200
    assert client.get(f"/api/documents/{doc_id}").status_code == 404


def test_run_delete_and_startup_recovery(fresh):
    from fastapi.testclient import TestClient
    from app.main import app
    run_id = orchestrator.create_run("interrupted", {"questions": [], "urls": []})
    db.run("UPDATE runs SET status='running' WHERE id=?", (run_id,))
    db.run("UPDATE tasks SET status='running' WHERE run_id=? AND seq=0", (run_id,))
    with TestClient(app) as client:
        detail = client.get(f"/api/runs/{run_id}").json()
        assert detail["run"]["status"] == "failed"
        assert detail["tasks"][0]["status"] == "failed"
        assert client.delete(f"/api/runs/{run_id}").status_code == 200
        assert client.get(f"/api/runs/{run_id}").status_code == 404


def test_brsr_wrapped_lines_and_leadership_nil_skip():
    block = extraction.Block("page 31", "\n".join([
        "ESSENTIAL INDICATORS",
        "Parameter Unit FY 2023-2024 FY 2022-2023",
        "From non-renewable sources",
        "5,87,01,326.4 – Mega",
        "Total electricity consumption (D) 4,83,43,489.2- Mega Joules",
        "Joules",
        "Total Scope 1 emissions (Break-up of the GHG into Metric tonnes of CO2",
        "124.27 Not calculated",
        "Total Scope 2 emissions (Break-up of the GHG into Metric tonnes of CO2",
        "13207.80 10877.29",
        "Total volume of water withdrawal (in kilolitres) 28,665 KL 23,000 KL",
        "LEADERSHIP INDICATORS",
        "Total volume of water withdrawal (in kilolitres) Nil Nil",
    ]))
    facts = extraction.column_facts(block, {})
    by = {(f["metric"], f["year"]): f["value"] for f in facts}
    assert by[("nonrenewable_electricity", "FY2023-24")] == pytest.approx(58701326.4 / 3600, rel=1e-4)
    assert by[("scope1_emissions", "FY2023-24")] == 124.27
    assert ("scope1_emissions", "FY2022-23") not in by
    assert by[("scope2_location_emissions", "FY2023-24")] == 13207.80
    assert by[("water_withdrawal", "FY2023-24")] == 28665.0


def test_llm_provider_resolution_and_settings(monkeypatch):
    from app import llm
    for k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "OPENAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert not llm.configured()
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    cfg = llm.resolve()
    assert cfg[0] == "test-key" and "generativelanguage.googleapis.com" in cfg[1] and cfg[2] == "gemini-2.5-flash"


def test_modular_agents_answer_edit_and_pdf_report(fresh):
    from fastapi.testclient import TestClient
    from app.agents import REGISTRY, catalogue
    from app.main import app
    assert len(REGISTRY) == 12
    assert [a["agent_id"] for a in catalogue()] == [f"AGT-{i:02d}" for i in range(1, 13)]
    client = TestClient(app)
    client.post("/api/documents", files=[("files", ("bill.txt", b"Total electricity consumption in FY2024-25 was 500 MWh."))])
    run = orchestrator.create_run("assess BRSR", {"urls": [], "questions": [{"qid": "Q1", "question": "Total electricity consumption in FY2024-25"}]})
    orchestrator.execute(run)
    ans = client.get(f"/api/runs/{run}").json()["answers"][0]
    edit_res = client.post(f"/api/answers/{ans['id']}/review", json={
        "actor": "Lead", "note": "adjusted meter", "action": "edited", "edited_value": "520", "edited_unit": "MWh"})
    assert edit_res.status_code == 200
    updated = client.get(f"/api/runs/{run}").json()
    assert updated["answers"][0]["value"] == "520"
    assert "edited (500 -> 520)" in updated["approvals"][0]["action"]
    pdf_res = client.get(f"/api/runs/{run}/report.pdf")
    assert pdf_res.status_code == 200 and pdf_res.content.startswith(b"%PDF-")


def test_guidance_exclusion_duplicate_handling_and_women_board_mapping(fresh):
    from fastapi.testclient import TestClient
    from app import questionnaire
    from app.main import app

    mapper = questionnaire.Mapper()
    for q in (
        "Number of lady directors",
        "Women directors",
        "Female board members",
        "Number of women on the board",
        "Gender diversity on the board",
    ):
        assert mapper.map(q)[0] == "women_on_board", f"Failed mapping: {q}"
    assert mapper.map("Board size")[0] == "board_size"
    assert mapper.map("What percentage of the workforce are women?")[0] == "women_percentage"

    client = TestClient(app)
    r1 = client.post("/api/documents", files=[
        ("files", ("company_report.txt", b"Total electricity consumption in FY2024-25 was 900 MWh.")),
        ("files", ("brsr_guidance_manual.txt", b"Guidance note on BRSR. Revenue from operations was INR 50 crore.")),
        ("files", ("README.md", b"# Documentation\nRevenue was INR 10 crore.")),
    ]).json()
    assert r1[0]["doc_role"] == "company_evidence" and r1[0]["facts"] == 1
    assert r1[1]["doc_role"] == "framework_guidance" and r1[1]["facts"] == 0
    assert r1[2]["doc_role"] == "reference_doc" and r1[2]["facts"] == 0

    dup = client.post("/api/documents", files=[
        ("files", ("company_report_copy.txt", b"Total electricity consumption in FY2024-25 was 900 MWh.")),
    ]).json()
    assert dup[0]["duplicate"] is True and dup[0]["duplicate_of"] == r1[0]["document_id"]
    assert len(client.get("/api/documents").json()) == 3


def test_all_frameworks_insufficient_evidence_and_registry_statuses(fresh):
    from app.agents import catalogue
    res = compliance.assess(
        {"electricity_consumption": 1000, "board_size": 9, "scope1_emissions": 50},
        set(),
        ["BRSR", "GRI", "IFRS S1", "IFRS S2", "ESRS", "GHG Protocol"],
        low_confidence={"electricity_consumption"},
    )
    by_fw = {(r["framework"], r["code"]): r["status"] for r in res}
    assert by_fw[("BRSR", "P6-E1")] == "insufficient_evidence"
    assert by_fw[("IFRS S1", "S1-27")] == "disclosed"
    assert by_fw[("GHG Protocol", "Corp-S1")] == "disclosed"
    assert by_fw[("GHG Protocol", "Corp-S3")] == "missing_disclosure"

    run_id = orchestrator.create_run("check", {"questions": [], "urls": []})
    db.run("UPDATE tasks SET status='running', attempts=2 WHERE run_id=? AND seq=0", (run_id,))
    statuses = {a["name"]: a["status"] for a in catalogue()}
    assert statuses["orchestrator"] == "retrying"
