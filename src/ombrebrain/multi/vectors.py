"""Opt-in embeddings. No generation endpoint, hidden retries, redirects or proxy inheritance."""

import http.client
import json
import math
import os
import re
import stat
import time
from urllib.parse import urlsplit
from pathlib import Path
from .db import digest, one, require, uid
from .recall import get, VISIBLE

MAX_TRIES = 4
DROP_JOB = "DELETE FROM job WHERE event=? AND nonce=?"


def validate_batch(data, count):
    if not isinstance(data, list) or len(data) != count or count < 1:
        raise ValueError("batch size")
    vectors = []
    for index, item in enumerate(data):
        v = item.get("embedding")
        if item.get("index") != index or not isinstance(v, list) or not 0 < len(v) <= 65536:
            raise ValueError("batch layout")
        if vectors and len(v) != len(vectors[0]):
            raise ValueError("mixed dimensions")
        if not all(type(f) in (float, int) and math.isfinite(f) and abs(f) < 1e30 for f in v) or not any(v):
            raise ValueError("bad vector")
        vectors.append(v)
    return vectors


class Provider:
    def __init__(self, base, model, key, allow):
        self.base = urlsplit(base.rstrip("/"))
        self.model = model
        self.key = key
        self.ready = bool(key)
        require(
            self.base.scheme == "https"
            and self.base.hostname
            and not self.base.username
            and not self.base.query
            and not self.base.fragment
            and model
        )
        self.identity = digest(base + "\n" + model)
        self.allowed = allow if isinstance(allow, Path) else frozenset(allow)

    def _allowlist(self):
        allowed = self.allowed
        if not isinstance(allowed, Path):
            return allowed
        try:
            mode = allowed.stat().st_mode
            if not stat.S_ISREG(mode) or not mode & 0o444:
                return ()
            lines = allowed.read_text(encoding="ascii").removesuffix("\n").split("\n")
        except (OSError, UnicodeError):
            return ()
        return lines if all(re.fullmatch(r"[0-9a-f]{64}", line) for line in lines) else ()

    def _approved_batch(self, texts):
        allowed = self._allowlist()
        return all(digest(t) in allowed for t in texts)

    def approved(self, text):
        return self._approved_batch((text,))

    def embed(self, texts):
        require(self.ready and 0 < len(texts) <= 8)
        texts = tuple(texts)
        body = json.dumps({"model": self.model, "input": texts})
        c = http.client.HTTPSConnection(self.base.hostname, self.base.port, timeout=6)
        try:
            require(self._approved_batch(texts))
            c.request(
                "POST",
                self.base.path + "/embeddings",
                body,
                {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
            )
            response = c.getresponse()
            if response.status in (401, 403):
                self.ready = False
            require(response.status == 200)
            result = json.loads(response.read(8388608))
            require(result.get("model", self.model) == self.model)
            vectors = validate_batch(result["data"], len(texts))
        finally:
            c.close()
        require(self._approved_batch(texts))
        return vectors


def configured():
    if os.getenv("OMBRE_EMBED_BACKEND") != "api" or not os.getenv("OMBRE_MULTI_ALLOW"):
        return None
    return Provider(
        os.environ["OMBRE_EMBED_BASE_URL"],
        os.environ["OMBRE_EMBED_MODEL"],
        os.environ.get("OMBRE_EMBED_API_KEY", ""),
        Path(os.environ["OMBRE_MULTI_ALLOW"]),
    )


def _prune_exhausted(db):
    # The last attempt may still be in flight until its lease expires.
    db.execute("DELETE FROM job WHERE tries>=? AND due<=?", (MAX_TRIES, time.time()))


def enqueue(model, db, s, key, content):
    if not model or not model.approved(content):
        return False
    _prune_exhausted(db)
    if one(db, "SELECT count(*) FROM job WHERE tries<?", MAX_TRIES)[0] >= 1000:
        return False
    if db.execute("SELECT 1 FROM profile WHERE identity<>?", (model.identity,)).fetchone():
        return False
    db.execute(
        "INSERT OR IGNORE INTO job(event,nonce,member,issuer,source,identity) VALUES (?,?,?,?,?,?)",
        (key, uid(), s["id"], s["issuer"], s["source"], model.identity),
    )
    return True


def authorized(store, db, job):
    principal = store.principal(db, job["issuer"], job["source"])
    require(principal["id"] == job["member"])
    row = get(db, principal, job["event"])
    require(row["speaker"] == principal["person"] and store.embedding.approved(row["content"]))
    return row["content"]


def drain(store, limit=100):
    model = store.embedding
    done = 0
    with store.tx() as db:
        _prune_exhausted(db)
    for _ in range(limit):
        if not model or not model.ready:
            break
        with store.tx() as db:
            if db.execute("SELECT 1 FROM profile WHERE identity<>?", (model.identity,)).fetchone():
                break
            job = db.execute(
                "SELECT * FROM job WHERE identity=? AND tries<? AND due<=? ORDER BY due LIMIT 1",
                (model.identity, MAX_TRIES, time.time()),
            ).fetchone()
            if not job:
                break
            ref = (job["event"], job["nonce"])
            attempt = job["tries"] + 1
            try:
                text = authorized(store, db, job)
            except PermissionError:
                db.execute(DROP_JOB, ref)
                continue
            db.execute(
                "UPDATE job SET due=?,tries=tries+1 WHERE event=?",
                (time.time() + max(30, 5**attempt), job["event"]),
            )
        try:
            from ombrebrain.storage.vector_codec import encode_vector

            vec = model.embed([text])[0]
            blob = encode_vector(vec)
        except Exception:
            if attempt == MAX_TRIES or not model.approved(text):
                with store.tx() as db:
                    db.execute(DROP_JOB, ref)
            continue
        with store.tx() as db:
            if not db.execute("SELECT 1 FROM job WHERE event=? AND nonce=?", ref).fetchone():
                continue
            try:
                authorized(store, db, job)
            except PermissionError:
                db.execute(DROP_JOB, ref)
                continue
            db.execute("INSERT OR IGNORE INTO profile VALUES (1,?,?)", (model.identity, len(vec)))
            if not db.execute(
                "SELECT 1 FROM profile WHERE identity=? AND dimensions=?", (model.identity, len(vec))
            ).fetchone():
                if attempt == MAX_TRIES:
                    db.execute(DROP_JOB, ref)
                continue
            db.execute("INSERT OR REPLACE INTO vector VALUES (?,?)", (job["event"], blob))
            db.execute(DROP_JOB, ref)
            done += 1
    return done


def query_vector(store, token, text):
    model = store.embedding
    if not model or not model.ready or not model.approved(text):
        return None
    with store.tx() as db:
        s = store.auth(db, token)
        profile = db.execute("SELECT dimensions FROM profile WHERE identity=?", (model.identity,)).fetchone()
        if (
            not profile
            or not db.execute(
                VISIBLE + " AND e.archived=0 AND EXISTS (SELECT 1 FROM vector WHERE event=e.id) LIMIT 1",
                (s["id"], s["room"]),
            ).fetchone()
        ):
            return None
    try:
        import numpy as np

        vec = np.asarray(model.embed([text])[0], dtype=float)
        if model.approved(text) and len(vec) == profile[0] and np.isfinite(vec).all() and np.linalg.norm(vec) > 0:
            return vec / np.linalg.norm(vec)
    except Exception:
        pass
    return None


def similarity(db, key, query):
    row = db.execute("SELECT payload FROM vector WHERE event=?", (key,)).fetchone()
    if not row:
        return None
    try:
        import numpy as np
        from ombrebrain.storage.vector_codec import decode_vector

        v = decode_vector(row[0]).astype(float)
        if len(v) == len(query) and np.linalg.norm(v) > 0:
            return round(float(v @ query / np.linalg.norm(v)), 6)
    except ValueError:
        pass
    return None
