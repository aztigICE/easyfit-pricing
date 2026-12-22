"""SQLite persistence for EasyFit Pricing.

Owns the schema and migrations (``PRAGMA user_version``), all-or-nothing
sales saves, restock locking, closing, retention, integrity checks and backups.
Pricing maths comes from :mod:`pricing`; this module never formats UI text
beyond user-facing validation messages.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import sys
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import pricing

log = logging.getLogger("easyfit.storage")

SCHEMA_VERSION = 3
RETENTION_DAYS = 60
CLOCK_JUMP_DAYS = 14
DAILY_BACKUPS_KEPT = 60
PRE_DELETE_BACKUPS_KEPT = 20
PRE_RESTORE_BACKUPS_KEPT = 20
MAX_NAME_LENGTH = 60
MAX_INVENTORY = 100_000
MAX_PRICE = 100_000
MAX_PIECES = 100_000
MAX_DAYS_AHEAD = 366
MAX_COST = 100_000_000
MAX_BALE_LENGTH = 60

DAILY_PREFIX = "easyfit-daily-"
PRE_DELETE_PREFIX = "easyfit-pre-delete-"
PRE_RESTORE_PREFIX = "easyfit-pre-restore-"
PRE_UPGRADE_PREFIX = "easyfit-pre-upgrade-"
PRE_UPGRADE_BACKUPS_KEPT = 20

REQUIRED_TABLES = {"items", "batches", "daily_sales", "app_meta"}

# Version 1 exactly as 1.0.x created it. Later versions change it only through MIGRATIONS.
SCHEMA_V1 = """
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE batches (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    batch_num INTEGER NOT NULL,
    arrival_date TEXT NOT NULL,
    arrival_price INTEGER NOT NULL CHECK (arrival_price >= 25 AND arrival_price % 25 = 0),
    initial_inventory INTEGER NOT NULL CHECK (initial_inventory > 0),
    locked_start_date TEXT,
    sold_out_date TEXT,
    UNIQUE (item_id, batch_num)
);
CREATE TABLE daily_sales (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    sale_date TEXT NOT NULL,
    pieces_sold INTEGER NOT NULL CHECK (pieces_sold >= 0),
    UNIQUE (batch_id, sale_date)
);
CREATE TABLE app_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX idx_batches_item ON batches(item_id);
"""


def _statements(sql: str) -> list[str]:
    return [s for s in (part.strip() for part in sql.split(";")) if s]


def _create_v1(conn: sqlite3.Connection) -> None:
    for stmt in _statements(SCHEMA_V1):
        conn.execute(stmt)


def _add_arrival_details(conn: sqlite3.Connection) -> None:
    """v2: optional cost and bale name per arrival. Records only; pricing never reads them."""
    conn.execute("ALTER TABLE batches ADD COLUMN cost INTEGER CHECK (cost IS NULL OR cost >= 0)")
    conn.execute("ALTER TABLE batches ADD COLUMN bale_name TEXT")


def _add_closed_date(conn: sqlite3.Connection) -> None:
    """v3: the last day on sale of an arrival closed with pieces left."""
    conn.execute("ALTER TABLE batches ADD COLUMN closed_date TEXT")


# MIGRATIONS[n] takes a database from version n to n + 1. A new database runs
# every step, so it always ends up identical to an upgraded one.
MIGRATIONS = [_create_v1, _add_arrival_details, _add_closed_date]


class ValidationError(Exception):
    """A problem the shop owner can fix; the message is shown as-is."""


def default_db_path() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "EasyFit Pricing" / "easyfit.db"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "EasyFit Pricing" / "easyfit.db"
    return Path.home() / ".local" / "share" / "EasyFit Pricing" / "easyfit.db"


def fmt_day(d: date) -> str:
    """``Mon 7 Dec 2026`` style date for messages."""
    return f"{d:%a} {d.day} {d:%b %Y}"


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _date(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None


def _plain_int(value, label: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        elif isinstance(value, str) and re.fullmatch(r"\s*\d+\s*", value):
            value = int(value)
        else:
            raise ValidationError(f"{label} must be a whole number.")
    if value < lo or value > hi:
        raise ValidationError(f"{label} must be between {lo:,} and {hi:,}.")
    return value


def clean_name(name) -> str:
    if not isinstance(name, str):
        raise ValidationError("Item name is required.")
    name = " ".join(name.split())
    if not name:
        raise ValidationError("Item name is required.")
    if len(name) > MAX_NAME_LENGTH:
        raise ValidationError(f"Item name must be {MAX_NAME_LENGTH} characters or fewer.")
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValidationError("Item name can't contain control characters.")
    return name


def clean_cost(value) -> int | None:
    """What an arrival cost, in whole pesos. ``None`` or blank means "not entered", which is not ₱0."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _plain_int(value, "Cost", 0, MAX_COST)


def clean_bale_name(value) -> str | None:
    """A bale label: trimmed, inner spaces collapsed. Blank means "not entered"."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError("Bale name must be text.")
    if any(unicodedata.category(c) == "Cc" for c in value):
        raise ValidationError("Bale name can't contain control characters.")
    value = " ".join(value.split())
    if not value:
        return None
    if len(value) > MAX_BALE_LENGTH:
        raise ValidationError(f"Bale name must be {MAX_BALE_LENGTH} characters or fewer.")
    return value


def _parse_day(value, label: str = "Date") -> date:
    try:
        return pricing.parse_date(value)
    except ValueError as exc:
        raise ValidationError(f"{label}: {exc}") from exc


def _readonly_uri(path) -> str:
    """SQLite read-only URI for ``path``, escaped so ``#``, ``?`` and ``%`` in folder names survive."""
    return Path(path).resolve().as_uri() + "?mode=ro"


def check_database_file(path: Path) -> str | None:
    """Return an error message if ``path`` is not a healthy EasyFit database."""
    try:
        conn = sqlite3.connect(_readonly_uri(path), uri=True)
    except sqlite3.Error as exc:
        return f"That file can't be opened as a database ({exc})."
    try:
        result = conn.execute("PRAGMA quick_check").fetchone()[0]
        if result != "ok":
            return f"That backup failed its integrity check ({result})."
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not REQUIRED_TABLES <= tables:
            return "That file is not an EasyFit Pricing backup."
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            return "That backup was made by a newer version of EasyFit Pricing."
    except sqlite3.DatabaseError as exc:
        return f"That file is not a valid database ({exc})."
    finally:
        conn.close()
    return None


class Storage:
    def __init__(self, path, today_fn=date.today):
        self.path = Path(path)
        self.today_fn = today_fn
        self.warnings: list[str] = []
        self.corrupt = False
        self.conn: sqlite3.Connection | None = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._open()

    # ------------------------------------------------------------ lifecycle

    @property
    def backup_dir(self) -> Path:
        return self.path.parent / "backups"

    def _open(self) -> None:
        conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        self.conn = conn
        # Integrity check before anything writes to the file.
        try:
            result = conn.execute("PRAGMA quick_check").fetchone()[0]
        except sqlite3.DatabaseError as exc:
            result = str(exc)
        if result != "ok":
            self.corrupt = True
            self.warnings.append(
                "The database failed its integrity check. Your data may be damaged — "
                "use Restore Backup to go back to a recent backup."
            )
            log.error("quick_check failed: %s", result)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = FULL")
        try:
            self._migrate()
        except BaseException:
            self.close()
            raise

    def _migrate(self) -> None:
        """Run each pending step of MIGRATIONS in its own transaction, oldest first."""
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        target = SCHEMA_VERSION
        if version > target:
            raise RuntimeError("This database was created by a newer version of EasyFit Pricing.")
        if version == target:
            return
        if version > 0 and self.conn.execute("SELECT EXISTS (SELECT 1 FROM items)").fetchone()[0]:
            backup = self._safe_backup(
                self.backup_dir / f"{PRE_UPGRADE_PREFIX}v{target}-{self._stamp()}.db",
                PRE_UPGRADE_PREFIX, PRE_UPGRADE_BACKUPS_KEPT,
            )
            if backup is None:
                self.warnings.append(
                    "EasyFit Pricing couldn't save a backup before updating your data to this version. "
                    "Your data is fine; use Export Backup to save a copy now."
                )
            else:
                log.info("backed up version %d database to %s before upgrading", version, backup)
        for step in range(version, target):
            with self._tx():
                MIGRATIONS[step](self.conn)
                self.conn.execute(f"PRAGMA user_version = {step + 1}")
            log.info("database upgraded to version %d", step + 1)

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    @contextmanager
    def _tx(self):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    # ------------------------------------------------------------ meta

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO app_meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def check_clock(self, today: date | None = None) -> list[str]:
        """Warn when the system date jumped backwards or far forwards."""
        today = today or self.today_fn()
        warnings: list[str] = []
        last = _date(self.get_meta("last_opened_date"))
        if last is not None:
            if today < last:
                warnings.append(
                    f"Your computer's date ({fmt_day(today)}) is earlier than the last time "
                    f"EasyFit Pricing was opened ({fmt_day(last)}). Check the computer's clock before saving sales."
                )
            elif today > last + timedelta(days=CLOCK_JUMP_DAYS):
                warnings.append(
                    f"It's been more than {CLOCK_JUMP_DAYS} days since EasyFit Pricing was last opened "
                    f"({fmt_day(last)}). If that's not right, check the computer's clock. "
                    "Unentered selling days count as 0 sold."
                )
        if last is None or today > last:
            self.set_meta("last_opened_date", today.isoformat())
        return warnings

    # ------------------------------------------------------------ loading

    def load_items(self) -> list[dict]:
        """Every item with its batches (by batch_num) and their saved sales."""
        items: dict[int, dict] = {}
        for r in self.conn.execute("SELECT id, name, created_at FROM items ORDER BY id"):
            items[r["id"]] = {"id": r["id"], "name": r["name"], "created_at": r["created_at"], "batches": []}
        batches: dict[int, dict] = {}
        for r in self.conn.execute("SELECT * FROM batches ORDER BY item_id, batch_num"):
            b = {
                "id": r["id"],
                "item_id": r["item_id"],
                "batch_num": r["batch_num"],
                "arrival_date": _date(r["arrival_date"]),
                "arrival_price": r["arrival_price"],
                "initial_inventory": r["initial_inventory"],
                "locked_start_date": _date(r["locked_start_date"]),
                "sold_out_date": _date(r["sold_out_date"]),
                "cost": r["cost"],
                "bale_name": r["bale_name"],
                "closed_date": _date(r["closed_date"]),
                "sales": {},
            }
            batches[b["id"]] = b
            items[b["item_id"]]["batches"].append(b)
        for r in self.conn.execute("SELECT batch_id, sale_date, pieces_sold FROM daily_sales"):
            batches[r["batch_id"]]["sales"][_date(r["sale_date"])] = r["pieces_sold"]
        return list(items.values())

    def load_item(self, item_id: int) -> dict | None:
        for item in self.load_items():
            if item["id"] == item_id:
                return item
        return None

    def all_names(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT name FROM items ORDER BY name COLLATE NOCASE")]

    def find_item_by_name(self, name: str) -> dict | None:
        key = name.casefold()
        for r in self.conn.execute("SELECT id, name FROM items"):
            if r["name"].casefold() == key:
                return {"id": r["id"], "name": r["name"]}
        return None

    @staticmethod
    def is_hidden(item: dict, today: date) -> bool:
        """Items whose latest batch sold out or was closed more than 60 days ago are hidden from the price pages."""
        if not item["batches"]:
            return True
        last = item["batches"][-1]
        ended = last["closed_date"] or last["sold_out_date"]
        return ended is not None and (today - ended).days > RETENTION_DAYS

    def visible_items(self, today: date | None = None) -> list[dict]:
        today = today or self.today_fn()
        return [i for i in self.load_items() if not self.is_hidden(i, today)]

    # ------------------------------------------------------------ arrivals

    def add_arrival(self, name, initial_inventory, arrival_date, arrival_price, cost=None, bale_name=None) -> dict:
        name = clean_name(name)
        inv = _plain_int(initial_inventory, "Initial inventory", 1, MAX_INVENTORY)
        price = _plain_int(arrival_price, "Arrival price", pricing.PRICE_STEP, MAX_PRICE)
        if price % pricing.PRICE_STEP:
            raise ValidationError("Arrival price must be a multiple of ₱25 (₱25, ₱50, ₱75 …).")
        requested = _parse_day(arrival_date, "Arrival date")
        arrival = pricing.to_selling_day(requested)
        today = self.today_fn()
        if arrival > today + timedelta(days=MAX_DAYS_AHEAD):
            raise ValidationError("Arrival date can't be more than a year from today.")
        cost = clean_cost(cost)
        bale_name = clean_bale_name(bale_name)
        with self._tx():
            bale_name = self._existing_bale_spelling(bale_name)
            existing = self.find_item_by_name(name)
            if existing:
                item_id = existing["id"]
                last = self.conn.execute(
                    "SELECT batch_num, arrival_date FROM batches WHERE item_id = ? ORDER BY batch_num DESC LIMIT 1",
                    (item_id,),
                ).fetchone()
                last_arrival = _date(last["arrival_date"])
                if arrival < last_arrival:
                    raise ValidationError(
                        f"{existing['name']}: the new arrival date can't be before batch "
                        f"{last['batch_num']}'s arrival ({fmt_day(last_arrival)})."
                    )
                batch_num = last["batch_num"] + 1
                locked = None
            else:
                cur = self.conn.execute(
                    "INSERT INTO items(name, created_at) VALUES(?, ?)",
                    (name, datetime.now().isoformat(timespec="seconds")),
                )
                item_id = cur.lastrowid
                batch_num = 1
                locked = arrival
            cur = self.conn.execute(
                "INSERT INTO batches(item_id, batch_num, arrival_date, arrival_price, initial_inventory, "
                "locked_start_date, cost, bale_name) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (item_id, batch_num, arrival.isoformat(), price, inv, _iso(locked), cost, bale_name),
            )
            batch_id = cur.lastrowid
            self._reevaluate_item(item_id)
        return {
            "item_id": item_id,
            "batch_id": batch_id,
            "batch_num": batch_num,
            "arrival_date": arrival.isoformat(),
            "shifted_from_sunday": requested != arrival,
        }

    def rename_item(self, item_id, new_name) -> str:
        new_name = clean_name(new_name)
        with self._tx():
            row = self.conn.execute("SELECT name FROM items WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                raise ValidationError("That item no longer exists.")
            clash = self.find_item_by_name(new_name)
            if clash and clash["id"] != item_id:
                raise ValidationError(f"There's already an item called {clash['name']}.")
            self.conn.execute("UPDATE items SET name = ? WHERE id = ?", (new_name, item_id))
        return new_name

    # ------------------------------------------------------------ cost and bale (records only)

    def _existing_bale_spelling(self, bale_name: str | None, exclude_batch: int | None = None) -> str | None:
        """Reuse the first spelling of a bale name that differs only in case or spacing.

        The arrival being edited is left out, so the only arrival using a name can still respell it.
        """
        if bale_name is None:
            return None
        key = bale_name.casefold()
        rows = self.conn.execute(
            "SELECT bale_name, MIN(id) AS first FROM batches "
            "WHERE bale_name IS NOT NULL AND id IS NOT ? GROUP BY bale_name",
            (exclude_batch,),
        ).fetchall()
        matches = sorted((r["first"], r["bale_name"]) for r in rows if r["bale_name"].casefold() == key)
        return matches[0][1] if matches else bale_name

    def list_bale_names(self) -> list[str]:
        """Distinct bale names, A to Z, ignoring case."""
        seen: dict[str, str] = {}
        for r in self.conn.execute(
            "SELECT bale_name, MIN(id) AS first FROM batches WHERE bale_name IS NOT NULL "
            "GROUP BY bale_name ORDER BY first"
        ):
            seen.setdefault(r["bale_name"].casefold(), r["bale_name"])
        return sorted(seen.values(), key=lambda n: (n.casefold(), n))

    def update_arrival_details(self, batch_id, cost, bale_name) -> dict:
        """Change an arrival's cost and bale name. Nothing else, so no price or state can move."""
        batch_id = _plain_int(batch_id, "Arrival", 1, 2**62)
        cost = clean_cost(cost)
        bale_name = clean_bale_name(bale_name)
        with self._tx():
            if self.conn.execute("SELECT 1 FROM batches WHERE id = ?", (batch_id,)).fetchone() is None:
                raise ValidationError("That arrival no longer exists. Refresh and try again.")
            bale_name = self._existing_bale_spelling(bale_name, exclude_batch=batch_id)
            self.conn.execute("UPDATE batches SET cost = ?, bale_name = ? WHERE id = ?", (cost, bale_name, batch_id))
        return {"batch_id": batch_id, "cost": cost, "bale_name": bale_name}

    # ------------------------------------------------------------ closing

    @staticmethod
    def last_day_range(batch: dict, today: date) -> tuple[date, date]:
        """Earliest and latest day a batch can be closed on: from its last sale (or its start) to today."""
        sold_days = [d for d, n in batch["sales"].items() if n > 0]
        return (max([batch["locked_start_date"], *sold_days]),
                today if pricing.is_selling_day(today) else pricing.prev_selling_day(today))

    @staticmethod
    def newer_batch_in_use(batches: list[dict], index: int, sales: list[dict] | None = None) -> str | None:
        """Why the batches after ``index`` can't go back to waiting, or ``None`` when they can."""
        for j in range(index + 1, len(batches)):
            num = batches[j]["batch_num"]
            if sum((sales[j] if sales else batches[j]["sales"]).values()) > 0:
                return f"batch {num} already has sales. Use Correct sales to clear batch {num}'s sales first."
            if batches[j]["closed_date"] is not None:
                return f"batch {num} is closed. Reopen batch {num} first."
        return None

    def _batch_in_item(self, batch_id) -> tuple[dict, int, str]:
        batch_id = _plain_int(batch_id, "Arrival", 1, 2**62)
        row = self.conn.execute("SELECT item_id FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if row is None:
            raise ValidationError("That arrival no longer exists. Refresh and try again.")
        item = self.load_item(row["item_id"])
        index = next(i for i, b in enumerate(item["batches"]) if b["id"] == batch_id)
        label = item["name"] if len(item["batches"]) == 1 else f"{item['name']} (batch {item['batches'][index]['batch_num']})"
        return item, index, label

    def close_arrival(self, batch_id, last_day=None) -> dict:
        """End a batch that still has pieces left. ``last_day`` is its last day on sale (today by default).

        The leftover pieces stay on record and are never counted as sold. A
        waiting restock then starts the way it does after a sell-out.
        """
        with self._tx():
            item, index, label = self._batch_in_item(batch_id)
            b = item["batches"][index]
            today = self.today_fn()
            if b["closed_date"] is not None:
                raise ValidationError(f"{label} is already closed.")
            if b["sold_out_date"] is not None:
                raise ValidationError(f"{label} is already sold out, so there is nothing to close.")
            start = b["locked_start_date"]
            if start is None or start > today:
                raise ValidationError(f"{label} isn't on sale yet, so it can't be closed.")
            earliest, latest = self.last_day_range(b, today)
            day = latest if last_day in (None, "") else _parse_day(last_day, "Last day on sale")
            if not pricing.is_selling_day(day):
                raise ValidationError("The shop is closed on Sundays. Pick the last day it was on sale.")
            if day > latest:
                raise ValidationError("The last day on sale can't be later than today.")
            if day < start:
                raise ValidationError(f"{label} went on sale {fmt_day(start)}. The last day can't be before that.")
            if day < earliest:
                raise ValidationError(f"{label} has sales on {fmt_day(earliest)}. The last day can't be before that.")
            self.conn.execute("UPDATE batches SET closed_date = ? WHERE id = ?", (day.isoformat(), b["id"]))
            self._reevaluate_item(item["id"])
        return {"batch_id": b["id"], "closed_date": day.isoformat(),
                "stock_left": b["initial_inventory"] - sum(b["sales"].values())}

    def reopen_arrival(self, batch_id) -> dict:
        """Undo :meth:`close_arrival`. Newer batches go back to waiting, so none may be in use yet."""
        with self._tx():
            item, index, label = self._batch_in_item(batch_id)
            b = item["batches"][index]
            if b["closed_date"] is None:
                raise ValidationError(f"{label} isn't closed.")
            blocked = self.newer_batch_in_use(item["batches"], index)
            if blocked:
                raise ValidationError(f"{label} can't be reopened: {blocked}")
            self.conn.execute("UPDATE batches SET closed_date = NULL WHERE id = ?", (b["id"],))
            self._reevaluate_item(item["id"])
        return {"batch_id": b["id"]}

    # ------------------------------------------------------------ sales

    def save_sales(self, rows) -> dict:
        """Validate every ``(batch_id, sale_date, pieces_sold)`` row, then commit them together.

        Nothing is written unless every row passes. Returns the ids of the
        items that were touched.
        """
        parsed: dict[tuple[int, date], int] = {}
        for row in rows:
            try:
                batch_id, sale_date, pieces = row
            except (TypeError, ValueError):
                raise ValidationError("Each sales row needs a batch, a date and pieces sold.") from None
            batch_id = _plain_int(batch_id, "Batch", 1, 2**62)
            day = _parse_day(sale_date, "Sale date")
            if isinstance(pieces, (int, float)) and not isinstance(pieces, bool) and pieces < 0:
                raise ValidationError("Pieces sold can't be negative.")
            pieces = _plain_int(pieces, "Pieces sold", 0, MAX_PIECES)
            if not pricing.is_selling_day(day):
                raise ValidationError(f"The shop is closed on Sundays — nothing can be saved for {fmt_day(day)}.")
            if (batch_id, day) in parsed:
                raise ValidationError(f"{fmt_day(day)} is listed twice for the same batch.")
            parsed[(batch_id, day)] = pieces
        if not parsed:
            return {"items": []}

        with self._tx():
            owners = {}
            for (batch_id, _), _ in parsed.items():
                if batch_id in owners:
                    continue
                r = self.conn.execute("SELECT item_id FROM batches WHERE id = ?", (batch_id,)).fetchone()
                if r is None:
                    raise ValidationError("One of the batches no longer exists. Refresh and try again.")
                owners[batch_id] = r["item_id"]
            item_ids = sorted(set(owners.values()))
            for item_id in item_ids:
                self._apply_item_sales(item_id, {k: v for k, v in parsed.items() if owners[k[0]] == item_id})
        return {"items": item_ids}

    def _apply_item_sales(self, item_id: int, incoming: dict[tuple[int, date], int]) -> None:
        item = self.load_item(item_id)
        name = item["name"]
        batches = item["batches"]
        new_sales = [dict(b["sales"]) for b in batches]
        index = {b["id"]: i for i, b in enumerate(batches)}
        for (batch_id, day), pieces in incoming.items():
            new_sales[index[batch_id]][day] = pieces

        unlock: set[int] = set()
        for i, b in enumerate(batches):
            mine = sorted((day, n) for (bid, day), n in incoming.items() if bid == b["id"])
            if not mine:
                continue
            label = name if len(batches) == 1 else f"{name} (batch {b['batch_num']})"
            locked = b["locked_start_date"]
            if locked is None:
                raise ValidationError(f"{label} isn't on sale yet, so sales can't be saved for it.")
            for day, _ in mine:
                if day < locked:
                    raise ValidationError(f"{label} goes on sale {fmt_day(locked)} — no sales before then.")
                if b["closed_date"] is not None and day > b["closed_date"]:
                    raise ValidationError(
                        f"{label} was closed on {fmt_day(b['closed_date'])}. Reopen it to save later sales."
                    )
                for newer in batches[i + 1:]:
                    nl = newer["locked_start_date"]
                    if nl is not None and day >= nl:
                        raise ValidationError(
                            f"{label} ended {fmt_day(pricing.prev_selling_day(nl))} — batch "
                            f"{newer['batch_num']} went on sale {fmt_day(nl)}."
                        )
            inv = b["initial_inventory"]
            counted = {d: n for d, n in new_sales[i].items() if d >= locked}
            total = sum(counted.values())
            if total > inv:
                for day, n in mine:
                    remaining = inv - (total - counted.get(day, 0))
                    if n > remaining:
                        remaining = max(remaining, 0)
                        piece_word = "piece" if remaining == 1 else "pieces"
                        raise ValidationError(
                            f"{label}: only {remaining} {piece_word} left to sell on {fmt_day(day)} "
                            f"({inv} in stock at arrival)."
                        )
                raise ValidationError(f"{label}: total sales would be more than the {inv} pieces that arrived.")

            # Undo sell-out: a sold-out batch coming back while a newer batch is locked.
            # A closed batch has ended either way, so the newer batch keeps its start.
            was_sold_out = b["sold_out_date"] is not None
            now_sold_out = pricing.sold_out_date(inv, locked, new_sales[i]) is not None
            if was_sold_out and not now_sold_out and b["closed_date"] is None:
                locked_newer = [n for n in batches[i + 1:] if n["locked_start_date"] is not None]
                if locked_newer:
                    blocked = self.newer_batch_in_use(batches, i, new_sales)
                    if blocked:
                        raise ValidationError(f"{label} would no longer be sold out, but {blocked}")
                    unlock.update(n["id"] for n in batches[i + 1:])

        for (batch_id, day), pieces in incoming.items():
            self.conn.execute(
                "INSERT INTO daily_sales(batch_id, sale_date, pieces_sold) VALUES(?, ?, ?) "
                "ON CONFLICT(batch_id, sale_date) DO UPDATE SET pieces_sold = excluded.pieces_sold",
                (batch_id, day.isoformat(), pieces),
            )
        for batch_id in unlock:
            self.conn.execute("DELETE FROM daily_sales WHERE batch_id = ?", (batch_id,))
            self.conn.execute(
                "UPDATE batches SET locked_start_date = NULL, sold_out_date = NULL WHERE id = ?", (batch_id,)
            )
        self._reevaluate_item(item_id)

    def _reevaluate_item(self, item_id: int) -> None:
        """Recompute start locks and sold-out dates for one item's batches.

        A batch with sales, or one that was closed, keeps the start it already has.
        """
        item = self.load_item(item_id)
        prev_ended: date | None = None
        for i, b in enumerate(item["batches"]):
            in_use = sum(b["sales"].values()) > 0 or b["closed_date"] is not None
            if i == 0:
                locked = b["locked_start_date"] or pricing.to_selling_day(b["arrival_date"])
            elif prev_ended is not None:
                if b["locked_start_date"] is None or not in_use:
                    locked = max(pricing.to_selling_day(b["arrival_date"]), pricing.next_selling_day(prev_ended))
                else:
                    locked = b["locked_start_date"]
            else:
                locked = b["locked_start_date"] if in_use else None

            if locked is None:
                self.conn.execute("DELETE FROM daily_sales WHERE batch_id = ? AND pieces_sold = 0", (b["id"],))
                so = None
            else:
                self.conn.execute(
                    "DELETE FROM daily_sales WHERE batch_id = ? AND pieces_sold = 0 AND sale_date < ?",
                    (b["id"], locked.isoformat()),
                )
                so = pricing.sold_out_date(b["initial_inventory"], locked, b["sales"])
                last_day = so or b["closed_date"]
                if last_day is not None:
                    self.conn.execute(
                        "DELETE FROM daily_sales WHERE batch_id = ? AND pieces_sold = 0 AND sale_date > ?",
                        (b["id"], last_day.isoformat()),
                    )
            self.conn.execute(
                "UPDATE batches SET locked_start_date = ?, sold_out_date = ? WHERE id = ?",
                (_iso(locked), _iso(so), b["id"]),
            )
            prev_ended = b["closed_date"] or so

    # ------------------------------------------------------------ deletes

    def delete_newest_batch(self, item_id) -> dict:
        item = self.load_item(item_id)
        if item is None:
            raise ValidationError("That item no longer exists.")
        if len(item["batches"]) < 2:
            raise ValidationError("Only restocked items have a newest batch to delete. Use Delete item instead.")
        newest = item["batches"][-1]
        if sum(newest["sales"].values()) > 0:
            raise ValidationError(
                f"Batch {newest['batch_num']} of {item['name']} already has sales. "
                "Use Correct sales to clear them first."
            )
        backup = self.pre_delete_backup()
        with self._tx():
            self.conn.execute("DELETE FROM batches WHERE id = ?", (newest["id"],))
            self._reevaluate_item(item_id)
        return {"deleted_batch": newest["batch_num"], "backup": str(backup) if backup else None}

    def delete_item(self, item_id) -> dict:
        row = self.conn.execute("SELECT name FROM items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise ValidationError("That item no longer exists.")
        backup = self.pre_delete_backup()
        with self._tx():
            self.conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        return {"deleted": row["name"], "backup": str(backup) if backup else None}

    # ------------------------------------------------------------ backups

    def backup_to(self, target) -> Path:
        """Copy the live database to ``target`` with SQLite's backup API (tmp + atomic rename)."""
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        dst = sqlite3.connect(str(tmp))
        try:
            self.conn.backup(dst)
        finally:
            dst.close()
        os.replace(tmp, target)
        return target

    def _safe_backup(self, target: Path, prefix: str, keep: int) -> Path | None:
        try:
            out = self.backup_to(target)
            self._prune(prefix, keep)
            return out
        except Exception:  # backups must never block the app
            log.exception("backup failed: %s", target)
            try:
                tmp = target.with_name(target.name + ".tmp")
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            return None

    def _prune(self, prefix: str, keep: int) -> None:
        files = sorted(p for p in self.backup_dir.glob(prefix + "*.db"))
        for old in files[:-keep] if len(files) > keep else []:
            try:
                old.unlink()
            except OSError:
                log.warning("could not remove old backup %s", old)

    def daily_backup(self, today: date | None = None) -> Path | None:
        """One backup per day (also called on midnight rollover); keeps the newest 60."""
        today = today or self.today_fn()
        target = self.backup_dir / f"{DAILY_PREFIX}{today.isoformat()}.db"
        if target.exists():
            return None
        return self._safe_backup(target, DAILY_PREFIX, DAILY_BACKUPS_KEPT)

    def _stamp(self) -> str:
        return datetime.now().strftime("%Y%m%d-%H%M%S-%f")

    def pre_delete_backup(self) -> Path | None:
        target = self.backup_dir / f"{PRE_DELETE_PREFIX}{self._stamp()}.db"
        return self._safe_backup(target, PRE_DELETE_PREFIX, PRE_DELETE_BACKUPS_KEPT)

    def restore_from(self, source) -> Path | None:
        """Replace the live database with ``source`` after checking it.

        The current database is backed up first. Returns that backup's path.
        """
        source = Path(source)
        if not source.is_file():
            raise ValidationError("That backup file doesn't exist.")
        staged = self.path.with_name(self.path.name + ".restore.tmp")
        try:
            src = sqlite3.connect(_readonly_uri(source), uri=True)
            dst = sqlite3.connect(str(staged))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
        except sqlite3.Error as exc:
            if staged.exists():
                staged.unlink()
            raise ValidationError(f"That file can't be read as a database ({exc}).") from exc
        problem = check_database_file(staged)
        if problem:
            staged.unlink()
            raise ValidationError(problem)
        safety = self._safe_backup(
            self.backup_dir / f"{PRE_RESTORE_PREFIX}{self._stamp()}.db", PRE_RESTORE_PREFIX, PRE_RESTORE_BACKUPS_KEPT
        )
        self.close()
        try:
            os.replace(staged, self.path)
        finally:
            self.warnings = []
            self.corrupt = False
            self._open()
        return safety
