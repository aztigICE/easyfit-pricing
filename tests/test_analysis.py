"""Per-arrival history and the inventory summary, as of a chosen selling day."""

import random
from datetime import date, timedelta

import pytest

import analysis
import pricing

MON = date(2026, 11, 2)


def d(offset: int) -> date:
    return MON + timedelta(days=offset)


def batch(num, start, price, inv, sales=None, locked=True, cost=None, bale=None, arrival=None):
    sales = sales or {}
    return {"id": num, "batch_num": num, "arrival_date": arrival or start, "arrival_price": price,
            "initial_inventory": inv, "locked_start_date": start if locked else None,
            "sold_out_date": pricing.sold_out_date(inv, start, sales) if locked else None,
            "sales": sales, "cost": cost, "bale_name": bale}


def item(*batches, name="Tee"):
    return {"id": 1, "name": name, "batches": list(batches)}


# ---------------------------------------------------------------- figures from the owner's sheet

def test_cargo_pants_row_matches_the_sheet():
    # 231 pieces at 375, 139 sold, 34 days counted on 23 Nov 2026.
    start = date(2026, 10, 21)
    r = analysis.item_analysis(item(batch(1, start, 375, 231, {date(2026, 11, 20): 139}, cost=48, bale="Wh (75B) Cargo Pants")),
                               date(2026, 11, 23), date(2026, 11, 23))
    row = r["rows"][-1]
    assert (row["initial_inventory"], row["stock_left"], row["sold"]) == (231, 92, 139)
    assert row["end_date"] == date(2026, 11, 23) and row["days"] == 34
    assert float(row["suggested_price"]) == 149.35 and round(row["sold_pct"], 2) == 60.17
    assert row["active"] is True and row["high_sales"] is True
    assert (row["cost"], row["bale_name"]) == (48, "Wh (75B) Cargo Pants")


def test_sold_out_arrival_matches_the_history_sheet():
    # 30 Dec to 17 Jan is 19 days with both ends and the Sundays counted.
    start, end = date(2025, 12, 30), date(2026, 1, 17)
    r = analysis.item_analysis(item(batch(1, start, 200, 321, {end: 321})), date(2026, 11, 23), date(2026, 11, 23))
    row = r["rows"][0]
    assert (row["start_date"], row["end_date"], row["days"]) == (start, end, 19)
    assert (row["stock_left"], row["sold_pct"], row["suggested_price"], row["active"]) == (0, 100.0, None, False)
    assert row["price"] is None and row["last_price"] is not None


@pytest.mark.parametrize("sold,high", [(0, False), (82, False), (89, False), (90, True), (300, True)])
def test_high_sales_starts_at_exactly_30_percent(sold, high):
    r = analysis.item_analysis(item(batch(1, MON, 100, 300, {MON: sold} if sold else {})), MON, MON)
    assert r["rows"][0]["high_sales"] is high


# ---------------------------------------------------------------- as-of rules

def test_sales_after_the_day_are_not_counted():
    it = item(batch(1, MON, 100, 10, {MON: 2, d(1): 3, d(2): 5}))
    r = analysis.item_analysis(it, d(1), d(9))["rows"][0]
    assert (r["sold"], r["stock_left"], r["end_date"], r["active"]) == (5, 5, d(1), True)
    r = analysis.item_analysis(it, d(2), d(9))["rows"][0]
    assert (r["sold"], r["stock_left"], r["end_date"], r["active"]) == (10, 0, d(2), False)


def test_days_without_an_entry_still_age_the_arrival():
    r = analysis.item_analysis(item(batch(1, MON, 100, 10)), d(7), d(7))["rows"][0]
    assert r["days"] == 8 and r["sold"] == 0
    assert r["price"] == 50  # 3-day rule on Mon-Wed, Thu-Sat, then the next Monday


def test_restock_starting_next_selling_day_takes_over_like_the_dress_row():
    it = item(batch(1, MON, 100, 5, {MON: 5}), batch(2, d(1), 300, 175, cost=69))
    r = analysis.item_analysis(it, MON, MON)
    assert [x["batch_num"] for x in r["rows"]] == [1, 2]
    row = r["rows"][-1]
    assert (row["end_date"], row["sold"], row["days"], row["price"]) == (d(1), 0, 1, 300)
    assert float(row["suggested_price"]) == 300 and row["upcoming"] is True and row["active"] is True
    # The same report made later says the same thing.
    assert analysis.item_analysis(it, MON, d(20))["rows"] == r["rows"]


def test_saturday_sell_out_hands_over_on_monday():
    it = item(batch(1, MON, 100, 5, {d(5): 5}), batch(2, d(7), 300, 20))
    assert analysis.item_analysis(it, d(5), d(5))["rows"][-1]["batch_num"] == 2


def test_distant_restock_leaves_the_sold_out_arrival_inactive():
    it = item(batch(1, MON, 100, 5, {MON: 5}), batch(2, d(30), 300, 20))
    r = analysis.item_analysis(it, d(3), d(3))
    assert [x["batch_num"] for x in r["rows"]] == [1] and r["rows"][-1]["active"] is False
    assert r["waiting"] == [{"batch_num": 2, "initial_inventory": 20, "arrival_price": 300,
                             "start_date": d(30), "tentative": False, "cost": None, "bale_name": None}]


def test_item_still_on_sale_is_not_replaced_by_its_restock():
    # Sales saved ahead for Friday sell it out, but on Monday all ten are still there.
    it = item(batch(1, MON, 100, 10, {d(4): 10}), batch(2, d(5), 200, 20))
    r = analysis.item_analysis(it, MON, MON)
    assert [x["batch_num"] for x in r["rows"]] == [1]
    assert (r["rows"][0]["stock_left"], r["rows"][0]["price"]) == (10, 100)
    assert [w["batch_num"] for w in r["waiting"]] == [2]


def test_restock_waiting_behind_old_stock():
    it = item(batch(1, MON, 50, 10), batch(2, d(3), 200, 20, locked=False, cost=40, bale="B"))
    r = analysis.item_analysis(it, d(3), d(3))
    assert [x["batch_num"] for x in r["rows"]] == [1]
    assert r["waiting"][0]["tentative"] is True and r["waiting"][0]["cost"] == 40
    # A later day never loses the old stock's price, even past the planned restock date.
    far = analysis.item_analysis(it, d(18), d(3))["rows"]
    assert [x["batch_num"] for x in far] == [1] and far[0]["price"] == 10 and far[0]["active"] is True


def test_item_not_on_sale_yet():
    it = item(batch(1, d(30), 100, 10))
    r = analysis.item_analysis(it, MON, MON)["rows"][0]
    assert (r["upcoming"], r["end_date"], r["days"], r["price"]) == (True, d(30), 1, 100)
    # A past day before it existed has nothing to show.
    assert analysis.item_analysis(it, MON, d(40)) is None
    assert analysis.item_analysis({"id": 1, "name": "Empty", "batches": []}, MON, MON) is None


def test_random_shops_hold_the_basic_truths():
    rng = random.Random(11)
    for _ in range(300):
        today = pricing.to_selling_day(d(rng.randint(0, 60)))
        batches, start = [], MON
        for n in range(1, rng.randint(1, 4) + 1):
            inv, sales, day = rng.randint(1, 30), {}, start
            left = inv
            while day < today and left:
                sold = min(left, rng.randint(0, 6))
                if sold:
                    sales[day] = sold
                left -= sold
                day = pricing.next_selling_day(day)
            batches.append(batch(n, start, 25 * rng.randint(1, 12), inv, sales))
            if left:
                if rng.random() < 0.5:
                    batches.append(batch(n + 1, start, 100, 5, locked=False))
                break
            start = pricing.next_selling_day(max(sales))
            if rng.random() < 0.3:
                break
        it = item(*batches)
        for as_of in {pricing.to_selling_day(d(rng.randint(0, 90))) for _ in range(4)}:
            r = analysis.item_analysis(it, as_of, today)
            if r is None:
                assert as_of < MON or batches[0]["locked_start_date"] > as_of
                continue
            rows = r["rows"]
            assert [x["batch_num"] for x in rows] == list(range(1, len(rows) + 1))
            assert sum(x["active"] for x in rows) <= 1 and not any(x["active"] for x in rows[:-1])
            assert len(rows) + len(r["waiting"]) == len(batches)
            for x in rows:
                assert x["sold"] + x["stock_left"] == x["initial_inventory"]
                assert x["last_price"] is not None and x["days"] >= 1
                assert (x["price"] is None) == (x["stock_left"] == 0) == (not x["active"])
