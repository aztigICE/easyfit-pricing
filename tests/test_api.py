import base64
import json
import threading
import urllib.error
import urllib.request
from datetime import date, timedelta
from http.server import ThreadingHTTPServer
from io import BytesIO

import pytest
from openpyxl import load_workbook

import main
import pricing
from api import Api

MON = date(2026, 11, 2)


def d(offset: int) -> date:
    return MON + timedelta(days=offset)


class FakeDialogs:
    def __init__(self, save=None, open_=None):
        self.save, self.open_, self.opened = save, open_, []

    def save_file(self, filename, kind):
        self.last_filename = filename
        return self.save

    def open_file(self, kind):
        return self.open_

    def open_folder(self, path):
        self.opened.append(path)


@pytest.fixture
def api(store, clock):
    return Api(store, today_fn=clock, mode="serve")


def ok(result):
    assert "error" not in result, result
    json.dumps(result)  # always JSON-serialisable
    return result


def add(api, name, inv, arrival, price):
    return ok(api.add_arrival(name, inv, arrival, price))


# ---------------------------------------------------------------- basics

def test_bootstrap_and_startup_backup(api, store):
    r = ok(api.bootstrap())
    assert r["today"] == "2026-11-02" and r["has_items"] is False and r["is_sunday"] is False
    assert list(store.backup_dir.glob("easyfit-daily-*.db"))


def test_errors_are_returned_not_raised(api):
    assert "multiple of ₱25" in api.add_arrival("Tee", 5, "2026-11-02", 30)["error"]
    assert "error" in api.get_daily("not-a-date")
    assert "error" in api.rename_item(999, "x")
    assert "error" in api.delete_item(999)
    assert "error" in api.get_corrections(999)
    assert "error" in api.save_daily("2026-11-02", "nope")


def test_only_public_methods_are_endpoints(api):
    eps = main.public_endpoints(api)
    assert "get_daily" in eps and "save_daily" in eps
    assert not any(name.startswith("_") for name in eps)


# ---------------------------------------------------------------- daily sales

def test_daily_rows_and_live_fields(api, clock):
    add(api, "Dress", 231, "2026-11-02", 375)
    r = ok(api.get_daily("2026-11-02"))
    row = r["rows"][0]
    assert row["status"] == "New arrival" and row["price"] == 375
    assert row["stock_open"] == 231 and row["max_pieces"] == 231 and row["pieces_sold"] is None
    ok(api.save_daily("2026-11-02", [{"batch_id": row["batch_id"], "pieces_sold": 139}]))
    clock.today = d(1)
    row = ok(api.get_daily("2026-11-03"))["rows"][0]
    assert row["price"] == 350 and row["status"] == "Marked down" and row["old_price"] == 375
    assert row["stock_open"] == 92 and row["sold_before"] == 139


def test_daily_untouched_rows_save_as_zero(api, store):
    add(api, "A", 5, "2026-11-02", 100)
    add(api, "B", 5, "2026-11-02", 100)
    rows = ok(api.get_daily("2026-11-02"))["rows"]
    ok(api.save_daily("2026-11-02", [{"batch_id": rows[0]["batch_id"], "pieces_sold": 2},
                                    {"batch_id": rows[1]["batch_id"], "pieces_sold": None}]))
    sales = [b["sales"] for i in store.load_items() for b in i["batches"]]
    assert sales == [{MON: 2}, {MON: 0}]


def test_daily_oversell_error_and_nothing_saved(api, store):
    add(api, "A", 5, "2026-11-02", 100)
    add(api, "B", 5, "2026-11-02", 100)
    rows = ok(api.get_daily("2026-11-02"))["rows"]
    res = api.save_daily("2026-11-02", [{"batch_id": rows[0]["batch_id"], "pieces_sold": 1},
                                        {"batch_id": rows[1]["batch_id"], "pieces_sold": 6}])
    assert "only 5 pieces left" in res["error"]
    assert all(b["sales"] == {} for i in store.load_items() for b in i["batches"])


def test_sunday_is_closed(api):
    add(api, "A", 5, "2026-11-02", 100)
    r = ok(api.get_daily("2026-11-08"))
    assert r["closed"] is True and r["rows"] == []


def test_unentered_banner_latest_three_and_older_count(api, clock):
    add(api, "A", 50, "2026-11-02", 100)
    clock.today = d(7)  # next Monday: Mon..Sat last week unentered (6 days)
    r = ok(api.get_daily())
    assert r["unentered"] == ["2026-11-07", "2026-11-06", "2026-11-05"]
    assert r["unentered_older"] == 3


def test_sold_out_batch_only_shows_through_sold_out_day(api):
    add(api, "A", 2, "2026-11-02", 100)
    bid = ok(api.get_daily("2026-11-02"))["rows"][0]["batch_id"]
    ok(api.save_daily("2026-11-02", [{"batch_id": bid, "pieces_sold": 2}]))
    assert len(ok(api.get_daily("2026-11-02"))["rows"]) == 1
    assert ok(api.get_daily("2026-11-03"))["rows"] == []


# ---------------------------------------------------------------- items / restock

def test_items_rows_and_next_batch_preview(api, clock):
    add(api, "Tee", 10, "2026-11-02", 50)
    add(api, "Cap", 2, "2026-11-08", 100)  # Sunday -> Monday 9th
    r = ok(api.get_items())
    names = [row["name"] for row in r["rows"]]
    assert names == ["Cap", "Tee"]
    cap = r["rows"][0]
    assert cap["arrival_date"] == "2026-11-09" and cap["price"] is None and cap["status"].startswith("On sale")
    tee = r["rows"][1]
    assert tee["price"] == 50 and tee["stock_left"] == 10
    prev = ok(api.preview_arrival("tee", "2026-11-03"))
    assert prev["is_restock"] and prev["prev_sold_out"] is False and prev["remaining"] == 10
    assert prev["start_date"] == "2026-11-09" and "₱10" in prev["message"]
    add(api, "tee", 5, "2026-11-03", 75)
    tee = [x for x in ok(api.get_items())["rows"] if x["name"] == "Tee"][0]
    assert tee["next_batch"]["tentative"] is True and tee["next_batch"]["start_date"] == "2026-11-09"
    assert tee["can_delete_newest"] is True
    assert set(r["names"]) == {"Tee", "Cap"}


def test_restock_preview_after_sold_out(api):
    add(api, "Tee", 2, "2026-11-02", 50)
    bid = ok(api.get_daily("2026-11-02"))["rows"][0]["batch_id"]
    ok(api.save_daily("2026-11-02", [{"batch_id": bid, "pieces_sold": 2}]))
    prev = ok(api.preview_arrival("Tee", "2026-11-02"))
    assert prev["prev_sold_out"] is True and prev["start_date"] == "2026-11-03"
    assert "sold out" in prev["message"]
    add(api, "Tee", 4, "2026-11-02", 100)
    row = ok(api.get_items())["rows"][0]
    assert row["batch_num"] == 1 and row["next_batch"]["tentative"] is False


def test_preview_rejects_earlier_restock(api):
    add(api, "Tee", 2, "2026-11-04", 50)
    assert "can't be before" in api.preview_arrival("Tee", "2026-11-03")["error"]


def test_rename_and_delete_flow(api):
    r = add(api, "Tee", 2, "2026-11-02", 50)
    assert ok(api.rename_item(r["item_id"], "T-shirt"))["name"] == "T-shirt"
    assert ok(api.delete_item(r["item_id"]))["deleted"] == "T-shirt"
    assert ok(api.get_items())["rows"] == []


def test_corrections_roundtrip(api, clock):
    r = add(api, "Tee", 10, "2026-11-02", 100)
    clock.today = d(3)
    c = ok(api.get_corrections(r["item_id"]))
    b = c["batches"][0]
    assert [x["date"] for x in b["days"]] == ["2026-11-02", "2026-11-03", "2026-11-04"]
    entries = [{"date": x["date"], "pieces_sold": n} for x, n in zip(b["days"], [1, 2, 3])]
    ok(api.save_corrections(b["batch_id"], entries))
    assert ok(api.get_corrections(r["item_id"]))["batches"][0]["total"] == 6
    bad = api.save_corrections(b["batch_id"], [{"date": "2026-11-02", "pieces_sold": 20}])
    assert "only 5 pieces left" in bad["error"]


# ---------------------------------------------------------------- calendar / performance / history

def test_forecast_labels_and_end_date(api, clock):
    add(api, "Tee", 10, "2026-11-02", 50)
    add(api, "Tee", 5, "2026-11-02", 75)
    add(api, "Late", 3, "2026-11-04", 25)
    f = ok(api.get_forecast())
    days = f["days"]
    assert days[0] == "2026-11-02"
    late = [r for r in f["rows"] if r["name"] == "Late"][0]
    assert late["cells"][0]["state"] == "before"
    assert late["cells"][2]["label"] == "Arrives"
    tee = [r for r in f["rows"] if r["name"] == "Tee"][0]
    labels = {c.get("label") for c in tee["cells"]}
    assert "New batch ~" in labels and "Arrives" in labels
    # ends on the latest item's ₱10 day: Tee batch 2 (₱75) starting Mon 9th
    tl = pricing.build_item_timeline(
        [{"batch_num": 1, "arrival_date": MON, "arrival_price": 50, "initial_inventory": 10,
          "locked_start_date": MON, "sales": {}},
         {"batch_num": 2, "arrival_date": MON, "arrival_price": 75, "initial_inventory": 5,
          "locked_start_date": None, "sales": {}}], MON)
    assert f["end_date"] == tl[-1].floor_date.isoformat()
    drops = [c for c in tee["cells"] if c.get("dropped")]
    assert drops and all(c["old_price"] > c["price"] and c["reason"] for c in drops)


def test_forecast_locked_new_batch_label(api):
    add(api, "Tee", 1, "2026-11-02", 50)
    bid = ok(api.get_daily("2026-11-02"))["rows"][0]["batch_id"]
    ok(api.save_daily("2026-11-02", [{"batch_id": bid, "pieces_sold": 1}]))
    add(api, "Tee", 5, "2026-11-02", 75)
    f = ok(api.get_forecast())
    cells = f["rows"][0]["cells"]
    assert cells[0]["batch_num"] == 1 and cells[0]["price"] == 50  # sells out today
    assert cells[1]["label"] == "New batch" and cells[1]["price"] == 75 and not cells[1]["tentative"]


def test_calendar_history_no_entry(api, clock):
    add(api, "Tee", 10, "2026-11-02", 100)
    bid = ok(api.get_daily("2026-11-02"))["rows"][0]["batch_id"]
    ok(api.save_daily("2026-11-02", [{"batch_id": bid, "pieces_sold": 1}]))
    clock.today = d(2)
    h = ok(api.get_calendar_history())
    assert len(h["days"]) == 30 and h["days"][-1] == "2026-11-04"
    cells = h["rows"][0]["cells"]
    assert cells[-3] == {**cells[-3], "price": 100, "sold": 1, "has_entry": True}
    assert cells[-2]["has_entry"] is False and cells[-2]["sold"] == 0
    assert cells[-1]["has_entry"] is False
    assert cells[0]["state"] == "none"


def test_performance_stats(api, clock):
    r = add(api, "Tee", 10, "2026-11-02", 100)
    bid = ok(api.get_daily("2026-11-02"))["rows"][0]["batch_id"]
    ok(api.save_daily("2026-11-02", [{"batch_id": bid, "pieces_sold": 3}]))
    clock.today = d(4)
    p = ok(api.get_performance(r["item_id"]))
    s = p["item"]["stats"]
    assert s["sold"] == 3 and s["selling_days"] == 4 and s["average_per_day"] == 0.8
    # Tue: gap drop to ₱75; Tue-Thu at ₱75 with no sales -> 3-day drop to ₱50 on Fri
    assert s["markdowns"] == 1 and s["price_today"] == 50
    assert p["item"]["projection"][-1]["price"] == 10
    assert ok(api.get_performance())["item"]["name"] == "Tee"


def test_three_week_totals_and_restock_mid_window(api, clock):
    add(api, "Tee", 2, "2026-11-02", 50)
    bid = ok(api.get_daily("2026-11-02"))["rows"][0]["batch_id"]
    ok(api.save_daily("2026-11-03", [{"batch_id": bid, "pieces_sold": 2}]))
    add(api, "Tee", 5, "2026-11-04", 100)
    clock.today = d(7)
    h = ok(api.get_three_week())
    assert len(h["days"]) == 18 and h["end_date"] == "2026-11-09"
    rows = [r for r in h["rows"] if r["name"] == "Tee"]
    assert [r["batch_num"] for r in rows] == [1, 2] and all(r["multi_batch"] for r in rows)
    t1 = rows[0]["totals"]
    assert t1 == {"sold": 2, "first_price": 50, "last_price": 50, "markdowns": 0, "stock_left": 0}
    assert rows[1]["totals"]["first_price"] == 100
    # end date clamps to the 60-day lookback and to today
    assert ok(api.get_three_week("2020-01-01"))["end_date"] == (d(7) - timedelta(days=60)).isoformat()
    assert ok(api.get_three_week("2030-01-01"))["end_date"] == "2026-11-09"
    assert ok(api.get_three_week("2026-11-08"))["end_date"] == "2026-11-07"  # Sunday -> Saturday


def test_retention_hides_from_pages_and_reports(api, clock):
    add(api, "Old", 1, "2026-11-02", 50)
    bid = ok(api.get_daily("2026-11-02"))["rows"][0]["batch_id"]
    ok(api.save_daily("2026-11-02", [{"batch_id": bid, "pieces_sold": 1}]))
    clock.today = d(61)
    assert ok(api.get_items())["rows"] == [] and ok(api.get_items())["names"] == ["Old"]
    assert ok(api.get_forecast())["rows"] == []
    assert ok(api.get_report_preview())["items"] == 0
    add(api, "old", 3, clock.today.isoformat(), 50)
    assert len(ok(api.get_items())["rows"]) == 1


# ---------------------------------------------------------------- Excel via API

def _wb_from(result):
    return load_workbook(BytesIO(base64.b64decode(result["data"])))


def test_report_preview_and_download(api, clock):
    add(api, "=1+1", 10, "2026-11-02", 100)
    add(api, "Alpha", 3, "2026-11-02", 500)
    clock.today = date(2026, 11, 8)  # Sunday -> report for Monday
    p = ok(api.get_report_preview())
    assert p["report_date"] == "2026-11-09" and p["items"] == 2
    assert p["filename"] == "EasyFit Pricing report 2026-11-09.xlsx"
    assert p["history_to"] == "2026-11-09" and p["outlook_from"] == "2026-11-10"
    assert [r["name"] for r in p["sheet_rows"]] == ["=1+1", "Alpha"] and p["sheet_more"] == 0
    # Alpha held ₱500 for 3 days twice (Mon 2 → Thu 5 → Mon 9): marked down on the report date
    assert p["sheet_rows"][1] == {"name": "Alpha", "price": 450, "status": None, "stock_left": 3,
                                  "next_price": 450, "marked_down": True}
    assert p["sheet_rows"][0]["marked_down"] is True
    by_price = ok(api.get_report_preview(None, "price", "desc"))
    assert [r["name"] for r in by_price["sheet_rows"]] == ["Alpha", "=1+1"]
    wb = _wb_from(ok(api.download_report()))
    assert wb.sheetnames == ["Price list", "Price history", "Price outlook"]
    ws = wb["Price list"]
    assert [ws.cell(r, 1).value for r in (3, 4)] == ["=1+1", "Alpha"]  # name sort, "=" before "A"
    assert ws.cell(3, 1).data_type == "s"
    wb2 = _wb_from(ok(api.download_report(None, "price", "desc")))
    assert wb2["Price list"].cell(3, 1).value == "Alpha"
    for name in wb2.sheetnames:
        assert [wb2[name].cell(r, 1).value for r in (3, 4)] == ["Alpha", "=1+1"]


def test_save_report_with_dialog_and_open_folder(store, clock, tmp_path):
    target = tmp_path / "out" / "report"
    (tmp_path / "out").mkdir()
    dialogs = FakeDialogs(save=str(target))
    api = Api(store, today_fn=clock, dialogs=dialogs)
    add(api, "Tee", 5, "2026-11-02", 100)
    r = ok(api.save_report("2026-11-02"))
    assert r["path"].endswith("report.xlsx")
    assert dialogs.last_filename == "EasyFit Pricing report 2026-11-02.xlsx"
    load_workbook(r["path"])
    ok(api.open_export_folder())
    assert dialogs.opened == [str(tmp_path / "out")]
    dialogs.save = None
    assert api.save_report()["cancelled"] is True


def test_open_folder_before_any_export_is_an_error(api):
    assert "error" in api.open_export_folder()


# ---------------------------------------------------------------- backup / restore via API

def test_backup_export_and_restore_dialogs(store, clock, tmp_path):
    dialogs = FakeDialogs(save=str(tmp_path / "mybackup"))
    api = Api(store, today_fn=clock, dialogs=dialogs)
    add(api, "Before", 5, "2026-11-02", 100)
    r = ok(api.export_backup())
    assert r["path"].endswith("mybackup.db")
    add(api, "After", 5, "2026-11-02", 100)
    dialogs.open_ = r["path"]
    ok(api.restore_backup())
    assert [x["name"] for x in ok(api.get_items())["rows"]] == ["Before"]


def test_backup_download_and_upload_restore(api):
    add(api, "Before", 5, "2026-11-02", 100)
    b = ok(api.download_backup())
    assert b["filename"] == "EasyFit Pricing backup 2026-11-02.db"
    add(api, "After", 5, "2026-11-02", 100)
    ok(api.restore_backup_data(b["data"]))
    assert [x["name"] for x in ok(api.get_items())["rows"]] == ["Before"]
    assert "error" in api.restore_backup_data(base64.b64encode(b"junk" * 50).decode())
    assert "error" in api.restore_backup_data("@@not base64@@")


def test_heartbeat_takes_backup_across_midnight(api, store, clock):
    before = set(store.backup_dir.glob("easyfit-daily-*.db"))
    clock.today = d(1)
    assert ok(api.heartbeat())["today"] == "2026-11-03"
    after = set(store.backup_dir.glob("easyfit-daily-*.db"))
    assert len(after - before) == 1
    assert store.get_meta("last_opened_date") == "2026-11-03"


# ---------------------------------------------------------------- serve mode HTTP

@pytest.fixture
def server(api):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), main.make_handler(api, 0))
    port = srv.server_address[1]
    srv.RequestHandlerClass = main.make_handler(api, port)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield port
    srv.shutdown()
    srv.server_close()


def _post(port, name, args, host=None):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/{name}", data=json.dumps({"args": args}).encode(),
        headers={"Content-Type": "application/json", **({"Host": host} if host else {})}, method="POST")
    with urllib.request.urlopen(req) as resp:
        return resp.status, json.loads(resp.read()), resp.headers


def test_serve_calls_endpoints_as_json(server):
    status, body, headers = _post(server, "bootstrap", [])
    assert status == 200 and body["mode"] == "serve"
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    _, body, _ = _post(server, "add_arrival", ["Tee", 5, "2026-11-02", 30])
    assert "error" in body


def test_serve_rejects_private_unknown_and_foreign_host(server):
    for name in ("_store", "_report_data", "nope"):
        with pytest.raises(urllib.error.HTTPError) as e:
            _post(server, name, [])
        assert e.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(server, "bootstrap", [], host="evil.example:80")
    assert e.value.code == 403


def test_serve_marks_its_pages_so_the_browser_uses_fetch(server):
    # The page asks for "/" and checks this header to tell --serve from the desktop window.
    with urllib.request.urlopen(f"http://127.0.0.1:{server}/") as resp:
        assert resp.headers[main.SERVE_MODE_HEADER] == "serve"
    _, _, headers = _post(server, "bootstrap", [])
    assert headers[main.SERVE_MODE_HEADER] == "serve"


def test_page_does_not_guess_the_mode_from_the_browser_engine():
    # The Mac window is WebKit, not Edge, so sniffing window.chrome.webview sent
    # every call to the wrong server there.
    source = (main.WEB_DIR / "js" / "api.js").read_text(encoding="utf-8")
    assert "chrome.webview" not in source
    assert main.SERVE_MODE_HEADER in source
    assert "pywebviewready" in source


def _policy(text):
    return {d.split()[0]: d.split()[1:] for d in (p.strip() for p in text.split(";")) if d}


def test_page_policy_lets_the_mac_bridge_run_but_nothing_from_outside():
    # pywebview builds and answers its Mac (WebKit) bridge with eval, and WebKit
    # applies the page's CSP even to the app's own injected scripts.
    html = (main.WEB_DIR / "index.html").read_text(encoding="utf-8")
    meta = html.split('http-equiv="Content-Security-Policy" content="', 1)[1].split('"', 1)[0]
    policy = _policy(meta)
    assert policy["script-src"] == ["'self'", "'unsafe-eval'"]
    assert policy["default-src"] == ["'self'"] and policy["connect-src"] == ["'self'"]
    assert "'unsafe-inline'" not in meta and "http" not in meta


def test_serve_policy_still_blocks_eval(server):
    # In --serve both policies apply, so the stricter header keeps eval off there.
    with urllib.request.urlopen(f"http://127.0.0.1:{server}/") as resp:
        policy = _policy(resp.headers["Content-Security-Policy"])
    assert policy["script-src"] == ["'self'"]


def test_page_waits_for_the_bridge_functions_not_just_the_object():
    # The empty window.pywebview.api object exists before its functions do.
    source = (main.WEB_DIR / "js" / "api.js").read_text(encoding="utf-8")
    assert "window.pywebview.api) settle" not in source
    assert 'typeof window.pywebview.api[name] !== "function"' in source


def test_serve_static_blocks_traversal(server):
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(f"http://127.0.0.1:{server}/../storage.py")
    assert e.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(f"http://127.0.0.1:{server}/%2e%2e/storage.py")
    assert e.value.code == 404
