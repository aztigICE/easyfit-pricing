"""Excel workbook builder for EasyFit Pricing (pure ``openpyxl``).

Takes plain, already-sorted rows prepared by the API and lays them out on
three sheets: ``Price list``, ``Price history`` and ``Price outlook``.
Item names are always written as text so a name like ``=1+1`` is never
evaluated as a formula.
"""

from __future__ import annotations

from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

PESO = '"₱"#,##0'
PESO_CENTS = '"₱"#,##0.00'
PERCENT = "0%"
DATE_FMT = "ddd d mmm yyyy"
SHORT_DATE_FMT = "ddd d mmm"

INK = "101828"                                          # design-system ink
HEADER_FILL = PatternFill("solid", fgColor="F2F4F7")   # design-system grey 100
MARKDOWN_FILL = PatternFill("solid", fgColor="FEE4E2")  # red tint, markdowns only (a step darker than Red 50 so it prints)
TITLE_FONT = Font(bold=True, size=14, color=INK)
HEADER_FONT = Font(bold=True, color=INK)
MARKDOWN_FONT = Font(bold=True, color="B42318")         # design-system red text
THIN = Side(style="thin", color="D0D5DD")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _text(ws: Worksheet, row: int, col: int, value: str):
    """Write ``value`` as a plain string cell, never a formula."""
    cell = ws.cell(row=row, column=col)
    cell.value = value
    cell.data_type = "s"
    return cell


def _header(ws: Worksheet, row: int, headers: list) -> None:
    for col, value in enumerate(headers, start=1):
        if isinstance(value, date):
            cell = ws.cell(row=row, column=col, value=value)
            cell.number_format = SHORT_DATE_FMT
        else:
            cell = _text(ws, row, col, str(value))
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.border = BOX
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _display_len(value, number_format: str) -> int:
    if value is None:
        return 0
    if isinstance(value, date):
        return 16 if number_format == DATE_FMT else 11
    if isinstance(value, float):
        return len(f"{value:,.2f}") + 2
    if isinstance(value, int):
        return len(f"{value:,}") + 2
    return max(len(line) for line in str(value).splitlines() or [""])


def _autofit(ws: Worksheet, min_width: int = 6, max_width: int = 48) -> None:
    widths: dict[int, int] = {}
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            n = _display_len(cell.value, cell.number_format)
            widths[cell.column] = max(widths.get(cell.column, 0), n)
    for col, n in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(min_width, min(max_width, n + 2))


def _print_setup(ws: Worksheet, title_rows: str) -> None:
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = title_rows
    ws.print_options.gridLines = True


def _title(ws: Worksheet, text: str) -> None:
    cell = _text(ws, 1, 1, text)
    cell.font = TITLE_FONT


def build_workbook(
    report_date: date,
    price_list: list[dict],
    history_days: list[date],
    history_rows: list[dict],
    outlook_days: list[date],
    outlook_rows: list[dict],
) -> Workbook:
    """Build the three-sheet report.

    ``price_list`` rows: ``name, batch_num, arrival_date, start_date, arrival_price,
    initial_inventory, sold, stock_left, suggested_price, price, next_price, next_reason``.
    ``history_rows``: ``name, prices[], markdowns[], sold``.
    ``outlook_rows``: ``name, price, prices[], markdowns[]``.
    Prices are ``int`` or ``None``.
    """
    wb = Workbook()

    # ---- Price list
    ws = wb.active
    ws.title = "Price list"
    _title(ws, f"EasyFit Pricing — price list for {report_date:%a} {report_date.day} {report_date:%b %Y}")
    headers = ["Item", "Batch", "Arrival date", "On sale from", "Arrival price", "Initial inventory",
               "Sold", "Stock left", "Sold %", "Suggested price", f"Price {report_date:%a %d %b}",
               "Next price", "Reason"]
    _header(ws, 2, headers)
    for r, row in enumerate(price_list, start=3):
        _text(ws, r, 1, row["name"])
        ws.cell(r, 2, row["batch_num"])
        ws.cell(r, 3, row["arrival_date"]).number_format = DATE_FMT
        ws.cell(r, 4, row["start_date"]).number_format = DATE_FMT
        ws.cell(r, 5, row["arrival_price"]).number_format = PESO
        ws.cell(r, 6, row["initial_inventory"])
        ws.cell(r, 7, row["sold"])
        ws.cell(r, 8, row["stock_left"])
        ws.cell(r, 9, row["sold"] / row["initial_inventory"]).number_format = PERCENT
        ws.cell(r, 10, row["suggested_price"]).number_format = PESO_CENTS
        price_cell = ws.cell(r, 11, row["price"])
        price_cell.number_format = PESO
        if row["price"] is None:
            _text(ws, r, 11, row.get("status") or "—")
        next_cell = ws.cell(r, 12, row["next_price"])
        next_cell.number_format = PESO
        if row["next_price"] is None:
            _text(ws, r, 12, "—")
        elif row["price"] is not None and row["next_price"] < row["price"]:
            next_cell.fill = MARKDOWN_FILL
            next_cell.font = MARKDOWN_FONT
        _text(ws, r, 13, row["next_reason"])
    ws.freeze_panes = "B3"
    _autofit(ws)
    _print_setup(ws, "2:2")

    # ---- Price history / outlook share a layout
    def grid(title: str, heading: str, days: list[date], rows: list[dict], lead: list[tuple[str, str]],
             tail: list[tuple[str, str]]) -> None:
        ws = wb.create_sheet(title)
        _title(ws, heading)
        _header(ws, 2, ["Item", *[h for h, _ in lead], *days, *[h for h, _ in tail]])
        first_day_col = 2 + len(lead)
        for r, row in enumerate(rows, start=3):
            _text(ws, r, 1, row["name"])
            for i, (_, key) in enumerate(lead):
                c = ws.cell(r, 2 + i, row.get(key))
                c.number_format = PESO
            for i, price in enumerate(row["prices"]):
                c = ws.cell(r, first_day_col + i, price)
                c.number_format = PESO
                if row["markdowns"][i]:
                    c.fill = MARKDOWN_FILL
                    c.font = MARKDOWN_FONT
            for i, (_, key) in enumerate(tail):
                ws.cell(r, first_day_col + len(days) + i, row.get(key))
        ws.freeze_panes = ws.cell(3, first_day_col)
        _autofit(ws)
        _print_setup(ws, "2:2")

    span = lambda days: (f"{days[0]:%a %d %b} – {days[-1]:%a %d %b %Y}" if days else "no selling days")
    grid("Price history", f"Prices over the past month ({span(history_days)}). Red = marked down that day.",
         history_days, history_rows, [], [("Sold", "sold")])
    grid("Price outlook",
         f"Expected prices for the next month ({span(outlook_days)}) if nothing more sells. Red = markdown.",
         outlook_days, outlook_rows, [(f"Price {report_date:%a %d %b}", "price")], [])
    return wb


def workbook_bytes(wb: Workbook) -> bytes:
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
