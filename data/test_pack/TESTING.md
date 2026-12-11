# Test pack: Project Kestrel

A fictional data room for checking the app by hand. The company, Halden Precision Components,
is invented. Recreate the files at any time with `python scripts/make_test_pack.py`.

The documents disagree with each other on purpose, as real ones do. Today the app shows you
each document's figures with their sources; spotting the disagreements automatically is the
reconciliation work still to come.

| Topic | Disagreement |
|---|---|
| FY2024 revenue | The CIM says 1,050; the audited accounts say 1,000 ($m). The workbook's note explains why. |
| Adjusted EBITDA | The CIM lists four add-backs (220 → 265). The management schedule adds a fifth, consulting of 8 (→ 273). |
| Units | The PDFs are in $ millions, the workbook in $ thousands, the supplier CSV in EUR thousands. |

## Before you start

1. Start Docker Desktop, then the database: `docker compose up -d postgres`.
2. Apply the migrations: `alembic upgrade head`.
3. Start the API from the `pe-analyst` folder: `uvicorn pe_analyst.main:app --reload --port 8000`.
4. Start the frontend: `cd frontend` then `npm run dev`. Sign in or register.

Files 08 and 09 need Tesseract OCR on the machine running the API. Without it they show the
"not installed" behaviour described below, which is also worth checking.

## 1. Set up the deal

On **Deals**, click **New deal**: name `Project Kestrel`, company `Halden Precision
Components`, sector `Industrials`, stage `Screening`. Open it.

**Expect:** the header shows HALDEN PRECISION COMPONENTS · INDUSTRIALS and a SCREENING badge,
and the activity feed says you created the deal.

## 2. Upload, file by file

Upload into the deal with **Upload documents**, or on the **Documents** page.

| File | Expect |
|---|---|
| `01_Project_Kestrel_CIM.pdf` | Processed. Type **CIM**. Its status lists `also_contains: management_adjustment_schedule`. 6 pages, 4 risk factors. |
| `02_Halden_Audited_Accounts_FY2024.pdf` | Processed. Type **Audited financials** (the auditor's opinion decides it). Statement lines are read: revenue 1,000, EBITDA 220. |
| `03_Management_Adjusted_EBITDA_Bridge.pdf` | Processed. Type **EBITDA adjustment schedule**. |
| `04_Halden_Financials_2022_2025.xlsx` | Processed. Type **Historical financials**. 3 sheets. **5 warnings**: a formula with no saved result (E10), a SUM whose saved result disagrees with its cells (`P&L!D9`: saved −190,000, actual sum −194,000), a hidden sheet, hidden cells, and the spreadsheet note. |
| `05_Top_Customers_FY2024.csv` | Processed. Type **Customer data**. One unit hint: `($000)`. |
| `06_Supplier_Spend_EU.csv` | Processed. A warning that decimal commas were used, so `41.250,50` reads as 41,250.50. Unit hint: EUR thousands. Type **Other** (no rule covers supplier spend yet). |
| `07_Halden_Budget_Legacy.xls` | Processed, with a warning that legacy XLS keeps values only. Unit hint: $ millions. The `Budget 2025` column is read as a budget period. |
| `08_Scanned_Covenant_Certificate.pdf` | **With Tesseract:** read by OCR, with a "Page 1 is a scan and was read by OCR (mean confidence N%)" warning and a table of covenant ratios. **Without:** processed, but the warning says page 1 has no text layer and was not read. |
| `09_Photo_of_Debt_Schedule.png` | **With Tesseract:** a table (Term loan 180 / 195, Total debt 200 / 215) with FY2024 / FY2023 headers. **Without:** status **Failed**, with "Images are read with OCR, which is not installed on this server". |
| `10_Copy_of_CIM.pdf` | **Duplicate.** It is byte-identical to 01, so no new document appears and the page says it was already uploaded. |
| `11_Renamed_Zip_Not_A_PDF.pdf` | **Refused** straight away (unsupported file): the content is a zip, whatever the name says. |

## 3. Look inside an extraction

Open http://localhost:8000/docs, click **Authorize**, sign in, then call
`GET /api/v1/documents/{id}/extraction` for the workbook (04).

**Expect:**
- On the `P&L` sheet, cell `D6` has `formula: "=D4+D5"` and `cached_value: 400000`, kept apart.
- `E10` has a formula but no number (never calculated); `D10` has its saved result, 210,000.
- Row 11 cells are flagged `hidden: true`.
- The headers read FY2022A to FY2024A as **actual** and FY2025B as **budget**.
- The `Monthly FY2025` headers read as months 2025-01 to 2025-03.
- Unit hints include `($ in thousands)` and a number format that *displays* thousands while
  storing ones.

## 4. Versions

In `/docs`, call `POST /api/v1/documents` with `12_Project_Kestrel_CIM_v2.pdf` and
`replaces_document_id` set to the id of file 01.

**Expect:** version 2 in the same family, filed in the same deal. The Documents page shows only
v2 (marked `v2`), and `GET /documents/{id}/versions` lists both.

## 5. Run an analysis

From the deal, click **New analysis**, tick **02 (audited accounts)**, set the industry, and run.

**Expect:** the figures fill in from the accounts with page citations, and the run completes.
The defaults assume revenue 1,000, EBITDA 220 and debt 200, which these accounts match. The
deal's activity feed records the uploads and processing, and **Latest screen** shows the
result, labelled as an internal scorecard.

## 6. Figures and discrepancies

Upload 01, 02, 03, 04 and 07 into the deal, then click **Figures** on the deal page.

**Expect:**
- About 75 figures, all **Pending**, grouped by metric.
- Each figure shows its period and basis, the value in $m and as written ("-600000
  (thousands)"), its label and a source link. `p.3` opens the PDF page; workbook figures show
  `P&L!D5`.
- The **Discrepancies** tab lists **5**:
  - revenue FY2024: audited 1,000 vs CIM 1,050;
  - EBITDA FY2024: audited 220 (calculated) vs workbook 210;
  - EBITDA FY2023: audited 196 vs workbook 181;
  - gross profit FY2024: audited 400 vs CIM 440;
  - adjusted EBITDA FY2024: CIM 265 vs management schedule 273.
- Workbook revenue (1,000,000 in thousands) is **not** flagged against the audited 1,000
  (millions).

Then try:
- **Correct** the CIM's FY2024 revenue to `1000` with a reason. The revenue discrepancy
  disappears; the figure shows "was 1,050 → 1000" and its history keeps the original.
- **Reject** the workbook's FY2024 EBITDA with a reason. That discrepancy disappears.
- **Resolve** the adjusted EBITDA discrepancy ("Second figure stands", note: "Schedule adds
  consulting costs"). It stays resolved when you click **Compare again**.

## 7. Other checks

- **Classification override:** `PUT /documents/{id}/classification` on file 06 with
  `{"document_type": "customer_data"}`. The method becomes `analyst` and is kept on reprocessing.
- **Jump to:** press Ctrl K and type `kes` to find the deal and its documents.
- **Organizations:** register a second user, add them to your organization in `/docs`
  (`POST /organizations/{id}/members`), then add them to the deal. Before that, a user outside
  the organization cannot be added to the deal.
- **Isolation:** a user in another organization gets 404 for every Kestrel document and the
  deal itself.
