"""Who may do what, with central-auth, another login or none in front.   python -m unittest discover tests"""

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
from login import CENTRAL_AUTH, parse_login  # noqa: E402
from pipeline.config import DEFAULTS, validate  # noqa: E402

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

    def serve(self, handler, login, names=CENTRAL_AUTH):
        server = common.Server(("127.0.0.1", 0), type("Handler", (handler,), {"login": login, "names": names}))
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
        for role in ("app-guest", "app-admin"):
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
        for headers in (signed_in(), signed_in("viewer", "editor", "manager"), signed_in("admin"), signed_in("guest"), signed_in("not-app-admin", "app-guest2")):
            for method, path in (("GET", "/"), ("GET", "/api/info"), ("GET", "/api/admin/state"), ("POST", "/api/search"),
                                 ("POST", "/api/admin/run"), ("PUT", "/api/admin/upload?name=a.pdf"), ("DELETE", "/api/admin/books/a")):
                self.assertEqual(call(method, path, headers, {} if method == "POST" else None)[0], 403, f"{headers}: {method} {path}")

    def test_request_size(self):
        call = self.serve(app.Handler, login=True)
        text = "x" * 200_000
        self.assertIn("too large", call("POST", "/api/search", signed_in("app-admin"), {"query": text})[1])
        self.assertEqual(call("POST", "/api/admin/texts", signed_in("app-admin"), {"title": "t", "text": text})[0], 200)

    def test_malformed_requests_get_an_answer(self):
        call = self.serve(app.Handler, login=True)
        old = app.search.search
        app.search.search = lambda *a: {}
        self.addCleanup(setattr, app.search, "search", old)
        (common.Dirs.output / "content.db").touch()
        real_meta, app.db_meta = app.db_meta, lambda: {}
        self.addCleanup(setattr, app, "db_meta", real_meta)
        guest, boss = signed_in("app-guest"), signed_in("app-admin")
        self.assertEqual(call("POST", "/api/search", guest, {"query": "fox"})[0], 200)
        for body in ({"query": "x", "book": ["a"]}, {"query": "x" * 4001}, b'{"query": "x", "k": 1e999}', b"[" * 90_000, b"[]"):
            self.assertEqual(call("POST", "/api/search", guest, body)[0], 400, str(body)[:50])
        for name in ("..%2Fx.pdf", "-x.pdf", ".pdf", "x.html", "%D9%83" * 190 + ".pdf"):
            self.assertEqual(call("PUT", f"/api/admin/upload?name={name}", boss, b"%PDF-1.4")[0], 400, name)
        self.assertEqual(call("PUT", "/api/admin/upload?name=x.pdf", boss, b"<html>")[0], 400)
        self.assertEqual(list(common.Dirs.input.iterdir()), [])  # nothing is left behind

    def test_one_person_cannot_spend_everything(self):
        quota = common.Quota(3)
        self.assertEqual([quota.wait("lina") for _ in range(3)], [0, 0, 0])
        self.assertGreater(quota.wait("lina"), 0)
        self.assertEqual(quota.wait("omar"), 0)

    def test_ocr_language(self):
        for lang in ("ar", "ara+eng", "zh-Hans", "ar, en", None):
            validate(DEFAULTS | {"extract": {"ocr": "auto", "lang": lang}})
        for lang in ("--output=/x", "-o", "../x", "ar;id", "ar --x"):
            with self.assertRaises(ValueError, msg=lang):
                validate(DEFAULTS | {"extract": {"ocr": "auto", "lang": lang}})

    def test_admin_part(self):
        call = self.serve(app.Handler, login=True)
        pdf = b"%PDF-1.4 test"
        others = (signed_in("guest"), signed_in("app-guest"), signed_in("viewer", "manager"), signed_in(),
                  signed_in("app-guest", "app-admin2"), signed_in("app-guest", "editor"), signed_in("app-guest") | {"X-Auth-App-Admin": "1"})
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
            self.assertEqual(call(method, path, signed_in("app-admin", "extra"), body)[0], expected, f"{method} {path}")
        self.assertEqual(call("GET", "/api/admin/state", signed_in("app-admin"))[0], 200)
        self.assertEqual(call("GET", "/api/admin/state", signed_in("app-guest"))[0], 403)

    def test_page_has_the_admin_part_for_admins_only(self):
        call = self.serve(app.Handler, login=True)
        for headers, admin_page in ((signed_in("app-admin"), True), (signed_in("app-guest"), False)):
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

    def test_another_login(self):
        names = parse_login({"preset": "custom", "user_header": "Remote-User", "roles_header": "Remote-Groups", "roles_separator": "|",
                             "admin_roles": ["Book Admins"], "admin_users": ["omar"], "guest_roles": ["readers"], "sign_out": "https://login.example.com/out?a=1&b=2"})
        call = self.serve(app.Handler, True, names)

        def who(user, groups=""):
            return PUBLIC_HOST | {"Remote-User": user, "Remote-Groups": groups}
        for headers, guest, manager in (
            (who("lina", "x|Book Admins"), 200, 200), (who("omar"), 200, 200), (who("lina", "readers|x"), 200, 403),
            (who("lina", "x"), 403, 403), (who("lina", "x,readers"), 403, 403), (who("Omar"), 403, 403), (who("", "Book Admins"), 403, 403),
            # The names of central-auth mean nothing here: the other proxy would not remove them.
            (signed_in("app-admin"), 403, 403), (who("lina", "readers") | {"X-Auth-User": "omar", "X-Auth-App-Roles": "app-admin"}, 200, 403),
        ):
            self.assertEqual(call("GET", "/api/info", headers)[0], guest, headers)
            self.assertEqual(call("GET", "/api/admin/state", headers)[0], manager, headers)
        page = call("GET", "/", who("omar"))[1]
        self.assertIn('name="app-sign-out" content="https://login.example.com/out?a=1&amp;b=2"', page)

    def test_a_login_without_roles(self):
        call = self.serve(app.Handler, True, parse_login({"preset": "custom", "user_header": "X-Forwarded-User", "admin_users": ["omar", "عمر"]}))
        for user, manager in (("lina", 403), ("omar", 200), ("عمر".encode(), 200), ("علي".encode(), 403)):
            headers = PUBLIC_HOST | {"X-Forwarded-User": user}
            page = call("GET", "/", headers)[1]
            self.assertEqual('id="view-settings"' in page, manager == 200)
            self.assertNotIn("app-sign-out", page)
            self.assertEqual(call("POST", "/api/admin/run", headers, {})[0], manager)
        self.assertEqual(call("GET", "/", PUBLIC_HOST)[0], 403)

    def test_a_header_that_arrives_twice(self):
        for login in (True, False):
            server = common.Server(("127.0.0.1", 0), type("Handler", (app.Handler,), {"login": login}))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            for twice in ("X-Auth-User", "x-auth-app-roles"):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                conn.putrequest("GET", "/")
                for name, value in (("X-Auth-User", "lina"), ("X-Auth-App-Roles", "app-admin"), (twice, "app-guest")):
                    conn.putheader(name, value)
                conn.endheaders()
                self.assertEqual(conn.getresponse().status, 403)
                conn.close()

    def test_login_settings(self):
        for section in (None, {}, {"preset": "central-auth"}):
            self.assertEqual(parse_login(section), CENTRAL_AUTH)
        ok = {"preset": "custom", "user_header": "Remote-User"}
        parse_login(ok | {"sign_out": "/logout"})
        for bad in ([], {"preset": "other"}, {"user_header": "Remote-User"}, {"preset": "custom"}, ok | {"guest_role": ["x"]},
                    ok | {"user_header": "Remote_User"}, ok | {"user_header": 1}, ok | {"admin_roles": ["x"]}, ok | {"guest_roles": ["x"]},
                    ok | {"roles_header": "remote-user"}, ok | {"admin_users": "omar"}, ok | {"admin_users": [""]},
                    ok | {"roles_header": "R", "guest_roles": ["a,b"]}, ok | {"roles_header": "R", "roles_separator": ""},
                    ok | {"sign_out": "javascript:alert(1)"}, ok | {"sign_out": "//evil.example"}, ok | {"sign_out": "logout"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                parse_login(bad)


if __name__ == "__main__":
    unittest.main()
