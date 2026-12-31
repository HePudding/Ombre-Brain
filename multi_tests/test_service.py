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
