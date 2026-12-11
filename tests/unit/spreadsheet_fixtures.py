"""Builds realistic deal workbooks for the spreadsheet tests.

openpyxl writes formulas without saved results (unlike Excel). ``inject_cached_values`` adds
them to the sheet XML the way Excel stores them, so both cases ("saved by Excel" and "saved
without calculating") can be tested.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.workbook.defined_name import DefinedName


def inject_cached_values(data: bytes, cached: dict[tuple[int, str], float]) -> bytes:
    """``cached[(sheet_number_from_1, "B7")] = value`` writes a saved result for that formula."""

    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            content = source.read(item.filename)
            match = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", item.filename)
            if match:
                xml = content.decode("utf-8")
                for (sheet, ref), value in cached.items():
                    if sheet != int(match.group(1)):
                        continue
                    xml, count = re.subn(
                        rf'(<c r="{ref}"[^>]*><f>[^<]*</f>)<v\s*/?>(</v>)?',
                        rf"\g<1><v>{value}</v>",
                        xml,
                    )
                    assert count == 1, f"no formula cell {ref} in sheet {sheet}"
                content = xml.encode("utf-8")
            target.writestr(item, content)
    return out.getvalue()


def deal_workbook() -> bytes:
    wb = Workbook()
    pl = wb.active
    pl.title = "P&L"
    pl["A1"] = "ABC Manufacturing - Income Statement"
    pl.merge_cells("A1:D1")
    pl["A2"] = "($ in thousands)"
    pl.append(["", "FY2023A", "FY2024A", "FY2025E"])  # row 3
    pl.append(["Revenue", 22000, 25000, 27000])  # row 4
    pl.append(["Cost of sales", -12000, -13500, -14000])  # row 5
    pl.append(["Gross profit", "=B4+B5", "=C4+C5", "=D4+D5"])  # row 6
    pl.append(["Selling and admin", -4000, -4300, -4500])  # row 7
    pl.append(["Owner compensation", -800, -850, -900])  # row 8
    pl.append(["Total operating expenses", "=SUM(B7:B8)", "=SUM(C7:C8)", "=SUM(D7:D8)"])  # 9
    pl.append(["EBITDA", "=B6+B9", "=C6+C9", "=D6+D9"])  # row 10
    pl.append(["Internal adjustment (do not share)", 150, 175, 200])  # row 11, hidden
    pl.row_dimensions[11].hidden = True
    pl["C10"].comment = Comment("Includes one-off legal costs of 400", "CFO")
    pl["B4"].number_format = "#,##0,"
    pl["A13"] = (
        "Note: FY2024 revenue was restated following the adoption of the new revenue "
        "recognition policy for multi-year service contracts."
    )

    monthly = wb.create_sheet("Monthly")
    monthly.append(["Revenue by month", None, None, None])
    monthly.append(["", datetime(2025, 1, 31), datetime(2025, 2, 28), datetime(2025, 3, 31)])
    monthly.append(["Revenue", 2100, 2050, 2300])
    monthly.append([])
    monthly.append(["Customer", "FY2024 revenue", "Share"])
    monthly.append(["Customer A", 9000, 0.36])
    monthly.append(["Customer B", 6500, 0.26])
    monthly.append(["Other", 9500, 0.38])
    monthly.append(["Total", "=SUM(B6:B8)", "=SUM(C6:C8)"])

    workings = wb.create_sheet("Old workings")
    workings["A1"] = "Superseded EBITDA"
    workings["B1"] = 7100
    workings.sheet_state = "hidden"

    wb.defined_names["Revenue_FY24"] = DefinedName("Revenue_FY24", attr_text="'P&L'!$C$4")

    buffer = io.BytesIO()
    wb.save(buffer)
    # Saved results as Excel would store them. D9 is deliberately stale (the sum of D7:D8 is
    # -5400), and D10 has no saved result at all, as if the file was saved without calculating.
    return inject_cached_values(
        buffer.getvalue(),
        {
            (1, "B6"): 10000, (1, "C6"): 11500, (1, "D6"): 13000,
            (1, "B9"): -4800, (1, "C9"): -5150, (1, "D9"): -5000,
            (1, "B10"): 5200, (1, "C10"): 6350,
            (2, "B9"): 25000, (2, "C9"): 1.0,
        },
    )


def write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path
