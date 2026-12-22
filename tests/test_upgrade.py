"""Schema upgrades: a real v1 shop database opened by this version.

``fixtures/v1_shop.db`` was made by EasyFit Pricing 1.0.2 (schema v1): seven
items, nine arrivals, restocks, sold-out batches, a batch not on sale yet, an
item hidden by the 60-day rule, a Sunday arrival and names that look like
HTML and a formula. ``fixtures/v1_shop_snapshot.json`` holds what that version
showed on 1 Dec 2026: every price, forecast, calendar, performance figure,
3-week history, daily sheet and report row.
"""

import json
import shutil
import sqlite3
from datetime import date
from pathlib import Path

import pytest

import storage
from api import Api

FIXTURES = Path(__file__).parent / "fixtures"
V1_DB = FIXTURES / "v1_shop.db"
SNAPSHOT_DAY = date(2026, 12, 1)
V1_COLUMNS = {
    "items": "id, name, created_at",
    "batches": "id, item_id, batch_num, arrival_date, arrival_price, initial_inventory, "
               "locked_start_date, sold_out_date",
    "daily_sales": "id, batch_id, sale_date, pieces_sold",
    "app_meta": "key, value",
}
NEW_ITEM_ROW_KEYS = {"cost", "bale_name", "arrivals"}
NEW_ITEMS_KEYS = {"missing_details"}
NEW_PREVIEW_KEYS = {"inventory_items"}
NEW_DAILY_ROW_KEYS = {"closing"}


def _raw_rows(path: Path, version_expected: int | None = None) -> dict:
    con = sqlite3.connect(path)
    try:
        if version_expected is not None:
            assert con.execute("PRAGMA user_version").fetchone()[0] == version_expected
        return {t: con.execute(f"SELECT {cols} FROM {t} ORDER BY 1").fetchall() for t, cols in V1_COLUMNS.items()}
    finally:
        con.close()


def _schema(conn) -> list:
    return conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name").fetchall()


@pytest.fixture
def v1_copy(tmp_path):
    target = tmp_path / "shop" / "easyfit.db"
    target.parent.mkdir()
    shutil.copyfile(V1_DB, target)
    return target


def _json(value):
    return json.loads(json.dumps(value))


def _views(api: Api, perf_ids) -> dict:
    """Everything the snapshot recorded, from this version, with the new record fields removed."""
    items = _json(api.get_items())
    assert NEW_ITEMS_KEYS <= set(items)
    for key in NEW_ITEMS_KEYS:
        items.pop(key)
    for row in items["rows"]:
        assert NEW_ITEM_ROW_KEYS <= set(row)
        for key in NEW_ITEM_ROW_KEYS:
            row.pop(key)
    preview = _json(api.get_report_preview())
    assert NEW_PREVIEW_KEYS <= set(preview)
    for key in NEW_PREVIEW_KEYS:
        preview.pop(key)
    daily = {d: _json(api.get_daily(d)) for d in ("2026-11-06", "2026-11-13", "2026-11-30", "2026-12-01")}
    for row in (r for sheet in daily.values() for r in sheet["rows"]):
        assert row["closing"] is False
        for key in NEW_DAILY_ROW_KEYS:
            row.pop(key)
    return {
        "get_items": items,
        "get_forecast": _json(api.get_forecast()),
        "get_calendar_history": _json(api.get_calendar_history()),
        "get_performance": {i: _json(api.get_performance(int(i))) for i in perf_ids},
        "get_three_week": _json(api.get_three_week()),
        "get_three_week_earlier": _json(api.get_three_week("2026-11-14")),
        "get_daily": daily,
        "get_report_preview": preview,
        "report_data": _json(_report(api)),
    }


def _report(api):
    from api import _j
    return _j(api._report_data(None))


# ---------------------------------------------------------------- upgrade

def test_v1_database_upgrades_and_every_old_row_survives(v1_copy):
    before = _raw_rows(v1_copy, version_expected=1)
    s = storage.Storage(v1_copy, today_fn=lambda: SNAPSHOT_DAY)
    try:
        assert s.conn.execute("PRAGMA user_version").fetchone()[0] == storage.SCHEMA_VERSION == 3
        assert s.warnings == []
        for table, cols in V1_COLUMNS.items():
            after = [tuple(r) for r in s.conn.execute(f"SELECT {cols} FROM {table} ORDER BY 1")]
            assert after == before[table] and after, table
        details = s.conn.execute("SELECT cost, bale_name, closed_date FROM batches").fetchall()
        assert len(details) == 9 and all(tuple(r) == (None, None, None) for r in details)
        assert all(b["cost"] is None and b["bale_name"] is None for i in s.load_items() for b in i["batches"])
    finally:
        s.close()


def test_upgrade_takes_a_backup_of_the_old_file_first(v1_copy):
    before = _raw_rows(v1_copy)
    storage.Storage(v1_copy, today_fn=lambda: SNAPSHOT_DAY).close()
    backups = list((v1_copy.parent / "backups").glob("easyfit-pre-upgrade-v3-*.db"))
    assert len(backups) == 1
    assert _raw_rows(backups[0], version_expected=1) == before
    # Opening again finds nothing to upgrade and takes no second backup.
    storage.Storage(v1_copy, today_fn=lambda: SNAPSHOT_DAY).close()
    assert len(list((v1_copy.parent / "backups").glob("easyfit-pre-upgrade-*.db"))) == 1


def test_new_and_empty_databases_upgrade_without_a_backup(tmp_path):
    storage.Storage(tmp_path / "new.db").close()
    con = sqlite3.connect(tmp_path / "empty_v1.db")
    for stmt in filter(None, (x.strip() for x in storage.SCHEMA_V1.split(";"))):
        con.execute(stmt)
    con.execute("PRAGMA user_version = 1")
    con.commit()
    con.close()
    storage.Storage(tmp_path / "empty_v1.db").close()
    assert not list((tmp_path / "backups").glob("easyfit-pre-upgrade-*.db"))


def test_fresh_database_matches_an_upgraded_one(tmp_path, v1_copy):
    fresh = storage.Storage(tmp_path / "fresh.db")
    upgraded = storage.Storage(v1_copy, today_fn=lambda: SNAPSHOT_DAY)
    try:
        assert _schema(fresh.conn) == _schema(upgraded.conn)
        for s in (fresh, upgraded):
            assert s.conn.execute("PRAGMA user_version").fetchone()[0] == storage.SCHEMA_VERSION
        cols = [r[1] for r in fresh.conn.execute("PRAGMA table_info(batches)")]
        assert cols[-3:] == ["cost", "bale_name", "closed_date"]
    finally:
        fresh.close()
        upgraded.close()


def test_a_failed_upgrade_step_leaves_the_database_as_it_was(tmp_path, monkeypatch):
    s = storage.Storage(tmp_path / "x.db")
    s.add_arrival("Tee", 5, "2026-11-02", 100)
    s.close()

    def broken_step(conn):
        conn.execute("ALTER TABLE batches ADD COLUMN half_done TEXT")
        raise RuntimeError("step failed")

    monkeypatch.setattr(storage, "SCHEMA_VERSION", storage.SCHEMA_VERSION + 1)
    monkeypatch.setattr(storage, "MIGRATIONS", [*storage.MIGRATIONS, broken_step])
    with pytest.raises(RuntimeError, match="step failed"):
        storage.Storage(tmp_path / "x.db")
    con = sqlite3.connect(tmp_path / "x.db")
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] == len(storage.MIGRATIONS) - 1
        assert "half_done" not in [r[1] for r in con.execute("PRAGMA table_info(batches)")]
        assert con.execute("SELECT COUNT(*) FROM batches").fetchone()[0] == 1
    finally:
        con.close()


def test_a_v2_database_keeps_its_cost_and_bale(tmp_path, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(storage, "SCHEMA_VERSION", 2)
        con = sqlite3.connect(tmp_path / "v2.db", isolation_level=None)
        for step in storage.MIGRATIONS[:2]:
            step(con)
        con.execute("INSERT INTO items VALUES (1, 'Tee', '2026-11-02T08:00:00')")
        con.execute("INSERT INTO batches VALUES (1, 1, 1, '2026-11-02', 100, 5, '2026-11-02', NULL, 38, 'Wh Mix')")
        con.execute("PRAGMA user_version = 2")
        con.close()
    s = storage.Storage(tmp_path / "v2.db", today_fn=lambda: SNAPSHOT_DAY)
    try:
        batch = s.load_items()[0]["batches"][0]
        assert (batch["cost"], batch["bale_name"], batch["closed_date"]) == (38, "Wh Mix", None)
        assert len(list(s.backup_dir.glob("easyfit-pre-upgrade-v3-*.db"))) == 1
    finally:
        s.close()


def test_migrations_list_matches_the_schema_version():
    assert len(storage.MIGRATIONS) == storage.SCHEMA_VERSION


# ---------------------------------------------------------------- prices are untouched

def test_prices_are_identical_before_and_after_the_upgrade(v1_copy):
    snapshot = json.loads((FIXTURES / "v1_shop_snapshot.json").read_text(encoding="utf-8"))
    s = storage.Storage(v1_copy, today_fn=lambda: SNAPSHOT_DAY)
    try:
        api = Api(s, today_fn=lambda: SNAPSHOT_DAY, mode="serve")
        expected = {k: v for k, v in snapshot.items() if k not in ("made_by", "today")}
        perf_ids = list(snapshot["get_performance"])
        assert _views(api, perf_ids) == expected

        # Filling in cost and bale on every arrival, sold-out and hidden ones included, changes nothing.
        batch_ids = [r[0] for r in s.conn.execute("SELECT id FROM batches")]
        for n, batch_id in enumerate(batch_ids):
            r = api.update_arrival_details(batch_id, n * 1000, f"Bale {n % 3}")
            assert "error" not in r, r
        assert _views(api, perf_ids) == expected
        assert api.get_items()["missing_details"] == 0
    finally:
        s.close()


# ---------------------------------------------------------------- restore

def test_restoring_a_v1_backup_upgrades_it(store, v1_copy):
    store.add_arrival("Current", 5, "2026-11-02", 100)
    store.restore_from(v1_copy)
    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == storage.SCHEMA_VERSION
    names = {i["name"] for i in store.load_items()}
    assert {"Floral dress", "Old cap", "=1+1"} <= names and "Current" not in names
    assert list(store.backup_dir.glob("easyfit-pre-upgrade-v3-*.db"))
    assert list(store.backup_dir.glob("easyfit-pre-restore-*.db"))


def test_a_backup_from_a_newer_version_is_refused(store, v1_copy):
    store.add_arrival("Keep", 5, "2026-11-02", 100)
    con = sqlite3.connect(v1_copy)
    con.execute(f"PRAGMA user_version = {storage.SCHEMA_VERSION + 1}")
    con.commit()
    con.close()
    assert "newer version" in storage.check_database_file(v1_copy)
    with pytest.raises(storage.ValidationError, match="newer version"):
        store.restore_from(v1_copy)
    assert [i["name"] for i in store.load_items()] == ["Keep"]
