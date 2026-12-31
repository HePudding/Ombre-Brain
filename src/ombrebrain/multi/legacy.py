"""Offline, opt-in import of a reviewed single-owner Markdown bucket tree."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import re
from .db import digest, require, one


def restore(source, dest):
    source, dest = Path(source), Path(dest)
    require(source.is_file() and not source.is_symlink() and not dest.exists())
    dest.touch(mode=0o600, exist_ok=False)
    try:
        with (
            closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as r,
            closing(sqlite3.connect(dest)) as w,
        ):
            one(r, "SELECT 1 FROM sqlite_master WHERE name='workspace'")
            r.backup(w)
            require(
                one(w, "PRAGMA integrity_check")[0] == "ok" and not w.execute("PRAGMA foreign_key_check").fetchone()
            )
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def buckets(root):
    root = Path(root)
    require(root.is_dir() and not root.is_symlink())
    for path in sorted(root.rglob("*.md")):
        require(
            not path.is_symlink() and path.resolve().is_relative_to(root.resolve()) and path.stat().st_size <= 262144
        )
        folders = path.relative_to(root).parts[:-1]
        require(not folders or folders[0] in ("permanent", "dynamic", "archive", "feel", "plans"))
        raw = path.read_text(encoding="utf-8-sig")
        require(raw.startswith("---\n"))
        header, sep, content = raw[4:].partition("\n---\n")
        require(sep and content.strip() and len(content) <= 8192)

        def field(key):
            matches = re.findall("^" + key + r":[ \t]*(.*)$", header, re.M)
            require(len(matches) <= 1)
            return matches[0].strip().strip("'\"") if matches else ""

        key = field("id")
        require(re.fullmatch(r"[a-zA-Z0-9_.:-]{1,160}", key))
        created = field("created")
        dt = datetime.fromisoformat(created) if created else datetime.now(timezone.utc)
        stamp = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
        archived = "archive" in folders or field("status") == "archived" or field("archived").lower() == "true"
        yield digest(key), digest(raw), content, stamp, archived


def migrate(store, root, agent=None, person=None, backup=None):
    require(bool(agent) == bool(person))
    if backup:
        restore(store.path, backup)
    counts = dict(total=0, existing=0, unknown=0, inserted=0)
    with store.tx() as db:
        if agent:
            one(db, "SELECT 1 FROM person p JOIN agent a ON a.w=p.w WHERE p.id=? AND a.id=?", person, agent)
        seen = set()
        for key, fingerprint, content, stamp, archived in buckets(root):
            require(key not in seen)
            seen.add(key)
            counts["total"] += 1
            row = db.execute("SELECT * FROM legacy WHERE key=?", (key,)).fetchone()
            if row:
                require(row["fingerprint"] == fingerprint)
                if row["person"]:
                    require(not person or (row["person"], row["agent"]) == (person, agent))
                    counts["existing"] += 1
                    continue
            if not person:
                counts["unknown"] += 1
                if backup:
                    db.execute("INSERT OR IGNORE INTO legacy(key,fingerprint) VALUES (?,?)", (key, fingerprint))
                continue
            counts["inserted"] += 1
            if not backup:
                continue
            member = store._member(db, agent, person)
            scope = dict(person=person, source="legacy", room=one(db, "SELECT room FROM member WHERE id=?", member)[0])
            eid = store.hold(db, scope, content)["id"]
            db.execute("UPDATE event SET created=?,archived=? WHERE id=?", (stamp, archived, eid))
            db.execute("INSERT OR REPLACE INTO legacy VALUES (?,?,?,?,?)", (key, fingerprint, agent, person, eid))
        require(counts["total"] == sum(counts[k] for k in ("unknown", "existing", "inserted")))
    return dict(counts, dry_run=not bool(backup))
