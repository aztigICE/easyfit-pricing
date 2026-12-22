"""Launcher for EasyFit Pricing.

    python main.py                       desktop window (pywebview / Edge WebView2)
    python main.py --serve               browser UI on http://127.0.0.1:8765
    python main.py --db path\\to\\file.db  use another database file
    python main.py --debug               verbose logging (and dev tools in the window)
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import logging
import logging.handlers
import mimetypes
import os
import subprocess
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import storage
from api import MAX_UPLOAD_BYTES, Api

APP_NAME = "EasyFit Pricing"
APP_VERSION = "1.1.0"
# Held while the desktop app runs so the installer can ask to close it first
# (packaging/installer.iss uses the same name as its AppMutex).
RUNNING_MUTEX = "EasyFitPricing.Running"
LOG_FILE_BYTES = 1_000_000
LOG_FILES_KEPT = 3
WEB_DIR = Path(__file__).resolve().parent / "web"
WRITE_CHUNK = 16 * 1024
WINDOW_BG = "#FFFFFF"
# Sent with every --serve response; the page reads it to pick fetch over the desktop bridge.
SERVE_MODE_HEADER = "X-EasyFit-Mode"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)

log = logging.getLogger("easyfit")


def public_endpoints(api: Api) -> dict:
    """Public methods of the Api class: the only callable endpoints."""
    return {
        name: getattr(api, name)
        for name, fn in inspect.getmembers(type(api), predicate=inspect.isfunction)
        if not name.startswith("_")
    }


# --------------------------------------------------------------------------- logging

def setup_logging(log_dir: Path, debug: bool) -> Path | None:
    """Log to the console (when there is one) and to a small rotating file beside the data."""
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # a windowed build has no console
        handlers.append(logging.StreamHandler())
    log_file = None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "easyfit.log"
        handlers.append(logging.handlers.RotatingFileHandler(
            log_file, maxBytes=LOG_FILE_BYTES, backupCount=LOG_FILES_KEPT, encoding="utf-8"))
    except OSError:
        log_file = None
    if not handlers:
        handlers.append(logging.NullHandler())
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers, force=True)

    def log_unhandled(exc_type, exc, tb):
        log.critical("unhandled error", exc_info=(exc_type, exc, tb))

    sys.excepthook = log_unhandled
    threading.excepthook = lambda a: log_unhandled(a.exc_type, a.exc_value, a.exc_traceback)
    return log_file


def show_message(text: str, error: bool = False) -> None:
    """A plain message box (the windowed build has no console to print to)."""
    if sys.platform == "win32":
        import ctypes

        flags = 0x10 if error else 0x40  # MB_ICONERROR / MB_ICONINFORMATION
        ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, flags)
        return
    if sys.stderr is not None:
        print(text, file=sys.stderr)
    if sys.platform == "darwin":
        # The text travels as an argument, never spliced into the script.
        script = ["on run argv", "display alert (item 1 of argv) message (item 2 of argv) as "
                  + ("critical" if error else "informational"), "end run"]
        cmd = ["osascript"]
        for line in script:
            cmd += ["-e", line]
        try:
            subprocess.run(cmd + [APP_NAME, text], check=False, timeout=600)
        except (OSError, subprocess.SubprocessError):
            log.warning("could not show message: %s", text)


# --------------------------------------------------------------------------- single instance

ERROR_ALREADY_EXISTS = 183


def _create_mutex(name: str):
    """Create or open a named Windows mutex. Returns ``(handle, already_existed)``."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    handle = kernel32.CreateMutexW(None, False, name)
    return handle, ctypes.get_last_error() == ERROR_ALREADY_EXISTS


def _close_handle(handle) -> None:
    import ctypes

    ctypes.windll.kernel32.CloseHandle(handle)


class SingleInstance:
    """One running copy per database file, so two windows never edit the same data."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path).resolve()
        key = hashlib.sha1(os.path.normcase(str(self.db_path)).encode("utf-8")).hexdigest()[:16]
        self.name = f"EasyFitPricing.{key}"
        self._handle = None
        self._lock_file = None

    def acquire(self) -> bool:
        """True if this process now owns the database; False if another copy has it open."""
        if sys.platform == "win32":
            handle, existed = _create_mutex(self.name)
            if not handle:
                return True  # can't tell: better to open than to refuse
            if existed:
                _close_handle(handle)
                return False
            self._handle = handle
            return True
        import fcntl

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.db_path.with_name(self.db_path.name + ".lock"), "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._lock_file = f
        return True

    def release(self) -> None:
        if self._handle:
            _close_handle(self._handle)
            self._handle = None
        if self._lock_file:
            self._lock_file.close()
            self._lock_file = None


def focus_existing_window() -> bool:
    """Bring this app's already-open window to the front. True if one was found."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    me = os.path.normcase(os.path.abspath(sys.executable))
    found = []

    def exe_of(pid: int) -> str:
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buf))
            ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            return os.path.normcase(buf.value) if ok else ""
        finally:
            kernel32.CloseHandle(handle)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def check(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, len(title))
        if title.value != APP_NAME:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        # A folder named "EasyFit Pricing" open in Explorer has the same title; match our program.
        if pid.value != os.getpid() and exe_of(pid.value) == me:
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(check, 0)
    if not found:
        return False
    hwnd = found[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


# --------------------------------------------------------------------------- serve mode

def make_handler(api: Api, port: int):
    endpoints = public_endpoints(api)
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "EasyFit"
        sys_version = ""

        def log_message(self, fmt, *args):
            log.debug("%s - %s", self.address_string(), fmt % args)

        def _headers(self, status: int, ctype: str, length: int) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header(SERVE_MODE_HEADER, "serve")
            self.end_headers()

        def _write_body(self, data: bytes) -> None:
            # Send in modest chunks: one large sendall() on Windows loopback can
            # stall and get reset when a network filter driver is present.
            for i in range(0, len(data), WRITE_CHUNK):
                self.wfile.write(data[i:i + WRITE_CHUNK])

        def _send_json(self, status: int, payload) -> None:
            body = json.dumps(payload).encode("utf-8")
            self._headers(status, "application/json; charset=utf-8", len(body))
            self._write_body(body)

        def _host_ok(self) -> bool:
            # Block DNS-rebinding: only answer requests addressed to this loopback port.
            return self.headers.get("Host", "") in allowed_hosts

        def do_GET(self):
            if not self._host_ok():
                return self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"})
            path = unquote(urlsplit(self.path).path)
            if path in ("", "/"):
                path = "/index.html"
            target = (WEB_DIR / path.lstrip("/")).resolve()
            if WEB_DIR not in target.parents or not target.is_file():
                return self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if target.suffix == ".js":
                ctype = "text/javascript"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            data = target.read_bytes()
            self._headers(HTTPStatus.OK, ctype, len(data))
            self._write_body(data)

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length < 0 or length > MAX_UPLOAD_BYTES * 2:
                self.close_connection = True
                return self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Request too large"})
            raw = self.rfile.read(length)  # always drain the body before answering
            if not self._host_ok():
                return self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"})
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc not in allowed_hosts:
                return self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"})
            path = urlsplit(self.path).path
            if not path.startswith("/api/"):
                return self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            fn = endpoints.get(path[len("/api/"):])
            if fn is None:
                return self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint"})
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "JSON only"})
            try:
                body = json.loads(raw or b"{}")
                args = body.get("args", [])
                if not isinstance(args, list):
                    raise ValueError("args must be a list")
            except (ValueError, AttributeError):
                return self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Bad request"})
            try:
                result = fn(*args)
            except TypeError as exc:
                result = {"error": f"Bad arguments: {exc}"}
            self._send_json(HTTPStatus.OK, result)

    return Handler


def serve(api: Api, port: int) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(api, port))
    print(f"{APP_NAME} running at http://127.0.0.1:{port}/  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# --------------------------------------------------------------------------- desktop mode

class WindowDialogs:
    """Native Save As / Open dialogs and Explorer for the desktop window."""

    FILE_TYPES = {
        "xlsx": ("Excel workbook (*.xlsx)",),
        "db": ("EasyFit Pricing backup (*.db)",),
    }

    def __init__(self):
        self.window = None

    def save_file(self, filename: str, kind: str):
        import webview

        result = self.window.create_file_dialog(
            webview.FileDialog.SAVE, save_filename=filename, file_types=self.FILE_TYPES[kind])
        if not result:
            return None
        return result if isinstance(result, str) else result[0]

    def open_file(self, kind: str):
        import webview

        result = self.window.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=False, file_types=self.FILE_TYPES[kind])
        if not result:
            return None
        return result if isinstance(result, str) else result[0]

    def open_folder(self, path: str) -> None:
        folder = Path(path)
        if not folder.is_dir():
            return
        if sys.platform == "win32":
            os.startfile(str(folder))  # noqa: S606 - opens Explorer on a folder we saved into
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])


def run_desktop(api: Api, dialogs: WindowDialogs, debug: bool) -> None:
    import webview

    window = webview.create_window(
        APP_NAME,
        url=str(WEB_DIR / "index.html"),
        js_api=api,
        width=1360,
        height=860,
        min_size=(1080, 640),
        background_color=WINDOW_BG,
        text_select=True,
    )
    dialogs.window = window
    webview.start(debug=debug, http_server=True, private_mode=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="EasyFit Pricing", description="Daily markdown prices for EasyFit.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {APP_VERSION}")
    parser.add_argument("--serve", action="store_true", help="serve the UI on http://127.0.0.1 instead of a window")
    parser.add_argument("--port", type=int, default=8765, help="port for --serve (default 8765)")
    parser.add_argument("--db", type=Path, default=None, help="database file (default: %%LOCALAPPDATA%%)")
    parser.add_argument("--debug", action="store_true", help="verbose logging and dev tools")
    args = parser.parse_args(argv)

    db_path = Path(args.db or storage.default_db_path()).resolve()
    setup_logging(db_path.parent / "logs", args.debug)
    log.info("%s %s starting; database: %s", APP_NAME, APP_VERSION, db_path)

    guard = SingleInstance(db_path)
    if not guard.acquire():
        log.info("already open for %s", db_path)
        if args.serve:
            print(f"Another copy of {APP_NAME} is already using {db_path}.", file=sys.stderr)
            return 1
        if not focus_existing_window():
            show_message(f"{APP_NAME} is already open.")
        return 0
    running = None
    try:
        if not args.serve and sys.platform == "win32":
            running, _ = _create_mutex(RUNNING_MUTEX)
        try:
            store = storage.Storage(db_path)
        except Exception as exc:
            log.exception("could not open the database")
            show_message(f"{APP_NAME} couldn't open its data file:\n{db_path}\n\n{exc}", error=True)
            return 1
        try:
            if args.serve:
                serve(Api(store, mode="serve"), args.port)
            else:
                dialogs = WindowDialogs()
                api = Api(store, mode="desktop", dialogs=dialogs)
                try:
                    run_desktop(api, dialogs, args.debug)
                except Exception as exc:
                    log.exception("the window could not be opened")
                    show_message(f"{APP_NAME} couldn't open its window.\n\n{exc}\n\n"
                                 "If this keeps happening, install the Microsoft Edge WebView2 Runtime "
                                 "and try again.", error=True)
                    return 1
        finally:
            store.close()
    finally:
        if running:
            _close_handle(running)
        guard.release()
    log.info("closed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
