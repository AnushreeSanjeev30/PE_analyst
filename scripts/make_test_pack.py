"""Write a test data room for one fictional deal to data/test_pack/.

    python scripts/make_test_pack.py

"Project Kestrel": a buyout of Halden Precision Components, an invented manufacturer. The pack
has one file per supported format and per behaviour worth checking, and the documents disagree
with each other the way real data rooms do. See data/test_pack/TESTING.md for what to upload and
what to expect.

Deliberate inconsistencies, for the reconciliation and QoE phases:
* FY2024 revenue: CIM 1,050 (management figure) vs audited accounts 1,000 ($ millions).
* Adjusted EBITDA add-backs: the CIM lists four (total 45); the standalone management schedule
  lists five (adds 8 of consulting costs, total 53).
* Units: the PDFs report $ millions, the workbook $ thousands, the supplier CSV EUR thousands.
* Charts: the management presentation plots revenue and EBITDA in a native chart (read from
  its embedded data); the lender extract draws a revenue bar chart with printed values, and a
  second one without values (recorded, never measured).
"""

from __future__ import annotations

import csv
import io
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.e2e.pdf_builder import Page, build_pdf  # noqa: E402
from tests.unit.spreadsheet_fixtures import inject_cached_values  # noqa: E402

OUTPUT_DIR = ROOT / "data" / "test_pack"

# ---------------------------------------------------------------------------
# PDFs
# ---------------------------------------------------------------------------


def cim(*, revised: bool = False) -> bytes:
    """Confidential information memorandum. ``revised`` is version 2 (EBITDA restated)."""

    title = Page().text("Project Kestrel", size=18).text(
        "Confidential Information Memorandum", size=14
    ).paragraph([
        "Halden Precision Components Ltd",
        "Prepared by the sell-side adviser for prospective acquirers. Strictly private and",
        "confidential. Version 2, revised following management review." if revised
        else "confidential. March 2026.",
    ])
    highlights = Page().text("Investment highlights", size=12).paragraph([
        "Halden designs and machines precision valve and sensor housings for industrial",
        "automation customers in Europe and North America.",
        "Market overview: industry demand for automation components grew 7% in 2025.",
        "Competition is fragmented; Halden is one of four specialist suppliers of scale.",
        "Management expects revenue of 1,140 in FY2025 as two new contracts ramp up.",
        "Management strategy focuses on pricing discipline and a second machining cell.",
    ])
    financials = Page().text("Historical financial performance ($ in millions)", size=12).table(
        [
            ["", "FY2023A", "FY2024A", "FY2025E"],
            ["Revenue", "905", "1,050", "1,140"],
            ["Gross profit", "362", "440", "479"],
            ["EBITDA", "196", "220" if not revised else "214", "246"],
            ["Capital expenditure", "(35)", "(40)", "(48)"],
        ],
        columns=(50, 260, 350, 440, 530),
    )
    bridge = Page().text("Adjusted EBITDA reconciliation FY2024 ($ in millions)", size=12).table(
        [
            ["Item", "Amount"],
            ["Reported EBITDA", "220" if not revised else "214"],
            ["Owner compensation normalisation", "18"],
            ["One-off legal costs (customer dispute)", "12"],
            ["Restructuring of the Leeds site", "9"],
            ["Related-party rent adjustment", "6"],
            ["Adjusted EBITDA", "265" if not revised else "259"],
        ],
        columns=(50, 330, 440),
    ).paragraph([
        "Adjustments are management's view and have not been verified by an independent",
        "accountant.",
    ])
    customers = Page().text("Customers", size=12).paragraph([
        "The two largest customers accounted for 38% of FY2024 revenue (Customer A 23%,",
        "Customer B 15%). Both relationships exceed ten years.",
    ])
    risks = Page().text("Risk Factors", size=12).paragraph([
        "The loss of either of our two largest customers could materially reduce revenue.",
        "A dispute with a former customer may result in further legal costs in 2026.",
        "Our Leeds site is leased from an entity controlled by the founder, and the rent may",
        "not reflect market terms.",
        "Higher steel prices could adversely affect gross margin if they cannot be passed on.",
    ])
    return build_pdf([title, highlights, financials, bridge, customers, risks])


def audited_accounts() -> bytes:
    """Audited statements in the layout the existing analysis reads (current year first)."""

    overview = Page().text("Halden Precision Components Ltd", size=14).paragraph([
        "Annual financial statements for the year ended 31 December 2024.",
    ])
    auditor = Page().text("Independent auditor's report", size=12).paragraph([
        "To the members of Halden Precision Components Ltd.",
        "In our opinion the financial statements present fairly, in all material respects,",
        "the financial position of the company at 31 December 2024 and its results for the",
        "year then ended.",
    ])
    header = ["", "2024", "2023"]
    income = Page().text("Statements of Operations (in millions)", size=12).table([
        header,
        ["Total revenues", "1,000", "905"],
        ["Cost of revenue", "600", "543"],
        ["Operating income", "150", "128"],
        ["Interest expense", "(20)", "(22)"],
        ["Net income", "100", "80"],
    ])
    balance = Page().text("Balance Sheets (in millions)", size=12).table([
        header,
        ["Inventories", "50", "46"],
        ["Total current assets", "200", "182"],
        ["Total assets", "1,000", "910"],
        ["Total current liabilities", "180", "171"],
        ["Long-term debt", "200", "215"],
        ["Total stockholders' equity", "400", "352"],
    ])
    cash = Page().text("Statement of Cash Flows (in millions)", size=12).table([
        header,
        ["Depreciation and amortization", "70", "68"],
        ["Net cash provided by operating activities", "140", "118"],
        ["Purchases of property and equipment", "(40)", "(35)"],
    ])
    notes = Page().text("Notes to the Financial Statements", size=12).paragraph([
        "Note 1. Revenue is recognised when control of the goods passes to the customer.",
        "Note 2. The term loan matures in 2029. The company was within its financial",
        "covenants throughout 2024.",
        "Note 3. The Leeds site is leased from a company controlled by the founder at an",
        "annual rent of 4.",
        "Note 4. Legal costs of 12 relate to a dispute with a former customer.",
    ])
    return build_pdf([overview, auditor, income, balance, cash, notes])


def management_bridge() -> bytes:
    page = Page().text("Adjusted EBITDA Reconciliation FY2024", size=14).text(
        "Prepared by management, May 2026 ($ in millions)", size=10
    ).table(
        [
            ["Item", "Amount"],
            ["Reported EBITDA", "220"],
            ["Owner compensation normalisation", "18"],
            ["One-off legal costs (customer dispute)", "12"],
            ["Restructuring of the Leeds site", "9"],
            ["Related-party rent adjustment", "6"],
            ["Strategy consulting (non-recurring)", "8"],
            ["Adjusted EBITDA", "273"],
        ],
        columns=(50, 330, 440),
    ).paragraph([
        "Note: the consulting add-back was not included in the CIM.",
    ])
    return build_pdf([page])


# ---------------------------------------------------------------------------
# Spreadsheets and CSV
# ---------------------------------------------------------------------------


def financials_workbook() -> bytes:
    """A management workbook in $ thousands, with the traps a real one has."""

    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.workbook.defined_name import DefinedName

    wb = Workbook()
    pl = wb.active
    pl.title = "P&L"
    pl["A1"] = "Halden Precision Components - Income Statement"
    pl.merge_cells("A1:E1")
    pl["A2"] = "($ in thousands)"
    pl.append(["", "FY2022A", "FY2023A", "FY2024A", "FY2025B"])  # row 3
    pl.append(["Revenue", 840_000, 905_000, 1_000_000, 1_140_000])  # 4
    pl.append(["Cost of sales", -512_000, -543_000, -600_000, -661_000])  # 5
    pl.append(["Gross profit", "=B4+B5", "=C4+C5", "=D4+D5", "=E4+E5"])  # 6
    pl.append(["Selling and admin", -150_000, -164_000, -176_000, -185_000])  # 7
    pl.append(["Owner compensation", -16_000, -17_000, -18_000, -18_000])  # 8
    pl.append(  # row 9
        ["Total operating expenses", "=SUM(B7:B8)", "=SUM(C7:C8)", "=SUM(D7:D8)", "=SUM(E7:E8)"]
    )
    pl.append(["EBITDA", "=B6+B9", "=C6+C9", "=D6+D9", "=E6+E9"])  # 10
    pl.append(["Internal adjustment (do not circulate)", 4_000, 5_000, 6_000, 6_000])  # 11
    pl.row_dimensions[11].hidden = True
    pl["D10"].comment = Comment("Includes one-off legal costs of 12,000", "CFO")
    pl["D4"].number_format = "#,##0,"  # shows 1,000 while storing 1,000,000
    pl["A13"] = (
        "Note: FY2024 revenue in this workbook agrees to the audited accounts; the CIM figure "
        "of 1,050 includes a contract signed in January 2025."
    )

    monthly = wb.create_sheet("Monthly FY2025")
    monthly.append(["Revenue by month ($ in thousands)", None, None, None])
    monthly.append(["", datetime(2025, 1, 31), datetime(2025, 2, 28), datetime(2025, 3, 31)])
    monthly.append(["Revenue", 88_000, 91_500, 97_200])

    workings = wb.create_sheet("Old workings")
    workings["A1"] = "Superseded EBITDA FY2024"
    workings["B1"] = 231_000
    workings.sheet_state = "hidden"

    wb.defined_names["Revenue_FY24"] = DefinedName("Revenue_FY24", attr_text="'P&L'!$D$4")

    buffer = io.BytesIO()
    wb.save(buffer)
    cached = {
        (1, "B6"): 328000, (1, "C6"): 362000, (1, "D6"): 400000, (1, "E6"): 479000,
        (1, "B9"): -166000, (1, "C9"): -181000,
        # D9 is stale: the sum of D7:D8 is -194,000, but the file saved -190,000.
        (1, "D9"): -190000, (1, "E9"): -203000,
        (1, "B10"): 162000, (1, "C10"): 181000, (1, "D10"): 210000,
        # E10 is left without a saved result: the file was saved without calculating it.
    }
    return inject_cached_values(buffer.getvalue(), cached)


def legacy_budget_xls() -> bytes:
    import xlwt

    book = xlwt.Workbook()
    sheet = book.add_sheet("Budget")
    sheet.write(0, 0, "FY2025 budget ($ in millions)")
    for col, header in enumerate(["", "Budget 2025", "FY2024"]):
        sheet.write(1, col, header)
    rows = [("Revenue", 1140, 1000), ("EBITDA", 246, 220), ("Capital expenditure", -48, -40)]
    for r, (label, budget, actual) in enumerate(rows, start=2):
        sheet.write(r, 0, label)
        sheet.write(r, 1, budget)
        sheet.write(r, 2, actual)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def customers_csv() -> bytes:
    rows = [
        ["Customer", "FY2024 revenue ($000)", "Share of revenue"],
        ["Customer A", "230,000", "23%"],
        ["Customer B", "150,000", "15%"],
        ["Customer C", "62,000", "6.2%"],
        ["Customer D", "48,000", "4.8%"],
        ["All other customers", "510,000", "51%"],
        ["Total", "1,000,000", "100%"],
    ]
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().encode("utf-8")


def supplier_spend_csv() -> bytes:
    """European convention: semicolons and decimal commas, EUR thousands."""

    lines = [
        "Lieferant;Ausgaben 2024;Anteil",
        "EUR in thousands;;",
        "Stahlwerk Nord GmbH;41.250,50;38,2",
        "Präzisionsguss AG;27.900,00;25,8",
        "Other suppliers;38.849,50;36,0",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8-sig")


# ---------------------------------------------------------------------------
# Images and scans (read by OCR; Tesseract must be installed on the server)
# ---------------------------------------------------------------------------


def _render(lines: list[tuple[str, str, str]], title: list[str], size: tuple[int, int]) -> object:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", size, 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=38)
    y = 60
    for line in title:
        draw.text((80, y), line, font=font, fill=0)
        y += 58
    y += 50
    for label, a, b in lines:
        draw.text((80, y), label, font=font, fill=0)
        for text, right in ((a, size[0] - 520), (b, size[0] - 120)):
            width = draw.textlength(text, font=font)
            draw.text((right - width, y), text, font=font, fill=0)
        y += 80
    return image


def debt_schedule_png() -> bytes:
    image = _render(
        [
            ("", "FY2024", "FY2023"),
            ("Term loan", "180", "195"),
            ("Revolving credit facility", "20", "20"),
            ("Total debt", "200", "215"),
            ("Interest expense", "(20)", "(22)"),
        ],
        ["Halden Precision Components", "Debt schedule ($ in millions)"],
        (1800, 820),
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")  # type: ignore[attr-defined]
    return buffer.getvalue()


def scanned_covenant_letter_pdf() -> bytes:
    """An image-only PDF, as a scanner produces: no text layer at all."""

    image = _render(
        [
            ("", "Required", "Actual"),
            ("Net leverage (x)", "3.50", "1.95"),
            ("Interest cover (x)", "3.00", "7.50"),
        ],
        [
            "Lender compliance certificate",
            "Halden Precision Components - 31 December 2024",
            "The company was in compliance with all covenants.",
        ],
        (1700, 1100),
    )
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PDF", resolution=200)  # type: ignore[attr-defined]
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Presentations and charts
# ---------------------------------------------------------------------------


def management_presentation() -> bytes:
    """A management deck: a native chart, a KPI table, speaker notes and a picture."""

    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    deck = Presentation()
    title = deck.slides.add_slide(deck.slide_layouts[0])
    title.shapes.title.text = "Halden Precision Components"
    title.placeholders[1].text = "Management presentation, Project Kestrel, April 2026"

    performance = deck.slides.add_slide(deck.slide_layouts[5])
    performance.shapes.title.text = "Financial performance ($ in millions)"
    data = CategoryChartData()
    data.categories = ["FY2022", "FY2023", "FY2024", "FY2025E"]
    data.add_series("Revenue", (840, 905, 1050, 1140))
    data.add_series("EBITDA", (162, 196, 220, 246))
    performance.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.8), Inches(1.6), Inches(8.4), Inches(4.6), data
    )
    performance.notes_slide.notes_text_frame.text = (
        "FY2024 revenue includes the contract signed in January 2025, as in the CIM."
    )

    kpis = deck.slides.add_slide(deck.slide_layouts[5])
    kpis.shapes.title.text = "Profitability ($ in millions)"
    rows = [
        ["", "FY2023", "FY2024"],
        ["Gross profit", "362", "440"],
        ["Capital expenditure", "(35)", "(40)"],
    ]
    table = kpis.shapes.add_table(3, 3, Inches(1), Inches(1.8), Inches(7), Inches(1.6)).table
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            table.cell(r, c).text = text

    from PIL import Image

    picture = io.BytesIO()
    Image.new("RGB", (400, 240), (122, 31, 43)).save(picture, format="PNG")
    picture.seek(0)
    site = deck.slides.add_slide(deck.slide_layouts[5])
    site.shapes.title.text = "The Leeds site"
    site.shapes.add_picture(picture, Inches(1), Inches(1.8), Inches(5))

    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def lender_extract_pdf() -> bytes:
    """Two bar charts drawn as shapes: one prints its values, one does not."""

    labelled = Page().text("Lender presentation extract", size=14).text(
        "Revenue ($ in millions)", size=12
    ).bar_chart(["FY2022", "FY2023", "FY2024"], [840, 905, 1000])
    unlabelled = Page().text("Order backlog ($ in millions)", size=12).bar_chart(
        ["FY2022", "FY2023", "FY2024"], [310, 340, 365], labels=False
    )
    return build_pdf([labelled, unlabelled])


def renamed_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "This is a zip archive renamed to .pdf.")
    return buffer.getvalue()


FILES = {
    "01_Project_Kestrel_CIM.pdf": lambda: cim(),
    "02_Halden_Audited_Accounts_FY2024.pdf": audited_accounts,
    "03_Management_Adjusted_EBITDA_Bridge.pdf": management_bridge,
    "04_Halden_Financials_2022_2025.xlsx": financials_workbook,
    "05_Top_Customers_FY2024.csv": customers_csv,
    "06_Supplier_Spend_EU.csv": supplier_spend_csv,
    "07_Halden_Budget_Legacy.xls": legacy_budget_xls,
    "08_Scanned_Covenant_Certificate.pdf": scanned_covenant_letter_pdf,
    "09_Photo_of_Debt_Schedule.png": debt_schedule_png,
    "11_Renamed_Zip_Not_A_PDF.pdf": renamed_zip,
    "12_Project_Kestrel_CIM_v2.pdf": lambda: cim(revised=True),
    "13_Management_Presentation.pptx": management_presentation,
    "14_Lender_Presentation_Charts.pdf": lender_extract_pdf,
}


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, build in FILES.items():
        (OUTPUT_DIR / name).write_bytes(build())
        print(f"wrote {OUTPUT_DIR / name}")
    # A byte-identical copy under another name, for duplicate detection.
    duplicate = OUTPUT_DIR / "10_Copy_of_CIM.pdf"
    shutil.copyfile(OUTPUT_DIR / "01_Project_Kestrel_CIM.pdf", duplicate)
    print(f"wrote {duplicate}")


if __name__ == "__main__":
    main()
