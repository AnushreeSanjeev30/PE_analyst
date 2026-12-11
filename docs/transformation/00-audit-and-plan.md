# PE Deal Intelligence: Phase 0 Audit and Transformation Plan

Status: Phases 0–5 complete (see sections 10–12). Next: Phase 6 (management EBITDA bridge and QoE review).
Baseline: `pytest` gives 293 passed, 0 failed (2026-12-10, branch
`feature/deal-rooms-and-analyst-workflow` @ `7736519`).

This audit was written from the code, not the README. Where the two disagree, the code wins and
the difference is noted.

---

## 1. Repository audit

### A. Implemented and working (verified in code and covered by tests)

| Area | What exists | Where |
|---|---|---|
| Auth | Self-registration, bcrypt hashes, HS256 JWT (60 min). The role is re-read from the DB on every request. | `auth/` |
| Deal rooms | Owner plus members. Access is computed by `accessible_room_ids`. Deleting a room returns its documents and analyses to their owners. | `deal_rooms/` |
| PDF ingestion | pypdf text, pdfplumber tables (ruled lines, then a whitespace fallback), keyword section detection, statement rows with page references, regex risk factors, notes, industry passages | `document_intelligence/service.py`, `extractor.py` |
| Statement mapping | Label-synonym mapping onto `FinancialStatement`. Accounting identities are applied and flagged as derived. Missing fields stay missing (`missing`), not defaulted. | `document_intelligence/financial_mapping.py` |
| Input proposals | Each suggestion is labelled Document / Calculated / Default / Needs input | `deals/assumptions.py` |
| Engines | Ratios, growth, cash-flow and QoE analyzers, DCF, comparables, LBO (sources and uses, debt schedule, cash flow, returns), scenarios, sensitivity, break-even | `engines/financial/`, `valuation/`, `src/lbo/` |
| Agent pipeline | 10 deterministic stages, plus optional LLM narration that checks figures against the report | `src/agents/` |
| Decision explanation | Rule-based, no LLM | `src/agents/decision_explanation.py` |
| Saved runs | Background runs, history, comparison, PDF/DOCX export | `deals/` |
| RAG | Chunking, embeddings (OpenAI / Gemini / offline), pgvector or a local store, reranking. Results are filtered to documents the caller may read. | `rag/` |
| LLM layer | 6 HTTP providers behind `LLMService`. Every call is logged in fine-tuning format. | `llm/` |
| Evaluation | Three suites: extraction (SEC XBRL gold set), citation accuracy, recommendation consistency | `evaluation/`, `scripts/` |
| CI | ruff, mypy, pytest, eval gate (0.8), `alembic upgrade head`, frontend build | `.github/workflows/ci.yml` |
| Frontend | React 19 + TypeScript + Vite, 11 pages, PDF citation viewer | `frontend/src/` |

### B. Partially implemented

- **OCR.** This only runs Tesseract on images *embedded* in a PDF page. It does not render a page
  to an image first, so scanned pages without an embedded image object are missed, and no OCR
  confidence is recorded.
- **Evidence.** `SourceReference` holds a page and an excerpt, plus a confidence that is
  hard-coded to `0.85` (`service.py:_reference`). There is no evidence ID, reporting period,
  currency or unit per fact, and no extraction-method field. `domain.Evidence` exists but no
  production code uses it.
- **Audit log.** One row per HTTP request (method, path, status). There are no domain events
  ("analyst accepted adjustment X"), and the `details` column is never written.
- **RBAC.** There are two global roles. `admin` sees *every* record, which is a cross-tenant
  superuser once more than one organization exists. Deal-level roles are only owner and member.
- **LLM layer.** One `generate()` call per request. Fallback happens only when choosing the
  provider at startup, with no retry on failure. `response_schema` is passed to providers but
  outputs are not validated against it. There is no cost tracking and no prompt versioning.
- **Background work.** `BackgroundTasks` runs inside the API process. The startup hook marks
  interrupted runs as failed. This is safe only with one worker.
- **Period handling.** The mapper reads the first two numeric columns as current and prior
  periods. There is no period detection, monthly or quarterly data, or segment data.

### C. Missing

- Organizations and tenancy (no `organization_id` anywhere)
- Foreign-key constraints (none exist; integrity relies on application code)
- Deal metadata: company, sector, stage or status, archive and reopen
- Document versioning, content hashing and duplicate detection
- Document processing status. Upload is synchronous, so a failure is just an HTTP error.
- Every non-PDF format: XLSX, XLS, CSV, DOCX, PPTX and images
- Object storage. Originals live on local disk and reports as JSON files.
- An evidence store in the database, and discrepancy detection
- QoE adjustments workflow; diligence findings as stored, reviewable records; management questions
- Analyst comments and activity history
- Excel export
- A job queue, retries, monitoring, metering, retention and deletion

### D. Retain as-is

Financial engines, DCF, comparables, LBO, scenarios, sensitivity, the financial mapping
philosophy (no invented figures), the Document / Calculated / Default / Needs-input labelling,
`decision_explanation`, narration figure-checking, the RAG access filter, PDF/DOCX export,
evaluation harness, CI.

### E. Modify

| Component | Change |
|---|---|
| `deal_rooms` | Becomes `deals`: add organization, company, status, archive. Keep `/deal-rooms` routes as aliases. |
| `documents` | Add organization, deal, hash, MIME type, size, storage key, version, processing status |
| Document report JSON on disk | Move into DB evidence tables. Keep the JSON as a read fallback until it is migrated. |
| Upload endpoint | Store the file, enqueue processing, return `202` with a status. Keep a `?sync=true` path for tests and scripts. |
| `PDFExtractor` | Becomes one processor behind a format registry |
| `LLMService` | Add capability routing, retries, fallback, schema validation, cost and prompt-version logging |
| `admin` role | Split into platform admin and organization admin |
| Audit middleware | Keep, and add a domain `activity_events` table |
| Agent pipeline | Consumes the evidence layer instead of raw report JSON |

### F. Deprecate (kept working, not extended)

- `POST /deals/analyze` (blocking). The async run endpoint replaces it.
- BUY/HOLD/REJECT as the headline output. It becomes an optional internal screening scorecard.
  The IC debate agents stay but are moved off the primary path.
- The `src/domain` package (unused duplicate models)
- `DocumentReportStore`, once its contents are migrated to the DB

### G. Security and scalability gaps

1. **No tenant isolation.** This is a blocker for SaaS.
2. **Global `admin` reads everything.** In a multi-tenant system that would mean reading across
   tenants.
3. **Open registration** gives anyone an analyst account. There is no invitation flow.
4. **The upload handler is `async def` but runs CPU-bound extraction synchronously**, which
   blocks the event loop for every request while a large PDF is parsed.
5. The whole upload is read into memory before the size check.
6. **Originals and LLM logs sit on local disk unencrypted.** The LLM logs contain document text.
7. There is no login rate limiting or lockout.
8. The JWT is kept in `localStorage`, so any XSS could read it. There are no refresh tokens and
   no revocation.
9. There are no FKs, so orphaned rows are possible.
10. The audit middleware opens a new DB session per request, and `accessible_room_ids` is
    recomputed on each access check. Both are fine now but won't scale.
11. Analysis runs are lost on restart and limited to a single process.

### H. Dependencies between changes

```
Tenancy + FKs ─┬─> Deals (org-scoped) ─┬─> Documents v2 (hash, version, status, storage key)
               │                       │        │
Job queue ─────┴───────────────────────┼────────┴─> Processor registry (PDF, XLSX, DOCX, PPTX, image)
Object storage ────────────────────────┘                  │
                                                           v
                                            Evidence store (facts + provenance)
                                                │            │
                              Reconciliation / discrepancies  Diligence findings
                                                │            │
                                             QoE bridge   Mgmt questions
                                                └─────┬──────┘
                                       Assumption sets (versioned) -> existing engines
                                                      │
                                             Exports (XLSX, DOCX, PDF)
```

Tenancy, the job queue and object storage have to come first. Every later table carries
`organization_id`, every ingestion runs as a job, and every file goes through storage.
Retrofitting them later would mean touching every table and endpoint a second time.

---

## 2. Feature inventory → new modules

| New module | Existing code it builds on | Net new |
|---|---|---|
| A. Deal workspace | `deal_rooms`, `deal_analyses` | Org scope, metadata, status, archive, comments, activity |
| B. Document intelligence | `document_intelligence`, `rag` | Processor registry, 5 new formats, async jobs, versioning, dedup |
| Evidence layer | `SourceReference`, provenance labels | `evidence_items`, `discrepancies`, review states |
| C. Financial intelligence | `financial_mapping`, `engines/financial` | Periods, units, currencies, segments, reconciliation, QoE workflow |
| D. Due diligence | `DueDiligenceAgent`, risk factor extraction | Stored findings, statuses, management questions |
| E. Valuation | `valuation/`, `src/lbo/`, `deals/assumptions.py` | Versioned assumption sets with per-field provenance |

---

## 3. Target architecture

A **modular monolith**: one Python codebase and one database, run as two processes.

```
React SPA ──> FastAPI (API process) ──┬──> PostgreSQL + pgvector  (metadata, evidence, jobs)
                                      ├──> Object storage (S3 API; local driver in dev)
                                      └──> enqueue job
              Worker process(es) <────┘   (same codebase: ingestion, analysis runs, exports)
                     └──> AI capability router ──> providers (Groq/OpenAI/Anthropic/Gemini/...)
```

Package layout (new packages marked *):

```
pe_analyst/
  tenancy/*        organizations, memberships, request tenant context
  deals/           (exists) + deal workspace, comments, activity
  documents/       (renamed from document_intelligence over time, alias kept)
    processors/*   pdf.py, spreadsheet.py, docx.py, pptx.py, image.py, registry.py
  evidence/*       facts, provenance, discrepancies, review
  financials/*     statements, periods, reconciliation
  qoe/*            adjustments, EBITDA bridge
  diligence/*      findings, questions
  storage/*        object storage interface (local, s3)
  jobs/*           queue, worker, retry
  ai/*             capabilities, routing, schemas, cost ledger (wraps llm/)
  engines/, valuation/, lbo/  (unchanged)
```

No microservices. The worker is the same code started with a different command.

---

## 4. Database changes

### Phase 1 (foundation)

| Table | Change |
|---|---|
| `organizations` *new* | id, name, slug, created_at, `ai_data_policy` (JSON: which providers may receive this org's data) |
| `organization_members` *new* | org_id, user_id, role (`owner` / `admin` / `member` / `viewer`) |
| `users` | + `is_platform_admin`. The existing `role=admin` maps to this. |
| `deal_rooms` → `deals` | + organization_id, company_name, sector, status (`screening` / `diligence` / `ic_review` / `closed_won` / `closed_lost`), archived_at, updated_at, metadata JSON |
| `deal_room_members` → `deal_members` | + role (`lead` / `member` / `viewer`) |
| `documents` | + organization_id, deal_id (renamed from deal_room_id), sha256, mime_type, size_bytes, storage_key, version, family_id, status, processor, processor_version, error, processed_at |
| `deal_analyses` | + organization_id, deal_id (renamed) |
| `jobs` *new* | id, org_id, kind, payload, status, attempts, max_attempts, run_after, locked_by, locked_at, last_error |
| `evidence_items` *new* | All fields from spec §5. `classification` is one of `reported` / `calculated` / `inferred` / `analyst_confirmed` / `unverified`, plus a source locator (JSON: page / slide / sheet!range / bbox). |
| `discrepancies` *new* | metric, period, evidence_a_id, evidence_b_id, values, difference, likely_reason, status, resolution |
| `activity_events` *new* | org_id, deal_id, actor, verb, object_type, object_id, details |
| All tables | Real foreign keys. `ON DELETE` rules are chosen per table. |

Existing data is migrated in place (see decision 3 in section 9).

### Later phases

`financial_periods`, `qoe_adjustments`, `diligence_findings`, `management_questions`,
`comments`, `assumption_sets` (immutable versions), `ai_calls` (provider, model, prompt version,
tokens, cost, latency), `exports`.

---

## 5. API changes

- **New:** `/organizations`, `/organizations/{id}/members`, `/deals` (CRUD, archive, reopen),
  `/deals/{id}/documents`, `/documents/{id}/status`, `/documents/{id}/versions`,
  `/deals/{id}/evidence`, `/evidence/{id}` (review: accept, correct, reject),
  `/deals/{id}/discrepancies`, `/deals/{id}/activity`. QoE and diligence routes come in later
  phases.
- **Kept as aliases:** `/deal-rooms/*` maps to `/deals/*`. Existing `/documents/*` and
  `/deals/analyses/*` keep their response shapes, with only additive fields.
- **Behaviour change:** `POST /documents/upload` returns `202` with a status. `?sync=true`
  keeps the old synchronous behaviour for scripts and tests during the transition.
- **Tenant context:** the organization comes from the `X-Organization-Id` header, validated
  against membership. With a single membership it defaults to that organization.

---

## 6. Frontend changes

Phase 1 is backend only. Later, the navigation is rebuilt around Deal Pipeline → Deal Workspace,
which has tabs for Overview, Documents, Financials, QoE, Diligence, Valuation, Scenarios,
Evidence and Reports. Existing pages are reused inside those tabs: `DealDetailPage`,
`DocumentDetailPage`, `DealReportPage`, `ComparePage`, `SensitivityPage`. New work is a
split-pane document review, the EBITDA bridge, a filterable findings register and an evidence
register. There is no chatbot UI.

---

## 7. Official roadmap: CIM-to-Diligence first (agreed 2026-12-10)

The first commercial workflow is **CIM-to-Diligence**. The input is a CIM, historical
financial statements and supporting Excel files. The output is structured multi-period
statements, cross-document discrepancies, a preliminary EBITDA bridge, financial red flags,
evidence-grounded management questions, and an Excel workbook plus screening report. Every
phase serves that workflow.

| Phase | Implementation | Priority |
|---|---|---|
| 0 | Repository audit | Done |
| — | Tenancy foundation (organizations, deal workspace, isolation, activity) | Done (see section 10) |
| 1 | Background jobs, storage, document versions and classification | Critical |
| 2 | PDF + Excel + CSV extraction (Excel as its own tested component) | Critical |
| 3 | Period-aware canonical financial data model | Critical |
| 4 | Analyst extraction review interface (review gate) | Critical |
| 5 | Financial reconciliation engine | Critical |
| 6 | Management EBITDA bridge and QoE review | Critical |
| 7 | Deterministic financial red flags | High |
| 8 | Evidence-grounded management questions | High |
| 9 | Excel workbook and screening report exports | High |
| 10 | Real-document evaluation and paid pilots | Critical |

**Kept as they are, not expanded until the core workflow works:** the DCF, comparables, LBO,
scenario and sensitivity engines, and the investment committee simulation (kept, but off the
main path).

**Deferred:** advanced vision (charts, photographs), PowerPoint, audio, billing and metering,
and a capability-based multi-model router. The ingestion and evidence interfaces are still
designed so images, charts and slides can be added as new processors without restructuring
(see section 7a).

### 7a. Design contracts for Phases 1–4

**Processor interface (Phase 1–2).** One `DocumentProcessor` per format, registered by MIME
type and extension. Each takes the stored original and returns a format-neutral
`ProcessedDocument`: text blocks, tables and metadata, each with a `SourceLocator`. A locator
is a tagged union, `pdf_page` (page, optional bbox) or `sheet_range` (sheet, A1 range), with
`slide` and `image_region` reserved for later processors. Adding a format means adding a
processor, with no schema change.

**Classification (Phase 1).** Each document version gets one type, plus the signals that
decided it and a confidence. The types: `cim`, `audited_financials`, `management_accounts`,
`financial_model`, `management_adjustment_schedule`, `customer_data`, `management_presentation`,
`legal_contract`, `other`. Deterministic rules come first (title phrases, an auditor's report,
an "Adjusted EBITDA reconciliation" heading, sheet names); an LLM is used only as a fallback,
and its result is marked as such. The analyst can override the type. The type picks the default
extraction route, but table-level detection still runs inside every document, because a CIM can
contain both historical financials and a management bridge.

**Canonical financial fact (Phase 3).** The single representation that the engines,
reconciliation, QoE and reports consume. Agent-specific financial structures are replaced by it
over time, not added to.

```json
{
  "id": "fact_…", "organization_id": "…", "deal_id": "…",
  "document_id": "…", "document_version": 2,
  "metric": "revenue", "raw_label": "Net sales",
  "value": 25000000, "raw_text": "25,000", "scale_in_source": "thousands",
  "currency": "USD",
  "period": {"start": "2025-01-01", "end": "2025-12-31", "type": "FY", "fiscal_year_end": "12-31"},
  "basis": "actual | projected | budget | pro_forma | ltm",
  "scope": "consolidated | segment:<name>",
  "source": {"kind": "pdf_page", "page": 14, "table": "Historical Financial Performance"},
  "extraction": {"method": "pdf_table | xlsx_cell | ocr | llm", "processor_version": "…", "model": null},
  "classification": "reported | calculated | inferred | analyst_confirmed | unverified",
  "derived_from": [],
  "confidence": 0.9,
  "created_at": "…"
}
```

**Review gate (Phase 4).** Extracted facts are immutable. Each analyst decision (accept,
correct, reject) is an append-only review record holding the original value, the corrected
value, the reviewer, the time and a reason. The fact's current value and status are derived
from its latest review. Reconciliation (Phase 5) and QoE (Phase 6) read only reviewed
facts, or show unreviewed ones explicitly as "pending review".

**Excel (Phase 2).** This is a separate component with its own fixtures. It handles multiple and
hidden sheets, merged cells, formulas and cached values (both kept, never one overwriting the
other), units and currencies stated in headers, monthly and annual columns, subtotals and
blanks. It never assumes a workbook is a clean statement.

## 8. Risks

1. **Scope.** This is many weeks of work. Each phase is designed to ship independently, with
   the existing app still working.
2. **Extraction accuracy on real CIMs** is the product's make-or-break factor. Synthetic test
   PDFs overstate it, so real (redacted) documents are needed for evaluation by Phase 2.
3. **Vision-model data use.** Sending confidential pages to external providers needs an
   organization-level policy (the `ai_data_policy` column) before it is enabled.
4. **Migration of existing data.** Deal rooms with members from different users must end up in
   one organization, or the sharing breaks.
5. **Rename churn.** `deal_room_id` → `deal_id` touches many files and tests. Aliases keep the
   API stable, and the change is done in one commit.

---

## 9. Decisions (made 2026-12-10)

1. **Job queue: Postgres-backed.** A `jobs` table with `SELECT … FOR UPDATE SKIP LOCKED` and a
   worker command. There is no Redis.
2. **File storage: a storage interface** with a local-disk driver and an S3-compatible driver
   (MinIO in docker-compose).
3. **Existing data: one organization per existing user.** Each deal room, document and
   analysis moves into its owner's organization. Links that would cross organizations (room
   members other than the owner; items filed in someone else's room) are removed by the
   migration, and each removal is logged in `activity_events` with
   `details.reason = "tenancy migration"`.

---

## 10. Phase 1 progress

Changes to the plan above, made while implementing:

- **No `deal_rooms` → `deals` rename yet.** `/api/v1/deals/*` already serves analyses, so a
  `/deals/{id}` route would sit beside `/deals/analyses`. The rename will be a separate,
  mechanical change. The tables and `/deal-rooms` routes keep their names until then.
- **No `is_platform_admin` column.** `users.role` stays as the platform role, but it no
  longer grants any access to tenant data.
- **Organization roles are `owner` / `admin` / `member`.** There is no `viewer` yet; read-only
  access needs write endpoints to be role-checked first.
- **The documents v2 columns, `evidence_items` and `discrepancies` move to Phases 2–3**, where
  their first consumers are built. That avoids designing columns nothing reads yet.
- **Activity events use a sequential integer id**, so events written in the same clock tick
  still have a defined order.

| Increment | Status |
|---|---|
| 1. Tenancy: organizations, members, org resolution (`X-Organization-Id`), org-scoped access for deals, documents, analyses and RAG; deal stage/company/sector/archive; activity events; FKs; migration `e7a1c3f9b204` | Done. 13 new tests in `tests/unit/test_tenancy.py`. Migration verified on Postgres 16 (2026-12-10): seeded pre-tenancy data covering kept, cross-user and dangling links migrated as designed; `alembic check` reports no drift; downgrade and re-upgrade are clean. |
| 2. (Phase 1) Postgres job queue and worker; analysis runs move onto it; migration `f3b8d2a61c57` | Done. 10 new tests in `tests/unit/test_jobs.py`. Verified on Postgres 16: 4 workers on 60 jobs, each run exactly once; API → queue → worker → completed analysis end to end, and cross-organization access returns 404. |
| 3. (Phase 1) Storage interface: local + S3-compatible; uploads and downloads go through it | Done. Verified against a real S3 server (SeaweedFS): driver, upload → process → serve byte-identical, wrong credentials refused. **Change:** docker-compose uses SeaweedFS, because MinIO no longer publishes free images (Docker Hub and quay.io both refused pulls on 2026-12-10). The driver speaks plain S3, so AWS, MinIO or anything S3-compatible still works. |
| 4. (Phase 1) Documents: content hash and duplicate detection, versions, processing status, async upload (`POST /documents`, 202) with the sync route kept and deprecated; processor registry (PDF); deterministic classification with analyst override; migration `a91c6e4f2d08` | Done. 22 new tests in `tests/unit/test_documents_v2.py`; migration verified on Postgres (backfill, no drift, down/up). Frontend uploads via the new route and shows status and type. |
| 5. Frontend: organization switcher, deal stage/archive, activity feed | Moved to Phase 4 (review interface), where the workspace UI is rebuilt |

---

## 11. Phase 2: multimodal extraction (done 2026-12-10)

**Scope agreed:** PDF, Excel (XLSX/XLS), CSV, plus scans and images of documents (PNG/JPEG/TIFF)
through OCR. Deferred: vision models for charts and photographs (they will be classified
`inferred` and gated by an organization-level data-use switch), PowerPoint, and facility
photos.

**Built:**

- `extraction.py`: the format-neutral `ProcessedDocument` (text blocks, tables, cells, sheets,
  named ranges, unit hints, OCR summary). Every element has a `SourceLocator` of kind
  `pdf_page` (+ bbox in points), `sheet_range` or `image_region` (+ bbox in pixels). Cells keep
  displayed text, parsed number, formula and saved value as separate fields. It is stored per
  document and served at `GET /documents/{id}/extraction`.
- `spreadsheet.py`: XLSX via openpyxl (read twice: formulas and saved values), XLS via xlrd
  (values only, stated), and CSV (delimiter, encoding and decimal-comma detection). It covers
  hidden sheets, rows and columns (flagged), merged ranges, comments, notes, named ranges,
  tables split at blank rows, a size cap with a warning, and a SUM check that compares saved
  results with their ranges.
- `structure.py`: period headers (FY / Q / H / M / YTD / LTM, with the basis only when stated),
  dates judged by their spacing, unit statements, Excel display-scaling number formats, total
  rows, and number parsing that refuses ambiguous European formats unless told the convention.
- `ocr.py`: Tesseract word boxes and confidences, followed by deterministic lines, cells,
  tables and paragraphs. Scanned PDF pages (< 25 characters of text) are rendered at 300 dpi
  with pypdfium2. Statement lines from OCR pages take the page's lowest table confidence.
- `ImageProcessor`, `XlsxProcessor`, `XlsProcessor`, `CsvProcessor` in the registry; content
  sniffing and the extension must agree.
- Classification: new `historical_financials` type and content rules for customer data and
  financial models. An audit opinion outweighs statement headings.

**Verified:** 7 new API tests, 48 spreadsheet tests and 10 OCR tests. The 2 real-Tesseract tests
skip on machines without Tesseract and were run in a Linux container (Tesseract 5.5): 80/80
passed for the OCR, spreadsheet and document suites. CI now installs Tesseract so they always run there.

**Known limits:**

- Tables placed side by side, separated only by a blank column, come out as one table.
- Text-layer PDF tables have page-level locators (no cell boxes); OCR tables have cell boxes.
- Spreadsheet figures are not yet in the page-shaped report the analysis reads. They reach
  analysis as canonical facts in Phase 3; the report says so.
- OCR accuracy has only been measured on synthetic renders. Real scans are needed (Phase 10).
- Found while building the test pack (data/test_pack): statement *pages* are recognised by a
  fixed list of headings ("Statements of Operations", "Balance Sheets", "Cash Flows", ...).
  The singular "Statement of Operations" and the UK/IFRS "Statement of profit or loss" are not
  on it, so those pages' lines are not read. Phase 3 should replace heading lists with
  period-aware table detection.
- In the UI, opening a spreadsheet original downloads it. The side-by-side review with cell
  highlighting is Phase 4.

---

## 12. Phases 3–5: facts, review gate, reconciliation (done 2026-12-11)

**Phase 3, canonical facts** (`src/pe_analyst/evidence/`). `financial_facts` holds one row per
figure, never updated. The builder (`builder.py`) turns a `ProcessedDocument` into facts:

- **Periods:** from headers. For text-layer PDF tables they are read from the first rows; a
  one-column schedule takes the single FY its heading names.
- **Units:** from the nearest stated unit on the same page or sheet. Unknown stays NULL; no
  value is invented.
- **Basis:** from the header, or `actual` for audited accounts and annual reports, with
  `basis_source = document_type`.
- **Costs:** stored as magnitudes; the as-written number is kept.
- **Calculated facts:** EBITDA and gross profit, only when the document does not report them,
  with `derived_from`.
- **Metrics:** labels match a canonical catalogue exactly (`metrics.py`). Adjusted EBITDA is
  a separate metric.
- **Not stored:** cells without a number (formulas never calculated). Hidden cells are kept
  at half confidence.

Facts are built in the processing job; `python -m pe_analyst.evidence.backfill` covers
documents processed earlier.

**Phase 4, review gate.** `fact_reviews` is append-only (accept, correct with value and
reason, reject with reason). The current state (`pending`/`accepted`/`corrected`/`rejected`,
current value, `analyst_confirmed`) is derived from the latest review. UI: the deal **Figures**
page, with status tabs, document and metric filters, source links and inline correct/reject
forms that require a reason.

**Phase 5, reconciliation** (`reconciliation.py`). Per metric and period, one current fact
per document (reported preferred over calculated; rejected and unit-less excluded) is grouped
by agreement: 0.5%, or half a unit of the coarser scale. There is one discrepancy per pair of
disagreeing groups, represented by the most authoritative document. Reasons come only from
data. Different stated currencies are not compared. `sync` keeps records in step: new ones
open; a resolved record whose figures change reopens; a vanished one is deleted if open or
marked `obsolete` if resolved. Resolution (`a_correct`/`b_correct`/`both_valid`/`neither`)
requires a note. It runs after processing, filing and every review. Missing fiscal years are
reported per metric.

**Verified:**

- 11 new tests (`tests/unit/test_evidence_layer.py`) on the test pack through the real API:
  the planted disagreements are found; unit-normalized agreements are not flagged; a correction
  settles a disagreement and keeps the original; rejections leave the comparison; resolutions
  survive recomputation; isolation holds; backfill works.
- Migration `b4e2c7d9f310` verified on Postgres 16: upgrade, `alembic check` (no drift),
  downgrade and re-upgrade.
- Full stack on Postgres with the test pack: 75 facts, 15 groups compared, 5 discrepancies.
  These are the 3 planted ones (revenue FY2024 1,000 vs 1,050; EBITDA FY2024 220 vs 210;
  adjusted EBITDA 265 vs 273) plus 2 the data implies (CIM gross profit 440 vs audited
  1,000 − 600; workbook FY2023 EBITDA 181 vs audited 196).

**Known limits:**

- **Analyses don't use reviewed facts yet.** The analysis form still maps its own statements
  from the documents; feeding it reviewed facts is Phase 8.
- **Only facts are compared.** Totals within one document (does the balance sheet balance?)
  are not checked yet.
- **The statement-heading gap** noted in section 11 still applies to the page-shaped report,
  but no longer to facts, which read every table.
- **No side-by-side review panel.** Clicking a source opens the PDF page in a viewer, and
  spreadsheet sources show their cell address.

