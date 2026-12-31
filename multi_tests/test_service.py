import secrets
import tempfile
import threading
import unittest
from pathlib import Path
from importlib.util import find_spec


class Service(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(find_spec("ombrebrain.multi"))
        from ombrebrain.multi.server import serve
        from ombrebrain.multi.client import Client
        from ombrebrain.multi.db import Store

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.s = Store(self.dir / "brain.db")
        self.w = self.s.workspace("lab")
        self.a = self.s.agent(self.w, "guide")
        self.x, self.y = (self.s.person(self.w, "guest") for _ in range(2))
        self.http = serve(self.s, 0)
        self.port = self.http.server_port
        thread = threading.Thread(target=self.http.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.client = lambda t: Client(t, self.port)
        self.direct = lambda p: self.client(self.s.issue(self.a, p)[1])
        self.secret = secrets.token_hex(12)

    def test_direct(self):
        x, y = self.direct(self.x), self.direct(self.y)
        self.assertIn("hold", x.tools())
        item = x.call("hold", content=self.secret)
        self.assertEqual(x.call("breath_search", query=self.secret)["items"][0]["id"], item["id"])
        self.assertEqual(y.call("breath_search", query=self.secret)["items"], [])
        with self.assertRaises(PermissionError):
            y.call("read", id=item["id"])
        with self.assertRaises(PermissionError):
            x.call("hold", content="hi", user_id=self.y)

    def group(self):
        self.assertTrue(hasattr(self.s, "group"))
        r = self.s.group(self.a, "room")
        self.s.join(r, self.x)
        self.s.join(r, self.y)
        return r

    def test_membership_epochs(self):
        r = self.group()
        x, y = [self.client(self.s.issue(self.a, p, r)[1]) for p in (self.x, self.y)]
        e = x.call("hold", content=self.secret)["id"]
        self.assertEqual(y.call("read", id=e)["content"], self.secret)
        z = self.s.person(self.w, "guest")
        self.s.join(r, z)
        with self.assertRaises(PermissionError):
            self.client(self.s.issue(self.a, z, r)[1]).call("read", id=e)
        self.s.leave(r, self.y)
        with self.assertRaises(PermissionError):
            y.tools()
        self.s.join(r, self.y)
        with self.assertRaises(PermissionError):
            y.tools()
        key, t = self.s.issue(self.a, self.y, r)
        y = self.client(t)
        with self.assertRaises(PermissionError):
            y.call("read", id=e)
        self.s.revoke(key)
        with self.assertRaises(PermissionError):
            y.tools()
        with self.assertRaises(PermissionError):
            self.s.join(r, self.s.person(self.s.workspace("lab"), "guest"))
        with self.assertRaises(PermissionError):
            self.s.issue(self.s.agent(self.w, "guide"), self.x, r)

    def test_gateway(self):
        self.assertTrue(hasattr(self.s, "gateway"))
        from ombrebrain.multi.client import exchange

        r = self.group()
        key, token = self.s.gateway(self.a, "network", "bot")
        with self.assertRaises(PermissionError):
            self.client(token)
        b, proof = self.s.invite(key, self.x, "account", "group", r)

        def get():
            return exchange(token, "network", "bot", "account", "group", self.port)

        with self.assertRaises(PermissionError):
            get()
        with self.assertRaises(PermissionError):
            self.direct(self.y).call("confirm", proof=proof)
        self.direct(self.x).call("confirm", proof=proof)
        g = get()
        e = g.call("hold", content=self.secret)["id"]
        self.assertEqual(self.client(self.s.issue(self.a, self.y, r)[1]).call("read", id=e)["speaker"], self.x)
        with self.assertRaises(PermissionError):
            exchange(token, "network", "bot", "account", "direct", self.port)
        with self.assertRaises(PermissionError):
            exchange(token, "other", "bot", "account", "group", self.port)
        with self.assertRaises(PermissionError):
            g.call("read", id=e, domain=r)
        self.s.unbind(b)
        with self.assertRaises(PermissionError):
            g.tools()
        with self.assertRaises(PermissionError):
            get()
        _, proof = self.s.invite(key, self.y, "account", "group", r)
        self.direct(self.y).call("confirm", proof=proof)
        new = get()
        with self.assertRaises(PermissionError):
            g.tools()
        self.s.revoke(key)
        with self.assertRaises(PermissionError):
            new.tools()
