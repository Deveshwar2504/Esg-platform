# ESG Sustainability Intelligence Platform

Autonomous multi-agent AI system for ESG sustainability reporting, questionnaire auto-fill, deterministic emissions calculations, conflict detection, compliance assessment, and full audit lineage across **BRSR, GRI, IFRS S1, IFRS S2, ESRS, and GHG Protocol**.

---

## 1. Project Overview
The ESG Sustainability Intelligence Platform acts as a digital sustainability analyst. Given company evidence documents (digital/scanned PDFs, multi-sheet Excel workbooks, Word memos, CSV/text, or public sustainability URLs) and an ESG questionnaire, 12 specialized agents coordinate to extract normalized metrics with page/cell locators, map questions semantically, retrieve evidence via hybrid search, compute Scope 1/2/3 and intensity KPIs deterministically, detect conflicting values, assess framework compliance, verify every citation, and generate Markdown/PDF/CSV reports.

No answer is hardcoded, no citation is fabricated, and no LLM arithmetic is used for calculations.

## 2. Problem Statement
Enterprise sustainability teams process hundreds of heterogeneous files and questionnaires across energy, water, emissions, waste, workforce diversity, safety, and governance. Manual review suffers from three critical flaws:
1. **Scattered Evidence Flaw**: Data is spread across departments, facilities, and formats (merged Excel cells, hidden sheets, scanned statements), making evidence lookup slow and error-prone.
2. **Untrustworthy Numbers**: Conflicting actual vs. estimated figures, inconsistent units (`kWh` vs `MJ` vs `GWh`, `KL` vs `m³`), and unsourced emission factors produce indefensible reports.
3. **Blind Compliance**: Teams cannot distinguish a missing disclosure or insufficient evidence from a true non-compliance finding, or trace how a final answer was derived.

## 3. Objectives
- Process digital/scanned PDFs (OCR), multi-sheet Excel (merged cells, hidden sheets, formulas), Word, CSV, and web pages while preserving page/sheet/cell citations and confidence.
- Separate company evidence from framework guidance manuals and flag SHA-256 duplicate uploads.
- Auto-fill questionnaires using semantic + rule-based mapping without fixed column names.
- Enforce deterministic Scope 1, Scope 2 (location & market), Scope 3, and intensity calculations using versioned emission factors.
- Detect unit, basis (actual vs. estimated), and facility-boundary conflicts without silently choosing a winner.
- Provide full observability, human approval/editing, failure recovery, and audit lineage.

## 4. Technology Stack & Architectural Justification
- **Backend & API**: Python 3.12, FastAPI, Uvicorn
- **Orchestration & State**: Custom SQLite checkpoint state machine (`app/orchestrator.py`) + 12 modular agent files (`app/agents/`)
- **Document Extraction**: `pdfplumber`, `openpyxl`, `python-docx`, `pytesseract` (Tesseract OCR), `Pillow`
- **Retrieval & Mapping**: `scikit-learn` (TF-IDF + TruncatedSVD LSA), BM25, Reciprocal Rank Fusion
- **Web Research & Scraping**: `requests`, `BeautifulSoup4`, `Playwright` (Chromium), `robots.txt` parser
- **Reporting & Dashboard**: `reportlab` (PDF), CSV, plain HTML5 / CSS3 / JavaScript
- **Database**: SQLite (`sqlite3`)
- **Testing & Deployment**: `pytest`, Docker, Render (`render.yaml`)

### Why Lightweight Alternatives Were Chosen (8 GB RAM, CPU-Only Environment)
- **Custom SQLite state machine (`app/orchestrator.py`) instead of LangGraph**: The 12-agent workflow is linear with Planner-controlled conditional skipping; storing checkpoints directly in the SQLite `tasks` table makes the execution graph and audit trail identical, supporting retries and failure recovery with zero extra orchestration overhead.
- **BM25 + TF-IDF/SVD (`app/retrieval.py`) instead of ChromaDB + Sentence Transformers**: Avoids ~1.5–2 GB of PyTorch/ONNX embedding dependencies on an 8 GB RAM Windows laptop while providing fast, zero-download hybrid keyword + semantic retrieval with period, facility, and company filters.
- **FastAPI HTML/CSS/JS dashboard (`static/`) instead of Streamlit**: Serves UI and API from a single FastAPI process with live polling, inline review/settings modals, visual charts, and direct PDF/CSV downloads.
- **Direct parameterized `sqlite3` (`app/db.py`) instead of SQLAlchemy**: Keeps relational lineage (`runs → tasks → answers → facts → chunks → documents`) transparent and fast across background execution threads.

## 5. Architecture
```mermaid
flowchart LR
  UI[Web Dashboard] --> API[FastAPI Backend]
  API --> ING[Ingest + Classification + Extraction] --> DB[(SQLite)]
  API --> O[Orchestrator] --> P[Planner]
  P --> R[Research] --> WS[Web Search] --> SC[Web Scraping] --> X[Document Extraction]
  X --> M[ESG Mapping] --> RAG[Hybrid RAG] --> C[Calculation] --> CO[Compliance] --> V[Verification] --> G[Report Generation]
  O <--> DB
  H[Human Reviewer] -->|Conflict / Edit / Approve| API
```

### The 12 Agents (`app/agents/`)
| ID | Agent | Module | Role & Responsibilities |
|---|---|---|---|
| `AGT-01` | Orchestrator | `orchestrator.py` | Validates available inputs (`company_evidence`, URLs, or search) and opens the run |
| `AGT-02` | Planner | `planner.py` | Selects required pipeline agents and optionally derives topics/frameworks via LLM |
| `AGT-03` | Research | `research.py` | Extracts target frameworks, topics, reporting period, and candidate search queries |
| `AGT-04` | Web Search | `web_search.py` | Searches public sustainability sources via Tavily or Brave (skips cleanly if unconfigured) |
| `AGT-05` | Web Scraping | `web_scraping.py` | Fetches web pages/PDFs with `robots.txt`, rate limits, SSRF checks, pagination, and Playwright JS rendering |
| `AGT-06` | Document Extraction | `document_extraction.py` | Audits extracted facts, surfaces OCR/hidden-sheet/formula warnings, and flags low-confidence items |
| `AGT-07` | ESG Mapping | `esg_mapping.py` | Maps questionnaire items to the 25-metric catalogue, period, and facility via rules + TF-IDF + optional LLM |
| `AGT-08` | RAG | `rag.py` | Runs BM25 + LSA hybrid retrieval, resolves non-conflicting facts, and drafts cited questionnaire answers |
| `AGT-09` | Calculation | `calculation.py` | Computes deterministic Scope 1/2/3 emissions and intensity KPIs and flags reported-vs-calculated mismatches |
| `AGT-10` | Compliance | `compliance.py` | Evaluates framework rules, separating `disclosed`, `missing_disclosure`, `insufficient_evidence`, `non_compliance`, `not_applicable`, and `not_material` |
| `AGT-11` | Verification | `verification.py` | Re-checks every `answered` item against stored source text and deterministic calculation records |
| `AGT-12` | Report Generation | `report_generation.py` | Generates Markdown and formatted ReportLab PDF reports from verified database records |

## 6. Core Subsystems
- **Workflow & Recovery (`app/orchestrator.py`)**: Persists every task status, attempt count, latency, input/output summary, and error traceback. On agent failure (or server crash/restart via FastAPI `lifespan`), resuming executes only pending/failed tasks without re-running completed agents.
- **Document Classification & Extraction (`app/ingest.py`, `app/extraction.py`)**: Auto-classifies uploads into `company_evidence` (`primary` vs `secondary`), `framework_guidance`, or `reference_doc` (excluding guidance manuals/textbooks from company metrics and RAG answers), detects SHA-256 duplicates without creating redundant independent evidence, evaluates Excel formulas (`+`, `-`, `*`, `/`, `SUM`, `AVERAGE`, `MIN`, `MAX`), reads hidden sheets and merged cells, and auto-detects Tesseract OCR on Windows/Linux.
- **Hybrid RAG (`app/retrieval.py`)**: Splits documents into locator-tagged chunks, runs BM25 keyword scoring + TF-IDF/TruncatedSVD cosine similarity, fuses rankings via Reciprocal Rank Fusion, and filters by reporting year, facility, and company while prioritizing `primary` records.
- **Deterministic Calculations (`app/calc.py`, `data/emission_factors.json`)**: Computes Scope 1 (`diesel`, `petrol`, `natural gas`, `LPG`), Scope 2 location-based & market-based (Indian CEA grid factors v19–v22 matched strictly by reporting year), partial Scope 3 (water supply + wastewater treatment, UK DESNZ 2026), GHG intensity per revenue/employee, and women workforce percentage.
- **Conflict Detection & Compliance (`app/conflicts.py`, `app/compliance.py`, `data/frameworks.json`)**: Detects unit conversion factor mismatches, actual-vs-estimated disagreements, and facility-sum vs. company-total boundary mismatches without silently choosing one value. Supports `BRSR`, `GRI`, `IFRS S1`, `IFRS S2`, `ESRS`, and `GHG Protocol`.
- **Database Schema**: Documented with ER diagram and SQL DDL in [docs/DATABASE.md](docs/DATABASE.md).

## 7. Installation, Environment & Execution
### Prerequisites
- Python 3.12+
- Tesseract OCR (`apt install tesseract-ocr`, `brew install tesseract`, or Windows installer; auto-detected on `PATH` and standard Windows install paths, or set `TESSERACT_CMD`).

### Windows Quick Start
Double-click `start.bat` or run `.\run.ps1` inside `esg\`.

### Manual Setup (PowerShell)
```powershell
cd "C:\Users\DELL\Downloads\esg-platform (2)\esg"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe eval\make_dataset.py
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --reload-dir app --reload-dir static
```
Open **http://127.0.0.1:8000** in your browser.

### Environment Variables ([.env.example](.env.example))
The app reads exported environment variables and loads `.env` if present (keys can also be saved via **Configure API keys** in the dashboard header):
- `APP_TOKEN`: Optional token protecting write endpoints (`X-App-Token`).
- `DATA_DIR`: SQLite storage directory (default `var`).
- `MAX_UPLOAD_MB`: Upload size cap per file (default `25`).
- `SCRAPE_DELAY_SECONDS`: Minimum per-host delay between web requests (default `2`).
- `TESSERACT_CMD`: Optional explicit path to `tesseract.exe`.
- `LLM_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY` / `GROQ_API_KEY` / `OPENROUTER_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_PRICE_IN_PER_M`, `LLM_PRICE_OUT_PER_M`: Optional LLM configuration for planning & hard mapping.
- `TAVILY_API_KEY` / `BRAVE_API_KEY`: Optional web search keys.

### Docker & Render Deployment
```bash
docker build -t esg .
docker run -p 8000:8000 -e APP_TOKEN=choose-one esg
```
For Render, push to a public GitHub repository and create a Blueprint from [render.yaml](render.yaml). By default `APP_TOKEN` is left unset so reviewers can access the live URL without a token (optionally add `APP_TOKEN` in Render's Environment tab to lock write actions). *(Free instances sleep and use ephemeral storage unless a persistent disk is attached.)*

## 8. Testing & Evaluation Results
```powershell
.\.venv\Scripts\python.exe -m pytest -v --basetemp=.pytest_tmp
.\.venv\Scripts\python.exe eval\evaluate.py        # Synthetic benchmark
.\.venv\Scripts\python.exe eval\evaluate_real.py   # Real public BRSR benchmark (BSE Ltd FY2023-24)
.\.venv\Scripts\python.exe eval\holdout.py         # Untuned phrasing holdout
.\.venv\Scripts\python.exe eval\stress.py          # 1,000 questions, 60 documents
```

### Evaluation Formulas
- **Extraction Accuracy** = `(Expected ground-truth facts matched within 0.1%–0.5% tolerance) / Total expected facts`
- **Auto-Fill Accuracy** = `(Questions with matching expected status and value) / Total questions`
- **Evidence Coverage** = `(Answered questions with ≥1 stored source citation) / Total answered questions`
- **Validation Pass Rate** = `(Answered questions passing Verification re-check against source chunks & calculations) / Checked answered questions`

### Measured Results (Rules-Only Mode, No LLM)
- **Automated Test Suite (`pytest`)**: **19/19 passed** (`16.51s`).
- **1. Synthetic Ground-Truth (`eval/evaluate.py`, fictional company across 4 formats, 24 questions)**:
  - Extraction accuracy: **22/22 (100.0%)**
  - Auto-fill accuracy: **24/24 (100.0%)**
  - Evidence coverage: **18/18 (100.0%)**
  - Validation pass rate: **18/18 (100.0%)**
  - *Note: Optimistic because the synthetic dataset and extractor were created together.*
- **2. Real-World Public BRSR Filing (`eval/evaluate_real.py`, BSE Limited BRSR FY2023-24, `BSE_20062024151526_BRSR2324.pdf`, 19 manually labelled metrics across pages 4, 29–32)**:
  - Extraction accuracy: **19/19 (100.0%)** — extracts FY2023-24 & FY2022-23 renewable/non-renewable/total electricity, water withdrawal, wastewater discharged, Scope 1, Scope 2, total waste (page 32), total/women employees, and board size/women directors.
  - Auto-fill accuracy (strict raw match): **10/13 (76.9%)** — `R6`/`R9` (Scope 2) match the reported numbers (`13207.8`, `10877.3`) and are flagged `needs_review` because calculated `electricity × CEA factor` differs from BSE's reported Scope 2; `R13` computes partial Scope 3 (`9.406 tCO2e`) from water/wastewater.
  - Evidence coverage: **11/11 (100.0%)**
  - Validation pass rate: **11/11 (100.0%)**
  - *REC Limited BRSR FY2024-25* (`eval/real_check.py <pdf>`): **19/19** hand-read values (parser tuned on that filing).
- **3. Untuned Hold-Out (`eval/holdout.py`)**: Extraction **9/9 (100%)**, Question mapping **12/12 (100%)**.
- **4. Stress Test (`eval/stress.py`)**: **1,000 questions** over **60 documents** completed in **11.9 s** run time (**1.8 s** ingest).

## 9. Dashboard Screenshots
| 12-Agent Pipeline & Overview | Answers & Audit Lineage |
|---|---|
| ![Workflow Pipeline](docs/screenshots/workflow_pipeline.png) | ![Answers and Lineage](docs/screenshots/answers_lineage.png) |
| **Deterministic Calculations & Factors** | **Agent Monitoring Timeline** |
| ![Calculations and Factors](docs/screenshots/calculations_factors.png) | ![Monitoring Timeline](docs/screenshots/monitoring_timeline.png) |

## 10. Limitations & Future Improvements
- **Catalogue & Retrieval Scope**: Covers 25 canonical ESG metrics; semantic retrieval uses TF-IDF + SVD rather than neural embeddings, and `"semantic"` similarity in `eval/holdout.py` only tests 12 questions.
- **Unseen Real-World PDF Layouts**: Multi-level wrapped BRSR headers or multi-column ESG databook layouts outside standard BRSR tables can still be missed without layout-specific tuning.
- **External APIs**: Without `LLM_API_KEY` or `TAVILY_API_KEY`/`BRAVE_API_KEY`, planning/mapping fall back to deterministic rules and web search is skipped; live cloud LLM mode has not been benchmarked here.
- **Emission Factors & Compliance**: Scope 3 covers water supply & wastewater only; fuel factors use UK DESNZ 2026 rather than India-specific fuel factors; framework codes in `data/frameworks.json` are indicative.
- **Future Work**: Neural embeddings (when GPU/memory permits), expanded Scope 3 categories (commuting, travel, purchased goods), and multi-tenant workspace authentication.
