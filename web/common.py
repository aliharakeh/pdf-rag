"""The web server under the app: request checks, who is an admin, static files, JSON, start-up.

It listens on 127.0.0.1 only. On a PC there is no login, and whoever uses the machine may do everything.
On a server, a login stands in front (--login), such as central-auth with NGINX: it lets only signed-in people
through and names the user and their roles in headers, which replace anything the browser sent. See login.py.
Requests that change anything or cost money must carry the X-PDF-RAG header, which a page from
another site cannot send to this server without CORS.
"""

from __future__ import annotations

import argparse
import html
import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))  # for `pipeline`

from login import CENTRAL_AUTH, load_login  # noqa: E402
from pipeline.config import CONFIG_PATH  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"
HOST = "127.0.0.1"
# Not from the system: Windows can map .js to text/plain, which browsers refuse for modules.
CONTENT_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
ADMIN_HTML_RE = re.compile(r"[ \t]*<!-- admin -->.*?<!-- /admin -->\n?", re.DOTALL)
PREFIX_RE = re.compile(r"/[A-Za-z0-9_-]+")


class Dirs:
    """The data folders (serve() applies --input / --output)."""
    input = ROOT_DIR / "input"
    output = ROOT_DIR / "output"

    @classmethod
    def db(cls) -> Path:
        return cls.output / "content.db"


class BaseHandler(BaseHTTPRequestHandler):
    server_version = "pdf-rag"
    login = False        # --login: every request must come through the login in front
    names = CENTRAL_AUTH  # which headers and roles that login uses
    max_json = 100_000   # bytes in a JSON request body

    # -- the app's routes: return True when the request was answered
    def api_get(self, parts: list[str], query: dict) -> bool:
        return False

    def api_post(self, parts: list[str], body: dict) -> bool:
        return False

    # -- who is asking
    def _identity(self, header: str | None) -> str:
        """A header of the login. Python reads headers as Latin-1, but names can be in any script."""
        value = (self.headers.get(header) or "") if header else ""
        try:
            value = value.encode("latin-1").decode("utf-8")
        except UnicodeError:
            pass
        return value.strip()

    def _user(self) -> str:
        """The signed-in user; empty when the app is used directly on this machine."""
        return self._identity(self.names.user_header)

    def _roles(self) -> set[str]:
        """The roles in this app."""
        roles = self._identity(self.names.roles_header).split(self.names.roles_separator)
        return {name.strip() for name in roles} - {""}

    def _is_admin(self) -> bool:
        """On this machine without a login, everybody is."""
        if not self.login and not self._user():
            return True
        return self.names.is_admin(self._user(), self._roles())

    def _require_admin(self) -> None:
        if not self._is_admin():
            raise PermissionError("only admins of this app may do this")

    # -- helpers
    def _json(self, data, status: int = 200) -> bool:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        return True

    def _error(self, status: int, message: str) -> bool:
        return self._json({"error": message}, status)

    def _file(self, path: Path, content_type: str | None = None) -> bool:
        ctype = (content_type or CONTENT_TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0]
                 or "application/octet-stream")
        size = path.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with path.open("rb") as f:
            shutil.copyfileobj(f, self.wfile)
        return True

    def _app_prefix(self) -> str:
        """The path NGINX mounts this app under, e.g. "/pdf-rag"; empty at the root."""
        prefix = (self.headers.get("X-Forwarded-Prefix") or "").strip()
        return prefix if PREFIX_RE.fullmatch(prefix) else ""

    def _html(self, path: Path) -> bool:
        """An HTML page, told the path it is served under (so its links keep working there), who is
        signed in and whether they are an admin. Others get it without the parts marked "admin".
        The server checks every request again."""
        meta = {"app-base": self._app_prefix() + "/"}
        if self._user():
            meta["app-user"] = self._user()
            meta["app-admin"] = "1" if self._is_admin() else "0"
            if self.names.sign_out:
                meta["app-sign-out"] = self.names.sign_out
        tags = "".join(f'\n  <meta name="{k}" content="{html.escape(v, quote=True)}">' for k, v in meta.items())
        text = path.read_text(encoding="utf-8")
        if not self._is_admin():
            text = ADMIN_HTML_RE.sub("", text)
        text = text.replace("<head>", "<head>" + tags, 1)
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        return True

    def _body_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 <= length <= self.max_json:
            raise ValueError("request too large")
        body = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(body, dict):
            raise ValueError("the request must be a JSON object")
        return body

    def _allowed(self, mutating: bool) -> bool:
        for header in (self.names.user_header, self.names.roles_header):
            if header and len(self.headers.get_all(header) or []) > 1:  # one may come from the browser
                self._error(HTTPStatus.FORBIDDEN, f"{header} arrived twice: the login must replace it, not add to it")
                return False
        if self.login:  # the proxy has checked the host name and the session
            if not self._user():
                self._error(HTTPStatus.FORBIDDEN, "not signed in: open this app through its login address")
                return False
        else:
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in ("127.0.0.1", "localhost"):
                self._error(HTTPStatus.FORBIDDEN, "bad host: behind a login, start this app with --login")
                return False
        if self._user() and not self.names.may_open(self._user(), self._roles()):
            self._error(HTTPStatus.FORBIDDEN, "your account has no role for this app")
            return False
        if mutating and self.headers.get("X-PDF-RAG") != "1":
            self._error(HTTPStatus.FORBIDDEN, "missing X-PDF-RAG header")
            return False
        return True

    def log_message(self, fmt, *args) -> None:  # quiet console
        pass

    def _route(self) -> tuple[list[str], dict]:
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.split("/") if p]
        return parts, {k: v[-1] for k, v in parse_qs(url.query).items()}

    # -- requests
    def do_GET(self) -> None:
        if not self._allowed(False):
            return
        parts, query = self._route()
        try:
            if not parts or parts == ["index.html"]:
                self._html(STATIC_DIR / "index.html")
                return
            if parts[0] == "static" and len(parts) == 2:
                # Match real file names: a decoded "../" or drive path must never reach the file system.
                # The page itself is only served above, where the admin parts are taken out.
                for path in STATIC_DIR.iterdir():
                    if path.name == parts[1] and path.suffix != ".html" and path.is_file():
                        self._file(path)
                        return
            if not self.api_get(parts, query):
                self._error(HTTPStatus.NOT_FOUND, "not found")
        except PermissionError as e:
            self._error(HTTPStatus.FORBIDDEN, str(e))
        except LookupError as e:
            self._error(HTTPStatus.NOT_FOUND, str(e))
        except ValueError as e:
            self._error(HTTPStatus.BAD_REQUEST, str(e))

    def do_POST(self) -> None:
        if not self._allowed(True):
            return
        parts, _ = self._route()
        try:
            if not self.api_post(parts, self._body_json()):
                self._error(HTTPStatus.NOT_FOUND, "not found")
        except PermissionError as e:
            self._error(HTTPStatus.FORBIDDEN, str(e))
        except LookupError as e:
            self._error(HTTPStatus.NOT_FOUND, str(e))
        except RuntimeError as e:
            self._error(HTTPStatus.CONFLICT, str(e))
        except (ValueError, TypeError) as e:
            self._error(HTTPStatus.BAD_REQUEST, str(e))


class Server(ThreadingHTTPServer):
    # On Windows, address reuse lets two servers share a port without an error: whichever answers is luck.
    allow_reuse_address = os.name != "nt"


def serve(handler: type[BaseHandler], default_port: int) -> None:
    """Command line and main loop."""
    parser = argparse.ArgumentParser(description="pdf-rag web app")
    parser.add_argument("--port", type=int, default=default_port)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--login", action="store_true",
                        help="behind central-auth or another login: refuse requests that do not name a signed-in user, "
                             "and keep the admin part for admins")
    parser.add_argument("--input", type=Path, default=Dirs.input, help="folder of books, .pdf or .txt (default: input/)")
    parser.add_argument("--output", type=Path, default=Dirs.output, help="output folder (default: output/)")
    args = parser.parse_args()
    handler.login = args.login
    try:
        handler.names = load_login(CONFIG_PATH)
    except ValueError as e:
        sys.exit(f"{CONFIG_PATH.name}: {e}")
    Dirs.input, Dirs.output = args.input.resolve(), args.output.resolve()
    for folder in (Dirs.input, Dirs.output):
        folder.mkdir(parents=True, exist_ok=True)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        server = Server((HOST, args.port), handler)
    except OSError as e:
        sys.exit(f"cannot listen on {HOST}:{args.port}: {e}")
    url = f"http://{HOST}:{args.port}/"
    print(f"pdf-rag: {url}  ({'behind a login' if args.login else 'this machine only'}, Ctrl+C to stop)", flush=True)
    if not args.no_browser and not args.login:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
