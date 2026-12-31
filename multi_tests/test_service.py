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

    def test_gateway_rebind_after_leave(self):
        from ombrebrain.multi.client import exchange

        room, other = self.group(), self.group()
        gateway, token = self.s.gateway(self.a, "network", "bot")
        x = self.direct(self.x)

        def bind(channel, target, person, account):
            _, proof = self.s.invite(gateway, person, account, channel, target)
            self.direct(person).call("confirm", proof=proof)
            return exchange(token, "network", "bot", account, channel, self.port)

        old = bind("group", room, self.x, "account")
        peer = bind("group", room, self.y, "peer")
        elsewhere = bind("other", other, self.x, "account")
        private = bind("direct", None, self.x, "account")
        pending, proof = self.s.invite(gateway, self.x, "second", "group", room)
        event = old.call("hold", content="before")["id"]
        self.s.leave(room, self.x)
        with self.s.tx() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM binding WHERE ended IS NULL").fetchone()[0], 3)
        self.s.join(room, self.x)
        with self.assertRaises(PermissionError):
            x.call("confirm", proof=proof)
        new = bind("group", room, self.x, "account")
        with self.assertRaises(PermissionError):
            old.tools()
        with self.assertRaises(PermissionError):
            new.call("read", id=event)
        self.assertEqual(peer.call("read", id=event)["content"], "before")
        fresh = new.call("hold", content="after")["id"]
        self.assertEqual(peer.call("read", id=fresh)["content"], "after")
        for client in (elsewhere, private):
            self.assertFalse(client.call("breath")["items"])
        with self.s.tx() as db:
            self.assertIsNotNone(db.execute("SELECT ended FROM binding WHERE id=?", (pending,)).fetchone()[0])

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

    def test_legacy_quarantine_archive_moves_roll_back_batch(self):
        from ombrebrain.multi.legacy import migrate

        src = self.dir / "buckets"
        archive = src / "archive"
        archive.mkdir(parents=True)
        hidden, visible = archive / "hidden.md", src / "visible.md"
        hidden.write_text("---\nid: hidden\n---\nhidden")
        visible.write_text("---\nid: visible\n---\nvisible")
        self.assertEqual(migrate(self.s, src, backup=self.dir / "quarantine.db")["unknown"], 2)
        with self.s.tx() as db:
            before = db.execute("SELECT * FROM legacy ORDER BY key").fetchall()

        (src / "a.md").write_text("---\nid: first\n---\nfirst")  # Sorted before either moved file.
        for path, target in ((hidden, src / hidden.name), (visible, archive / visible.name)):
            path.rename(target)
            with self.subTest(moved=path.name):
                with self.assertRaises(PermissionError):
                    migrate(self.s, src, self.a, self.x)
                with self.assertRaises(PermissionError):
                    migrate(self.s, src, self.a, self.x, backup=self.dir / f"{path.stem}.db")
                with self.s.tx() as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM event").fetchone())
                    self.assertEqual(db.execute("SELECT * FROM legacy ORDER BY key").fetchall(), before)
            target.rename(path)

        self.assertEqual(migrate(self.s, src, self.a, self.x, backup=self.dir / "claim.db")["inserted"], 3)
        self.assertEqual(migrate(self.s, src, self.a, self.x, backup=self.dir / "again.db")["existing"], 3)
        x = self.direct(self.x)
        self.assertEqual([item["content"] for item in x.call("archived")["items"]], ["hidden"])
        self.assertCountEqual([item["content"] for item in x.call("breath")["items"]], ["first", "visible"])

    def test_legacy_unversioned_quarantine_stays_unclaimed(self):
        from ombrebrain.multi.db import digest
        from ombrebrain.multi.legacy import migrate

        src = self.dir / "buckets"
        src.mkdir()
        raw = "---\nid: old\n---\nold"
        (src / "old.md").write_text(raw)
        with self.s.tx() as db:
            db.execute("INSERT INTO legacy(key,fingerprint) VALUES (?,?)", (digest("old"), digest(raw)))
        with self.assertRaises(PermissionError):
            migrate(self.s, src, self.a, self.x, backup=self.dir / "claim.db")
        with self.assertRaises(PermissionError):
            migrate(self.s, src, backup=self.dir / "rescan.db")
        with self.assertRaises(PermissionError):
            migrate(self.s, src, self.a, self.x)
        with self.s.tx() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM event").fetchone())
            row = db.execute("SELECT * FROM legacy").fetchone()
            self.assertEqual(tuple(row), (digest("old"), digest(raw), None, None, None))

    def test_legacy_unversioned_import_is_dedupe_only(self):
        from ombrebrain.multi.db import digest
        from ombrebrain.multi.legacy import migrate

        src = self.dir / "buckets"
        (src / "archive").mkdir(parents=True)
        raw = "---\nid: old\n---\nold"
        path = src / "archive" / "old.md"
        path.write_text(raw)
        migrate(self.s, src, self.a, self.x, backup=self.dir / "import.db")
        with self.s.tx() as db:
            db.execute("UPDATE legacy SET fingerprint=?", (digest(raw),))
        x = self.direct(self.x)
        eid = x.call("archived")["items"][0]["id"]
        x.call("correct", id=eid, content="corrected")
        before = x.call("export")
        path = path.rename(src / path.name)
        self.assertEqual(migrate(self.s, src, self.a, self.x, backup=self.dir / "again.db")["existing"], 1)
        self.assertEqual(x.call("export"), before)
        with self.assertRaises(PermissionError):
            migrate(self.s, src, self.a, self.y)
        x.call("forget", id=eid)
        self.assertEqual(migrate(self.s, src, self.a, self.x, backup=self.dir / "forgotten.db")["existing"], 1)
        self.assertFalse(x.call("export")["items"])
        with self.s.tx() as db:
            self.assertEqual(db.execute("SELECT fingerprint FROM legacy").fetchone()[0], digest(raw))
        path.write_text(raw + " changed")
        with self.assertRaises(PermissionError):
            migrate(self.s, src, self.a, self.x)

    def test_legacy_archive_comments(self):
        from ombrebrain.multi.legacy import migrate

        src = self.dir / "buckets"
        src.mkdir()
        for key, fields in (
            ("first", "archived: true # note"),
            ("second", "status: 'archived'\t# note"),
            ("third", 'archived: "True" # note\nstatus: archived'),
            ("visible", "archived: false # note\nstatus: active"),
        ):
            (src / f"{key}.md").write_text(f"---\nid: {key}\n{fields}\n---\n{key}")
        x = self.direct(self.x)
        migrate(self.s, src, self.a, self.x, backup=self.dir / "before.db")
        self.assertEqual([item["content"] for item in x.call("breath")["items"]], ["visible"])
        self.assertEqual({item["content"] for item in x.call("archived")["items"]}, {"first", "second", "third"})

    def test_legacy_ambiguous_archive_rolls_back_batch(self):
        from ombrebrain.multi.legacy import migrate

        src = self.dir / "buckets"
        src.mkdir()
        (src / "a.md").write_text("---\nid: first\n---\nvalid")
        (src / "archive").mkdir()
        invalid = (
            ("", "archived: yes"),
            ("", "status: unknown"),
            ("", "archived: # missing"),
            ("", "archived: false#note"),
            ("", 'archived: "false # note"'),
            ("", "archived: 'true"),
            ("", " archived: true"),
            ("", '"archived": true'),
            ("", "archived: true\nstatus: active"),
            ("", "status: archived\narchived: false"),
            ("", "status: archived\narchived: true\narchived: true"),
            ("archive", "status: archived\nstatus: archived"),
            ("archive", "archived: false"),
        )
        for i, (folder, fields) in enumerate(invalid):
            path = src / folder / "z.md"
            path.write_text(f"---\nid: bad{i}\n{fields}\n---\ninvalid")
            with self.subTest(folder=folder, fields=fields):
                with self.assertRaises(PermissionError):
                    migrate(self.s, src, self.a, self.x, backup=self.dir / f"before{i}.db")
                with self.s.tx() as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM event").fetchone())
                    self.assertIsNone(db.execute("SELECT 1 FROM legacy").fetchone())
            path.unlink()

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

    def configured_transport(self):
        from unittest.mock import patch

        from ombrebrain.multi.db import digest
        from ombrebrain.multi.vectors import configured

        allow = self.dir / "allow"
        allow.write_text(f"{digest('seed')}\n{digest('leaf')}\n")
        env = {
            "OMBRE_EMBED_BACKEND": "api",
            "OMBRE_MULTI_ALLOW": str(allow),
            "OMBRE_EMBED_BASE_URL": "https://example.invalid",
            "OMBRE_EMBED_MODEL": "synthetic",
            "OMBRE_EMBED_API_KEY": secrets.token_hex(8),
        }
        transport = patch("http.client.HTTPSConnection")
        connection = transport.start().return_value
        self.addCleanup(transport.stop)
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"data":[{"index":0,"embedding":[1,2]}]}'
        with patch.dict("os.environ", env, clear=True):
            self.s.embedding = configured()
        return allow, connection.request

    def test_allow_file_revoked_before_send(self):
        from ombrebrain.multi.db import digest
        from ombrebrain.multi.vectors import Provider, drain

        allow, request = self.configured_transport()
        x = self.direct(self.x)
        x.call("hold", content="seed")
        self.assertEqual(drain(self.s), 1)
        self.assertTrue(x.call("hold", content="leaf")["queued"])
        request.reset_mock()
        allow.write_text(digest("seed") + "\n")
        self.assertEqual(drain(self.s), 0)
        self.assertEqual(x.call("breath_search", query="leaf")["mode"], "literal")
        for invalid in (b"", b"\xff", (digest("leaf") + "\ninvalid\n").encode()):
            allow.write_bytes(invalid)
            self.assertFalse(x.call("hold", content="leaf")["queued"])
            self.assertEqual(x.call("breath_search", query="leaf")["mode"], "literal")
        allow.unlink()
        self.assertFalse(self.s.embedding.approved("leaf"))
        allow.mkdir()
        self.assertFalse(self.s.embedding.approved("leaf"))
        request.assert_not_called()
        offline = Provider("https://example.invalid", "synthetic", "", {digest("leaf")})
        self.assertTrue(offline.approved("leaf"))
        self.assertFalse(offline.approved("seed"))

    def test_allow_file_revoked_during_request_setup(self):
        from unittest.mock import DEFAULT, patch

        allow, _ = self.configured_transport()

        def revoke(*args, **kwargs):
            allow.unlink()
            return DEFAULT

        with patch("http.client.HTTPSConnection", side_effect=revoke) as connection:
            with self.assertRaises(PermissionError):
                self.s.embedding.embed(["leaf"])
            connection.return_value.request.assert_not_called()

    def test_allow_file_revoked_before_provider_returns(self):
        allow, request = self.configured_transport()
        request.side_effect = lambda *_: allow.unlink()
        with self.assertRaises(PermissionError):
            self.s.embedding.embed(["leaf"])
        self.assertEqual(request.call_count, 1)

    def test_allow_file_revoked_in_flight(self):
        from ombrebrain.multi.db import digest
        from ombrebrain.multi.vectors import drain

        allow, request = self.configured_transport()
        x = self.direct(self.x)
        x.call("hold", content="seed")
        self.assertEqual(drain(self.s), 1)
        request.side_effect = lambda *_: allow.unlink()
        self.assertEqual(x.call("breath_search", query="leaf"), {"mode": "literal", "items": []})
        allow.write_text(digest("leaf"))
        key = x.call("hold", content="leaf")["id"]
        self.assertEqual(drain(self.s), 0)
        self.assertEqual(request.call_count, 3)
        with self.s.tx() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM vector WHERE event=?", (key,)).fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM job").fetchone())
        self.assertEqual(x.call("read", id=key)["content"], "leaf")

    def test_allow_file_revoked_before_scoring(self):
        from unittest.mock import patch

        from ombrebrain.multi.vectors import drain, query_vector

        allow, _ = self.configured_transport()
        x = self.direct(self.x)
        x.call("hold", content="seed")
        self.assertEqual(drain(self.s), 1)

        def revoke_before_transaction(*args):
            result = query_vector(*args)
            self.assertIsNotNone(result)
            allow.unlink()
            return result

        with patch("ombrebrain.multi.vectors.query_vector", revoke_before_transaction):
            self.assertEqual(x.call("breath_search", query="leaf"), {"mode": "literal", "items": []})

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

    def test_final_attempt_retires_failed_jobs(self):
        from ombrebrain.multi.vectors import drain

        _, request = self.configured_transport()
        x = self.direct(self.x)
        for failure in ("timeout", "dimensions"):
            with self.subTest(failure=failure):
                request.reset_mock()
                request.side_effect = TimeoutError if failure == "timeout" else None
                if failure == "dimensions":
                    with self.s.tx() as db:
                        db.execute("INSERT INTO profile VALUES (1,?,3)", (self.s.embedding.identity,))
                key = x.call("hold", content="seed")["id"]
                for attempt in range(1, 5):
                    self.assertEqual(drain(self.s), 0)
                    self.assertEqual(request.call_count, attempt)
                    with self.s.tx() as db:
                        row = db.execute("SELECT tries FROM job WHERE event=?", (key,)).fetchone()
                        if attempt < 4:
                            self.assertEqual(row[0], attempt)
                            db.execute("UPDATE job SET due=0 WHERE event=?", (key,))
                        else:
                            self.assertIsNone(row)
                self.assertEqual(drain(self.s), 0)
                self.assertEqual(request.call_count, 4)
                self.assertEqual(x.call("read", id=key)["content"], "seed")

    def test_exhausted_jobs_release_capacity(self):
        from ombrebrain.multi.vectors import drain

        _, request = self.configured_transport()
        x = self.direct(self.x)
        with self.s.tx() as db:
            member = self.s.auth(db, x.token)
            for _ in range(1000):
                last = self.s.hold(db, member, "seed")
                self.assertTrue(last["queued"])
            self.assertFalse(self.s.hold(db, member, "seed")["queued"])
            db.execute("UPDATE job SET tries=4")
        self.assertTrue(x.call("hold", content="leaf")["queued"])
        with self.s.tx() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM job").fetchone()[0], 1)
        self.assertEqual(drain(self.s), 1)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(x.call("read", id=last["id"])["content"], "seed")

    def test_final_attempt_crash_and_restart(self):
        from ombrebrain.multi.db import Store
        from ombrebrain.multi.vectors import drain

        _, request = self.configured_transport()
        x = self.direct(self.x)
        key = x.call("hold", content="seed")["id"]
        with self.s.tx() as db:
            db.execute("UPDATE job SET tries=3")
        request.side_effect = SystemExit
        with self.assertRaises(SystemExit):
            drain(self.s)
        resumed = Store(self.s.path, self.s.embedding)
        with resumed.tx() as db:
            db.execute("UPDATE job SET due=0")
        self.assertEqual(drain(resumed), 0)
        self.assertEqual(request.call_count, 1)
        with resumed.tx() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM job").fetchone())
        self.assertEqual(x.call("read", id=key)["content"], "seed")

        self.assertTrue(x.call("correct", id=key, content="seed")["queued"])
        with resumed.tx() as db:
            db.execute("UPDATE job SET tries=3")
        request.side_effect = lambda *_: x.call("hold", content="leaf")
        self.assertEqual(drain(resumed, limit=1), 1)
        with resumed.tx() as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM vector WHERE event=?", (key,)).fetchone())
            self.assertEqual(db.execute("SELECT tries FROM job").fetchone()[0], 0)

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
