from datetime import date
from io import BytesIO

from openpyxl import load_workbook

import reports

RD = date(2026, 11, 2)
DAYS = [date(2026, 11, 2), date(2026, 11, 3)]


def build():
    price_list = [{
        "name": "=1+1", "batch_num": 1, "arrival_date": RD, "start_date": RD, "arrival_price": 375,
        "initial_inventory": 231, "sold": 139, "stock_left": 92, "suggested_price": 149.35,
        "price": 350, "next_price": 325, "next_reason": "Suggested ₱25+ below", "status": None,
    }, {
        "name": "Sold Tee", "batch_num": 2, "arrival_date": RD, "start_date": RD, "arrival_price": 100,
        "initial_inventory": 5, "sold": 5, "stock_left": 0, "suggested_price": 0.0,
        "price": None, "next_price": None, "next_reason": "Sold out", "status": "Sold out",
    }]
    history = [{"name": "=1+1", "prices": [375, 350], "markdowns": [False, True], "sold": 139},
               {"name": "Sold Tee", "prices": [100, None], "markdowns": [False, False], "sold": 5}]
    outlook = [{"name": "=1+1", "price": 350, "prices": [325, 325], "markdowns": [True, False]},
               {"name": "Sold Tee", "price": None, "prices": [None, None], "markdowns": [False, False]}]
    wb = reports.build_workbook(RD, price_list, DAYS, history, DAYS, outlook)
    return load_workbook(BytesIO(reports.workbook_bytes(wb)))


def test_three_sheets_in_order():
    assert build().sheetnames == ["Price list", "Price history", "Price outlook"]


def test_formula_like_names_stay_text_on_every_sheet():
    wb = build()
    for ws in wb.worksheets:
        cell = ws.cell(3, 1)
        assert cell.value == "=1+1"
        assert cell.data_type == "s"


def test_currency_formats():
    ws = build()["Price list"]
    assert ws.cell(3, 5).number_format == reports.PESO
    assert ws.cell(3, 10).number_format == reports.PESO_CENTS
    assert ws.cell(3, 10).value == 149.35
    assert ws.cell(3, 11).number_format == reports.PESO
    assert reports.PESO == '"₱"#,##0' and reports.PESO_CENTS == '"₱"#,##0.00'
    hist = build()["Price history"]
    assert hist.cell(3, 2).number_format == reports.PESO


def test_frozen_panes_and_print_setup():
    wb = build()
    assert wb["Price list"].freeze_panes == "B3"
    assert wb["Price history"].freeze_panes == "B3"
    assert wb["Price outlook"].freeze_panes == "C3"
    for ws in wb.worksheets:
        assert ws.page_setup.orientation == "landscape"
        assert ws.page_setup.fitToWidth == 1
        assert ws.page_setup.fitToHeight == 0
        assert ws.sheet_properties.pageSetUpPr.fitToPage is True


def test_markdowns_highlighted_and_unpriced_text():
    wb = build()
    ws = wb["Price list"]
    assert ws.cell(3, 12).fill.fgColor.rgb.endswith("FEE4E2")
    assert ws.cell(4, 11).value == "Sold out"
    hist = wb["Price history"]
    assert hist.cell(3, 3).fill.fgColor.rgb.endswith("FEE4E2")
    assert hist.cell(3, 2).fill.fgColor.rgb in (None, "00000000")
    assert hist.cell(4, 3).value is None
    assert hist.cell(3, 4).value == 139  # Sold column after the days


def test_autofit_column_widths():
    ws = build()["Price list"]
    assert ws.column_dimensions["M"].width >= len("Suggested ₱25+ below")
    assert ws.column_dimensions["A"].width >= 8


# ---------------------------------------------------------------- inventory sheets

def _arrival(**over):
    row = {"batch_num": 1, "start_date": date(2026, 10, 7), "end_date": RD, "initial_inventory": 231,
           "stock_left": 92, "sold": 139, "sold_pct": 139 * 100 / 231, "high_sales": True, "price": 150,
           "last_price": 150, "days": 27, "suggested_price": 149.35, "cost": 48, "bale_name": "Wh (75B) Cargo Pants",
           "active": True, "upcoming": False}
    return {**row, **over}


ENDED = dict(start_date=date(2024, 12, 30), end_date=date(2025, 1, 17), stock_left=0, sold=231, sold_pct=100.0,
             price=None, last_price=25, days=19, suggested_price=None, cost=None, bale_name=None, active=False)
SLOW = dict(stock_left=171, sold=60, sold_pct=60 * 100 / 231, high_sales=False)


def inventory():
    return [
        {"name": "=1+1", "rows": [_arrival(**ENDED), _arrival(batch_num=2, cost=0, bale_name="=2+2")]},
        {"name": "Bra", "rows": [_arrival(**ENDED)]},
        {"name": "Caps", "rows": [_arrival(**SLOW)]},
    ]


def build_inventory(items=None):
    wb = reports.build_workbook(RD, [], DAYS, [], DAYS, [], inventory() if items is None else items)
    return load_workbook(BytesIO(reports.workbook_bytes(wb)))


def _fill(cell):
    return cell.fill.fgColor.rgb[-6:] if cell.fill.fill_type else None


def test_inventory_sheets_come_after_the_existing_three():
    assert build_inventory().sheetnames == ["Price list", "Price history", "Price outlook",
                                            "Inventory & sales", "Arrival history"]


def test_summary_sheet_keeps_the_sheet_layout_and_colours():
    ws = build_inventory()["Inventory & sales"]
    assert ws["A1"].value == "INVENTORY & SALES ANALYSIS" and ws["A2"].value == "AS OF"
    assert ws["B2"].value.date() == RD and _fill(ws["B2"]) == "FFFF00" and ws["A2"].font.color.rgb[-6:] == "FF0000"
    assert ws["D3"].value == "ENDING INV." and "D3:E3" in [str(r) for r in ws.merged_cells.ranges]
    assert ws["H3"].value == "SALES %" and _fill(ws["H3"]) == "B5E6A2"
    active, grey, slow = 5, 6, 7
    assert [ws.cell(r, 2).value for r in (active, grey, slow)] == ["=1+1", "Bra", "Caps"]
    assert [ws.cell(r, 1).value for r in (active, grey, slow)] == [1, 2, 3]
    assert {_fill(ws.cell(active, c)) for c in range(1, 8)} == {"61CBF3"}
    assert [_fill(ws.cell(active, c)) for c in (8, 9, 10, 11, 12)] == ["FFC7CE", "61CBF3", "FFFF00", "FFFF00", "FFFF00"]
    assert _fill(ws.cell(slow, 8)) == "61CBF3"
    # Grey across the whole row; only the sales % cell keeps its pink, as in the owner's sheet.
    assert {_fill(ws.cell(grey, c)) for c in range(1, 13) if c != 8} == {"A6A6A6"}
    assert _fill(ws.cell(grey, 8)) == "FFC7CE"
    assert ws.cell(active, 10).value == 149.35 and ws.cell(active, 10).font.color.rgb[-6:] == "FF0000"
    assert ws.cell(active, 8).border.left.style == "dotted"
    assert ws.freeze_panes == "C5"


def test_history_sheet_keeps_the_sheet_layout_and_colours():
    ws = build_inventory()["Arrival history"]
    assert ws["A1"].value == "HISTORY" and ws["A1"].font.u == "single" and ws["A1"].font.color.rgb[-6:] == "FF0000"
    assert ws["A2"].value == "BEG. INV." and ws["C2"].value == "ENDING INV." and _fill(ws["G2"]) == "B5E6A2"
    assert ws["A4"].value == "=1+1" and ws["A4"].data_type == "s"
    ended, current = 5, 6
    assert ws.cell(ended, 1).value.date() == date(2024, 12, 30) and ws.cell(ended, 3).value.date() == date(2025, 1, 17)
    assert {_fill(ws.cell(ended, c)) for c in (1, 2, 3, 4, 5, 6, 8, 9)} == {"A6C9EC"}
    assert _fill(ws.cell(ended, 7)) == "FFC7CE"
    assert [_fill(ws.cell(ended, c)) for c in (10, 11)] == [None, None]
    assert [_fill(ws.cell(current, c)) for c in (10, 11)] == ["FFFF00", "FFFF00"]
    assert ws.cell(ended, 6).value == 25  # last price it sold at
    assert ws.cell(ended, 1).border.left.style == "thin"
    assert ws["A8"].value == "Bra"  # a blank row between items
    assert ws.freeze_panes == "A4"


def test_inventory_blanks_zeroes_and_formula_like_text():
    wb = build_inventory()
    ws = wb["Arrival history"]
    assert (ws["J5"].value, ws["K5"].value) == (None, None)       # not entered stays empty
    assert ws["J6"].value == 0 and ws["J6"].number_format == "#,##0"  # a typed 0 shows as 0
    assert ws["K6"].value == "=2+2" and ws["K6"].data_type == "s"
    assert ws["I5"].value == 0 and '"-"' in ws["I5"].number_format    # sold out prints "-"
    assert ws["A5"].number_format == "d-mmm-yy" and ws["A6"].number_format == "d-mmm"
    summary = wb["Inventory & sales"]
    assert summary["B5"].value == "=1+1" and summary["B5"].data_type == "s"
    assert summary["L5"].value == "=2+2" and summary["L5"].data_type == "s" and summary["K5"].value == 0


def test_dates_outside_the_report_year_show_their_year():
    rows = [_arrival(start_date=date(2025, 12, 29), end_date=date(2026, 1, 9)),
            _arrival(start_date=date(2027, 1, 4), end_date=date(2027, 1, 4), upcoming=True)]
    ws = build_inventory([{"name": "Tee", "rows": rows}])["Arrival history"]
    assert [ws[c].number_format for c in ("A5", "C5", "A6")] == ["d-mmm-yy", "d-mmm", "d-mmm-yy"]


def test_inventory_sheets_print_one_page_wide_without_splitting_items():
    many = [{"name": f"Item {i}", "rows": [_arrival(batch_num=n + 1) for n in range(7)]} for i in range(20)]
    wb = build_inventory(many)
    for name, rows in (("Inventory & sales", "$1:$4"), ("Arrival history", "$1:$3")):
        ws = wb[name]
        assert ws.page_setup.orientation == "landscape" and ws.page_setup.fitToWidth == 1 and ws.page_setup.fitToHeight == 0
        assert ws.print_title_rows == rows and not ws.print_options.gridLines
    ws = wb["Arrival history"]
    breaks = [b.id for b in ws.row_breaks.brk]
    assert breaks
    for row in breaks:
        assert str(ws.cell(row + 1, 1).value).startswith("Item ")  # every page starts with an item's name


def test_inventory_sheets_with_nothing_to_show():
    wb = build_inventory([])
    assert wb["Inventory & sales"].max_row == 4 and wb["Arrival history"].max_row == 3
