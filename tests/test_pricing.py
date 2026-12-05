from datetime import date, timedelta
from decimal import Decimal

import pytest

import pricing as p

MON = date(2026, 11, 2)  # a Monday
SAT = date(2026, 11, 7)
SUN = date(2026, 11, 8)


def d(offset: int) -> date:
    return MON + timedelta(days=offset)


# ---------------------------------------------------------------- calendar

def test_sunday_is_not_a_selling_day():
    assert not p.is_selling_day(SUN)
    assert all(p.is_selling_day(MON + timedelta(days=i)) for i in range(6))


def test_saturday_steps_directly_to_monday():
    assert p.next_selling_day(SAT) == d(7)
    assert p.prev_selling_day(d(7)) == SAT
    assert p.to_selling_day(SUN) == d(7)
    assert p.to_selling_day(SAT) == SAT


def test_selling_days_skip_sundays():
    days = p.selling_days(MON, d(13))
    assert len(days) == 12
    assert SUN not in days and d(14) not in days


def test_parse_date_rejects_garbage():
    assert p.parse_date("2026-11-02") == MON
    with pytest.raises(ValueError):
        p.parse_date("11/02/2026")
    with pytest.raises(ValueError):
        p.parse_date(12)


# ---------------------------------------------------------------- price rules

def test_suggested_price_worked_example():
    assert p.suggested_price(375, 231, 139) == Decimal("149.35")


def test_suggested_price_rounds_half_up():
    # 25 * (1 - 1/8) = 21.875 -> 21.88
    assert p.suggested_price(25, 8, 1) == Decimal("21.88")


def test_arrival_price_validation():
    assert p.is_valid_arrival_price(25)
    assert p.is_valid_arrival_price(500)
    assert not p.is_valid_arrival_price(0)
    assert not p.is_valid_arrival_price(10)
    assert not p.is_valid_arrival_price(130)
    assert not p.is_valid_arrival_price(True)
    assert not p.is_valid_arrival_price(100.0)


def test_gap_rule_exact_boundary_triggers():
    # suggested is exactly 75 = current - 25
    assert p.gap_rule_triggers(100, 100, 4, 1)
    assert not p.gap_rule_triggers(100, 100, 4, 0)


def test_gap_rule_uses_exact_integers_not_floats():
    # Floats say 375 * (1 - 1/3) = 250.00000000000003, which would miss the drop.
    assert 275 - 25 < 375 * (1 - 1 / 3)
    assert p.gap_rule_triggers(275, 375, 3, 1)
    assert p.decide_next(275, 1, 375, 3, 1) == (250, p.REASON_GAP)


def test_hold_when_gap_is_under_25():
    assert p.decide_next(100, 1, 100, 4, 0) == (100, p.REASON_HOLD)
    assert p.decide_next(100, 2, 100, 4, 0) == (100, p.REASON_HOLD)


def test_three_day_rule_drops_after_third_day():
    assert p.decide_next(100, 3, 100, 10, 0) == (75, p.REASON_STALE)


def test_gap_rule_wins_over_three_day_rule():
    assert p.decide_next(100, 3, 100, 4, 1) == (75, p.REASON_GAP)


def test_only_one_step_per_day_however_far_behind():
    # suggested is ₱50 but we only step ₱500 -> ₱475
    assert p.decide_next(500, 1, 500, 10, 9) == (475, p.REASON_GAP)


def test_price_never_steps_below_25():
    assert p.decide_next(50, 3, 500, 10, 0) == (25, p.REASON_STALE)
    assert p.decide_next(50, 1, 100, 10, 9) == (25, p.REASON_GAP)


def test_floor_rules_at_25():
    # Both ₱25 rules stop at ₱25, even with a huge gap.
    assert p.decide_next(25, 1, 500, 10, 9) == (25, p.REASON_HOLD)
    assert p.decide_next(25, 2, 500, 10, 9) == (10, p.REASON_LAST_DROP)


def test_at_floor_stays_at_10():
    assert p.decide_next(10, 1, 100, 10, 2) == (10, p.REASON_FLOOR)
    assert p.decide_next(10, 40, 100, 10, 2) == (10, p.REASON_FLOOR)


def test_sold_out_has_no_next_price():
    assert p.decide_next(100, 1, 100, 10, 10) == (None, p.REASON_SOLD_OUT)


# ---------------------------------------------------------------- replay

def test_replay_day_fields():
    rep = p.replay_batch(100, 10, MON, {MON: 2}, today=d(1))
    assert len(rep.days) == 1
    row = rep.days[0]
    assert set(row) == {
        "date", "price", "pieces_sold", "stock_open", "stock_left", "sold_to_date",
        "sell_through", "suggested_price", "days_at_price", "dropped_today", "has_entry",
    }
    assert row["stock_open"] == 10 and row["stock_left"] == 8
    assert row["sell_through"] == pytest.approx(0.2)
    assert row["suggested_price"] == 80.0
    assert row["has_entry"] is True and row["dropped_today"] is False


def test_unentered_past_days_count_as_zero_and_three_day_rule_runs():
    rep = p.replay_batch(100, 10, MON, {}, today=d(4))  # Friday, nothing saved
    assert [r["date"] for r in rep.days] == [d(0), d(1), d(2), d(3)]
    assert [r["price"] for r in rep.days] == [100, 100, 100, 75]
    assert [r["has_entry"] for r in rep.days] == [False] * 4
    assert rep.days[3]["dropped_today"] is True
    assert rep.next_date == d(4)
    assert rep.next_price == 75
    assert rep.next_days_at_price == 2


def test_today_counts_only_once_saved():
    rep = p.replay_batch(100, 10, MON, {}, today=MON)
    assert rep.days == [] and rep.next_date == MON and rep.next_price == 100
    rep = p.replay_batch(100, 10, MON, {MON: 0}, today=MON)
    assert len(rep.days) == 1 and rep.next_date == d(1)


def test_future_saved_dates_count_and_fill_gaps_with_zero():
    rep = p.replay_batch(100, 10, MON, {d(2): 1}, today=MON)
    assert [r["date"] for r in rep.days] == [d(0), d(1), d(2)]
    assert [r["pieces_sold"] for r in rep.days] == [0, 0, 1]


def test_replay_skips_sundays():
    rep = p.replay_batch(100, 10, SAT, {}, today=d(9))
    assert [r["date"] for r in rep.days] == [SAT, d(7), d(8)]
    assert rep.next_date == d(9)


def test_replay_exact_gap_drop_next_day():
    rep = p.replay_batch(100, 4, MON, {MON: 1}, today=d(1))
    assert rep.next_price == 75 and rep.next_reason == p.REASON_GAP


def test_replay_resets_days_at_price_on_change():
    rep = p.replay_batch(100, 10, MON, {}, today=d(5))
    assert [r["days_at_price"] for r in rep.days] == [1, 2, 3, 1, 2]


def test_replay_25_to_10_after_two_days():
    rep = p.replay_batch(50, 10, MON, {}, today=d(8))
    prices = [r["price"] for r in rep.days]
    assert prices == [50, 50, 50, 25, 25, 10, 10]
    assert rep.next_reason == p.REASON_FLOOR


def test_replay_last_drop_reason():
    rep = p.replay_batch(50, 10, MON, {}, today=d(4))
    assert [r["price"] for r in rep.days] == [50, 50, 50, 25]
    rep = p.replay_batch(50, 10, MON, {}, today=d(5))
    assert rep.next_price == 10 and rep.next_reason == p.REASON_LAST_DROP


def test_replay_stops_at_sold_out():
    rep = p.replay_batch(100, 5, MON, {MON: 2, d(1): 3, d(2): 0}, today=d(4))
    assert rep.sold_out_date == d(1)
    assert len(rep.days) == 2
    assert rep.next_price is None and rep.next_reason == p.REASON_SOLD_OUT
    assert rep.stock_left == 0
    assert p.project_batch(rep) == []


def test_sold_out_date_helper():
    assert p.sold_out_date(5, MON, {MON: 2, d(1): 3}) == d(1)
    assert p.sold_out_date(5, MON, {MON: 2}) is None
    assert p.sold_out_date(5, d(1), {MON: 5}) is None  # before start is ignored


def test_suggested_uses_arrival_price_not_current_price():
    rep = p.replay_batch(100, 10, MON, {}, today=d(4))
    rep2 = p.replay_batch(100, 10, MON, {d(4): 5}, today=d(5))
    assert rep.days[-1]["price"] == 75
    assert rep2.days[-1]["suggested_price"] == 50.0  # 100 * (1 - 5/10)


# ---------------------------------------------------------------- projection

def test_projection_runs_to_first_day_at_10():
    rep = p.replay_batch(50, 10, MON, {}, today=MON)
    proj = p.project_batch(rep)
    assert [r["price"] for r in proj] == [50, 50, 50, 25, 25, 10]
    assert proj[0]["date"] == MON
    assert proj[-1]["date"] == d(5)
    assert p.first_day_at_floor(rep, proj) == d(5)


def test_projection_to_end_date_stays_at_floor():
    rep = p.replay_batch(50, 10, MON, {}, today=MON)
    proj = p.project_batch(rep, end_date=d(9))
    assert proj[-1]["date"] == d(9)
    assert [r["price"] for r in proj][-3:] == [10, 10, 10]


def test_projection_capped_at_two_years():
    rep = p.replay_batch(50, 10, MON, {}, today=MON)
    proj = p.project_batch(rep, end_date=MON + timedelta(days=5000))
    assert proj[-1]["date"] <= MON + timedelta(days=p.MAX_PROJECTION_DAYS)


def test_projection_continues_from_replay_state():
    rep = p.replay_batch(100, 10, MON, {}, today=d(4))  # next day Fri at 75, day 2
    proj = p.project_batch(rep)
    assert proj[0] == {**proj[0], "date": d(4), "price": 75, "days_at_price": 2, "dropped_today": False}
    assert proj[1]["price"] == 75 and proj[2]["price"] == 50 and proj[2]["dropped_today"]


def test_batch_summary_shape():
    s = p.batch_summary(100, 10, MON, {MON: 1}, today=d(1))
    assert {"days", "next_price", "next_reason", "projection"} <= set(s)
    assert s["next_reason"] == p.REASON_HOLD


# ---------------------------------------------------------------- timeline

def _b(num, arrival, price, inv, locked=None, sales=None, bid=None):
    return {"id": bid or num, "batch_num": num, "arrival_date": arrival, "arrival_price": price,
            "initial_inventory": inv, "locked_start_date": locked, "sales": sales or {}}


def test_tentative_start_after_previous_first_day_at_10():
    batches = [_b(1, MON, 50, 10, locked=MON), _b(2, MON, 100, 5)]
    tl = p.build_item_timeline(batches, today=MON)
    assert tl[0].floor_date == d(5)
    assert tl[1].tentative is True
    assert tl[1].start_date == d(7)  # Saturday at ₱10, then Monday
    assert tl[0].end_date == d(5)
    assert all(r["date"] < d(7) for r in tl[0].projection)


def test_tentative_start_respects_later_arrival():
    batches = [_b(1, MON, 50, 10, locked=MON), _b(2, d(15), 100, 5)]
    tl = p.build_item_timeline(batches, today=MON)
    assert tl[1].start_date == d(15)


def test_tentative_start_shifts_one_day_at_a_time_while_stock_remains():
    batches = [_b(1, MON, 50, 10, locked=MON), _b(2, MON, 100, 5)]
    # Old batch already at ₱10 on Sat; still unsold on later days.
    tl = p.build_item_timeline(batches, today=d(8))  # Tue, Mon counted (0)
    assert tl[1].start_date == d(9)  # day after today's (uncounted) old-stock day
    batches[0]["sales"] = {d(8): 1}
    tl = p.build_item_timeline(batches, today=d(8))
    assert tl[1].start_date == d(9) + timedelta(days=1)


def test_locked_batch_uses_locked_start():
    batches = [_b(1, MON, 50, 2, locked=MON, sales={MON: 2}), _b(2, MON, 100, 5, locked=d(1))]
    tl = p.build_item_timeline(batches, today=d(3))
    assert tl[0].sold_out_date == MON
    assert tl[1].start_date == d(1) and not tl[1].tentative
    assert p.active_batch_index(tl, d(2)) == 1
    assert p.active_batch_index(tl, MON) == 0
    assert tl[1].day_on(d(1))["price"] == 100


def test_timeline_end_date_extends_projection():
    batches = [_b(1, MON, 50, 10, locked=MON)]
    tl = p.build_item_timeline(batches, today=MON, end_date=d(20))
    assert tl[0].projection[-1]["date"] == d(19)  # d(20) is a Sunday
    assert tl[0].floor_date == d(5)


def test_current_batch_index():
    batches = [_b(1, MON, 50, 2, locked=MON, sales={MON: 2}), _b(2, d(14), 100, 5, locked=d(14))]
    tl = p.build_item_timeline(batches, today=d(3))
    assert p.current_batch_index(tl, d(3)) == 0
    assert p.current_batch_index(tl, d(14)) == 1


# ---------------------------------------------------------------- sorting

ROWS = [
    {"item_id": 1, "name": "beta", "stock_left": 5, "price": 100, "arrival_date": "2026-11-02"},
    {"item_id": 2, "name": "Alpha", "stock_left": 5, "price": None, "arrival_date": "2026-11-05"},
    {"item_id": 3, "name": "alpha", "stock_left": 9, "price": 50, "arrival_date": "2026-11-02"},
    {"item_id": 4, "name": "Gamma", "stock_left": 0, "price": 100, "arrival_date": "2026-11-09"},
]


def ids(rows):
    return [r["item_id"] for r in rows]


def test_sort_name_default_a_to_z_case_insensitive_with_ties():
    assert ids(p.sort_rows(ROWS)) == [2, 3, 1, 4]
    assert ids(p.sort_rows(ROWS, "name", "desc")) == [4, 1, 3, 2]


def test_sort_quantity():
    assert ids(p.sort_rows(ROWS, "quantity")) == [3, 2, 1, 4]
    assert ids(p.sort_rows(ROWS, "quantity", "asc")) == [4, 2, 1, 3]


def test_sort_price_unpriced_last_both_directions():
    assert ids(p.sort_rows(ROWS, "price")) == [1, 4, 3, 2]
    assert ids(p.sort_rows(ROWS, "price", "asc")) == [3, 1, 4, 2]


def test_sort_arrival_newest_first_and_toggle():
    assert ids(p.sort_rows(ROWS, "arrival")) == [4, 2, 3, 1]
    assert ids(p.sort_rows(ROWS, "arrival", "asc")) == [3, 1, 2, 4]


def test_sort_unknown_key_falls_back_to_name():
    assert ids(p.sort_rows(ROWS, "bogus", "sideways")) == [2, 3, 1, 4]
