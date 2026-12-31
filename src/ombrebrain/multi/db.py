import hashlib
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS workspace(id TEXT PRIMARY KEY,name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agent(id TEXT PRIMARY KEY,w TEXT NOT NULL REFERENCES workspace,name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS person(id TEXT PRIMARY KEY,w TEXT NOT NULL REFERENCES workspace,name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS room(id TEXT PRIMARY KEY,agent TEXT NOT NULL REFERENCES agent,name TEXT NOT NULL,owner TEXT REFERENCES person,UNIQUE(agent,owner));
CREATE TABLE IF NOT EXISTS member(id TEXT PRIMARY KEY,room TEXT NOT NULL REFERENCES room,person TEXT NOT NULL REFERENCES person,joined REAL NOT NULL,ended REAL);
CREATE UNIQUE INDEX IF NOT EXISTS current_member ON member(room,person) WHERE ended IS NULL;
CREATE TABLE IF NOT EXISTS credential(id TEXT PRIMARY KEY,digest TEXT NOT NULL UNIQUE,member TEXT NOT NULL REFERENCES member,dead INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS gateway(id TEXT PRIMARY KEY,digest TEXT UNIQUE,agent TEXT REFERENCES agent,network TEXT NOT NULL,bot TEXT NOT NULL,dead INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS binding(id TEXT PRIMARY KEY,gateway TEXT NOT NULL REFERENCES gateway,account TEXT NOT NULL,channel TEXT NOT NULL,member TEXT NOT NULL REFERENCES member,proof TEXT UNIQUE,until REAL,confirmed REAL,ended REAL);
CREATE UNIQUE INDEX IF NOT EXISTS one_binding ON binding(gateway,account,channel) WHERE confirmed IS NOT NULL AND ended IS NULL;
CREATE TABLE IF NOT EXISTS session(digest TEXT PRIMARY KEY,binding TEXT NOT NULL REFERENCES binding,expires REAL NOT NULL);
CREATE INDEX IF NOT EXISTS expiry ON session(expires);
CREATE TABLE IF NOT EXISTS edge(src TEXT REFERENCES event(id) ON DELETE CASCADE,dst TEXT REFERENCES event(id) ON DELETE CASCADE,PRIMARY KEY(src,dst));
CREATE INDEX IF NOT EXISTS reverse_link ON edge(dst);
CREATE INDEX IF NOT EXISTS by_agent_owner ON room(agent,owner);
CREATE TABLE IF NOT EXISTS preference(agent TEXT REFERENCES agent,person TEXT REFERENCES person,scope TEXT NOT NULL,value TEXT NOT NULL,PRIMARY KEY(agent,person,scope));
CREATE TABLE IF NOT EXISTS published(agent TEXT PRIMARY KEY REFERENCES agent,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS legacy(key TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,agent TEXT REFERENCES agent,person TEXT REFERENCES person,linked TEXT REFERENCES event(id) ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS profile(slot INTEGER PRIMARY KEY CHECK(slot=1),identity TEXT NOT NULL,dimensions INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS vector(event TEXT PRIMARY KEY REFERENCES event(id) ON DELETE CASCADE,payload BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS job(event TEXT PRIMARY KEY REFERENCES event(id) ON DELETE CASCADE,nonce TEXT NOT NULL,member TEXT NOT NULL REFERENCES member,issuer TEXT NOT NULL,source TEXT NOT NULL,identity TEXT NOT NULL,tries INTEGER NOT NULL DEFAULT 0,due REAL NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS due_job ON job(identity,due);
CREATE TABLE IF NOT EXISTS event(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE NOT NULL,room TEXT NOT NULL REFERENCES room,speaker TEXT NOT NULL REFERENCES person,content TEXT NOT NULL,created REAL NOT NULL,
kind TEXT NOT NULL,subject TEXT REFERENCES person,feeling TEXT,source TEXT NOT NULL,archived INTEGER NOT NULL DEFAULT 0,modified REAL);
CREATE INDEX IF NOT EXISTS chronology ON event(room,seq);
CREATE TABLE IF NOT EXISTS audience(member TEXT REFERENCES member,event TEXT REFERENCES event(id) ON DELETE CASCADE, PRIMARY KEY(member,event));
"""


def uid():
    return secrets.token_hex(16)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def require(condition):
    if not condition:
        raise PermissionError("not allowed")


def one(db, sql, *args):
    row = db.execute(sql, args).fetchone()
    require(row is not None)
    return row


class Store:
    def __init__(self, path, embedding=None):
        self.embedding = embedding
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(not self.path.is_symlink())
        if not self.path.exists():
            self.path.touch(mode=0o600, exist_ok=False)
        require(self.path.stat().st_mode & 0o077 == 0)
        with self.tx() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def create(self, query, *fields):
        key = uid()
        with self.tx() as db:
            db.execute(query, (key, *fields))
        return key

    def workspace(self, name):
        return self.create("INSERT INTO workspace VALUES (?,?)", name)

    def agent(self, workspace, name):
        return self.create("INSERT INTO agent VALUES (?,?,?)", workspace, name)

    def person(self, workspace, name):
        return self.create("INSERT INTO person VALUES (?,?,?)", workspace, name)

    def _member(self, db, agent, person, room=None):
        one(db, "SELECT 1 FROM person p JOIN agent a ON p.w=a.w WHERE a.id=? AND p.id=?", agent, person)
        if not room:
            key = uid()
            if db.execute("INSERT OR IGNORE INTO room VALUES (?,?,?,?)", (key, agent, "direct", person)).rowcount:
                db.execute("INSERT INTO member VALUES (?,?,?,?,NULL)", (uid(), key, person, time.time()))
            room = one(db, "SELECT id FROM room WHERE agent=? AND owner=?", agent, person)[0]
        return one(
            db,
            "SELECT m.id FROM member m JOIN room r ON r.id=m.room WHERE m.ended IS NULL AND m.room=? AND m.person=? AND r.agent=?",
            room,
            person,
            agent,
        )[0]

    def issue(self, agent, person, room=None):
        key, token = uid(), secrets.token_urlsafe(32)
        with self.tx() as db:
            member = self._member(db, agent, person, room)
            db.execute("INSERT INTO credential(id,digest,member) VALUES (?,?,?)", (key, digest(token), member))
        return key, token

    def gateway(self, agent, network, bot):
        token = secrets.token_urlsafe(32)
        return self.create(
            "INSERT INTO gateway(id,digest,agent,network,bot) VALUES (?,?,?,?,?)", digest(token), agent, network, bot
        ), token

    def invite(self, gateway, person, account, channel, room=None):
        key, proof = uid(), secrets.token_urlsafe(32)
        with self.tx() as db:
            agent = one(db, "SELECT agent FROM gateway WHERE id=? AND dead=0", gateway)[0]
            require(bool(room) == (channel != "direct") and account and channel)
            if room:
                one(db, "SELECT 1 FROM room WHERE id=? AND owner IS NULL", room)
            member = self._member(db, agent, person, room)
            db.execute(
                "INSERT INTO binding VALUES (?,?,?,?,?,?,?,NULL,NULL)",
                (key, gateway, account, channel, member, digest(proof), time.time() + 600),
            )
        return key, proof

    def unbind(self, binding):
        with self.tx() as db:
            require(
                db.execute("UPDATE binding SET ended=? WHERE id=? AND ended IS NULL", (time.time(), binding)).rowcount
            )

    def confirm(self, db, s, proof):
        require(s["owner"] and s["source"] == "direct")
        require(
            db.execute(
                """UPDATE binding SET confirmed=?,proof=NULL WHERE proof=? AND until>? AND ended IS NULL
        AND member IN (SELECT m.id FROM member m JOIN room r ON m.room=r.id WHERE m.ended IS NULL AND m.person=? AND r.agent=?)""",
                (time.time(), digest(proof), time.time(), s["person"], s["agent"]),
            ).rowcount
        )
        return {"confirmed": True}

    def exchange(self, token, network, bot, account, channel):
        require(all(isinstance(x, str) and 0 < len(x) <= 256 for x in (network, bot, account, channel)))
        with self.tx() as db:
            binding = one(
                db,
                """SELECT b.id FROM gateway g JOIN binding b ON b.gateway=g.id JOIN member m ON b.member=m.id JOIN room r ON m.room=r.id
            WHERE g.digest=? AND g.network=? AND g.bot=? AND g.dead=0 AND b.account=? AND b.channel=? AND b.confirmed IS NOT NULL AND b.ended IS NULL AND m.ended IS NULL AND r.agent=g.agent""",
                digest(token),
                network,
                bot,
                account,
                channel,
            )[0]
            db.execute("DELETE FROM session WHERE expires<=?", (time.time(),))
            require(one(db, "SELECT count(*) FROM session WHERE binding=?", binding)[0] < 256)
            bearer = secrets.token_urlsafe(32)
            db.execute("INSERT INTO session VALUES (?,?,?)", (digest(bearer), binding, time.time() + 60))
            return {"access_token": bearer, "expires_in": 60}

    def auth(self, db, token):
        h = digest(token)
        cred = db.execute("SELECT id FROM credential WHERE digest=?", (h,)).fetchone()
        if cred:
            return self.principal(db, cred[0], "direct")
        return self.principal(
            db, one(db, "SELECT binding FROM session WHERE digest=? AND expires>?", h, time.time())[0], "gateway"
        )

    def principal(self, db, issuer, source):
        if source == "direct":
            member = one(db, "SELECT member FROM credential WHERE id=? AND dead=0", issuer)[0]
        else:
            member = one(
                db,
                """SELECT b.member FROM binding b JOIN gateway g ON g.id=b.gateway JOIN member m ON m.id=b.member JOIN room r ON m.room=r.id
            WHERE b.id=? AND b.confirmed IS NOT NULL AND b.ended IS NULL AND g.dead=0 AND r.agent=g.agent""",
                issuer,
            )[0]
        return one(
            db,
            "SELECT m.*,r.agent,r.owner,? AS issuer,? AS source FROM member m JOIN room r ON r.id=m.room WHERE m.id=? AND m.ended IS NULL",
            issuer,
            source,
            member,
        )

    def hold(self, db, s, content, kind="episode", subject=None, feeling=None):
        require(kind in ("episode", "promise", "preference", "reflection", "relation"))
        if subject:
            one(db, "SELECT 1 FROM member WHERE person=? AND room=? AND ended IS NULL", subject, s["room"])
        key = uid()
        db.execute(
            "INSERT INTO event(id,room,speaker,content,created,kind,subject,feeling,source) VALUES (?,?,?,?,?,?,?,?,?)",
            (key, s["room"], s["person"], content, time.time(), kind, subject, feeling, s["source"]),
        )
        db.execute("INSERT INTO audience SELECT id,? FROM member WHERE room=? AND ended IS NULL", (key, s["room"]))
        from .vectors import enqueue

        queued = enqueue(self.embedding, db, s, key, content) if s["source"] != "legacy" else False
        return {"id": key, "queued": queued}

    def call(self, token, name, args):
        from .contract import validate
        from .recall import operate

        from .vectors import query_vector, enqueue

        validate(name, args)
        vector = None
        if name == "breath_search":
            require(args.get("mode", "auto") in ("auto", "literal"))
            if args.get("mode") != "literal":
                vector = query_vector(self, token, args["query"])
        with self.tx() as db:
            s = self.auth(db, token)
            if name == "confirm":
                return self.confirm(db, s, args["proof"])
            if name == "hold":
                return self.hold(db, s, **args)
            if vector is not None and (not self.embedding or not self.embedding.approved(args["query"])):
                vector = None
            result = operate(db, s, name, args, vector)
            if name in ("archive", "correct"):
                key = args["id"]
                db.execute("DELETE FROM job WHERE event=?", (key,))
                db.execute("DELETE FROM vector WHERE event=?", (key,))
                if name == "correct" and not one(db, "SELECT archived FROM event WHERE id=?", key)[0]:
                    result["queued"] = enqueue(self.embedding, db, s, key, args["content"])
            return result

    def group(self, agent, name):
        return self.create("INSERT INTO room VALUES (?,?,?,NULL)", agent, name)

    def join(self, room, person):
        with self.tx() as db:
            one(
                db,
                "SELECT 1 FROM room r JOIN agent a ON r.agent=a.id JOIN person p ON a.w=p.w WHERE r.id=? AND r.owner IS NULL AND p.id=?",
                room,
                person,
            )
            key = uid()
            db.execute("INSERT INTO member VALUES (?,?,?,?,NULL)", (key, room, person, time.time()))
            return key

    def leave(self, room, person):
        with self.tx() as db:
            member = one(
                db,
                """SELECT m.id FROM member m JOIN room r ON r.id=m.room
                WHERE m.room=? AND m.person=? AND m.ended IS NULL AND r.owner IS NULL""",
                room,
                person,
            )[0]
            ended = time.time()
            db.execute("UPDATE member SET ended=? WHERE id=?", (ended, member))
            db.execute("UPDATE binding SET ended=? WHERE member=? AND ended IS NULL", (ended, member))

    def revoke(self, key):
        with self.tx() as db:
            require(
                db.execute("UPDATE credential SET dead=1 WHERE id=?", (key,)).rowcount
                or db.execute("UPDATE gateway SET dead=1 WHERE id=?", (key,)).rowcount
            )

    def publish(self, agent, value):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO published VALUES (?,?)", (agent, value))

    def reindex(self):
        with self.tx() as db:
            db.execute("REINDEX")
            require(
                one(db, "PRAGMA integrity_check")[0] == "ok" and not db.execute("PRAGMA foreign_key_check").fetchone()
            )
