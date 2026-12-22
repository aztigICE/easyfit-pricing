"""Pure pricing, calendar and projection engine for EasyFit Pricing.

This module has no I/O. Every function takes plain Python values
(``datetime.date``, ``int``, ``dict``) and returns plain values, so it can be
tested in isolation and reused by storage, the API and the Excel report.

Money is always handled as whole pesos (``int``). The only non-integer value
is the suggested price, which is computed exactly with ``Fraction`` and then
rounded half-up to two decimals for display.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

PRICE_STEP = 25
LAST_STEP_PRICE = 25
FLOOR_PRICE = 10
DAYS_BEFORE_STALE_DROP = 3
DAYS_AT_25_BEFORE_FLOOR = 2
MAX_PROJECTION_DAYS = 730  # calendar days (2 years)

REASON_HOLD = "Hold"
REASON_GAP = "Suggested ₱25+ below"
REASON_STALE = "3 days at this price"
REASON_LAST_DROP = "Last drop to ₱10"
REASON_FLOOR = "At floor"
REASON_SOLD_OUT = "Sold out"
REASON_CLOSED = "Closed"

SUNDAY = 6


# --------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------

def is_selling_day(d: date) -> bool:
    """Monday to Saturday are selling days. The shop is closed on Sundays."""
    return d.weekday() != SUNDAY


def next_selling_day(d: date) -> date:
    """The selling day after ``d`` (Saturday steps straight to Monday)."""
    n = d + timedelta(days=1)
    if not is_selling_day(n):
        n += timedelta(days=1)
    return n


def prev_selling_day(d: date) -> date:
    """The selling day before ``d`` (Monday steps straight back to Saturday)."""
    p = d - timedelta(days=1)
    if not is_selling_day(p):
        p -= timedelta(days=1)
    return p


def to_selling_day(d: date) -> date:
    """``d`` itself when it is a selling day, otherwise the following Monday."""
    return d if is_selling_day(d) else next_selling_day(d)


def selling_days(start: date, end: date) -> list[date]:
    """All selling days from ``start`` to ``end`` inclusive."""
    out: list[date] = []
    d = to_selling_day(start)
    while d <= end:
        out.append(d)
        d = next_selling_day(d)
    return out


def parse_date(value) -> date:
    """Parse an ISO ``YYYY-MM-DD`` string (or pass a ``date`` through)."""
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError("Dates must be written as YYYY-MM-DD.")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"'{value}' is not a valid date (use YYYY-MM-DD).") from exc


# --------------------------------------------------------------------------
# Price rules
# --------------------------------------------------------------------------

def is_valid_arrival_price(price) -> bool:
    return (
        isinstance(price, int)
        and not isinstance(price, bool)
        and price >= PRICE_STEP
        and price % PRICE_STEP == 0
    )


def suggested_price_exact(arrival_price: int, initial_inventory: int, sold_to_date: int) -> Fraction:
    """``arrival_price × (1 − sold_to_date / initial_inventory)`` as an exact fraction."""
    return Fraction(arrival_price * (initial_inventory - sold_to_date), initial_inventory)


def suggested_price(arrival_price: int, initial_inventory: int, sold_to_date: int) -> Decimal:
    """Suggested price rounded half-up to two decimals, e.g. ₱375, 231, 139 → 149.35."""
    exact = suggested_price_exact(arrival_price, initial_inventory, sold_to_date)
    value = Decimal(exact.numerator) / Decimal(exact.denominator)
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def gap_rule_triggers(current_price: int, arrival_price: int, initial_inventory: int, sold_to_date: int) -> bool:
    """True when the suggested price is ₱25 or more below the current price.

    Uses exact integer cross-multiplication, never floats:
    ``(current_price − 25) × initial_inventory ≥ arrival_price × (initial_inventory − sold_to_date)``
    """
    return (current_price - PRICE_STEP) * initial_inventory >= arrival_price * (initial_inventory - sold_to_date)


def decide_next(
    current_price: int,
    days_at_price: int,
    arrival_price: int,
    initial_inventory: int,
    sold_to_date: int,
) -> tuple[int | None, str]:
    """Price for the next selling day, evaluated after a selling day closes.

    Returns ``(next_price, reason)``. ``next_price`` is ``None`` once sold out.
    At most one step is taken, however far the suggested price has fallen.
    """
    if sold_to_date >= initial_inventory:
        return None, REASON_SOLD_OUT
    if current_price > LAST_STEP_PRICE:
        if gap_rule_triggers(current_price, arrival_price, initial_inventory, sold_to_date):
            return current_price - PRICE_STEP, REASON_GAP
        if days_at_price >= DAYS_BEFORE_STALE_DROP:
            return current_price - PRICE_STEP, REASON_STALE
        return current_price, REASON_HOLD
    if current_price == LAST_STEP_PRICE:
        if days_at_price >= DAYS_AT_25_BEFORE_FLOOR:
            return FLOOR_PRICE, REASON_LAST_DROP
        return current_price, REASON_HOLD
    return current_price, REASON_FLOOR


# --------------------------------------------------------------------------
# Replay and projection for one batch
# --------------------------------------------------------------------------

def _money(value: Decimal) -> float:
    return float(value)


def sold_out_date(initial_inventory: int, start: date, sales: dict[date, int]) -> date | None:
    """First day the cumulative saved sales reach the initial inventory."""
    total = 0
    for d in sorted(k for k in sales if k >= start):
        total += sales[d]
        if total >= initial_inventory:
            return d
    return None


@dataclass
class BatchReplay:
    arrival_price: int
    initial_inventory: int
    start_date: date
    days: list[dict] = field(default_factory=list)
    sold_to_date: int = 0
    sold_out_date: date | None = None
    closed_date: date | None = None  # last day on sale, when closed with pieces left
    next_date: date | None = None
    next_price: int | None = None
    next_reason: str = REASON_HOLD
    next_days_at_price: int = 1
    next_dropped: bool = False
    last_price: int | None = None

    @property
    def stock_left(self) -> int:
        return self.initial_inventory - self.sold_to_date

    @property
    def markdowns(self) -> int:
        return sum(1 for d in self.days if d["dropped_today"])


def replay_batch(
    arrival_price: int,
    initial_inventory: int,
    start_date: date,
    sales: dict[date, int],
    today: date,
    closed_date: date | None = None,
) -> BatchReplay:
    """Replay every counted selling day of a batch in date order.

    Counted days run from ``start_date`` through the later of yesterday and
    the last saved date. Unentered days in that range count as 0 sold, so the
    3-day rule keeps running. Replay stops on the day the batch sells out, or
    on ``closed_date``, the last day of a batch closed with pieces left.
    """
    start = to_selling_day(start_date)
    rep = BatchReplay(arrival_price, initial_inventory, start, closed_date=closed_date)
    saved = {d: n for d, n in sales.items() if d >= start}
    yesterday = today - timedelta(days=1)
    last_counted = closed_date if closed_date is not None else max([yesterday, *saved.keys()])

    price = arrival_price
    days_at_price = 1
    dropped = False
    sold = 0
    reason = REASON_HOLD
    d = start
    while d <= last_counted:
        stock_open = initial_inventory - sold
        pieces = saved.get(d, 0)
        sold += pieces
        rep.days.append({
            "date": d,
            "price": price,
            "pieces_sold": pieces,
            "stock_open": stock_open,
            "stock_left": initial_inventory - sold,
            "sold_to_date": sold,
            "sell_through": sold / initial_inventory,
            "suggested_price": _money(suggested_price(arrival_price, initial_inventory, sold)),
            "days_at_price": days_at_price,
            "dropped_today": dropped,
            "has_entry": d in saved,
        })
        rep.last_price = price
        nxt, reason = decide_next(price, days_at_price, arrival_price, initial_inventory, sold)
        if nxt is None:
            rep.sold_out_date = d
            break
        if nxt != price:
            price, days_at_price, dropped = nxt, 1, True
        else:
            days_at_price, dropped = days_at_price + 1, False
        d = next_selling_day(d)

    rep.sold_to_date = sold
    if rep.sold_out_date is not None:
        rep.next_reason = REASON_SOLD_OUT
        return rep
    if closed_date is not None:
        rep.next_reason = REASON_CLOSED
        return rep
    rep.next_date = next_selling_day(rep.days[-1]["date"]) if rep.days else start
    rep.next_price = price
    rep.next_reason = reason if rep.days else REASON_HOLD
    rep.next_days_at_price = days_at_price
    rep.next_dropped = dropped
    return rep


def project_batch(rep: BatchReplay, end_date: date | None = None) -> list[dict]:
    """Zero-sale selling days from the next selling day onward.

    Without ``end_date`` the projection stops on the first day at ₱10. With an
    ``end_date`` it runs up to that date. Either way it is capped at two years.
    """
    if rep.next_date is None or rep.next_price is None:
        return []
    cap = rep.next_date + timedelta(days=MAX_PROJECTION_DAYS)
    end = min(end_date, cap) if end_date is not None else cap
    out: list[dict] = []
    price = rep.next_price
    days_at_price = rep.next_days_at_price
    dropped = rep.next_dropped
    sold = rep.sold_to_date
    inv = rep.initial_inventory
    d = rep.next_date
    while d <= end:
        out.append({
            "date": d,
            "price": price,
            "days_at_price": days_at_price,
            "dropped_today": dropped,
            "stock_left": inv - sold,
            "sold_to_date": sold,
            "suggested_price": _money(suggested_price(rep.arrival_price, inv, sold)),
        })
        if end_date is None and price == FLOOR_PRICE:
            break
        nxt, _ = decide_next(price, days_at_price, rep.arrival_price, inv, sold)
        if nxt != price:
            price, days_at_price, dropped = nxt, 1, True
        else:
            days_at_price, dropped = days_at_price + 1, False
        d = next_selling_day(d)
    return out


def first_day_at_floor(rep: BatchReplay, projection: list[dict] | None = None) -> date | None:
    for row in rep.days:
        if row["price"] == FLOOR_PRICE:
            return row["date"]
    for row in projection if projection is not None else project_batch(rep):
        if row["price"] == FLOOR_PRICE:
            return row["date"]
    return None


def batch_summary(
    arrival_price: int,
    initial_inventory: int,
    start_date: date,
    sales: dict[date, int],
    today: date,
    end_date: date | None = None,
) -> dict:
    """Replay plus projection in the documented result shape."""
    rep = replay_batch(arrival_price, initial_inventory, start_date, sales, today)
    if end_date is not None:
        end_date = min(end_date, today + timedelta(days=MAX_PROJECTION_DAYS))
    projection = project_batch(rep, end_date)
    return {
        "days": rep.days,
        "next_date": rep.next_date,
        "next_price": rep.next_price,
        "next_reason": rep.next_reason,
        "projection": projection,
        "sold_to_date": rep.sold_to_date,
        "stock_left": rep.stock_left,
        "sold_out_date": rep.sold_out_date,
    }


# --------------------------------------------------------------------------
# Multi-batch item timeline
# --------------------------------------------------------------------------

@dataclass
class BatchTimeline:
    id: int | None
    batch_num: int
    arrival_date: date
    arrival_price: int
    initial_inventory: int
    start_date: date
    tentative: bool
    replay: BatchReplay
    projection: list[dict]
    floor_date: date | None
    end_date: date | None  # last selling day before the next batch starts

    @property
    def sold_out_date(self) -> date | None:
        return self.replay.sold_out_date

    @property
    def closed_date(self) -> date | None:
        return self.replay.closed_date

    @property
    def ended_date(self) -> date | None:
        """The day that lets the next batch start: the closing day if there is one, else the sell-out."""
        return self.closed_date or self.sold_out_date

    def last_active_day(self) -> date | None:
        """Last day this batch sells, or ``None`` when it runs open-ended."""
        return self.sold_out_date or self.closed_date or self.end_date

    def is_active_on(self, d: date) -> bool:
        if d < self.start_date or not is_selling_day(d):
            return False
        last = self.last_active_day()
        return last is None or d <= last

    def day_on(self, d: date) -> dict | None:
        """Replay or projection row for ``d`` while this batch is the one on sale."""
        if not self.is_active_on(d):
            return None
        for row in self.replay.days:
            if row["date"] == d:
                return {**row, "projected": False}
        for row in self.projection:
            if row["date"] == d:
                return {**row, "projected": True, "pieces_sold": 0, "has_entry": False}
        return None

    def price_before(self, d: date) -> int | None:
        """Price of this batch on the selling day before ``d`` (same batch only)."""
        prev = prev_selling_day(d)
        row = self.day_on(prev)
        return row["price"] if row else None


def build_item_timeline(batches: list[dict], today: date, end_date: date | None = None) -> list[BatchTimeline]:
    """Lay the batches of one item end to end.

    ``batches`` are dicts with ``id``, ``batch_num``, ``arrival_date``,
    ``arrival_price``, ``initial_inventory``, ``locked_start_date``,
    ``sales`` (``{date: pieces}``) and optionally ``closed_date``, ordered by
    ``batch_num``.

    A locked batch starts on its locked date. An unlocked newer batch starts
    tentatively on the later of its arrival date, the selling day after the
    previous batch first reaches ₱10, and the selling day after the previous
    batch's next uncounted day, so it shifts forward while old stock remains.
    """
    if end_date is not None:
        end_date = min(end_date, today + timedelta(days=MAX_PROJECTION_DAYS))
    out: list[BatchTimeline] = []
    for i, b in enumerate(batches):
        arrival = b["arrival_date"]
        locked = b.get("locked_start_date")
        tentative = False
        if locked is not None:
            start = locked
        elif i == 0:
            start = to_selling_day(arrival)
        else:
            prev = out[-1]
            if prev.ended_date is not None:
                start = max(to_selling_day(arrival), next_selling_day(prev.ended_date))
            else:
                candidates = [to_selling_day(arrival)]
                if prev.floor_date is not None:
                    candidates.append(next_selling_day(prev.floor_date))
                if prev.replay.next_date is not None:
                    candidates.append(next_selling_day(prev.replay.next_date))
                start = max(candidates)
                tentative = True
        if out:
            out[-1].end_date = prev_selling_day(start)
            out[-1].projection = [r for r in out[-1].projection if r["date"] < start]
        rep = replay_batch(b["arrival_price"], b["initial_inventory"], start, b.get("sales", {}), today,
                           b.get("closed_date"))
        to_floor = project_batch(rep)
        floor = first_day_at_floor(rep, to_floor)
        if end_date is not None and (not to_floor or to_floor[-1]["date"] < end_date):
            projection = project_batch(rep, end_date)
        else:
            projection = to_floor
        out.append(BatchTimeline(
            id=b.get("id"),
            batch_num=b["batch_num"],
            arrival_date=arrival,
            arrival_price=b["arrival_price"],
            initial_inventory=b["initial_inventory"],
            start_date=start,
            tentative=tentative,
            replay=rep,
            projection=projection,
            floor_date=floor,
            end_date=None,
        ))
    return out


def active_batch_index(timeline: list[BatchTimeline], d: date) -> int | None:
    """Index of the batch on sale on ``d``, if any."""
    for i in range(len(timeline) - 1, -1, -1):
        if timeline[i].is_active_on(d):
            return i
    return None


def current_batch_index(timeline: list[BatchTimeline], today: date) -> int:
    """Batch shown for an item "today": the latest started batch, else the first."""
    idx = 0
    for i, t in enumerate(timeline):
        if t.start_date <= today and not t.tentative:
            idx = i
    return idx


def timeline_floor_date(timeline: list[BatchTimeline]) -> date | None:
    """First ₱10 day of the item's last batch (the end of its forecast)."""
    if not timeline:
        return None
    return timeline[-1].floor_date


# --------------------------------------------------------------------------
# Sorting shared by the Items page and the Excel report
# --------------------------------------------------------------------------

SORT_KEYS = ("name", "quantity", "price", "arrival")
DEFAULT_SORT_DIR = {"name": "asc", "quantity": "desc", "price": "desc", "arrival": "desc"}


def sort_rows(rows: list[dict], key: str = "name", direction: str | None = None) -> list[dict]:
    """Sort item rows the same way the client-side tables do.

    Rows need ``name``, ``stock_left``, ``price`` (``None`` when unpriced),
    ``arrival_date`` (ISO string) and ``item_id``. Unpriced rows always sort
    last. Ties fall back to name A–Z, then item id.
    """
    if key not in SORT_KEYS:
        key = "name"
    if direction not in ("asc", "desc"):
        direction = DEFAULT_SORT_DIR[key]
    sign = -1 if direction == "desc" else 1

    def tie(r: dict) -> tuple:
        return (r["name"].casefold(), r["name"], r.get("item_id") or 0, r.get("batch_num") or 0)

    if key == "name":
        return sorted(rows, key=tie, reverse=(direction == "desc"))
    if key == "quantity":
        return sorted(rows, key=lambda r: (sign * (r.get("stock_left") or 0), *tie(r)))
    if key == "price":
        return sorted(rows, key=lambda r: (
            r.get("price") is None,
            sign * (r.get("price") or 0),
            *tie(r),
        ))
    # arrival date: ISO strings compare chronologically; map to ordinal for sign flip
    return sorted(rows, key=lambda r: (
        r.get("arrival_date") is None,
        sign * (date.fromisoformat(r["arrival_date"]).toordinal() if r.get("arrival_date") else 0),
        *tie(r),
    ))
