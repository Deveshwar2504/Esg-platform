# Complete End-to-End Demo Script

1. **Launch Platform**: Start the server (`start.bat` or `.\run.ps1`) and open `http://127.0.0.1:8000` (note LLM/Search status in the header and optional `Configure API keys` modal).
2. **Inspect Agents**: Open the **Agents** tab to show all 12 registered agents (`AGT-01` through `AGT-12`) with declared input/output schemas, tools, and live statuses.
3. **Upload Real & Synthetic Documents**:
   - First upload the 4 files from `eval/dataset/` (`sustainability_report.pdf`, `operations_register.xlsx`, `environment_memo.docx`, `scanned_effluent_statement.pdf`).
   - Open the **Documents** tab and click `operations_register.xlsx` and `scanned_effluent_statement.pdf` to show extracted facts, Excel formulas (`=60000+24000`), hidden Governance sheet warnings, Tesseract OCR warnings, and exact page/cell references.
   - Upload a duplicate file to demonstrate SHA-256 duplicate detection warning (skipped from independent evidence).
4. **Upload Questionnaire & Inject Failure**:
   - In **2. Run a workflow**, select `eval/dataset/questionnaire.csv` (24 questions), select target frameworks (`BRSR`, `GRI`, `IFRS S1`, `IFRS S2`, `ESRS`, `GHG Protocol`), and set **Recovery demo: fail this agent once** = `calculation`.
   - Click **Start run**.
5. **Show Failure & Recovery**:
   - In **Workflow**, watch the 12-agent pipeline stepper stop at `calculation` (`failed`), then click **Resume from failed agent**.
   - Show that previously completed agents (`orchestrator` through `rag`) were NOT re-run (`attempts = 1`), while `calculation` recovered and completed the pipeline.
6. **Questionnaire Auto-Fill & Audit Lineage**:
   - Open **Answers** to show coverage cards, stacked breakdown bar, Evidence Coverage (`100%`), Validation Pass Rate (`100%`), and filter/search tools.
   - Click **Lineage** on a Scope 1 answer (`Q11`) to show the 6-step trace (`Question -> Agent Task -> Answer -> Calculation -> Sources -> Approvals`), and demonstrate **Edit** / **Approve** via the modal.
7. **Hybrid RAG Evidence Search**:
   - Open **Evidence Search**, query `"anti-bribery"` or `"climate risk"` with period/facility filters to demonstrate BM25 + LSA Reciprocal Rank Fusion retrieval and primary vs. secondary tags.
8. **Deterministic Calculations & Factors**:
   - Open **Calculations** to show Scope 1, Scope 2 (location & market), Scope 3, and intensity KPIs, the visual emissions chart, exact formulas, and versioned CEA/DESNZ emission factors.
9. **Conflict Detection & Resolution**:
   - Open **Conflicts** (`water_withdrawal`: `48,200 m3` actual vs `53,000 m3` estimated). Click **Use this value**, enter reviewer name & reason, and confirm the pipeline re-runs downstream tasks and updates `Q3` + **Audit**.
10. **Compliance Matrix**:
    - Open **Compliance** to show `disclosed`, `missing_disclosure`, `insufficient_evidence`, `non_compliance`, `not_applicable`, and `not_material` across BRSR, GRI, IFRS S1/S2, ESRS, and GHG Protocol.
11. **Monitoring & Audit Trail**:
    - Open **Monitoring** (agent durations, timeline bars, tool/LLM event log) and **Audit** (all human approvals, edits, and conflict decisions).
12. **Export Final Report**:
    - Open **Report** to view the formatted Markdown report and download **PDF** (`/report.pdf`), **Markdown**, and **Answers CSV**.
13. **Real Public BRSR Filing**:
    - Upload `BSE_20062024151526_BRSR2324.pdf` (BSE Limited BRSR FY2023-24) and show the 17 extracted facts and honest evaluation metrics from `eval/evaluate_real.py` (`89.5%` extraction, `100%` evidence coverage & validation).
