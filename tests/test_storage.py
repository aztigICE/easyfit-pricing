import sqlite3
from datetime import date, timedelta

import pytest

import storage
from storage import ValidationError

MON = date(2026, 11, 2)


def d(offset: int) -> date:
    return MON + timedelta(days=offset)


def batches_of(store, item_id):
    return store.load_item(item_id)["batches"]


def rows(store, table):
    return store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ---------------------------------------------------------------- schema

def test_new_database_is_empty_with_schema_and_pragmas(store):
    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == storage.SCHEMA_VERSION
    assert store.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert store.conn.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    tables = {r[0] for r in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"items", "batches", "daily_sales", "app_meta"} <= tables
    assert store.load_items() == []
    assert store.warnings == []


def test_reopen_keeps_data(tmp_path, clock):
    s = storage.Storage(tmp_path / "x.db", today_fn=clock)
    s.add_arrival("Shirt", 10, "2026-11-02", 100)
    s.close()
    s2 = storage.Storage(tmp_path / "x.db", today_fn=clock)
    assert [i["name"] for i in s2.load_items()] == ["Shirt"]
    s2.close()


def test_default_db_path_is_under_localappdata(monkeypatch):
    monkeypatch.setattr(storage.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\x\AppData\Local")
    p = storage.default_db_path()
    assert p.parts[-2:] == ("EasyFit Pricing", "easyfit.db")
    monkeypatch.setattr(storage.sys, "platform", "linux")
    p = storage.default_db_path()
    assert p.parts[-4:] == (".local", "share", "EasyFit Pricing", "easyfit.db")


def test_corrupt_database_warns_on_open(tmp_path, clock):
    path = tmp_path / "bad.db"
    s = storage.Storage(path, today_fn=clock)
    for i in range(300):
        s.add_arrival(f"Item {i:03d} " + "x" * 40, 10, "2026-11-02", 100)
    s.close()
    data = bytearray(path.read_bytes())
    page = 4096
    for off in range(page * 2 + 8, page * 2 + 200):
        data[off] = 0xAB
    path.write_bytes(bytes(data))
    s = storage.Storage(path, today_fn=clock)
    assert s.corrupt is True
    assert any("integrity check" in w for w in s.warnings)
    s.close()


# ---------------------------------------------------------------- arrivals

def test_add_first_arrival_locks_immediately(store):
    r = store.add_arrival("  Floral   Dress ", 20, "2026-11-02", 375)
    item = store.load_item(r["item_id"])
    assert item["name"] == "Floral Dress"
    b = item["batches"][0]
    assert b["batch_num"] == 1 and b["locked_start_date"] == MON


def test_sunday_arrival_shifts_to_monday(store):
    r = store.add_arrival("Cap", 5, "2026-11-08", 100)
    assert r["arrival_date"] == "2026-11-09" and r["shifted_from_sunday"] is True


@pytest.mark.parametrize("inv,price,msg", [
    (0, 100, "Initial inventory"),
    (5, 110, "multiple of ₱25"),
    (5, 0, "Arrival price"),
    ("abc", 100, "whole number"),
    (5, 2.5, "whole number"),
])
def test_arrival_validation(store, inv, price, msg):
    with pytest.raises(ValidationError, match=msg):
        store.add_arrival("Cap", inv, "2026-11-02", price)
    assert rows(store, "items") == 0


def test_blank_and_long_names_rejected(store):
    with pytest.raises(ValidationError):
        store.add_arrival("   ", 5, "2026-11-02", 100)
    with pytest.raises(ValidationError):
        store.add_arrival("x" * 61, 5, "2026-11-02", 100)


def test_names_are_unique_case_insensitively_and_restock_appends(store):
    a = store.add_arrival("Denim Jacket", 5, "2026-11-02", 500)
    b = store.add_arrival("denim JACKET", 8, "2026-11-04", 450)
    assert a["item_id"] == b["item_id"]
    assert b["batch_num"] == 2
    assert rows(store, "items") == 1


def test_restock_cannot_precede_latest_arrival(store):
    store.add_arrival("Tee", 5, "2026-11-04", 100)
    with pytest.raises(ValidationError, match="can't be before batch 1"):
        store.add_arrival("Tee", 5, "2026-11-03", 100)


def test_restock_after_sold_out_locks_immediately(store):
    r = store.add_arrival("Tee", 3, "2026-11-02", 100)
    b1 = batches_of(store, r["item_id"])[0]
    store.save_sales([(b1["id"], "2026-11-03", 3)])
    r2 = store.add_arrival("Tee", 4, "2026-11-03", 100)
    b2 = batches_of(store, r["item_id"])[1]
    assert b2["locked_start_date"] == d(2)  # day after sold-out
    # later arrival wins
    store.close()


def test_restock_after_sold_out_uses_later_arrival(store):
    r = store.add_arrival("Tee", 3, "2026-11-02", 100)
    b1 = batches_of(store, r["item_id"])[0]
    store.save_sales([(b1["id"], "2026-11-02", 3)])
    store.add_arrival("Tee", 4, "2026-11-10", 100)
    assert batches_of(store, r["item_id"])[1]["locked_start_date"] == d(8)


def test_restock_with_stock_left_stays_unlocked_until_sold_out(store):
    r = store.add_arrival("Tee", 3, "2026-11-02", 100)
    b1 = batches_of(store, r["item_id"])[0]
    store.add_arrival("Tee", 4, "2026-11-02", 100)
    b2 = batches_of(store, r["item_id"])[1]
    assert b2["locked_start_date"] is None
    with pytest.raises(ValidationError, match="isn't on sale yet"):
        store.save_sales([(b2["id"], "2026-11-03", 1)])
    store.save_sales([(b1["id"], "2026-11-02", 1), (b1["id"], "2026-11-03", 2)])
    b1, b2 = batches_of(store, r["item_id"])
    assert b1["sold_out_date"] == d(1)
    assert b2["locked_start_date"] == d(2)


# ---------------------------------------------------------------- cost and bale

def _details(store, batch_id):
    r = store.conn.execute("SELECT cost, bale_name FROM batches WHERE id = ?", (batch_id,)).fetchone()
    return r["cost"], r["bale_name"]


def test_arrival_details_are_optional_and_empty_is_not_zero(store):
    plain = store.add_arrival("Tee", 5, "2026-11-02", 100)
    free = store.add_arrival("Cap", 5, "2026-11-02", 100, cost=0, bale_name="")
    full = store.add_arrival("Dress", 5, "2026-11-02", 100, cost="1500", bale_name="  Bale   A ")
    assert _details(store, plain["batch_id"]) == (None, None)
    assert _details(store, free["batch_id"]) == (0, None)
    assert _details(store, full["batch_id"]) == (1500, "Bale A")
    loaded = {i["name"]: i["batches"][0] for i in store.load_items()}
    assert (loaded["Tee"]["cost"], loaded["Tee"]["bale_name"]) == (None, None)
    assert (loaded["Dress"]["cost"], loaded["Dress"]["bale_name"]) == (1500, "Bale A")


@pytest.mark.parametrize("cost, msg", [
    (-1, "between 0 and 100,000,000"), (100_000_001, "between 0 and 100,000,000"),
    (12.5, "whole number"), ("12.50", "whole number"), ("abc", "whole number"), (True, "whole number"),
])
def test_cost_validation(store, cost, msg):
    with pytest.raises(ValidationError, match=msg):
        store.add_arrival("Tee", 5, "2026-11-02", 100, cost=cost)
    assert store.load_items() == []


def test_cost_limits_accepted(store):
    a = store.add_arrival("Tee", 5, "2026-11-02", 100, cost=100_000_000)
    b = store.add_arrival("Cap", 5, "2026-11-02", 100, cost=12.0)
    assert _details(store, a["batch_id"])[0] == 100_000_000
    assert _details(store, b["batch_id"])[0] == 12


@pytest.mark.parametrize("bale, msg", [
    ("x" * 61, "60 characters"), ("Bale\x07A", "control characters"), ("Bale\nA", "control characters"),
    ("Bale\tA", "control characters"), ("Bale\x7fA", "control characters"), (42, "text"),
])
def test_bale_name_validation(store, bale, msg):
    with pytest.raises(ValidationError, match=msg):
        store.add_arrival("Tee", 5, "2026-11-02", 100, bale_name=bale)
    assert store.load_items() == []


def test_bale_names_reuse_the_first_spelling(store):
    a = store.add_arrival("Tee", 5, "2026-11-02", 100, bale_name="Bale A")
    b = store.add_arrival("Cap", 5, "2026-11-02", 100, bale_name="  bale   a ")
    c = store.add_arrival("Dress", 5, "2026-11-02", 100, bale_name="BALE A")
    assert {_details(store, r["batch_id"])[1] for r in (a, b, c)} == {"Bale A"}
    assert store.list_bale_names() == ["Bale A"]


def test_list_bale_names_sorted_a_to_z(store):
    for n, bale in enumerate(["mixed tops", "Bale B", None, "apparel 1", "bale b"]):
        store.add_arrival(f"Item {n}", 5, "2026-11-02", 100, bale_name=bale)
    assert store.list_bale_names() == ["apparel 1", "Bale B", "mixed tops"]


def test_update_arrival_details_changes_only_those_fields(store):
    item_id, batch_id = _item(store, inv=2)
    store.save_sales([(batch_id, d(0), 1), (batch_id, d(1), 1)])  # sold out
    before = dict(store.conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone())
    sales = store.conn.execute("SELECT * FROM daily_sales ORDER BY id").fetchall()
    result = store.update_arrival_details(batch_id, "250", " Bale  C ")
    assert result == {"batch_id": batch_id, "cost": 250, "bale_name": "Bale C"}
    after = dict(store.conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone())
    assert {k: v for k, v in after.items() if k not in ("cost", "bale_name")} == \
        {k: v for k, v in before.items() if k not in ("cost", "bale_name")}
    assert [tuple(r) for r in store.conn.execute("SELECT * FROM daily_sales ORDER BY id")] == [tuple(r) for r in sales]
    # Clearing puts both back to "not entered".
    store.update_arrival_details(batch_id, None, "")
    assert _details(store, batch_id) == (None, None)


def test_update_arrival_details_on_a_hidden_item(store, clock):
    _, batch_id = _item(store, inv=1)
    store.save_sales([(batch_id, d(0), 1)])
    clock.advance(90)
    assert store.visible_items() == []
    store.update_arrival_details(batch_id, 99, "Old bale")
    assert _details(store, batch_id) == (99, "Old bale")


def test_update_arrival_details_errors(store):
    _, batch_id = _item(store)
    with pytest.raises(ValidationError, match="no longer exists"):
        store.update_arrival_details(batch_id + 99, 1, "x")
    with pytest.raises(ValidationError, match="whole number"):
        store.update_arrival_details(batch_id, "1.5", "x")
    assert _details(store, batch_id) == (None, None)


def test_the_only_arrival_using_a_bale_can_change_its_spelling(store):
    a = store.add_arrival("Tee", 5, "2026-11-02", 100, bale_name="bale a")
    store.update_arrival_details(a["batch_id"], None, "Bale A")
    assert _details(store, a["batch_id"])[1] == "Bale A"
    b = store.add_arrival("Cap", 5, "2026-11-02", 100, bale_name="BALE a")
    store.update_arrival_details(a["batch_id"], None, "BALE A")  # Cap still uses "Bale A"
    assert {_details(store, a["batch_id"])[1], _details(store, b["batch_id"])[1]} == {"Bale A"}


# ---------------------------------------------------------------- sales

def _item(store, inv=10, price=100, arrival="2026-11-02", name="Tee"):
    r = store.add_arrival(name, inv, arrival, price)
    return r["item_id"], r["batch_id"]


def test_save_and_overwrite_sales(store):
    _, bid = _item(store)
    store.save_sales([(bid, "2026-11-02", 2)])
    store.save_sales([(bid, "2026-11-02", 3)])
    assert batches_of(store, 1)[0]["sales"] == {MON: 3}


def test_all_or_nothing_saves(store):
    _, b1 = _item(store, name="A")
    _, b2 = _item(store, name="B")
    with pytest.raises(ValidationError):
        store.save_sales([(b1, "2026-11-02", 2), (b2, "2026-11-02", 99)])
    assert rows(store, "daily_sales") == 0


def test_overselling_states_exact_remaining_pieces(store):
    _, bid = _item(store, inv=10)
    store.save_sales([(bid, "2026-11-02", 4), (bid, "2026-11-03", 3)])
    with pytest.raises(ValidationError, match=r"only 3 pieces left to sell on Wed 4 Nov 2026"):
        store.save_sales([(bid, "2026-11-04", 4)])
    with pytest.raises(ValidationError, match=r"only 5 pieces left to sell on Mon 2 Nov 2026"):
        store.save_sales([(bid, "2026-11-04", 2), (bid, "2026-11-02", 6)])
    store.save_sales([(bid, "2026-11-04", 3)])


@pytest.mark.parametrize("pieces", [-1, 1.5, "two", True])
def test_bad_pieces_rejected(store, pieces):
    _, bid = _item(store)
    with pytest.raises(ValidationError):
        store.save_sales([(bid, "2026-11-02", pieces)])


def test_sunday_sales_rejected(store):
    _, bid = _item(store)
    with pytest.raises(ValidationError, match="closed on Sundays"):
        store.save_sales([(bid, "2026-11-08", 1)])


def test_sales_before_start_rejected(store):
    _, bid = _item(store, arrival="2026-11-04")
    with pytest.raises(ValidationError, match="goes on sale"):
        store.save_sales([(bid, "2026-11-03", 1)])


def test_sales_on_or_after_newer_locked_start_rejected(store):
    item_id, b1 = _item(store, inv=2)
    store.save_sales([(b1, "2026-11-02", 2)])
    store.add_arrival("Tee", 5, "2026-11-02", 100)
    with pytest.raises(ValidationError, match="went on sale"):
        store.save_sales([(b1, "2026-11-03", 0)])


def test_unknown_batch_and_duplicate_rows(store):
    _, bid = _item(store)
    with pytest.raises(ValidationError, match="no longer exists"):
        store.save_sales([(999, "2026-11-02", 1)])
    with pytest.raises(ValidationError, match="twice"):
        store.save_sales([(bid, "2026-11-02", 1), (bid, "2026-11-02", 2)])


def test_moving_pieces_across_days_changes_sold_out_date(store):
    item_id, b1 = _item(store, inv=5)
    store.save_sales([(b1, "2026-11-02", 2), (b1, "2026-11-03", 3)])
    assert batches_of(store, item_id)[0]["sold_out_date"] == d(1)
    store.save_sales([(b1, "2026-11-02", 0), (b1, "2026-11-03", 2), (b1, "2026-11-04", 3)])
    b = batches_of(store, item_id)[0]
    assert b["sold_out_date"] == d(2)
    assert sum(b["sales"].values()) == 5


def test_sold_out_date_moving_earlier_drops_trailing_zero_rows(store):
    item_id, b1 = _item(store, inv=5)
    store.save_sales([(b1, "2026-11-02", 2), (b1, "2026-11-03", 0), (b1, "2026-11-04", 3)])
    store.save_sales([(b1, "2026-11-02", 5), (b1, "2026-11-04", 0)])
    b = batches_of(store, item_id)[0]
    assert b["sold_out_date"] == MON
    assert set(b["sales"]) == {MON}


def test_undo_sell_out_allowed_when_newer_batch_has_no_sales(store):
    item_id, b1 = _item(store, inv=3)
    store.save_sales([(b1, "2026-11-02", 3)])
    store.add_arrival("Tee", 4, "2026-11-02", 100)
    b2 = batches_of(store, item_id)[1]
    assert b2["locked_start_date"] == d(1)
    store.save_sales([(b2["id"], "2026-11-03", 0)])  # saved zero row is fine
    store.save_sales([(b1, "2026-11-02", 2)])
    b1r, b2r = batches_of(store, item_id)
    assert b1r["sold_out_date"] is None
    assert b2r["locked_start_date"] is None
    assert b2r["sales"] == {}


def test_undo_sell_out_refused_when_newer_batch_has_sales(store):
    item_id, b1 = _item(store, inv=3)
    store.save_sales([(b1, "2026-11-02", 3)])
    store.add_arrival("Tee", 4, "2026-11-02", 100)
    b2 = batches_of(store, item_id)[1]
    store.save_sales([(b2["id"], "2026-11-03", 1)])
    with pytest.raises(ValidationError, match="Correct sales"):
        store.save_sales([(b1, "2026-11-02", 2)])
    b1r, b2r = batches_of(store, item_id)
    assert b1r["sales"] == {MON: 3}
    assert b2r["locked_start_date"] == d(1)


def test_relock_moves_with_sold_out_when_newer_batch_has_no_sales(store):
    item_id, b1 = _item(store, inv=3)
    store.save_sales([(b1, "2026-11-02", 1), (b1, "2026-11-03", 2)])
    store.add_arrival("Tee", 4, "2026-11-02", 100)
    assert batches_of(store, item_id)[1]["locked_start_date"] == d(2)
    store.save_sales([(b1, "2026-11-02", 3), (b1, "2026-11-03", 0)])
    assert batches_of(store, item_id)[1]["locked_start_date"] == d(1)


# ---------------------------------------------------------------- retention

def test_retention_hides_after_60_days_and_restock_revives(store, clock):
    item_id, b1 = _item(store, inv=1)
    store.save_sales([(b1, "2026-11-02", 1)])
    clock.today = MON + timedelta(days=60)
    assert [i["id"] for i in store.visible_items()] == [item_id]
    clock.today = MON + timedelta(days=61)
    assert store.visible_items() == []
    assert store.all_names() == ["Tee"]  # still in autocomplete
    assert len(store.load_items()) == 1  # still in SQLite
    store.add_arrival("tee", 5, clock.today.isoformat(), 100)
    assert [i["id"] for i in store.visible_items()] == [item_id]


# ---------------------------------------------------------------- rename / delete

def test_rename_checks_uniqueness(store):
    a, _ = _item(store, name="Tee")
    b, _ = _item(store, name="Cap")
    assert store.rename_item(a, "TEE") == "TEE"
    with pytest.raises(ValidationError, match="already an item"):
        store.rename_item(b, "tee")


def test_delete_newest_batch_rules(store):
    item_id, b1 = _item(store, inv=3)
    with pytest.raises(ValidationError, match="Only restocked"):
        store.delete_newest_batch(item_id)
    store.save_sales([(b1, "2026-11-02", 3)])
    store.add_arrival("Tee", 4, "2026-11-02", 100)
    b2 = batches_of(store, item_id)[1]
    store.save_sales([(b2["id"], "2026-11-03", 1)])
    with pytest.raises(ValidationError, match="already has sales"):
        store.delete_newest_batch(item_id)
    store.save_sales([(b2["id"], "2026-11-03", 0)])
    out = store.delete_newest_batch(item_id)
    assert out["deleted_batch"] == 2
    assert len(batches_of(store, item_id)) == 1
    assert list(store.backup_dir.glob(storage.PRE_DELETE_PREFIX + "*.db"))


def test_delete_item_cascades_and_backs_up(store):
    item_id, b1 = _item(store)
    store.save_sales([(b1, "2026-11-02", 1)])
    out = store.delete_item(item_id)
    assert out["deleted"] == "Tee" and out["backup"]
    assert rows(store, "items") == rows(store, "batches") == rows(store, "daily_sales") == 0


# ---------------------------------------------------------------- clock guard

def test_clock_guard(store, clock):
    assert store.check_clock() == []
    assert store.get_meta("last_opened_date") == "2026-11-02"
    clock.today = MON - timedelta(days=1)
    assert "earlier than" in store.check_clock()[0]
    assert store.get_meta("last_opened_date") == "2026-11-02"  # never moves backwards
    clock.today = MON + timedelta(days=14)
    assert store.check_clock() == []
    clock.today = MON + timedelta(days=29)
    assert "more than 14 days" in store.check_clock()[0]


# ---------------------------------------------------------------- backups

def test_daily_backup_once_per_day_and_prunes_to_60(store, clock):
    first = store.daily_backup()
    assert first and first.exists()
    assert store.daily_backup() is None
    for i in range(1, 70):
        clock.today = MON + timedelta(days=i)
        store.daily_backup()
    files = sorted(store.backup_dir.glob(storage.DAILY_PREFIX + "*.db"))
    assert len(files) == 60
    assert files[-1].name == f"{storage.DAILY_PREFIX}{clock.today.isoformat()}.db"
    assert not list(store.backup_dir.glob("*.tmp"))
    con = sqlite3.connect(files[-1])
    assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    con.close()


def test_pre_delete_backups_keep_20(store):
    for _ in range(25):
        assert store.pre_delete_backup() is not None
    assert len(list(store.backup_dir.glob(storage.PRE_DELETE_PREFIX + "*.db"))) == 20


def test_backup_errors_never_block(store):
    store.backup_dir.parent.mkdir(exist_ok=True)
    store.backup_dir.write_text("not a folder")
    assert store.daily_backup() is None
    assert store.pre_delete_backup() is None
    item_id, _ = _item(store)
    assert store.delete_item(item_id)["backup"] is None


def test_export_and_restore_backup(store, tmp_path):
    _item(store, name="Before")
    exported = store.backup_to(tmp_path / "out" / "copy.db")
    assert storage.check_database_file(exported) is None
    _item(store, name="After")
    safety = store.restore_from(exported)
    assert safety is not None and safety.exists()
    assert [i["name"] for i in store.load_items()] == ["Before"]
    # the pre-restore safety copy holds the replaced data
    assert storage.check_database_file(safety) is None


@pytest.mark.parametrize("folder", ["Mom's #1 backups", "50% off", "100%41 sure", "a&b=c"])
def test_restore_from_folders_with_url_characters(store, tmp_path, folder):
    _item(store, name="Before")
    exported = store.backup_to(tmp_path / folder / "copy.db")
    assert storage.check_database_file(exported) is None
    _item(store, name="After")
    store.restore_from(exported)
    assert [i["name"] for i in store.load_items()] == ["Before"]
    assert sorted(p.name for p in (tmp_path / folder).iterdir()) == ["copy.db"]


def test_restore_rejects_bad_files_and_keeps_current(store, tmp_path):
    _item(store, name="Keep")
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"definitely not sqlite" * 100)
    with pytest.raises(ValidationError):
        store.restore_from(junk)
    other = tmp_path / "other.db"
    con = sqlite3.connect(other)
    con.execute("CREATE TABLE t(x)")
    con.commit()
    con.close()
    with pytest.raises(ValidationError, match="not an EasyFit"):
        store.restore_from(other)
    with pytest.raises(ValidationError, match="doesn't exist"):
        store.restore_from(tmp_path / "missing.db")
    assert [i["name"] for i in store.load_items()] == ["Keep"]


@pytest.mark.parametrize("platform, parts", [
    ("darwin", ("Library", "Application Support", "EasyFit Pricing", "easyfit.db")),
    ("linux", (".local", "share", "EasyFit Pricing", "easyfit.db")),
])
def test_default_data_folder_per_platform(monkeypatch, tmp_path, platform, parts):
    monkeypatch.setattr(storage.sys, "platform", platform)
    monkeypatch.setattr(storage.Path, "home", classmethod(lambda cls: tmp_path))
    assert storage.default_db_path() == tmp_path.joinpath(*parts)
