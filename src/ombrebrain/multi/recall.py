import heapq
import time
from ombrebrain.retrieval.scoring import RetrievalFeatures, RetrievalWeights
from .db import require, one

# A member is an epoch, not a person. Join the audience before matching or scoring.
VISIBLE = """SELECT e.* FROM audience a CROSS JOIN event e ON a.event=e.id
WHERE a.member=? AND e.room=? """


def get(db, s, key, owned=False):
    row = one(db, VISIBLE + " AND e.id=?", s["id"], s["room"], key)
    require(row["speaker"] == s["person"] if owned else not row["archived"])
    return row


def output(row):
    item = dict(row)
    item.pop("seq", None)
    item.pop("room", None)
    return item


def operate(db, s, name, args, vector):
    if name == "agent_preference":
        row = db.execute("SELECT value FROM published WHERE agent=?", (s["agent"],)).fetchone()
        return {"value": row[0] if row else None}
    if name in ("set_name", "clear_name", "name"):
        identity = (s["agent"], s["person"])
        if name == "name":
            row = db.execute(
                "SELECT value FROM preference WHERE agent=? AND person=? AND scope IN (?,'shared') ORDER BY scope='shared' LIMIT 1",
                (*identity, s["id"]),
            ).fetchone()
            return {"value": args.get("current") or (row[0] if row else "guest")}
        scope = args["scope"]
        require(scope == "here" or (scope == "shared" and s["owner"]))
        pref = (*identity, s["id"] if scope == "here" else "shared")
        if name == "set_name":
            db.execute("INSERT OR REPLACE INTO preference VALUES (?,?,?,?)", (*pref, args["value"]))
        else:
            db.execute("DELETE FROM preference WHERE agent=? AND person=? AND scope=?", pref)
        return {"ok": True}
    key = args.get("id")
    if name in ("correct", "archive", "forget", "associate"):
        row = get(db, s, key, True)
        if name == "associate":
            other = args["other"]
            require(key != other and not row["archived"])
            get(db, s, other)
            db.execute("INSERT OR IGNORE INTO edge VALUES (?,?)", (key, other))
        elif name == "archive":
            db.execute("UPDATE event SET archived=1 WHERE id=?", (key,))
        elif name == "correct":
            db.execute("UPDATE event SET content=?,modified=? WHERE id=?", (args["content"], time.time(), key))
        else:
            db.execute("DELETE FROM event WHERE id=?", (key,))
        return {"ok": True}
    if name == "read":
        item = output(get(db, s, key))
        item["present"] = [
            r[0]
            for r in db.execute(
                "SELECT m.person FROM audience a JOIN member m ON m.id=a.member WHERE a.event=?", (key,)
            )
        ]
        return item
    sql = VISIBLE
    params = [s["id"], s["room"]]
    if name == "archived":
        sql += " AND e.archived=1 AND e.speaker=?"
        params.append(s["person"])
    elif name == "export":
        sql += " AND (e.archived=0 OR e.speaker=?)"
        params.append(s["person"])
        if "before" in args:
            cursor = one(db, sql + " AND e.id=?", *params, args["before"])
            sql += " AND e.seq<?"
            params.append(cursor["seq"])
    else:
        sql += " AND e.archived=0"
    if name == "related":
        get(db, s, key)
        sql += " AND e.id IN (SELECT dst FROM edge WHERE src=? UNION SELECT src FROM edge WHERE dst=?)"
        params.extend((key, key))
    if name == "today":
        sql += " AND date(e.created,'unixepoch')=date('now')"
    if name == "feel":
        sql += " AND e.feeling IS NOT NULL"
    if name == "promises":
        sql += " AND e.kind='promise'"
    if name == "relationships":
        sql += " AND (e.subject IS NOT NULL OR e.kind='relation')"
    if name not in ("breath", "breath_search"):
        return {"items": [output(row) for row in db.execute(sql + " ORDER BY e.seq DESC LIMIT 20", params)]}
    query = args.get("query", "").casefold()

    def candidates():
        now = time.time()
        for row in db.execute(sql, params):
            match = query in row["content"].casefold()
            from .vectors import similarity

            sim = similarity(db, row["id"], vector) if vector is not None else None
            if not match and (sim is None or sim < 0.25):
                continue
            decay = 1 / (1 + max(0, now - row["created"]) / 604800)
            features = RetrievalFeatures(
                lexical_similarity=float(bool(query) and match),
                semantic_similarity=sim or 0.0,
                temporal_proximity=decay,
                promise_relevance=float(row["kind"] == "promise"),
            )
            score = features.candidate_score(RetrievalWeights(temporal=0.15, promise=0.05))
            item = output(row)
            if sim is not None:
                item.update(similarity=sim, literal=match)
            yield score, row["seq"], item

    if vector is not None:
        return {
            "mode": "vector+literal",
            "dimensions": len(vector),
            "items": [it for _, _, it in heapq.nlargest(10, candidates())],
        }
    return {"mode": "literal" if query else "recency", "items": [it for _, _, it in heapq.nlargest(10, candidates())]}
