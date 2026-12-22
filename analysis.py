"""Arrival history and inventory summary for EasyFit Pricing (pure Python).

Reads the timeline that ``pricing`` works out and describes it one row per
arrival, as of a chosen selling day. Nothing here decides a price, and this
module has no I/O.
"""

from __future__ import annotations

from datetime import date

import pricing

HIGH_SALES_PERCENT = 30  # sales % is highlighted in the report from here up


def _arrival_row(batch: dict, t: pricing.BatchTimeline, as_of: date) -> dict:
    """One arrival as it stood at the close of ``as_of``."""
    inventory = t.initial_inventory
    rep = t.replay
    upcoming = t.start_date > as_of
    sold = 0 if upcoming else sum(n for d, n in batch["sales"].items() if t.start_date <= d <= as_of)
    left = inventory - sold
    closed = left > 0 and t.closed_date is not None and t.closed_date <= as_of
    if upcoming:
        end, price = t.start_date, t.arrival_price
    elif left == 0:
        end, price = rep.sold_out_date, rep.last_price
    elif closed:
        end, price = t.closed_date, rep.last_price
    else:
        end = as_of
        day = next((r for r in rep.days if r["date"] == as_of), None)
        # Past the counted days, project this arrival alone: a planned restock must not cut its price off.
        price = day["price"] if day else pricing.project_batch(rep, as_of)[-1]["price"]
    return {
        "batch_id": t.id,
        "batch_num": t.batch_num,
        "arrival_date": t.arrival_date,
        "start_date": t.start_date,
        "end_date": end,
        "arrival_price": t.arrival_price,
        "initial_inventory": inventory,
        "stock_left": left,
        "sold": sold,
        "sold_pct": sold * 100 / inventory,
        "high_sales": sold * 100 >= HIGH_SALES_PERCENT * inventory,
        "price": price if left and not closed else None,
        "last_price": price,
        "days": (end - t.start_date).days + 1,
        "suggested_price": pricing.suggested_price(t.arrival_price, inventory, sold) if left else None,
        "cost": batch["cost"],
        "bale_name": batch["bale_name"],
        "active": left > 0 and not closed,
        "closed": closed,
        "upcoming": upcoming,
    }


def _ended_by(t: pricing.BatchTimeline, as_of: date) -> bool:
    """Sold out or closed by the close of ``as_of``."""
    return any(d is not None and d <= as_of for d in (t.sold_out_date, t.closed_date))


def item_analysis(item: dict, as_of: date, today: date) -> dict | None:
    """``{"rows": [...], "waiting": [...]}`` for one item, or ``None`` when it had nothing to show.

    ``rows`` are the arrivals on sale by ``as_of``, oldest first; the last one
    is the item's summary row. Once everything before it has ended, an
    arrival that starts on the very next selling day is included too. An item
    that has never been on sale shows its first arrival, however far ahead.
    ``waiting`` lists the arrivals that are recorded but not in ``rows``.
    """
    batches = item["batches"]
    timeline = pricing.build_item_timeline(batches, today, as_of)
    count = sum(1 for t in timeline if not t.tentative and t.start_date <= as_of)
    if all(_ended_by(t, as_of) for t in timeline[:count]) and count < len(timeline) and not timeline[count].tentative:
        upcoming = timeline[count]
        if upcoming.start_date == pricing.next_selling_day(as_of) or (count == 0 and as_of >= today):
            count += 1
    if not count:
        return None
    pairs = list(zip(batches, timeline))
    return {
        "rows": [_arrival_row(b, t, as_of) for b, t in pairs[:count]],
        "waiting": [{
            "batch_num": t.batch_num, "initial_inventory": t.initial_inventory, "arrival_price": t.arrival_price,
            "start_date": t.start_date, "tentative": t.tentative, "cost": b["cost"], "bale_name": b["bale_name"],
        } for b, t in pairs[count:]],
    }
