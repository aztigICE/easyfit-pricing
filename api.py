"""JSON API exposed to the web UI (pywebview ``js_api`` and ``--serve``).

Every public method is an endpoint. Each one takes JSON-friendly arguments,
returns a JSON-friendly ``dict``, and reports problems the shop owner can fix
as ``{"error": "<message>"}`` instead of raising. All database work runs
behind a single lock.
"""

from __future__ import annotations

import base64
import functools
import logging
import tempfile
import threading
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import analysis
import pricing
import reports
import storage
from storage import ValidationError, fmt_day

log = logging.getLogger("easyfit.api")

HISTORY_SELLING_DAYS = 30
THREE_WEEK_CALENDAR_DAYS = 21
THREE_WEEK_LOOKBACK_DAYS = 60
REPORT_WINDOW_DAYS = 30
REPORT_PREVIEW_ROWS = 6
MAX_UPLOAD_BYTES = 256 * 1024 * 1024


def _j(value):
    """Convert dates/decimals inside ``value`` to JSON-friendly types."""
    if isinstance(value, dict):
        return {k: _j(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_j(v) for v in value]
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def endpoint(locked: bool = True):
    """Wrap a public method: hold the DB lock, JSON-convert, turn errors into ``{"error"}``."""

    def wrap(fn):
        @functools.wraps(fn)
        def inner(self, *args, **kwargs):
            try:
                if locked:
                    with self._lock:
                        result = fn(self, *args, **kwargs)
                else:
                    result = fn(self, *args, **kwargs)
                return _j(result)
            except ValidationError as exc:
                return {"error": str(exc)}
            except (TypeError, ValueError) as exc:
                log.warning("bad request to %s: %s", fn.__name__, exc)
                return {"error": f"That request couldn't be understood ({exc})."}
            except Exception as exc:  # keep the UI alive whatever happens
                log.exception("endpoint %s failed", fn.__name__)
                return {"error": f"Something went wrong: {exc}"}

        return inner

    return wrap


class NoDialogs:
    """Stand-in used by ``--serve`` and tests: no native dialogs available."""

    def save_file(self, filename: str, kind: str):
        return None

    def open_file(self, kind: str):
        return None

    def open_folder(self, path: str) -> None:
        return None


class Api:
    def __init__(self, store: storage.Storage, today_fn=date.today, mode: str = "desktop", dialogs=None):
        self._store = store
        self._today_fn = today_fn
        self._mode = mode
        self._dialogs = dialogs or NoDialogs()
        self._lock = threading.Lock()
        self._last_export_dir: Path | None = None
        self._startup_warnings: list[str] = []
        self._last_heartbeat: date | None = None
        with self._lock:
            self._startup_warnings = list(store.warnings) + store.check_clock(self._today())
            store.daily_backup(self._today())
            self._last_heartbeat = self._today()

    # ------------------------------------------------------------ helpers

    def _today(self) -> date:
        return self._today_fn()

    def _price_date(self) -> date:
        return pricing.to_selling_day(self._today())

    def _visible(self) -> list[dict]:
        return self._store.visible_items(self._today())

    def _timeline(self, item: dict, end_date: date | None = None) -> list[pricing.BatchTimeline]:
        return pricing.build_item_timeline(item["batches"], self._today(), end_date)

    @staticmethod
    def _item_or_error(items: list[dict], item_id) -> dict:
        for item in items:
            if item["id"] == item_id:
                return item
        raise ValidationError("That item no longer exists. Refresh and try again.")

    @staticmethod
    def _decide_after(row: dict, t: pricing.BatchTimeline) -> tuple[int | None, str]:
        if row["date"] == t.closed_date and row["stock_left"] > 0:
            return None, pricing.REASON_CLOSED
        return pricing.decide_next(row["price"], row["days_at_price"], t.arrival_price,
                                   t.initial_inventory, row["sold_to_date"])

    def _batch_day(self, b: dict, rep: pricing.BatchReplay, d: date) -> dict | None:
        """Price/sales for a locked batch on ``d`` (ignoring any tentative successor)."""
        if b["locked_start_date"] is None or d < b["locked_start_date"]:
            return None
        last_day = b["sold_out_date"] or b["closed_date"]
        if last_day is not None and d > last_day:
            return None
        for row in rep.days:
            if row["date"] == d:
                return {**row, "projected": False}
        if rep.next_date is None or d < rep.next_date:
            return None
        proj = pricing.project_batch(rep, end_date=d)
        if proj and proj[-1]["date"] == d:
            return {**proj[-1], "projected": True, "pieces_sold": 0, "has_entry": False}
        return None

    def _item_row(self, item: dict, tl: list[pricing.BatchTimeline]) -> dict:
        pd = self._price_date()
        idx = pricing.current_batch_index(tl, pd)
        cur = tl[idx]
        nxt = tl[idx + 1] if idx + 1 < len(tl) else None
        today_row = cur.day_on(pd)
        if today_row:
            price = today_row["price"]
            next_price, next_reason = self._decide_after(today_row, cur)
            status = "Marked down" if today_row["dropped_today"] else ("New arrival" if pd == cur.start_date else "")
            old_price = cur.price_before(pd) if today_row["dropped_today"] else None
        else:
            price, old_price = None, None
            if cur.sold_out_date is not None and cur.sold_out_date < pd:
                status = "Sold out"
                next_price, next_reason = None, pricing.REASON_SOLD_OUT
            elif cur.closed_date is not None and cur.closed_date < pd:
                status = "Closed"
                next_price, next_reason = None, pricing.REASON_CLOSED
            else:
                status = f"On sale {cur.start_date:%a} {cur.start_date.day} {cur.start_date:%b}"
                next_price, next_reason = cur.arrival_price, pricing.REASON_HOLD
        newest = item["batches"][-1]
        return {
            "item_id": item["id"],
            "name": item["name"],
            "batch_id": cur.id,
            "batch_num": cur.batch_num,
            "batch_count": len(tl),
            "arrival_date": cur.arrival_date,
            "start_date": cur.start_date,
            "shifted": cur.start_date != cur.arrival_date,
            "arrival_price": cur.arrival_price,
            "initial_inventory": cur.initial_inventory,
            "sold": cur.replay.sold_to_date,
            "stock_left": cur.replay.stock_left,
            "price": price,
            "old_price": old_price,
            "status": status,
            "next_price": next_price,
            "next_reason": next_reason,
            "suggested_price": pricing.suggested_price(cur.arrival_price, cur.initial_inventory,
                                                       cur.replay.sold_to_date),
            "next_batch": None if nxt is None else {
                "batch_num": nxt.batch_num,
                "start_date": nxt.start_date,
                "tentative": nxt.tentative,
                "arrival_price": nxt.arrival_price,
                "initial_inventory": nxt.initial_inventory,
            },
            "can_delete_newest": len(tl) > 1 and sum(newest["sales"].values()) == 0,
        }

    # ------------------------------------------------------------ app

    @endpoint()
    def bootstrap(self) -> dict:
        today = self._today()
        return {
            "today": today,
            "is_sunday": not pricing.is_selling_day(today),
            "price_date": self._price_date(),
            "warnings": self._startup_warnings,
            "mode": self._mode,
            "has_items": bool(self._visible()),
            "db_path": str(self._store.path),
            "backup_dir": str(self._store.backup_dir),
        }

    @endpoint()
    def heartbeat(self) -> dict:
        """Called every minute by the UI; takes the daily backup across midnight."""
        today = self._today()
        if self._last_heartbeat != today:
            self._store.daily_backup(today)
            if self._store.get_meta("last_opened_date") is None or \
                    self._store.get_meta("last_opened_date") < today.isoformat():
                self._store.set_meta("last_opened_date", today.isoformat())
            self._last_heartbeat = today
        return {"today": today, "price_date": self._price_date()}

    # ------------------------------------------------------------ daily sales

    @endpoint()
    def get_daily(self, day: str | None = None) -> dict:
        today = self._today()
        d = pricing.parse_date(day) if day else today
        out = {"date": d, "today": today, "is_today": d == today, "is_future": d > today,
               "closed": not pricing.is_selling_day(d), "rows": [], "unentered": [], "unentered_older": 0}
        items = self._visible()
        missing: set[date] = set()
        yesterday = today - timedelta(days=1)
        for item in items:
            batch_count = len(item["batches"])
            chosen = None
            for b in item["batches"]:
                if b["locked_start_date"] is None:
                    continue
                rep = pricing.replay_batch(b["arrival_price"], b["initial_inventory"],
                                           b["locked_start_date"], b["sales"], today, b["closed_date"])
                missing.update(r["date"] for r in rep.days if not r["has_entry"] and r["date"] <= yesterday)
                last_day = b["sold_out_date"] or b["closed_date"]
                if b["locked_start_date"] <= d and (last_day is None or last_day >= d):
                    chosen = (b, rep)
            if out["closed"] or chosen is None:
                continue
            b, rep = chosen
            row = self._batch_day(b, rep, d)
            if row is None:
                continue
            start = b["locked_start_date"]
            counted = {k: v for k, v in b["sales"].items() if k >= start}
            sold_before = sum(v for k, v in counted.items() if k < d)
            sold_other = sum(v for k, v in counted.items() if k != d)
            inv = b["initial_inventory"]
            old_price = None
            if row["dropped_today"]:
                prev = self._batch_day(b, rep, pricing.prev_selling_day(d))
                old_price = prev["price"] if prev else None
            out["rows"].append({
                "item_id": item["id"],
                "batch_id": b["id"],
                "batch_num": b["batch_num"],
                "batch_count": batch_count,
                "name": item["name"],
                "arrival_date": b["arrival_date"],
                "start_date": start,
                "arrival_price": b["arrival_price"],
                "initial_inventory": inv,
                "price": row["price"],
                "old_price": old_price,
                "days_at_price": row["days_at_price"],
                "status": "New arrival" if d == start else ("Marked down" if row["dropped_today"] else ""),
                "stock_open": inv - sold_before,
                "sold_before": sold_before,
                "max_pieces": inv - sold_other,
                "pieces_sold": b["sales"].get(d),
                "has_entry": d in b["sales"],
                "stock_left": inv - sold_before - b["sales"].get(d, 0),
                "closing": b["closed_date"] == d,
            })
        ordered = sorted(missing, reverse=True)
        out["unentered"] = ordered[:3]
        out["unentered_older"] = max(0, len(ordered) - 3)
        return out

    @endpoint()
    def save_daily(self, day: str, entries: list) -> dict:
        d = pricing.parse_date(day)
        if not isinstance(entries, list):
            raise ValidationError("Nothing to save.")
        rows = []
        for e in entries:
            pieces = e.get("pieces_sold")
            rows.append((e.get("batch_id"), d, 0 if pieces in (None, "") else pieces))
        result = self._store.save_sales(rows)
        return {"ok": True, "saved": len(rows), "items": result["items"]}

    # ------------------------------------------------------------ items

    def _arrival_details(self, item: dict, tl: list[pricing.BatchTimeline]) -> list[dict]:
        """Every arrival of an item: its cost and bale, and whether it can be closed or reopened."""
        today = self._today()
        out = []
        for i, (b, t) in enumerate(zip(item["batches"], tl)):
            start = b["locked_start_date"]
            ended = t.ended_date is not None
            can_close = start is not None and start <= today and not ended
            first, last = self._store.last_day_range(b, today) if can_close else (None, None)
            out.append({
                "batch_id": b["id"], "batch_num": b["batch_num"], "arrival_date": b["arrival_date"],
                "initial_inventory": b["initial_inventory"], "arrival_price": b["arrival_price"],
                "stock_left": t.replay.stock_left,
                "sold_out": t.sold_out_date is not None, "closed_date": b["closed_date"],
                "can_close": can_close, "close_from": first, "close_to": last,
                "can_reopen": b["closed_date"] is not None and t.sold_out_date is None
                and self._store.newer_batch_in_use(item["batches"], i) is None,
                "cost": b["cost"], "bale_name": b["bale_name"],
            })
        return out

    @endpoint()
    def get_items(self) -> dict:
        rows = []
        missing = 0
        for item in self._visible():
            tl = self._timeline(item)
            row = self._item_row(item, tl)
            arrivals = self._arrival_details(item, tl)
            current = next(a for a in arrivals if a["batch_id"] == row["batch_id"])
            row.update(cost=current["cost"], bale_name=current["bale_name"], arrivals=arrivals)
            missing += sum(1 for a in arrivals if a["cost"] is None and a["bale_name"] is None)
            rows.append(row)
        return {"rows": pricing.sort_rows(rows), "names": self._store.all_names(),
                "today": self._today(), "price_date": self._price_date(), "missing_details": missing}

    def _arrival_preview(self, name, arrival_date) -> dict:
        name = storage.clean_name(name)
        requested = pricing.parse_date(arrival_date)
        arrival = pricing.to_selling_day(requested)
        shifted = arrival != requested
        existing = self._store.find_item_by_name(name)
        if not existing:
            return {"is_restock": False, "name": name, "arrival_date": arrival, "shifted": shifted}
        item = self._store.load_item(existing["id"])
        last = item["batches"][-1]
        if arrival < last["arrival_date"]:
            raise ValidationError(f"{item['name']}: the new arrival date can't be before batch "
                                  f"{last['batch_num']}'s arrival ({fmt_day(last['arrival_date'])}).")
        tl = self._timeline(item)
        prev = tl[-1]
        info = {"is_restock": True, "name": item["name"], "arrival_date": arrival, "shifted": shifted,
                "batch_num": last["batch_num"] + 1}
        if prev.ended_date is not None:
            start = max(arrival, pricing.next_selling_day(prev.ended_date))
            how = f"was closed on {fmt_day(prev.closed_date)}" if prev.closed_date else \
                f"sold out on {fmt_day(prev.sold_out_date)}"
            info.update(prev_sold_out=True, start_date=start, message=(
                f"{item['name']} batch {prev.batch_num} {how}. "
                f"The new batch goes on sale {fmt_day(start)} at its own arrival price."))
        else:
            hypothetical = item["batches"] + [{
                "id": None, "batch_num": last["batch_num"] + 1, "arrival_date": arrival,
                "arrival_price": 25, "initial_inventory": 1, "locked_start_date": None, "sales": {}}]
            tl2 = pricing.build_item_timeline(hypothetical, self._today())
            start = tl2[-1].start_date
            floor = prev.floor_date
            remaining = prev.replay.stock_left
            info.update(prev_sold_out=False, start_date=start, remaining=remaining, floor_date=floor, message=(
                f"{item['name']} still has {remaining} piece{'s' if remaining != 1 else ''} of batch "
                f"{prev.batch_num} left. The new batch is planned to go on sale around {fmt_day(start)}, "
                f"after the old stock reaches ₱10"
                + (f" ({fmt_day(floor)})" if floor else "") +
                ". That date moves forward one selling day at a time until the old stock sells out. "
                "If you're done with the old stock, use Close arrival in the item's menu to start the new batch sooner."))
        return info

    @endpoint()
    def preview_arrival(self, name, arrival_date) -> dict:
        return self._arrival_preview(name, arrival_date)

    @endpoint()
    def add_arrival(self, name, initial_inventory, arrival_date, arrival_price, cost=None, bale_name=None) -> dict:
        result = self._store.add_arrival(name, initial_inventory, arrival_date, arrival_price,
                                         cost=cost, bale_name=bale_name)
        return {"ok": True, **result}

    @endpoint()
    def list_bale_names(self) -> dict:
        return {"names": self._store.list_bale_names()}

    @endpoint()
    def update_arrival_details(self, batch_id, cost, bale_name) -> dict:
        return {"ok": True, **self._store.update_arrival_details(batch_id, cost, bale_name)}

    @endpoint()
    def close_arrival(self, batch_id, last_day=None) -> dict:
        return {"ok": True, **self._store.close_arrival(batch_id, last_day)}

    @endpoint()
    def reopen_arrival(self, batch_id) -> dict:
        return {"ok": True, **self._store.reopen_arrival(batch_id)}

    @endpoint()
    def rename_item(self, item_id, new_name) -> dict:
        return {"ok": True, "name": self._store.rename_item(item_id, new_name)}

    @endpoint()
    def delete_newest_batch(self, item_id) -> dict:
        return {"ok": True, **self._store.delete_newest_batch(item_id)}

    @endpoint()
    def delete_item(self, item_id) -> dict:
        return {"ok": True, **self._store.delete_item(item_id)}

    @endpoint()
    def get_corrections(self, item_id) -> dict:
        item = self._item_or_error(self._store.load_items(), item_id)
        tl = self._timeline(item)
        batches = []
        for b, t in zip(item["batches"], tl):
            if b["locked_start_date"] is None:
                continue
            days = [{"date": r["date"], "price": r["price"], "pieces_sold": r["pieces_sold"],
                     "has_entry": r["has_entry"]} for r in t.replay.days]
            batches.append({
                "batch_id": b["id"], "batch_num": b["batch_num"], "start_date": b["locked_start_date"],
                "initial_inventory": b["initial_inventory"], "arrival_price": b["arrival_price"],
                "total": t.replay.sold_to_date, "days": days,
            })
        current = tl[pricing.current_batch_index(tl, self._price_date())].id
        return {"item_id": item["id"], "name": item["name"], "batches": batches, "current_batch_id": current}

    @endpoint()
    def save_corrections(self, batch_id, entries: list) -> dict:
        if not isinstance(entries, list) or not entries:
            raise ValidationError("Nothing to save.")
        rows = [(batch_id, e.get("date"), 0 if e.get("pieces_sold") in (None, "") else e.get("pieces_sold"))
                for e in entries]
        self._store.save_sales(rows)
        return {"ok": True}

    # ------------------------------------------------------------ pricing calendar

    @endpoint()
    def get_forecast(self) -> dict:
        pd = self._price_date()
        items = self._visible()
        cap = self._today() + timedelta(days=pricing.MAX_PROJECTION_DAYS)
        end = pd
        for item in items:
            floor = pricing.timeline_floor_date(self._timeline(item))
            if floor and floor > end:
                end = floor
        end = min(end, cap)
        days = pricing.selling_days(pd, end)
        rows = []
        for item in items:
            tl = self._timeline(item, end)
            base = self._item_row(item, tl)
            cells = []
            for d in days:
                idx = pricing.active_batch_index(tl, d)
                if idx is None:
                    started = [t for t in tl if t.start_date <= d]
                    state = "before" if not started else "closed" if started[-1].sold_out_date is None else "sold_out"
                    cells.append({"state": state})
                    continue
                t = tl[idx]
                r = t.day_on(d)
                label = None
                if d == t.start_date:
                    label = "Arrives" if t.batch_num == 1 else ("New batch ~" if t.tentative else "New batch")
                dropped = bool(r["dropped_today"]) and d != t.start_date
                reason = None
                if dropped:
                    prev = t.day_on(pricing.prev_selling_day(d))
                    if prev is not None:
                        reason = self._decide_after(prev, t)[1]
                cells.append({
                    "state": "price", "price": r["price"], "dropped": dropped,
                    "old_price": (t.price_before(d) if dropped else None),
                    "label": label, "batch_num": t.batch_num, "projected": r["projected"],
                    "tentative": t.tentative, "reason": reason,
                })
            rows.append({**base, "cells": cells})
        return {"days": days, "rows": pricing.sort_rows(rows), "end_date": end, "price_date": pd}

    @endpoint()
    def get_calendar_history(self) -> dict:
        today = self._today()
        last = today if pricing.is_selling_day(today) else pricing.prev_selling_day(today)
        days: list[date] = [last]
        while len(days) < HISTORY_SELLING_DAYS:
            days.append(pricing.prev_selling_day(days[-1]))
        days.reverse()
        rows = []
        for item in self._visible():
            tl = self._timeline(item)
            base = self._item_row(item, tl)
            reps = {b["id"]: t.replay for b, t in zip(item["batches"], tl)}
            cells = []
            for d in days:
                cell = {"state": "none"}
                for b in reversed(item["batches"]):
                    r = self._batch_day(b, reps[b["id"]], d)
                    if r is None:
                        continue
                    cell = {"state": "price", "price": r["price"], "sold": r["pieces_sold"],
                            "has_entry": r["has_entry"], "dropped": bool(r["dropped_today"]),
                            "batch_num": b["batch_num"], "new_batch": d == b["locked_start_date"]}
                    break
                cells.append(cell)
            rows.append({**base, "cells": cells})
        return {"days": days, "rows": pricing.sort_rows(rows), "today": today}

    # ------------------------------------------------------------ performance

    @endpoint()
    def get_performance(self, item_id=None) -> dict:
        items = self._visible()
        picker = sorted(({"item_id": i["id"], "name": i["name"]} for i in items),
                        key=lambda r: (r["name"].casefold(), r["item_id"]))
        if not items:
            return {"items": [], "item": None}
        item = self._item_or_error(items, item_id) if item_id is not None else \
            self._item_or_error(items, picker[0]["item_id"])
        tl = self._timeline(item)
        idx = pricing.current_batch_index(tl, self._price_date())
        t = tl[idx]
        base = self._item_row(item, tl)
        days = [{k: r[k] for k in ("date", "price", "pieces_sold", "suggested_price", "dropped_today",
                                   "has_entry", "stock_left")} for r in t.replay.days]
        projection = [{"date": r["date"], "price": r["price"], "dropped_today": r["dropped_today"]}
                      for r in t.projection]
        sold = t.replay.sold_to_date
        return {
            "items": picker,
            "item": {
                **base,
                "days": days,
                "projection": projection,
                "floor_date": t.floor_date,
                "stats": {
                    "sold": sold,
                    "inventory": t.initial_inventory,
                    "selling_days": len(days),
                    "average_per_day": round(sold / len(days), 1) if days else 0,
                    "markdowns": t.replay.markdowns,
                    "price_today": base["price"],
                },
            },
        }

    # ------------------------------------------------------------ 3-week history

    @endpoint()
    def get_three_week(self, end_date: str | None = None) -> dict:
        today = self._today()
        earliest = today - timedelta(days=THREE_WEEK_LOOKBACK_DAYS)
        end = pricing.parse_date(end_date) if end_date else today
        end = min(max(end, earliest), today)
        if not pricing.is_selling_day(end):
            end = pricing.prev_selling_day(end)
        start = end - timedelta(days=THREE_WEEK_CALENDAR_DAYS - 1)
        days = pricing.selling_days(start, end)
        rows = []
        for item in self._visible():
            tl = self._timeline(item)
            item_rows = []
            for b, t in zip(item["batches"], tl):
                if b["locked_start_date"] is None:
                    continue
                cells, sold, markdowns, prices = [], 0, 0, []
                active = False
                for d in days:
                    r = self._batch_day(b, t.replay, d)
                    if r is None:
                        cells.append({"state": "none"})
                        continue
                    active = True
                    counted = not r["projected"]
                    dropped = bool(r["dropped_today"]) and d != b["locked_start_date"]
                    cells.append({"state": "price", "price": r["price"],
                                  "sold": r["pieces_sold"] if counted else None,
                                  "has_entry": r["has_entry"], "dropped": dropped,
                                  "new_batch": d == b["locked_start_date"]})
                    sold += r["pieces_sold"] if counted else 0
                    markdowns += 1 if dropped else 0
                    prices.append(r["price"])
                if not active:
                    continue
                through = [r for r in t.replay.days if r["date"] <= end]
                stock_left = through[-1]["stock_left"] if through else b["initial_inventory"]
                item_rows.append({
                    "item_id": item["id"], "batch_id": b["id"], "batch_num": b["batch_num"],
                    "name": item["name"], "arrival_date": b["arrival_date"],
                    "totals": {"sold": sold, "first_price": prices[0], "last_price": prices[-1],
                               "markdowns": markdowns, "stock_left": stock_left},
                    "stock_left": stock_left, "price": prices[-1], "cells": cells,
                })
            for r in item_rows:
                r["multi_batch"] = len(item_rows) > 1
            rows.extend(item_rows)
        return {"days": days, "end_date": end, "earliest": earliest, "today": today,
                "rows": pricing.sort_rows(rows)}

    # ------------------------------------------------------------ inventory & sales

    def _inventory_rows(self, as_of: date) -> list[dict]:
        """Every item's latest arrival as of ``as_of``, with its full arrival history.

        Unlike the price pages, items hidden by the 60-day rule are included:
        this is the record of what past arrivals did.
        """
        rows = []
        for item in self._store.load_items():
            result = analysis.item_analysis(item, as_of, self._today())
            if result is not None:
                rows.append({"item_id": item["id"], "name": item["name"], **result["rows"][-1], **result})
        return rows

    @staticmethod
    def _sort_inventory(rows: list[dict], sort_key="name", sort_dir=None) -> list[dict]:
        keys = [{"item_id": r["item_id"], "name": r["name"], "stock_left": r["stock_left"], "price": r["price"],
                 "arrival_date": r["arrival_date"].isoformat()} for r in rows]
        by_id = {r["item_id"]: r for r in rows}
        return [by_id[k["item_id"]] for k in pricing.sort_rows(keys, sort_key, sort_dir)]

    @endpoint()
    def get_inventory(self) -> dict:
        as_of = self._price_date()
        return {"today": self._today(), "as_of": as_of, "rows": self._sort_inventory(self._inventory_rows(as_of))}

    # ------------------------------------------------------------ Excel report

    def _report_data(self, report_day, sort_key="name", sort_dir=None) -> dict:
        rd = pricing.to_selling_day(pricing.parse_date(report_day) if report_day else self._today())
        hist_days = pricing.selling_days(rd - timedelta(days=REPORT_WINDOW_DAYS - 1), rd)
        out_days = pricing.selling_days(pricing.next_selling_day(rd), rd + timedelta(days=REPORT_WINDOW_DAYS))
        end = out_days[-1] if out_days else rd
        price_list, history, outlook = [], [], []
        for item in self._visible():
            tl = self._timeline(item, end)
            idx = pricing.current_batch_index(tl, rd)
            t = tl[idx]
            r = t.day_on(rd)
            sold_by = t.replay.sold_to_date if r is None else r["sold_to_date"]
            if r is not None:
                price = r["price"]
                next_price, reason = self._decide_after(r, t)
                status = None
            elif t.sold_out_date is not None and t.sold_out_date < rd:
                price, next_price, reason, status = None, None, pricing.REASON_SOLD_OUT, "Sold out"
            elif t.closed_date is not None and t.closed_date < rd:
                price, next_price, reason, status = None, None, pricing.REASON_CLOSED, "Closed"
            else:
                price, next_price, reason = None, t.arrival_price, pricing.REASON_HOLD
                status = f"On sale {t.start_date:%d %b}"

            def price_on(d):
                i = pricing.active_batch_index(tl, d)
                if i is None:
                    return None, False
                row = tl[i].day_on(d)
                return row["price"], bool(row["dropped_today"]) and d != tl[i].start_date

            h = [price_on(d) for d in hist_days]
            o = [price_on(d) for d in out_days]
            hist_sold = 0
            for b, bt in zip(item["batches"], tl):
                hist_sold += sum(n for d, n in b["sales"].items()
                                 if hist_days and hist_days[0] <= d <= rd and bt.is_active_on(d))
            sort_fields = {"item_id": item["id"], "name": item["name"], "stock_left": t.initial_inventory - sold_by,
                           "price": price, "arrival_date": t.arrival_date.isoformat()}
            price_list.append({
                **sort_fields, "batch_num": t.batch_num, "arrival_date_d": t.arrival_date,
                "start_date": t.start_date, "arrival_price": t.arrival_price,
                "initial_inventory": t.initial_inventory, "sold": sold_by,
                "suggested_price": float(pricing.suggested_price(t.arrival_price, t.initial_inventory, sold_by)),
                "next_price": next_price, "next_reason": reason, "status": status,
            })
            history.append({**sort_fields, "prices": [p for p, _ in h], "markdowns": [m for _, m in h],
                            "sold": hist_sold})
            outlook.append({**sort_fields, "prices": [p for p, _ in o], "markdowns": [m for _, m in o]})
        order = [r["item_id"] for r in pricing.sort_rows(price_list, sort_key, sort_dir)]
        rank = {item_id: i for i, item_id in enumerate(order)}
        for rows in (price_list, history, outlook):
            rows.sort(key=lambda r: rank[r["item_id"]])
        for r in price_list:
            r["arrival_date"] = r.pop("arrival_date_d")
        return {"report_date": rd, "price_list": price_list, "history_days": hist_days, "history": history,
                "outlook_days": out_days, "outlook": outlook,
                "filename": f"EasyFit Pricing report {rd.isoformat()}.xlsx"}

    def _report_bytes(self, report_day, sort_key, sort_dir) -> tuple[str, bytes]:
        data = self._report_data(report_day, sort_key, sort_dir)
        wb = reports.build_workbook(data["report_date"], data["price_list"], data["history_days"],
                                    data["history"], data["outlook_days"], data["outlook"],
                                    self._sort_inventory(self._inventory_rows(data["report_date"]), sort_key, sort_dir))
        return data["filename"], reports.workbook_bytes(wb)

    @endpoint()
    def get_report_preview(self, report_day: str | None = None, sort_key="name", sort_dir=None) -> dict:
        data = self._report_data(report_day, sort_key, sort_dir)
        hd, od = data["history_days"], data["outlook_days"]
        markdowns = sum(sum(r["markdowns"]) for r in data["outlook"])
        marked_today = {r["item_id"]: bool(hd and hd[-1] == data["report_date"] and r["markdowns"][-1])
                        for r in data["history"]}
        sheet_rows = [{"name": r["name"], "price": r["price"], "status": r["status"], "stock_left": r["stock_left"],
                       "next_price": r["next_price"], "marked_down": marked_today[r["item_id"]]}
                      for r in data["price_list"]]
        return {
            "report_date": data["report_date"],
            "filename": data["filename"],
            "items": len(data["price_list"]),
            "inventory_items": len(self._inventory_rows(data["report_date"])),
            "history_from": hd[0] if hd else None, "history_to": hd[-1] if hd else None,
            "history_days": len(hd),
            "outlook_from": od[0] if od else None, "outlook_to": od[-1] if od else None,
            "outlook_days": len(od),
            "outlook_markdowns": markdowns,
            "sheet_rows": sheet_rows[:REPORT_PREVIEW_ROWS],
            "sheet_more": max(0, len(sheet_rows) - REPORT_PREVIEW_ROWS),
            "mode": self._mode,
        }

    @endpoint(locked=False)
    def save_report(self, report_day=None, sort_key="name", sort_dir=None) -> dict:
        """Desktop: build the workbook and write it where the Save As dialog points."""
        with self._lock:
            filename, data = self._report_bytes(report_day, sort_key, sort_dir)
        target = self._dialogs.save_file(filename, "xlsx")
        if not target:
            return {"cancelled": True}
        target = Path(target)
        if target.suffix.lower() != ".xlsx":
            target = target.with_suffix(".xlsx")
        tmp = target.with_name(target.name + ".tmp")
        try:
            tmp.write_bytes(data)
            tmp.replace(target)
        except PermissionError as exc:
            if tmp.exists():
                tmp.unlink()
            raise ValidationError(f"Couldn't save — is {target.name} open in Excel? Close it and try again.") from exc
        self._last_export_dir = target.parent
        return {"ok": True, "path": str(target), "filename": target.name}

    @endpoint()
    def download_report(self, report_day=None, sort_key="name", sort_dir=None) -> dict:
        """Browser (``--serve``): the workbook as base64 for a download link."""
        filename, data = self._report_bytes(report_day, sort_key, sort_dir)
        return {"ok": True, "filename": filename, "data": base64.b64encode(data).decode("ascii")}

    @endpoint(locked=False)
    def open_export_folder(self) -> dict:
        if self._last_export_dir is None:
            raise ValidationError("Nothing has been saved yet.")
        self._dialogs.open_folder(str(self._last_export_dir))
        return {"ok": True}

    # ------------------------------------------------------------ backups

    def _backup_name(self) -> str:
        return f"EasyFit Pricing backup {self._today().isoformat()}.db"

    @endpoint(locked=False)
    def export_backup(self) -> dict:
        target = self._dialogs.save_file(self._backup_name(), "db")
        if not target:
            return {"cancelled": True}
        target = Path(target)
        if target.suffix.lower() != ".db":
            target = target.with_suffix(".db")
        with self._lock:
            self._store.backup_to(target)
        self._last_export_dir = target.parent
        return {"ok": True, "path": str(target), "filename": target.name}

    @endpoint()
    def download_backup(self) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._store.backup_to(Path(tmp) / "backup.db")
            data = path.read_bytes()
        return {"ok": True, "filename": self._backup_name(), "data": base64.b64encode(data).decode("ascii")}

    @endpoint(locked=False)
    def restore_backup(self) -> dict:
        source = self._dialogs.open_file("db")
        if not source:
            return {"cancelled": True}
        with self._lock:
            safety = self._store.restore_from(source)
        return {"ok": True, "safety_backup": str(safety) if safety else None}

    @endpoint()
    def restore_backup_data(self, data_b64: str) -> dict:
        if not isinstance(data_b64, str) or len(data_b64) > MAX_UPLOAD_BYTES * 4 // 3 + 4:
            raise ValidationError("That file is too large to be an EasyFit Pricing backup.")
        try:
            raw = base64.b64decode(data_b64, validate=True)
        except ValueError as exc:
            raise ValidationError("That upload was damaged. Try again.") from exc
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "upload.db"
            src.write_bytes(raw)
            safety = self._store.restore_from(src)
        return {"ok": True, "safety_backup": str(safety) if safety else None}
