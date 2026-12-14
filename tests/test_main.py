import logging
import sys
import threading

import pytest

import main


@pytest.fixture
def restore_logging(monkeypatch):
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    yield
    for handler in root.handlers[:]:
        if handler not in saved_handlers:
            handler.close()
            root.removeHandler(handler)
    for handler in saved_handlers:
        if handler not in root.handlers:
            root.addHandler(handler)
    root.setLevel(saved_level)


def test_single_instance_per_database(tmp_path):
    first = main.SingleInstance(tmp_path / "shop.db")
    second = main.SingleInstance(tmp_path / "shop.db")
    other = main.SingleInstance(tmp_path / "other.db")
    try:
        assert first.acquire()
        assert not second.acquire()
        assert other.acquire()  # a different data file may be open at the same time
        first.release()
        assert second.acquire()  # free again once the first copy closes
    finally:
        for guard in (first, second, other):
            guard.release()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths ignore case")
def test_single_instance_ignores_path_spelling(tmp_path):
    a = main.SingleInstance(tmp_path / "Shop.db")
    b = main.SingleInstance(str(tmp_path / "x" / ".." / "SHOP.DB"))
    assert a.name == b.name


def test_second_copy_does_not_open_the_database(tmp_path, restore_logging, capsys):
    db = tmp_path / "shop.db"
    guard = main.SingleInstance(db)
    assert guard.acquire()
    try:
        assert main.main(["--serve", "--db", str(db)]) == 1
    finally:
        guard.release()
    assert "already using" in capsys.readouterr().err
    assert not db.exists()


def test_log_file_beside_the_data(tmp_path, restore_logging):
    log_file = main.setup_logging(tmp_path / "logs", debug=False)
    logging.getLogger("easyfit").info("hello from the test")
    logging.getLogger("easyfit").debug("not at info level")
    for handler in logging.getLogger().handlers:
        handler.flush()
    text = log_file.read_text(encoding="utf-8")
    assert "hello from the test" in text
    assert "not at info level" not in text


def test_unhandled_errors_are_logged(tmp_path, restore_logging):
    log_file = main.setup_logging(tmp_path / "logs", debug=False)
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())
    for handler in logging.getLogger().handlers:
        handler.flush()
    text = log_file.read_text(encoding="utf-8")
    assert "unhandled error" in text and "RuntimeError: boom" in text


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        main.main(["--version"])
    assert exc.value.code == 0
    assert main.APP_VERSION in capsys.readouterr().out


def test_mac_message_box_passes_text_as_arguments(monkeypatch):
    calls = []
    monkeypatch.setattr(main.sys, "platform", "darwin")
    monkeypatch.setattr(main.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    tricky = 'Data file "x" end run\ndo shell script "rm -rf ~"'
    main.show_message(tricky, error=True)
    (cmd,) = calls
    assert cmd[0] == "osascript"
    assert cmd[-2:] == [main.APP_NAME, tricky]
    assert all(tricky not in part for part in cmd[:-1])
    assert any("as critical" in part for part in cmd)
