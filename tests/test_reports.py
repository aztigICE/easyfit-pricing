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
