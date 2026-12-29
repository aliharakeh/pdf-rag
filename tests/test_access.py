"""Who may do what, with and without central-auth in front.   python -m unittest discover tests"""

import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web"))

import common  # noqa: E402  (first: makes `pipeline` importable)
import admin  # noqa: E402
import app  # noqa: E402

PUBLIC_HOST = {"Host": "pdf.example.com"}


def signed_in(*roles: str) -> dict:
    return PUBLIC_HOST | {"X-Auth-User": "lina", "X-Auth-App-Roles": ",".join(roles)}


class Access(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = common.Dirs.input, common.Dirs.output
        self.addCleanup(lambda: (setattr(common.Dirs, "input", old[0]), setattr(common.Dirs, "output", old[1])))
        common.Dirs.input, common.Dirs.output = Path(tmp.name, "in"), Path(tmp.name, "out")
        common.Dirs.input.mkdir()
        common.Dirs.output.mkdir()
        # Nothing here may start the pipeline or change the real config.json.
        for name, fake in (("save_ui_config", lambda body: None),):
            real = getattr(admin, name)
            setattr(admin, name, fake)
            self.addCleanup(setattr, admin, name, real)
        real_start = admin.JOB.start
        admin.JOB.start = lambda args: 1
        self.addCleanup(setattr, admin.JOB, "start", real_start)

    def serve(self, handler, login):
        server = common.Server(("127.0.0.1", 0), type("Handler", (handler,), {"login": login}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def call(method, path, headers=None, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
            conn.request(method, path, data, {"X-PDF-RAG": "1"} | (headers or {}))
            res = conn.getresponse()
            text = res.read().decode()
            conn.close()
            return res.status, text
        return call

    def test_login_is_required(self):
        call = self.serve(app.Handler, login=True)
        for method, path in (("GET", "/"), ("GET", "/static/app.js"), ("GET", "/api/info"), ("GET", "/api/admin/state"),
                             ("POST", "/api/search"), ("POST", "/api/admin/run"), ("PUT", "/api/admin/upload?name=a.pdf"),
                             ("DELETE", "/api/admin/books/a")):
            self.assertEqual(call(method, path, {}, {} if method == "POST" else None)[0], 403, f"{method} {path}")

    def test_every_role_asks_and_searches(self):
        call = self.serve(app.Handler, login=True)
        for role in ("guest", "app-guest", "app-admin", "super-admin"):
            status, page = call("GET", "/", signed_in(role) | {"X-Forwarded-Prefix": "/pdf-rag"})
            self.assertEqual(status, 200, role)
            self.assertIn('name="app-base" content="/pdf-rag/"', page)
            self.assertIn('name="app-user" content="lina"', page)
            self.assertEqual(call("GET", "/static/app.js", signed_in(role))[0], 200, role)
            self.assertEqual(call("GET", "/api/info", signed_in(role))[0], 200, role)
            # Allowed, but there are no books.
            self.assertEqual(call("POST", "/api/ask", signed_in(role), {"question": "x"})[0], 400, role)
            self.assertEqual(call("POST", "/api/search", signed_in(role), {"query": "x"})[0], 400, role)

    def test_other_roles_open_nothing(self):
        call = self.serve(app.Handler, login=True)
        for headers in (signed_in(), signed_in("viewer", "editor", "manager"), signed_in("admin"), signed_in("not-app-admin", "guest2")):
            for method, path in (("GET", "/"), ("GET", "/api/info"), ("GET", "/api/admin/state"), ("POST", "/api/search"),
                                 ("POST", "/api/admin/run"), ("PUT", "/api/admin/upload?name=a.pdf"), ("DELETE", "/api/admin/books/a")):
                self.assertEqual(call(method, path, headers, {} if method == "POST" else None)[0], 403, f"{headers}: {method} {path}")

    def test_request_size(self):
        call = self.serve(app.Handler, login=True)
        text = "x" * 200_000
        self.assertIn("too large", call("POST", "/api/search", signed_in("app-admin"), {"query": text})[1])
        self.assertEqual(call("POST", "/api/admin/texts", signed_in("app-admin"), {"title": "t", "text": text})[0], 200)

    def test_admin_part(self):
        call = self.serve(app.Handler, login=True)
        pdf = b"%PDF-1.4 test"
        others = (signed_in("guest"), signed_in("app-guest"), signed_in("guest", "app-guest"), signed_in("viewer", "manager"), signed_in(),
                  signed_in("app-guest", "app-admin2"), signed_in("guest") | {"X-Auth-App-Admin": "1"})
        # request: status for an admin (in this order, so that the book exists)
        for method, path, body, expected in (
            ("PUT", "/api/admin/upload?name=a.pdf", pdf, 200),
            ("PUT", "/api/admin/upload?name=a.pdf", pdf, 409),
            ("PUT", "/api/admin/upload?name=a.pdf&overwrite=1", pdf, 200),
            ("GET", "/api/admin/job", None, 200),
            ("GET", "/api/admin/books/a/pdf", None, 200),
            ("GET", "/api/admin/books/a/pages", None, 200),
            ("GET", "/api/admin/books/a/chunks", None, 200),
            ("GET", "/api/admin/nothing", None, 404),
            ("POST", "/api/admin/texts", {"title": "t", "text": "x"}, 200),
            ("POST", "/api/admin/run", {}, 200),
            ("POST", "/api/admin/stop", {}, 200),
            ("POST", "/api/admin/config", {}, 200),
            ("POST", "/api/admin/nothing", {}, 404),
            ("DELETE", "/api/admin/books/a", None, 200),
        ):
            for headers in others:
                self.assertEqual(call(method, path, headers, body)[0], 403, f"{headers}: {method} {path}")
            self.assertEqual(call(method, path, signed_in("guest", "app-admin"), body)[0], expected, f"{method} {path}")
        for role in ("super-admin", "app-admin"):
            self.assertEqual(call("GET", "/api/admin/state", signed_in(role))[0], 200, role)
        self.assertEqual(call("GET", "/api/admin/state", signed_in("guest"))[0], 403)

    def test_page_has_the_admin_part_for_admins_only(self):
        call = self.serve(app.Handler, login=True)
        for headers, admin_page in ((signed_in("super-admin"), True), (signed_in("app-admin"), True), (signed_in("guest"), False),
                                    (signed_in("app-guest"), False)):
            page = call("GET", "/", headers)[1]
            self.assertIn(f'name="app-admin" content="{int(admin_page)}"', page)
            self.assertIn('id="view-ask"', page)
            self.assertIn('id="viewer"', page)
            for part in ("view-embedding", "view-settings", "status-list", "text-dialog", "tab-chunks"):
                self.assertEqual(f'id="{part}"' in page, admin_page, part)
        self.assertEqual(call("GET", "/static/index.html", signed_in("app-guest"))[0], 404)

    def test_on_this_machine(self):
        call = self.serve(app.Handler, login=False)
        self.assertEqual(call("POST", "/api/admin/config", {}, {})[0], 200)
        page = call("GET", "/")[1]
        self.assertNotIn("app-user", page)
        self.assertIn('id="view-embedding"', page)
        self.assertEqual(call("GET", "/", PUBLIC_HOST)[0], 403)
        # Started without --login, but behind central-auth all the same: roles still count.
        behind = signed_in("app-guest") | {"Host": "127.0.0.1"}
        self.assertEqual(call("POST", "/api/admin/config", behind, {})[0], 403)


if __name__ == "__main__":
    unittest.main()
