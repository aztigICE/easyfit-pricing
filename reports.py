"""Excel workbook builder for EasyFit Pricing (pure ``openpyxl``).

Takes plain, already-sorted rows prepared by the API and lays them out on
five sheets: ``Price list``, ``Price history``, ``Price outlook``,
``Inventory & sales`` and ``Arrival history``. The last two keep the layout
and colours of the shop's own spreadsheet.
Item names are always written as text so a name like ``=1+1`` is never
evaluated as a formula.
"""

from __future__ import annotations

from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break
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


# --------------------------------------------------------------------------
# Inventory & sales / Arrival history: the shop's own spreadsheet look
# --------------------------------------------------------------------------

ACTIVE_FILL = PatternFill("solid", fgColor="61CBF3")
INACTIVE_FILL = PatternFill("solid", fgColor="A6A6A6")
HISTORY_FILL = PatternFill("solid", fgColor="A6C9EC")
YELLOW_FILL = PatternFill("solid", fgColor="FFFF00")
HIGH_SALES_FILL = PatternFill("solid", fgColor="FFC7CE")
SALES_HEADER_FILL = PatternFill("solid", fgColor="B5E6A2")

RED_BOLD = Font(bold=True, color="FF0000")
RED_LABEL = Font(bold=True, underline="single", color="FF0000")
SMALL = Font(size=10)

BLACK = Side(style="thin", color="000000")
DOTTED = Side(style="dotted", color="000000")
BLACK_BOX = Border(left=BLACK, right=BLACK, top=BLACK, bottom=BLACK)
BLACK_SIDES = Border(left=BLACK, right=BLACK)
SALES_BORDER = Border(left=DOTTED, right=BLACK, top=DOTTED, bottom=DOTTED)

CENTER = Alignment(horizontal="center", vertical="center")
CENTER_WRAP = Alignment(horizontal="center", vertical="center", wrap_text=True)
CENTER_LOW = Alignment(horizontal="center", vertical="bottom", wrap_text=True)
LEFT_WRAP = Alignment(horizontal="left", vertical="center", wrap_text=True)
LEFT_INDENT = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
RIGHT = Alignment(horizontal="right", vertical="center")

AMOUNT = '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)'  # zero prints as "-"
PIECES = "#,##0"
COST_CENTS = "#,##0.00"
SALES_PERCENT = "0.00"
DAY_MONTH = "d-mmm"
DAY_MONTH_YEAR = "d-mmm-yy"

HISTORY_ROWS_PER_PAGE = 36  # body rows that fit on a landscape A4 page
BALE_CHARS_PER_LINE = 46


def _styled(ws: Worksheet, row: int, col: int, value, fill=None, font=None, border=None, align=CENTER, fmt=None):
    if isinstance(value, str):
        cell = _text(ws, row, col, value)
        if value.startswith("="):
            cell.quotePrefix = True  # stays text even if the cell is edited in Excel
    else:
        cell = ws.cell(row=row, column=col, value=value)
    if fill is not None:
        cell.fill = fill
    if font is not None:
        cell.font = font
    if border is not None:
        cell.border = border
    cell.alignment = align
    if fmt is not None:
        cell.number_format = fmt
    return cell


def _day_format(day: date, as_of: date) -> str:
    """``16-Aug`` as in the shop's sheet, plus the year when it isn't the report's own year."""
    return DAY_MONTH if day.year == as_of.year else DAY_MONTH_YEAR


def _sheet_headers(ws: Worksheet, row: int, col: int, border: Border) -> None:
    """Sales TO-DATE … BALE, each spanning the two header rows."""
    headers = [("Sales TO-DATE", None, None, CENTER_WRAP), ("CURRENT PRICE", None, None, CENTER_WRAP),
               ("SALES %", SALES_HEADER_FILL, None, CENTER_LOW), ("# of days from NEW ARRIVAL", None, SMALL, CENTER_LOW),
               ("SUGGESTED PRICE", None, SMALL, CENTER_LOW), ("COST", None, SMALL, CENTER_LOW),
               ("BALE", None, SMALL, CENTER_LOW)]
    for c, (text, fill, font, align) in enumerate(headers, start=col):
        _styled(ws, row, c, text, fill, font, border, align)
        ws.cell(row + 1, c).border = border
        ws.merge_cells(start_row=row, end_row=row + 1, start_column=c, end_column=c)


def _sheet_print_setup(ws: Worksheet, title_rows: str, widths: list[float]) -> None:
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    _print_setup(ws, title_rows)
    ws.print_options.gridLines = False
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    margins = ws.page_margins
    margins.left = margins.right = 0.4
    margins.top = margins.bottom = 0.5
    margins.header = margins.footer = 0.25
    ws.oddFooter.center.text = "Page &P of &N"


def _summary_sheet(wb: Workbook, as_of: date, items: list[dict]) -> None:
    ws = wb.create_sheet("Inventory & sales")
    _styled(ws, 1, 1, "INVENTORY & SALES ANALYSIS", font=Font(bold=True), align=Alignment(vertical="center"))
    _styled(ws, 2, 1, "AS OF", font=RED_LABEL, align=Alignment(vertical="center"))
    _styled(ws, 2, 2, as_of, YELLOW_FILL, Font(bold=True), BLACK_BOX, CENTER, DAY_MONTH_YEAR)

    _styled(ws, 4, 1, "No.")
    _styled(ws, 4, 2, "PRODUCT")
    _styled(ws, 3, 3, "INV.", border=BLACK_BOX)
    _styled(ws, 4, 3, "Pcs", border=BLACK_SIDES)
    _styled(ws, 3, 4, "ENDING INV.", border=BLACK_BOX)
    ws.cell(3, 5).border = BLACK_BOX
    ws.merge_cells("D3:E3")
    _styled(ws, 4, 4, "Date", border=BLACK_SIDES)
    _styled(ws, 4, 5, "Pcs", border=BLACK_SIDES)
    _sheet_headers(ws, 3, 6, Border(left=BLACK, right=BLACK, top=BLACK))
    ws.cell(3, 12).alignment = Alignment(horizontal="left", vertical="bottom")

    for number, item in enumerate(items, start=1):
        r = number + 4
        row = item["rows"][-1]
        base = ACTIVE_FILL if row["active"] else INACTIVE_FILL
        accent = YELLOW_FILL if row["active"] else INACTIVE_FILL
        _styled(ws, r, 1, number, base)
        _styled(ws, r, 2, item["name"], base, align=LEFT_WRAP)
        _styled(ws, r, 3, row["initial_inventory"], base, fmt=PIECES)
        _styled(ws, r, 4, row["end_date"], base, fmt=_day_format(row["end_date"], as_of))
        _styled(ws, r, 5, row["stock_left"], base, fmt=PIECES)
        _styled(ws, r, 6, row["sold"], base, fmt=PIECES)
        _styled(ws, r, 7, row["last_price"], base, align=RIGHT, fmt=AMOUNT)
        _styled(ws, r, 8, row["sold_pct"], HIGH_SALES_FILL if row["high_sales"] else base, border=SALES_BORDER,
                fmt=SALES_PERCENT)
        _styled(ws, r, 9, row["days"], base, fmt=PIECES)
        _styled(ws, r, 10, row["suggested_price"] or 0, accent, RED_BOLD, align=RIGHT, fmt=AMOUNT)
        _styled(ws, r, 11, row["cost"], accent, RED_BOLD, align=RIGHT, fmt=COST_CENTS)
        _styled(ws, r, 12, row["bale_name"], accent, RED_BOLD, align=LEFT_INDENT)
    ws.freeze_panes = "C5"
    _sheet_print_setup(ws, "1:4", [6, 34, 10.5, 10.5, 10.5, 11, 11.5, 11, 12.5, 12, 12, 44])


def _history_sheet(wb: Workbook, as_of: date, items: list[dict]) -> None:
    ws = wb.create_sheet("Arrival history")
    _styled(ws, 1, 1, "HISTORY", font=RED_LABEL, align=Alignment(vertical="center"))
    for col, text in ((1, "BEG. INV."), (3, "ENDING INV.")):
        _styled(ws, 2, col, text, border=BLACK_BOX)
        ws.cell(2, col + 1).border = BLACK_BOX
        ws.merge_cells(start_row=2, end_row=2, start_column=col, end_column=col + 1)
        _styled(ws, 3, col, "Date", border=BLACK_BOX)
        _styled(ws, 3, col + 1, "Pcs", border=BLACK_BOX)
    _sheet_headers(ws, 2, 5, BLACK_BOX)

    r, used = 4, 0
    for item in items:
        # Name row, arrivals (a long bale takes two lines) and the blank row after them.
        height = 2 + sum(2 if len(row["bale_name"] or "") > BALE_CHARS_PER_LINE else 1 for row in item["rows"])
        if used and used + height > HISTORY_ROWS_PER_PAGE:
            ws.row_breaks.append(Break(id=r - 1))
            used = 0
        used += height
        _styled(ws, r, 1, item["name"], font=RED_LABEL, align=Alignment(vertical="center"))
        r += 1
        for row in item["rows"]:
            recorded = YELLOW_FILL if row["cost"] is not None or row["bale_name"] is not None else None
            cells = [
                (row["start_date"], HISTORY_FILL, None, CENTER, _day_format(row["start_date"], as_of)),
                (row["initial_inventory"], HISTORY_FILL, None, CENTER, PIECES),
                (row["end_date"], HISTORY_FILL, None, CENTER, _day_format(row["end_date"], as_of)),
                (row["stock_left"], HISTORY_FILL, None, CENTER, PIECES),
                (row["sold"], HISTORY_FILL, None, CENTER, PIECES),
                (row["last_price"], HISTORY_FILL, None, RIGHT, AMOUNT),
                (row["sold_pct"], HIGH_SALES_FILL if row["high_sales"] else HISTORY_FILL, None, CENTER, SALES_PERCENT),
                (row["days"], HISTORY_FILL, None, CENTER, PIECES),
                (row["suggested_price"] or 0, HISTORY_FILL, RED_BOLD, RIGHT, AMOUNT),
                (row["cost"], recorded, None, CENTER, PIECES),
                (row["bale_name"], recorded, None, CENTER_WRAP, None),
            ]
            for col, (value, fill, font, align, fmt) in enumerate(cells, start=1):
                _styled(ws, r, col, value, fill, font, BLACK_BOX, align, fmt)
            r += 1
        r += 1
    ws.freeze_panes = "A4"
    _sheet_print_setup(ws, "1:3", [11.5, 11.5, 11.5, 10.5, 12, 11.5, 12, 12.5, 12, 11.5, 44])


def build_workbook(
    report_date: date,
    price_list: list[dict],
    history_days: list[date],
    history_rows: list[dict],
    outlook_days: list[date],
    outlook_rows: list[dict],
    inventory: list[dict] | None = None,
) -> Workbook:
    """Build the report: three price sheets, plus two inventory sheets when ``inventory`` is given.

    ``price_list`` rows: ``name, batch_num, arrival_date, start_date, arrival_price,
    initial_inventory, sold, stock_left, suggested_price, price, next_price, next_reason``.
    ``history_rows``: ``name, prices[], markdowns[], sold``.
    ``outlook_rows``: ``name, price, prices[], markdowns[]``.
    ``inventory``: ``name, rows[]`` with each item's arrivals, oldest first (see ``analysis``).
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

    if inventory is not None:
        _summary_sheet(wb, report_date, inventory)
        _history_sheet(wb, report_date, inventory)
    return wb


def workbook_bytes(wb: Workbook) -> bytes:
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
