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


def _fields(header):
    fields = {}
    for line in header.split("\n"):
        if not line.strip(" \t") or line.lstrip(" \t").startswith("#"):
            continue
        key, sep, raw = line.partition(":")
        require(sep and raw.startswith((" ", "\t")) and key in ("id", "created", "archived", "status"))
        require(key not in fields)
        # A comment needs separating whitespace. No escapes or embedded quotes in this subset.
        value = re.split(r"(?<=[ \t])#", raw, maxsplit=1)[0].strip(" \t")
        scalar = re.fullmatch(r"""(['"]?)([^'"#]+)\1""", value)
        require(scalar)
        fields[key] = scalar[2]
    return fields


def _archived(fields, folders):
    flags = {True} if "archive" in folders else set()
    for key, yes, no in (("archived", "true", "false"), ("status", "archived", "active")):
        if key in fields:
            value = fields[key].lower()
            require(value in (yes, no))
            flags.add(value == yes)
    require(len(flags) <= 1)
    return True in flags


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

        fields = _fields(header)
        key = fields.get("id", "")
        require(re.fullmatch(r"[a-zA-Z0-9_.:-]{1,160}", key))
        created = fields.get("created")
        dt = datetime.fromisoformat(created) if created else datetime.now(timezone.utc)
        stamp = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
        yield digest(key), digest(raw), content, stamp, _archived(fields, folders)


def migrate(store, root, agent=None, person=None, backup=None):
    require(bool(agent) == bool(person))
    if backup:
        restore(store.path, backup)
    counts = dict(total=0, existing=0, unknown=0, inserted=0)
    with store.tx() as db:
        if agent:
            one(db, "SELECT 1 FROM person p JOIN agent a ON a.w=p.w WHERE p.id=? AND a.id=?", person, agent)
        seen = set()
        for key, raw_digest, content, stamp, archived in buckets(root):
            require(key not in seen)
            seen.add(key)
            counts["total"] += 1
            # The archive directory can change visibility without changing the Markdown.
            fingerprint = "v2:" + digest(f"{int(archived)}:{raw_digest}")
            row = db.execute("SELECT * FROM legacy WHERE key=?", (key,)).fetchone()
            if row:
                if row["person"]:
                    # Raw-only fingerprints are safe for deduplication, never for a first claim.
                    require(row["fingerprint"] in (fingerprint, raw_digest))
                    require(not person or (row["person"], row["agent"]) == (person, agent))
                    counts["existing"] += 1
                    continue
                require(row["fingerprint"] == fingerprint)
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
