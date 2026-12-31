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

    def test_recall_lifecycle(self):
        r = self.group()
        x, y = [self.client(self.s.issue(self.a, p, r)[1]) for p in (self.x, self.y)]
        alone = self.direct(self.x)
        private = alone.call("hold", content=self.secret)["id"]
        e = x.call("hold", content="I promised to visit", kind="promise", subject=self.y, feeling="calm")["id"]
        seen = y.call("read", id=e)
        self.assertEqual(seen["speaker"], self.x)
        self.assertEqual(seen["subject"], self.y)
        self.assertEqual(set(seen["present"]), {self.x, self.y})
        for name in ("breath", "today", "feel", "promises", "relationships", "export"):
            payload = y.call(name)
            self.assertIn(e, str(payload))
            self.assertNotIn(self.secret, str(payload))
        with self.assertRaises(PermissionError):
            y.call("forget", id=e)
        with self.assertRaises(PermissionError):
            y.call("correct", id=e, content="edited")
        with self.assertRaises(PermissionError):
            x.call("associate", id=e, other=private)
        e2 = x.call("hold", content="I saw a bird")["id"]
        x.call("associate", id=e, other=e2)
        self.assertEqual(y.call("related", id=e)["items"][0]["id"], e2)
        x.call("correct", id=e, content="I visited")
        self.assertNotIn("promised", str(y.call("read", id=e)))
        x.call("archive", id=e)
        self.assertNotIn(e, str(y.call("breath")))
        self.assertIn(e, str(x.call("archived")))
        x.call("forget", id=e)
        self.assertNotIn(e, str(x.call("export")))
        self.assertFalse(x.call("related", id=e2)["items"])
        with self.assertRaises(PermissionError):
            y.call("read", id=e)

    def test_consent(self):
        a, b = self.group(), self.group()
        x, y, z = [self.client(self.s.issue(self.a, p, r)[1]) for r, p in ((a, self.x), (b, self.x), (b, self.y))]
        alone = self.direct(self.x)
        alone.call("set_name", scope="shared", value="plain")
        self.assertEqual(x.call("name")["value"], "plain")
        self.assertNotEqual(z.call("name")["value"], "plain")
        y.call("set_name", scope="here", value="river")
        self.assertEqual(y.call("name")["value"], "river")
        self.assertEqual(y.call("name", current="sea")["value"], "sea")
        with self.assertRaises(PermissionError):
            y.call("set_name", scope="shared", value="fail")
        alone.call("clear_name", scope="shared")
        self.assertEqual(x.call("name")["value"], "guest")
        y.call("clear_name", scope="here")
        self.assertEqual(y.call("name")["value"], "guest")
        self.s.publish(self.a, "I prefer winter")
        self.assertEqual(x.call("agent_preference"), z.call("agent_preference"))
        self.assertNotIn(
            "winter", str(self.client(self.s.issue(self.s.agent(self.w, "guide"), self.x)[1]).call("agent_preference"))
        )

    def test_legacy(self):
        self.assertIsNotNone(find_spec("ombrebrain.multi.legacy"))
        from ombrebrain.multi.legacy import migrate, restore
        from ombrebrain.multi.db import Store

        src = self.dir / "buckets"
        src.mkdir()
        p = src / "one.md"
        p.write_text("---\nid: note1\ncreated: 2020-01-02T00:00:00+00:00\n---\n" + self.secret)
        x = self.direct(self.x)
        y = self.direct(self.y)
        self.assertEqual(migrate(self.s, src)["unknown"], 1)
        backup = self.dir / "before.db"
        self.assertEqual(migrate(self.s, src, backup=backup)["unknown"], 1)
        self.assertNotIn(self.secret, str(x.call("export")))
        r = migrate(self.s, src, self.a, self.x, backup=self.dir / "second.db")
        self.assertEqual(r["inserted"], 1)
        self.assertEqual(migrate(self.s, src, self.a, self.x, backup=self.dir / "third.db")["existing"], 1)
        self.assertEqual(len(x.call("export")["items"]), 1)
        self.assertNotIn(self.secret, str(y.call("export")))
        with self.assertRaises(PermissionError):
            migrate(self.s, src, self.a, self.y, backup=self.dir / "wrong.db")
        restore(backup, self.dir / "restored.db")
        old = Store(self.dir / "restored.db")
        self.assertFalse(old.call(x.token, "export", {})["items"])
        e = x.call("export")["items"][0]
        self.assertEqual(e["content"], self.secret)
        self.assertLess(e["created"], 1700000000)
        x.call("forget", id=e["id"])
        self.assertEqual(migrate(self.s, src, self.a, self.x, backup=self.dir / "fourth.db")["existing"], 1)
        self.assertFalse(x.call("export")["items"])

    def test_cli(self):
        import subprocess
        import sys

        def cli(*args):
            r = subprocess.run(
                [sys.executable, "-m", "ombrebrain.multi", "--db", self.s.path, *args], capture_output=True, text=True
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.strip()

        where = self.dir / "client.key"
        k = cli("issue", self.a, self.x, "--out", where)
        self.assertEqual(where.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(where.read_text().strip(), k)
        self.assertIn("items", cli("call", where, "breath", "--port", str(self.port)))
        cli("revoke", k)
        with self.assertRaises(PermissionError):
            self.client(where.read_text().strip())

    def test_embeddings(self):
        self.assertIsNotNone(find_spec("ombrebrain.multi.vectors"))
        from ombrebrain.multi.vectors import drain, validate_batch
        from ombrebrain.multi.db import Store

        class Synthetic:
            ready = True
            identity = "synthetic"
            calls = []

            def approved(self, text):
                return text in ("birch", "wood", "ocean", "cloud")

            def embed(self, texts):
                self.calls.extend(texts)
                return [
                    [float(t in ("birch", "wood")), float(t not in ("birch", "wood"))] + [0.0] * 4094 for t in texts
                ]

        model = Synthetic()
        self.s.embedding = model
        x = self.direct(self.x)
        y = self.direct(self.y)
        x.call("hold", content=self.secret)
        first = x.call("hold", content="birch")["id"]
        x.call("hold", content="ocean")
        cred, t = self.s.issue(self.a, self.y)
        self.client(t).call("hold", content="cloud")
        self.s.revoke(cred)
        resumed = Store(self.s.path, model)
        self.assertEqual(drain(resumed), 2)
        self.assertNotIn("cloud", model.calls)
        self.assertNotIn(self.secret, model.calls)
        self.assertFalse(y.call("breath_search", query="wood")["items"])
        data = x.call("breath_search", query="wood")
        self.assertEqual(data["mode"], "vector+literal")
        self.assertEqual(data["items"][0]["id"], first)
        self.assertEqual(data["items"][0]["similarity"], 1.0)
        self.assertEqual(data["dimensions"], 4096)
        self.assertFalse(x.call("breath_search", query="wood", mode="literal")["items"])
        x.call("forget", id=first)
        self.assertFalse(x.call("breath_search", query="wood")["items"])
        self.assertEqual(drain(resumed), 0)
        with self.s.tx() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM vector").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM job").fetchone()[0], 0)
        for payload in ([], [{"index": 0, "embedding": [float("nan")]}], [{"index": 1, "embedding": [1]}]):
            with self.assertRaises(ValueError):
                validate_batch(payload, 1)

    def test_failure_recovery(self):
        from ombrebrain.multi.vectors import drain

        class Offline:
            ready = False
            identity = "synthetic"
            broken = True

            def approved(self, text):
                return True

            def embed(self, texts):
                if self.broken:
                    raise TimeoutError
                return [[1.0, 2.0]]

        self.s.embedding = m = Offline()
        c = self.direct(self.x)
        key = c.call("hold", content="test")["id"]
        self.assertEqual(drain(self.s), 0)
        m.ready = True
        self.assertEqual(drain(self.s), 0)
        self.assertEqual(c.call("breath_search", query="test")["items"][0]["id"], key)
        self.assertEqual(drain(self.s), 0)
        with self.s.tx() as db:
            self.assertEqual(db.execute("SELECT tries FROM job").fetchone()[0], 1)
            db.execute("UPDATE job SET due=0")
        m.broken = False
        self.assertEqual(drain(self.s), 1)
        c.call("correct", id=key, content="changed")
        c.call("archive", id=key)
        with self.s.tx() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM vector").fetchone()[0], 0)
        self.assertEqual(drain(self.s), 0)
        self.assertTrue(hasattr(self.s, "reindex"))
        self.s.reindex()
        self.assertFalse(c.call("breath_search", query="changed")["items"])

    def test_cli_drain(self):
        import subprocess
        import sys

        a = subprocess.run(
            [sys.executable, "-m", "ombrebrain.multi", "--db", self.s.path, "drain"], text=True, capture_output=True
        )
        self.assertEqual(a.stdout.strip(), "0")

    def test_no_unbound_tools(self):
        import http.client
        import json

        c = self.direct(self.x)
        for path, headers in [
            ("/mcp", {"MCP-Protocol-Version": "invalid"}),
            ("/mcp", {"Origin": "https://invalid.example"}),
            ("/dashboard", {}),
        ]:
            from contextlib import closing

            with closing(http.client.HTTPConnection("127.0.0.1", self.port)) as conn:
                conn.request(
                    "POST",
                    path,
                    json.dumps({"jsonrpc": "2.0", "method": "tools/list", "id": 1}),
                    {"Authorization": "Bearer " + c.token, "Content-Type": "application/json", **headers},
                )
                self.assertIn(conn.getresponse().status, (400, 403))
        for args in ({"domain": "x"}, {"metadata": {"uid": "x"}}, {"user_id": self.y}, {"room": "x"}):
            with self.assertRaises(PermissionError):
                c.call("hold", content=self.secret, **args)

    def test_standard_sdk(self):
        import asyncio
        import json
        import httpx
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        async def probe():
            account = self.direct(self.x)
            async with httpx.AsyncClient(headers={"Authorization": "Bearer " + account.token}, trust_env=False) as http:
                async with streamable_http_client(f"http://127.0.0.1:{self.port}/mcp", http_client=http) as (
                    reader,
                    writer,
                    _,
                ):
                    async with ClientSession(reader, writer) as c:
                        await c.initialize()
                        self.assertIn("hold", [t.name for t in (await c.list_tools()).tools])
                        saved = await c.call_tool("hold", {"content": self.secret})
                        self.assertFalse(saved.isError)
                        key = json.loads(saved.content[0].text)["id"]
                        http.headers["Authorization"] = "Bearer " + self.direct(self.y).token
                        self.assertTrue((await c.call_tool("read", {"id": key})).isError)
                        self.assertNotIn(self.secret, str(await c.call_tool("breath", {})))

        asyncio.run(probe())

    def test_namespaces(self):
        from ombrebrain.multi.client import exchange

        def session(agent, p):
            key, token = self.s.gateway(agent, "net", "same")
            b, proof = self.s.invite(key, p, "same", "direct")
            self.client(self.s.issue(agent, p)[1]).call("confirm", proof=proof)
            return exchange(token, "net", "same", "same", "direct", self.port)

        other = self.s.workspace("lab")
        alpha = session(self.a, self.x)
        beta = session(self.s.agent(other, "guide"), self.s.person(other, "guest"))
        gamma = session(self.s.agent(self.w, "guide"), self.x)
        private = alpha.call("hold", content=self.secret)["id"]
        for c in (beta, gamma):
            for name in ("breath", "today", "export", "feel", "promises", "relationships", "archived"):
                self.assertNotIn(self.secret, str(c.call(name)))
            for action in ("read", "related", "archive", "forget"):
                with self.assertRaises(PermissionError):
                    c.call(action, id=private)
        self.assertEqual(alpha.call("read", id=private)["content"], self.secret)

    def test_expired_session(self):
        from ombrebrain.multi.client import exchange

        k, t = self.s.gateway(self.a, "platform", "bot")
        r = self.group()
        _, code = self.s.invite(k, self.x, "guest", "g", r)
        self.direct(self.x).call("confirm", proof=code)
        g = exchange(t, "platform", "bot", "guest", "g", self.port)
        with self.s.tx() as db:
            db.execute("UPDATE session SET expires=0")
        with self.assertRaises(PermissionError):
            g.tools()
        self.s.leave(r, self.x)
        self.s.join(r, self.x)
        with self.assertRaises(PermissionError):
            exchange(t, "platform", "bot", "guest", "g", self.port)
