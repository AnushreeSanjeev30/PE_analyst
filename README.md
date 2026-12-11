# PE-Analyst
PE-Analyst is an evidence-grounded agentic AI system for private equity investment analysis and decision support.

The platform is designed to reproduce major stages of the private equity investment workflow:

1. Company document ingestion.
2. Financial statement extraction.
3. Deterministic financial analysis.
4. Industry and competitor research.
5. Due diligence and red-flag detection.
6. Leveraged Buyout (LBO) modeling.
7. Scenario and sensitivity analysis.
8. Investment memo generation.
9. Multi-agent Investment Committee simulation.
10. Evidence-backed investment recommendations.

## Core Design Principle

PE-Analyst separates language-model reasoning from deterministic financial computation.

```text
Evidence
   ↓
Structured Data
   ↓
Deterministic Financial Engines
   ↓
Specialist AI Agents
   ↓
Cross-Agent Critique
   ↓
Scenario Analysis
   ↓
Investment Committee Simulation
   ↓
Auditable Investment Recommendation
```

LLMs interpret and reason.

Python performs financial calculations.

The workflow engine orchestrates analysis.

The database stores persistent state and audit history.

Evidence supports material investment claims.

## Architecture

```text
React Frontend
      ↓
FastAPI Backend
      ↓
Application Services
      ↓
Agentic Investment Workflow
      ↓
Specialist Agents
      ↓
Financial / LBO / Scenario Engines
      ↓
Retrieval and Evidence Layer
      ↓
PostgreSQL + pgvector
```

## Specialist Agents

The workflow runs these agents in order (`src/agents/orchestrator.py`):

1. Financial Agent: ratios, growth and quality of earnings
2. Valuation Agent: DCF, comparables and LBO
3. Scenario Analysis Agent: probability-weighted returns, break-even and capital-preservation exit multiples, and an exit x EBITDA sensitivity grid
4. Risk Agent
5. Due Diligence Agent: cited red flags
6. Industry Agent: cited market and competition findings
7. Investment Committee Agent: weighted scorecard
8. Deal Partner, Risk Officer and Operating Partner: the IC debate
9. IC Chairperson: final BUY / HOLD / REJECT ruling
10. Investment Memo Agent: the committee memo in Markdown

Document Intelligence (PDF text, tables and OCR) runs at upload time and feeds stages 1, 5 and 6.

## Deterministic Engines

Financial calculations are performed outside the LLM.

Engines include:

- Financial Ratio Engine
- Growth Analysis Engine
- Cash Flow Analysis Engine
- Quality of Earnings Engine
- LBO Projection Engine
- Debt Schedule Engine
- Return Calculation Engine
- Return Attribution Engine
- Scenario Engine
- Sensitivity Analysis Engine
- Break-Even Analysis Engine

## Technology Stack

### Backend

- Python 3.11+
- FastAPI
- Pydantic
- PostgreSQL
- pgvector

### AI and Agent Orchestration

- Groq (default, free tier: gpt-oss-120b), with xAI Grok, OpenAI, Anthropic, Gemini
  and Ollama as alternatives behind one provider-neutral `LLMService`

### Data Processing

- Pandas
- NumPy
- NumPy Financial

### Document Processing

- pypdf and pdfplumber
- Tesseract OCR (optional)

### Frontend

- React
- Vite

### Infrastructure

- Docker
- Docker Compose

## Project Status

The full workflow is implemented: upload PDF → extraction → specialist agents → IC debate →
memo. It runs behind an authenticated FastAPI backend with a React frontend, Postgres and
pgvector, Docker and CI.

## What the analyst gets back

Not just BUY / HOLD / REJECT. Every ruling comes with a **decision explanation**
(`ic_decision.explanation`, built in `src/agents/decision_explanation.py`):

- The rule that decided it, in plain words: the scorecard result, a Risk Officer veto, or a cap
  to HOLD.
- Each of the five scorecard areas, whether it counted for or against the deal, and its weight.
- What each conclusion rests on: **Document evidence** (quoted passages with file and page),
  **Calculated** (an engine's output from the inputs), or **Analyst input** (typed in for the
  run). The three deserve different levels of trust, so they are labelled.
- The quoted passages themselves: the risk-factor text behind a red flag, the industry
  excerpts, and the statement lines each financial figure was read from.
- What would have to change for a different ruling, the conditions to settle before signing,
  and the gaps in the evidence.

The explanation is assembled from fixed rules with no LLM, so it cannot disagree with the
decision. The same content is written into the memo as "Decision Rationale and Evidence".

## Working as a deal team

**Organizations** (`/api/v1/organizations`) are the tenants. Every account gets a personal
organization at registration. Owners and admins add registered colleagues by email, as
`owner`, `admin` or `member`. Only an owner can grant the owner role, and an organization
always keeps at least one owner. A user in several organizations picks one per request with
the `X-Organization-Id` header; without it, the first organization they joined is used.

**Deals** (`/api/v1/deal-rooms`) are the unit of sharing inside an organization. A deal holds
its documents, its analyses and its team, plus the company, sector and stage (`screening`,
`diligence`, `ic_review`, `closed_won`, `closed_lost`). The owner adds colleagues from the same
organization by email; every member can then read everything filed in the deal. Only the owner
or an organization owner/admin changes the team, edits, archives (`POST .../archive`, undone
by `.../reopen`) or deletes the deal, and only the person who ran an analysis or uploaded a
document can delete or move it. Anything not filed in a deal stays private to the user who
created it. `GET /api/v1/deal-rooms/{id}/activity` lists what happened in the deal and who
did it.

**Several documents per analysis.** A deal usually arrives as a set of files: a CIM, audited
accounts, a management presentation. An analysis takes `document_ids`, combines the evidence
from all of them, and takes each financial figure from the first document that reports it (so
list the audited accounts first). Documents in different units ("in thousands" vs "in
millions") are converted. Every citation records which file it came from.

**Inputs are proposed, then confirmed.** `POST /api/v1/deals/suggest-inputs` reads the selected
documents and proposes the financial statements, the operating assumptions, the competitive
position and the market growth rate. Each proposal is labelled **Document** (read from a cited
page), **Calculated** (arithmetic on such figures), **Default** (a house default the analyst
must set) or **Needs input**. The analyst corrects the form and submits a dozen
`valuation_assumptions`; the server expands them into the full DCF, comparables and LBO inputs
(`src/pe_analyst/deals/assumptions.py`). No JSON is typed. The raw `valuation_inputs` form
still works for scripts. The proposals use fixed rules, not an LLM: competitive position is
read from the company's own wording, which is a starting point to confirm, not a finding.

**Uploading documents.** `POST /api/v1/documents` stores the file and answers `202` straight
away with its status (`queued`). Processing (extraction, classification, search indexing) runs
as a background job, and `GET /api/v1/documents/{id}/status` shows it moving to `processed` or
`failed` with the reason. The format is checked by content, not by the name or the browser's
claim; the extension must also match. Uploading content identical to a
document you can already read returns that document (`200`, `duplicate: true`) instead of a
copy. Sending `replaces_document_id` uploads a new version: it joins the original's version
history and deal, listings show the latest version (`include_superseded=true` shows all), and
`GET /api/v1/documents/{id}/versions` lists them. The older `POST /api/v1/documents/upload`
still works and still waits for the report, but is deprecated.

**What is read from each format.** `GET /api/v1/documents/{id}/extraction` returns everything
read from a document, each item with its exact source: a PDF page (with a bounding box for scans),
a sheet and cell range, or a region of an image.

- **PDF**: page text and tables. Pages with no text layer (scans) are rendered and read by OCR.
- **Excel (XLSX/XLSM)**: every sheet, hidden ones included and flagged. Formulas and the values
  the file last saved are kept apart and never recalculated. A formula saved without a result
  stays unknown, and a `=SUM(...)` whose saved result disagrees with its cells is reported.
  Merged ranges, comments, named ranges and long notes are kept.
- **Legacy XLS**: values only. The format does not expose formulas, and the extraction says so.
- **CSV**: the delimiter and encoding are detected. Decimal commas (`1.234,56`) are only used
  when the file's own convention shows them, and a note says so.
- **Images (PNG, JPEG, TIFF)**: read by OCR, frame by frame.

Units are *recorded, not applied*: "$ in thousands", "(EUR m)" and Excel formats that scale what a
sheet shows (`#,##0,`) become unit hints, and every number stays as written. Column headers
that read as periods (FY2024, 2025E, Q1 2024, Jan-24, LTM) are recorded with the basis the
header states (`2025E` = projected), and with no basis when it states none. Total rows are
flagged.

**OCR** uses Tesseract with word-level confidences and positions; rows and columns are rebuilt
from the positions with no LLM involved. Figures read by OCR carry their OCR confidence (a
table's lowest), not a fixed one, and the document lists each scanned page with its confidence.
The Docker image includes Tesseract. Outside Docker, install it (`apt install tesseract-ocr`, or
the UB Mannheim build on Windows); without it, scanned pages are reported as unread and image
uploads fail with that reason. Charts and photographs are not interpreted yet.

**Financial facts.** After processing, every figure in a document's tables that names a known
metric becomes a *fact*: metric, period (FY2024, Q1 2025, 2025-01, LTM), basis (actual, projected,
budget, or not stated), the value as written and its stated scale, the value in single currency
units, the currency when stated, its exact source (page, cell or image region), how it was
obtained and its confidence. Adjusted EBITDA is always its own metric, never EBITDA. When a
document gives the parts but not the total, EBITDA (operating income + D&A) and gross profit
are added as *calculated* facts that link to their inputs. A figure whose unit no document
states keeps its as-written number and gets no normalized value. See
`GET /api/v1/deal-rooms/{id}/facts`.

**Review.** Facts are never edited. On a deal's **Figures** page the analyst accepts, corrects
(with the value the document should read and a reason) or rejects (with a reason) each figure.
Every decision is stored beside the original with who made it and when
(`POST /api/v1/facts/{id}/reviews`, history at `GET /api/v1/facts/{id}`). Rejected figures
drop out of comparisons; corrected ones are compared at their corrected value.

**Discrepancies.** Figures for the same metric and period are compared across a deal's
documents after units are applied, so 1,000,000 ($ thousands) agrees with 1,000 ($ millions).
Documents that agree form one side, represented by the most authoritative source (audited
accounts before a CIM). Each disagreement becomes a record with both values, their sources,
the difference and the explanations the data supports (management vs audited source,
different basis, a calculated figure, a possible ×1,000 unit slip, low OCR confidence), or
"unexplained". Nothing is chosen automatically: the analyst resolves each one with a
required note. Comparison runs after every upload, filing and review, or on demand with
`POST /api/v1/deal-rooms/{id}/reconcile`, which also lists missing years. After upgrading an
existing database, `python -m pe_analyst.evidence.backfill` builds facts for documents
processed before this existed.

**Document types.** Each document is classified as a CIM, annual report, audited financials,
historical financials, management accounts, management EBITDA adjustment schedule, management presentation, financial
model, customer data, legal contract or other. The rules are deterministic phrase matches, and
the status shows the signals behind the choice (for example "confidential information
memorandum, page 1"). Types that also scored, such as an adjustment schedule inside a CIM, are
listed under `also_contains`. The uploader can correct the type with
`PUT /api/v1/documents/{id}/classification`, and a correction is never overwritten.

**Citations open the source.** `GET /api/v1/documents/{id}/file` returns the original file to
anyone allowed to read the document. It is streamed through the API after the access check;
no storage URL is ever handed out. In the app, clicking any cited page opens the PDF at that
page beside the report.

**Comparing runs.** `GET /api/v1/deals/analyses/compare?base=..&other=..` lines up two saved
runs: every input that differs, every headline result that moved (IRR, MOIC, value per share,
risk), and each scorecard area whose vote flipped. Tick two runs on the Analyses page or inside
a deal.

**Less typing.** Picking documents reads them straight away. The company name comes from the
document title. Figures a document does not state outright are worked out from the lines it
does give (cost of sales from gross profit, operating income from EBITDA, equity from total
liabilities) and marked as derived. Margins, growth and debt recalculate when a figure is
edited, the exit multiple follows the entry multiple until it is changed, and a value the
analyst types is never overwritten. A checklist above the Run button names every input still
needed, says where in the accounts to find it, and jumps to the box.

**Reports to take away.** `GET /api/v1/deals/analyses/{id}/export?format=pdf|docx` returns the
analysis as an investment committee memo: the ruling and why, each reason's quoted source, the
key figures, scenarios, red flags, the memo text and the assumptions used.
`GET /api/v1/deals/analyses/compare/export` does the same for a comparison of two runs. Both
are built by `src/pe_analyst/deals/export.py` from the saved run. Word for editing, PDF for
sending. The buttons are on the report page and the comparison page.

## Saved analyses and background runs

`POST /api/v1/deals/analyses` starts a run in the background and returns an id;
`GET /api/v1/deals/analyses/{id}` returns its status and, once finished, the full report.
`GET /api/v1/deals/analyses` lists your history. The frontend uses these, so a long narrated
run cannot hit a proxy timeout and a finished report can be reopened without re-running it.
`POST /api/v1/deals/analyze` still blocks and returns the report, and saves it too.

Each run is a `deal_analysis` job on a Postgres-backed queue (`src/pe_analyst/jobs/`; no
Redis). `JOB_RUNNER` decides where jobs execute:

- `inline` (the default, for local development): inside the API process, straight after the
  request. If the API restarts mid-run, the analysis is marked failed on startup and must be
  run again.
- `worker` (what docker-compose uses): in `python -m pe_analyst.jobs.worker`. Runs survive API
  restarts. If a worker dies mid-run, the job is retried once its lock expires
  (`JOB_LOCK_TIMEOUT_SECONDS`). Several workers can run at once; each job goes to exactly one.

A queued run executes as the analyst who started it, with their current access. If they have
left the organization by then, the run fails rather than running with access they no longer
have.

## Who can see what

Nothing is ever visible outside its organization. Inside it, documents, document search and
saved analyses belong to the user who created them, and are shared with the team of the deal
they are filed in. Organization owners and admins can see everything in their organization.
Anyone else gets a 404. The platform-level `admin` role gives no access to any organization's
data. Documents uploaded before ownership was added have no owner and are hidden; upload them
again.

## Sample documents

`data/samples/` holds four fictional company documents. Three land on BUY, HOLD and REJECT.
The fourth, `Orion_Components_2025.pdf`, deliberately leaves figures out, to show the app
working them out or asking for them. Regenerate them with `python scripts/make_sample_pdfs.py`.

## How the LLM is used

The LLM never produces a number or a decision. Each agent finishes its deterministic report
first. If an LLM key is configured, a narrator (`src/agents/narration.py`) then writes analyst
commentary over that report, and the Memo Agent gets a full written draft. Any figure in the
LLM's text that is missing from the report is flagged in `warnings`. Without a key, the workflow
is fully deterministic and returns identical decisions.

```bash
# .env: free key from https://console.groq.com/keys
LLM_PROVIDER=groq
GROQ_API_KEY=gsk_...
```

## Market data

Comparable peers can be typed in, or fetched from Alpha Vantage (free key) by ticker:

```bash
MARKET_DATA_PROVIDER=alphavantage
MARKET_DATA_API_KEY=...
```

```json
"comparables": {"target": {...}, "peer_tickers": ["ORCL", "SAP", "ADBE"]}
```

Responses are cached for 24 hours in `data/market_cache/`, because the free tier allows about 25
calls a day.

## Document search quality

Search over uploaded documents needs an embedding model. `EMBEDDING_PROVIDER=auto` (the default)
uses OpenAI when `OPENAI_API_KEY` is set, otherwise Gemini when `GEMINI_API_KEY` is set (free
tier), otherwise an offline fallback that only matches exact words. Set one of the two keys for
real semantic search, then upload documents again so they are re-indexed.

## Evaluation and fine-tuning

```bash
python scripts/build_edgar_cases.py MSFT ADBE CRM --fiscal-year 2024  # extraction gold set (SEC XBRL)
python scripts/run_evals.py                                           # score; report -> data/eval_reports/
python scripts/export_finetune_data.py --review                       # approve/reject logged LLM outputs
python scripts/export_finetune_data.py                                # train.jsonl / val.jsonl
```

There are three suites: document extraction, citation accuracy and recommendation consistency.
See `src/pe_analyst/evaluation/datasets/README.md`. Every LLM call is logged in chat
fine-tuning format to `data/llm_logs/`. Reviewing those logs is how the fine-tuning dataset gets
built.

## Run with Docker

```bash
cp .env.example .env        # then set SECRET_KEY and, optionally, GROQ_API_KEY
docker compose up --build
```

This starts Postgres with pgvector, an S3-compatible object store for document originals
(SeaweedFS, credentials from `S3_ACCESS_KEY` / `S3_SECRET_KEY` in `.env`), the API on
http://localhost:8000 (migrations run on start), a worker that runs background jobs, and the
frontend on http://localhost:5173.

Outside Docker, originals are stored under `UPLOAD_DIR` (`STORAGE_BACKEND=local`) and jobs run
inside the API process (`JOB_RUNNER=inline`), so `uvicorn` alone is enough for development. For
AWS S3, set `STORAGE_BACKEND=s3`, the bucket and credentials, and
`STORAGE_S3_SERVER_SIDE_ENCRYPTION=AES256`.

`SECRET_KEY` must be a unique value of at least 32 characters when `APP_ENV=production`; the
app refuses to start otherwise.

Two settings matter when the frontend and API are not both on localhost:

- `VITE_API_BASE_URL`: the API URL the browser calls. It is baked into the frontend at build
  time, so rebuild the frontend image after changing it.
- `CORS_ORIGINS`: a JSON list of the frontend origins the API accepts, for example
  `CORS_ORIGINS=["https://your-frontend.example.com"]`.

## Development Setup

Clone the repository.

```bash
git clone <repository-url>
cd pe-analyst
```

Create a virtual environment.

### Windows

```bash
python -m venv .venv

.venv\Scripts\activate
```

### macOS / Linux

```bash
python3 -m venv .venv

source .venv/bin/activate
```

Upgrade pip.

```bash
python -m pip install --upgrade pip
```

Install the project in editable mode with development dependencies.

```bash
pip install -e ".[dev]"
```

Run tests (unit and end-to-end; no API keys or network needed).

```bash
pytest
```

Run Ruff.

```bash
ruff check .
```

