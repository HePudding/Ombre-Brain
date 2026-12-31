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
CREATE TABLE IF NOT EXISTS event(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE NOT NULL,room TEXT NOT NULL REFERENCES room,speaker TEXT NOT NULL REFERENCES person,content TEXT NOT NULL,created REAL NOT NULL);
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
    def __init__(self, path):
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

    def auth(self, db, token):
        return one(
            db,
            """SELECT m.*,r.agent,c.id AS issuer FROM credential c JOIN member m ON c.member=m.id JOIN room r ON r.id=m.room
        WHERE c.dead=0 AND c.digest=? AND m.ended IS NULL""",
            digest(token),
        )

    def hold(self, db, s, content):
        key = uid()
        db.execute(
            "INSERT INTO event(id,room,speaker,content,created) VALUES (?,?,?,?,?)",
            (key, s["room"], s["person"], content, time.time()),
        )
        db.execute("INSERT INTO audience SELECT id,? FROM member WHERE room=? AND ended IS NULL", (key, s["room"]))
        return {"id": key}

    def call(self, token, name, args):
        from .contract import validate

        validate(name, args)
        with self.tx() as db:
            s = self.auth(db, token)
            if name == "hold":
                return self.hold(db, s, **args)
            sql = "SELECT e.id,e.content,e.speaker,e.created FROM audience a JOIN event e ON e.id=a.event WHERE a.member=? AND e.room=?"
            if name == "read":
                return dict(one(db, sql + " AND e.id=?", s["id"], s["room"], args["id"]))
            return {
                "items": [
                    dict(x)
                    for x in db.execute(
                        sql + " AND instr(lower(content),lower(?)) ORDER BY seq DESC LIMIT 10",
                        (s["id"], s["room"], args["query"]),
                    )
                ]
            }
