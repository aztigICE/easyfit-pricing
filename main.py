"""Launcher for EasyFit Pricing.

    python main.py                       desktop window (pywebview / Edge WebView2)
    python main.py --serve               browser UI on http://127.0.0.1:8765
    python main.py --db path\\to\\file.db  use another database file
    python main.py --debug               verbose logging (and dev tools in the window)
"""

from __future__ import annotations

import argparse
import inspect
import json
import logging
import mimetypes
import os
import subprocess
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import storage
from api import MAX_UPLOAD_BYTES, Api

APP_NAME = "EasyFit Pricing"
WEB_DIR = Path(__file__).resolve().parent / "web"
WRITE_CHUNK = 16 * 1024
LIGHT_BG = "#FFF8E7"
DARK_BG = "#121212"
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


def windows_prefers_dark() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        winreg.CloseKey(key)
        return value == 0
    except OSError:
        return False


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

    dark = windows_prefers_dark()
    window = webview.create_window(
        APP_NAME,
        url=str(WEB_DIR / "index.html"),
        js_api=api,
        width=1360,
        height=860,
        min_size=(1080, 640),
        background_color=DARK_BG if dark else LIGHT_BG,
        text_select=True,
    )
    dialogs.window = window
    webview.start(debug=debug, http_server=True, private_mode=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="EasyFit Pricing", description="Daily markdown prices for EasyFit.")
    parser.add_argument("--serve", action="store_true", help="serve the UI on http://127.0.0.1 instead of a window")
    parser.add_argument("--port", type=int, default=8765, help="port for --serve (default 8765)")
    parser.add_argument("--db", type=Path, default=None, help="database file (default: %%LOCALAPPDATA%%)")
    parser.add_argument("--debug", action="store_true", help="verbose logging and dev tools")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    db_path = args.db or storage.default_db_path()
    store = storage.Storage(db_path)
    log.info("database: %s", db_path)
    try:
        if args.serve:
            api = Api(store, mode="serve")
            serve(api, args.port)
        else:
            dialogs = WindowDialogs()
            api = Api(store, mode="desktop", dialogs=dialogs)
            run_desktop(api, dialogs, args.debug)
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
