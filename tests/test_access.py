"""Who may do what, with and without central-auth in front.   python -m unittest discover tests"""

import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web"))

import admin  # noqa: E402
import common  # noqa: E402
import public  # noqa: E402

PUBLIC_HOST = {"Host": "pdf.example.com"}


def signed_in(*roles: str, general: str = "") -> dict:
    return PUBLIC_HOST | {"X-Auth-User": "lina", "X-Auth-App-Roles": ",".join(roles), "X-Auth-General-Roles": general}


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
        for handler in (public.Handler, admin.Handler):
            call = self.serve(handler, login=True)
            for method, path in (("GET", "/"), ("GET", "/static/app.js"), ("GET", "/api/info"), ("GET", "/api/state"),
                                 ("POST", "/api/search"), ("POST", "/api/run"), ("PUT", "/api/upload?name=a.pdf"), ("DELETE", "/api/books/a")):
                if method in ("PUT", "DELETE") and handler is public.Handler:
                    continue  # the public server does not know these methods
                self.assertEqual(call(method, path, {}, {} if method == "POST" else None)[0], 403, f"{method} {path}")

    def test_public_app(self):
        call = self.serve(public.Handler, login=True)
        status, page = call("GET", "/", signed_in("viewer") | {"X-Forwarded-Prefix": "/pdf-rag"})
        self.assertEqual(status, 200)
        self.assertIn('name="app-base" content="/pdf-rag/"', page)
        self.assertIn('name="app-user" content="lina"', page)
        self.assertEqual(call("GET", "/api/info", signed_in("viewer"))[0], 200)
        self.assertEqual(call("POST", "/api/ask", signed_in("viewer"), {"question": "x"})[0], 400)  # allowed: there are no books

    def test_admin_roles(self):
        call = self.serve(admin.Handler, login=True)
        pdf = b"%PDF-1.4 test"
        # request: status for viewer, editor, manager (in this order, so that the book exists)
        for method, path, body, expected in (
            ("GET", "/", None, (200, 200, 200)),
            ("GET", "/api/job", None, (200, 200, 200)),
            ("PUT", "/api/upload?name=a.pdf", pdf, (403, 200, 409)),
            ("PUT", "/api/upload?name=a.pdf&overwrite=1", pdf, (403, 403, 200)),
            ("POST", "/api/texts", {"title": "t", "text": "x"}, (403, 200, 200)),
            ("POST", "/api/run", {}, (403, 200, 200)),
            ("POST", "/api/run", {"prune": True}, (403, 403, 200)),
            ("POST", "/api/stop", {}, (403, 200, 200)),
            ("POST", "/api/config", {}, (403, 403, 200)),
            ("DELETE", "/api/books/a", None, (403, 403, 200)),
        ):
            for role, status in zip(("viewer", "editor", "manager"), expected):
                self.assertEqual(call(method, path, signed_in(role), body)[0], status, f"{role}: {method} {path} {body!r:.30}")

    def test_role_names(self):
        call = self.serve(admin.Handler, login=True)
        for headers, status in ((signed_in("non-editor", "manager2"), 403), (signed_in(), 403),
                                (signed_in("viewer", "editor"), 200), (signed_in(general="editor"), 200)):
            self.assertEqual(call("POST", "/api/stop", headers, {})[0], status, headers)
        self.assertIn('name="app-can" content="edit"', call("GET", "/", signed_in("editor"))[1])

    def test_on_this_machine(self):
        call = self.serve(admin.Handler, login=False)
        self.assertEqual(call("POST", "/api/config", {}, {})[0], 200)
        self.assertNotIn("app-user", call("GET", "/")[1])
        self.assertEqual(call("GET", "/", PUBLIC_HOST)[0], 403)
        # Started without --login, but behind central-auth all the same: roles still count.
        behind = signed_in("viewer") | {"Host": "127.0.0.1"}
        self.assertEqual(call("POST", "/api/config", behind, {})[0], 403)


if __name__ == "__main__":
    unittest.main()
