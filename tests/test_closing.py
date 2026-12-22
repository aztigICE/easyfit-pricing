"""Closing an arrival that still has pieces left, and reopening it."""

import base64
import json
from datetime import date, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook

import pricing
import storage
from api import Api
from storage import ValidationError

MON = date(2026, 11, 2)


def d(offset: int) -> date:
    return MON + timedelta(days=offset)


@pytest.fixture
def api(store, clock):
    return Api(store, today_fn=clock, mode="serve")


def ok(result):
    assert "error" not in result, result
    json.dumps(result)
    return result


def add(api, name, inv, arrival, price, **kw):
    return ok(api.add_arrival(name, inv, arrival.isoformat(), price, **kw))["batch_id"]


def sell(api, batch_id, day, pieces):
    return api.save_daily(day.isoformat(), [{"batch_id": batch_id, "pieces_sold": pieces}])


def batches(store):
    return store.load_items()[0]["batches"]


def inventory(api):
    return ok(api.get_inventory())["rows"][0]


@pytest.fixture
def shop(api, clock):
    """Batch 1 (10 pieces, 4 sold on Monday) with a restock waiting; today is Wednesday."""
    one = add(api, "Tee", 10, MON, 100)
    ok(sell(api, one, MON, 4))
    clock.today = d(2)
    two = add(api, "Tee", 8, d(2), 200)
    return one, two


# ---------------------------------------------------------------- closing

def test_closing_lets_the_restock_start_the_next_selling_day(api, store, clock, shop):
    one, two = shop
    assert batches(store)[1]["locked_start_date"] is None
    r = ok(api.close_arrival(one))
    assert r["closed_date"] == "2026-11-04" and r["stock_left"] == 6
    b1, b2 = batches(store)
    assert (b1["closed_date"], b1["sold_out_date"]) == (d(2), None)
    assert b2["locked_start_date"] == d(3)
    # Still on sale today, its last day; the new arrival takes over tomorrow at its own price.
    row = ok(api.get_daily("2026-11-04"))["rows"][0]
    assert row["batch_id"] == one and row["closing"] is True
    row = ok(api.get_daily("2026-11-05"))["rows"][0]
    assert (row["batch_id"], row["price"], row["closing"]) == (two, 200, False)


def test_last_day_can_be_in_the_past(api, store, clock, shop):
    one, two = shop
    ok(api.close_arrival(one, "2026-11-03"))
    assert batches(store)[1]["locked_start_date"] == d(2)
    assert ok(api.get_daily("2026-11-04"))["rows"][0]["batch_id"] == two
    assert ok(api.get_items())["rows"][0]["price"] == 200


def test_restock_that_arrives_later_waits_for_its_arrival(api, store, clock):
    one = add(api, "Tee", 10, MON, 100)
    add(api, "Tee", 8, d(9), 200)
    ok(api.close_arrival(one))
    assert batches(store)[1]["locked_start_date"] == d(9)


def test_restock_added_after_closing_starts_straight_away(api, store, clock):
    one = add(api, "Tee", 10, MON, 100)
    ok(api.close_arrival(one))
    clock.today = d(3)
    p = ok(api.preview_arrival("Tee", "2026-11-05"))
    assert p["start_date"] == "2026-11-05" and p["prev_sold_out"] is True and "was closed on Mon 2 Nov 2026" in p["message"]
    add(api, "Tee", 8, d(3), 200)
    assert batches(store)[1]["locked_start_date"] == d(3)


def test_saturday_close_and_sunday_default(api, store, clock):
    one = add(api, "Tee", 10, MON, 100)
    add(api, "Tee", 8, MON, 200)
    clock.today = d(6)  # Sunday: the last day on sale was Saturday
    assert ok(api.close_arrival(one))["closed_date"] == "2026-11-07"
    assert batches(store)[1]["locked_start_date"] == d(7)


@pytest.mark.parametrize("last_day,message", [
    ("2026-11-05", "later than today"), ("2026-11-01", "Sunday"), ("2026-10-30", "went on sale"), ("nope", "date"),
])
def test_bad_last_days_are_refused(api, store, shop, last_day, message):
    one, _ = shop
    r = api.close_arrival(one, last_day)
    assert message in r["error"] and batches(store)[0]["closed_date"] is None


def test_last_day_cannot_be_before_the_last_sale(api, store, clock, shop):
    one, _ = shop
    ok(sell(api, one, d(1), 2))
    assert "Tue 3 Nov 2026" in api.close_arrival(one, "2026-11-02")["error"]
    ok(sell(api, one, d(4), 1))  # saved ahead
    assert "Fri 6 Nov 2026" in api.close_arrival(one)["error"]


def test_only_the_arrival_on_sale_can_be_closed(api, store, clock, shop):
    one, two = shop
    assert "isn't on sale yet" in api.close_arrival(two)["error"]
    ok(api.close_arrival(one))
    assert "already closed" in api.close_arrival(one)["error"]
    assert "no longer exists" in api.close_arrival(999)["error"]
    assert "error" in api.close_arrival("x")
    clock.today = d(3)
    ok(sell(api, two, d(3), 8))
    assert "sold out" in api.close_arrival(two)["error"]


# ---------------------------------------------------------------- after closing

def test_no_sales_after_the_last_day_but_corrections_still_work(api, store, clock, shop):
    one, _ = shop
    ok(api.close_arrival(one, "2026-11-03"))
    before = batches(store)
    assert "was closed" in sell(api, one, d(2), 1)["error"]
    assert batches(store) == before
    ok(api.save_corrections(one, [{"date": "2026-11-03", "pieces_sold": 3}]))
    assert inventory(api)["rows"][0]["stock_left"] == 3


def test_correcting_a_closed_arrival_to_sold_out_and_back_keeps_the_restock_date(api, store, clock, shop):
    one, two = shop
    ok(api.close_arrival(one, "2026-11-03"))
    ok(sell(api, two, d(2), 1))
    ok(api.save_corrections(one, [{"date": "2026-11-02", "pieces_sold": 10}]))
    assert batches(store)[0]["sold_out_date"] == MON and batches(store)[1]["locked_start_date"] == d(2)
    ok(api.save_corrections(one, [{"date": "2026-11-02", "pieces_sold": 4}]))
    b1, b2 = batches(store)
    assert (b1["sold_out_date"], b1["closed_date"], b2["locked_start_date"]) == (None, d(1), d(2))
    assert b2["sales"][d(2)] == 1


def test_closed_arrival_stops_everywhere(api, store, clock):
    one = add(api, "Tee", 10, MON, 100)
    add(api, "Cap", 5, MON, 50)
    ok(sell(api, one, MON, 4))
    clock.today = d(1)
    ok(api.close_arrival(one))
    item = next(r for r in ok(api.get_items())["rows"] if r["name"] == "Tee")
    assert item["price"] is not None and (item["next_price"], item["next_reason"]) == (None, "Closed")
    clock.today = d(8)
    item = next(r for r in ok(api.get_items())["rows"] if r["name"] == "Tee")
    assert (item["price"], item["status"], item["next_price"], item["next_reason"]) == (None, "Closed", None, "Closed")
    assert item["stock_left"] == 6 and item["sold"] == 4
    assert [r["name"] for r in ok(api.get_daily("2026-11-04"))["rows"]] == ["Cap"]
    fc = next(r for r in ok(api.get_forecast())["rows"] if r["name"] == "Tee")
    assert {c["state"] for c in fc["cells"]} == {"closed"}
    perf = ok(api.get_performance(item["item_id"]))["item"]
    assert perf["projection"] == [] and [x["date"] for x in perf["days"]] == ["2026-11-02", "2026-11-03"]
    hist = next(r for r in ok(api.get_calendar_history())["rows"] if r["name"] == "Tee")
    assert sum(c["state"] == "price" for c in hist["cells"]) == 2
    week = next(r for r in ok(api.get_three_week())["rows"] if r["name"] == "Tee")
    assert week["totals"]["stock_left"] == 6 and sum(c["state"] == "price" for c in week["cells"]) == 2
    price = next(r for r in api._report_data(None)["price_list"] if r["name"] == "Tee")
    assert (price["price"], price["status"], price["next_price"], price["next_reason"]) == (None, "Closed", None, "Closed")


def test_closed_arrival_does_not_ask_for_missing_days(api, clock):
    one = add(api, "Tee", 10, MON, 100)
    ok(sell(api, one, MON, 1))
    clock.today = d(1)
    ok(api.close_arrival(one, "2026-11-02"))
    clock.today = d(9)
    assert ok(api.get_daily())["unentered"] == []


def test_closed_items_leave_the_price_pages_after_60_days(api, clock):
    one = add(api, "Tee", 10, MON, 100)
    ok(api.close_arrival(one))
    clock.today = d(60)
    assert len(ok(api.get_items())["rows"]) == 1
    clock.today = d(61)
    assert ok(api.get_items())["rows"] == []
    assert inventory(api)["stock_left"] == 10


# ---------------------------------------------------------------- the owner's sheets

def test_inventory_row_is_grey_and_keeps_the_leftovers(api, clock):
    # First HISTORY row: 188 pieces from 16 Aug to 29 Aug, 162 sold, 26 left, 14 days, suggested 13.83.
    clock.today = date(2025, 8, 16)
    one = add(api, "Polo", 188, date(2025, 8, 16), 100)
    ok(sell(api, one, date(2025, 8, 29), 162))
    clock.today = date(2025, 8, 29)
    ok(api.close_arrival(one))
    clock.today = date(2025, 9, 20)
    row = inventory(api)
    assert (row["active"], row["closed"], row["stock_left"], row["sold"]) == (False, True, 26, 162)
    assert (row["end_date"], row["days"], round(row["sold_pct"], 2)) == ("2025-08-29", 14, 86.17)
    assert row["suggested_price"] == 13.83 and row["price"] is None and row["last_price"] is not None
    wb = load_workbook(BytesIO(base64.b64decode(ok(api.download_report())["data"])))
    ws = wb["Inventory & sales"]
    assert {ws.cell(5, c).fill.fgColor.rgb[-6:] for c in range(1, 13) if c != 8} == {"A6A6A6"}
    assert [ws.cell(5, c).value for c in (3, 5, 6, 10)] == [188, 26, 162, 13.83]


def test_history_shows_the_closed_arrival_then_the_restock(api, clock, shop):
    one, _ = shop
    ok(api.close_arrival(one, "2026-11-03"))
    item = inventory(api)
    assert [(r["batch_num"], r["stock_left"], r["active"]) for r in item["rows"]] == [(1, 6, False), (2, 8, True)]
    assert item["waiting"] == []


def test_report_for_a_day_before_the_close_still_shows_it_on_sale(api, clock, shop):
    one, _ = shop
    ok(api.close_arrival(one, "2026-11-03"))
    clock.today = d(10)
    row = api._inventory_rows(MON)[0]
    assert (row["active"], row["closed"], row["end_date"], row["price"]) == (True, False, MON, 100)


# ---------------------------------------------------------------- reopening

def test_reopening_puts_everything_back(api, store, clock, shop):
    one, _ = shop
    views = lambda: [ok(api.get_items()), ok(api.get_forecast()), ok(api.get_daily()), ok(api.get_inventory()),
                     ok(api.get_report_preview())]
    before, before_rows = views(), batches(store)
    ok(api.close_arrival(one))
    assert views() != before
    ok(api.reopen_arrival(one))
    assert views() == before and batches(store) == before_rows


def test_reopening_refused_once_the_restock_has_sales(api, store, clock, shop):
    one, two = shop
    ok(api.close_arrival(one, "2026-11-03"))
    ok(sell(api, two, d(2), 1))
    assert "batch 2 already has sales" in api.reopen_arrival(one)["error"]
    ok(sell(api, two, d(2), 0))
    ok(api.reopen_arrival(one))
    assert batches(store)[1]["locked_start_date"] is None


def test_reopening_only_works_on_a_closed_arrival(api, shop):
    assert "isn't closed" in api.reopen_arrival(shop[0])["error"]
    assert "no longer exists" in api.reopen_arrival(999)["error"]


def test_closed_newer_arrival_pins_the_older_ones(api, store, clock, shop):
    one, two = shop
    ok(api.close_arrival(one, "2026-11-03"))
    ok(api.close_arrival(two))  # closed without a single sale
    assert "batch 2 is closed" in api.reopen_arrival(one)["error"]
    assert batches(store)[1]["closed_date"] == d(2)
    ok(api.reopen_arrival(two))
    ok(api.reopen_arrival(one))


def test_undoing_a_sell_out_does_not_wipe_a_closed_restock(api, store, clock):
    one = add(api, "Tee", 5, MON, 100)
    two = add(api, "Tee", 8, MON, 200)
    ok(sell(api, one, MON, 5))
    clock.today = d(1)
    ok(api.close_arrival(two))
    before = batches(store)
    assert "batch 2 is closed" in api.save_corrections(one, [{"date": "2026-11-02", "pieces_sold": 3}])["error"]
    assert batches(store) == before


def test_items_say_which_arrival_can_be_closed_or_reopened(api, clock, shop):
    one, two = shop
    flags = lambda: [(a["batch_id"], a["can_close"], a["can_reopen"]) for a in ok(api.get_items())["rows"][0]["arrivals"]]
    assert flags() == [(one, True, False), (two, False, False)]
    arrival = ok(api.get_items())["rows"][0]["arrivals"][0]
    assert (arrival["close_from"], arrival["close_to"]) == ("2026-11-02", "2026-11-04")
    ok(api.close_arrival(one, "2026-11-03"))
    assert flags() == [(one, False, True), (two, True, False)]
    ok(sell(api, two, d(2), 1))
    assert flags() == [(one, False, False), (two, True, False)]


def test_deleting_the_restock_leaves_the_closed_arrival_closed(api, store, clock, shop):
    one, _ = shop
    ok(api.close_arrival(one))
    ok(api.delete_newest_batch(store.load_items()[0]["id"]))
    assert [b["closed_date"] for b in batches(store)] == [d(2)]


# ---------------------------------------------------------------- engine

def test_replay_stops_at_the_closed_day_and_nothing_is_projected():
    rep = pricing.replay_batch(100, 10, MON, {MON: 2}, d(20), closed_date=d(3))
    assert rep.days[-1]["date"] == d(3) and rep.closed_date == d(3)
    assert (rep.next_date, rep.next_price, rep.next_reason) == (None, None, pricing.REASON_CLOSED)
    assert pricing.project_batch(rep, d(40)) == []
    same = pricing.replay_batch(100, 10, MON, {MON: 2}, d(20))
    assert same.days[:4] == rep.days  # closing never changes a price already charged


def test_a_closed_batch_that_sold_out_counts_as_sold_out():
    rep = pricing.replay_batch(100, 10, MON, {MON: 10}, d(20), closed_date=d(3))
    assert rep.sold_out_date == MON and rep.next_reason == pricing.REASON_SOLD_OUT


def test_storage_rejects_bad_ids(store):
    with pytest.raises(ValidationError):
        store.close_arrival(None)
    with pytest.raises(ValidationError):
        store.reopen_arrival(True)
    assert storage.SCHEMA_VERSION == 3
