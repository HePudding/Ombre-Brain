"""Local-only administration; no admin credential is accepted over HTTP."""

import argparse
import json
import os
import sys
from pathlib import Path
from .client import Client, exchange
from .db import Store, require
from .legacy import migrate, restore
from .server import serve


def keyfile(path):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o077 == 0)
    return path.read_text().strip()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=os.environ.get("OMBRE_MULTI_DB", "state/brain.db"))
    sub = parser.add_subparsers(required=True, dest="action")
    commands = {
        "init": "",
        "drain": "",
        "reindex": "",
        "workspace": "name",
        "agent": "workspace name",
        "person": "workspace name",
        "group": "agent name",
        "publish": "agent",
        "join": "room person",
        "leave": "room person",
        "issue": "agent person",
        "gateway": "agent network bot",
        "invite": "gateway person account channel",
        "unbind": "binding",
        "revoke": "key",
        "serve": "",
        "backup": "file",
        "restore": "file",
        "migrate": "folder",
        "call": "file tool",
        "via": "file network bot account channel tool",
        "confirm": "file proof",
    }
    for name, keys in commands.items():
        p = sub.add_parser(name)
        for k in keys.split():
            p.add_argument(k)
        if name in ("issue", "invite"):
            p.add_argument("--room")
        if name in ("gateway", "issue", "invite"):
            p.add_argument("--out", required=True, type=Path)
        if name in ("call", "via", "serve", "confirm"):
            p.add_argument("--port", type=int, default=8765)
        if name in ("call", "via"):
            p.add_argument("--stdin", action="store_true")
        if name == "serve":
            p.add_argument("--container", action="store_true")
        if name == "migrate":
            for k in ("agent", "person", "backup"):
                p.add_argument("--" + k)
    a = parser.parse_args()
    cmd = a.action
    if cmd in ("call", "via", "confirm"):
        c = (
            exchange(keyfile(a.file), a.network, a.bot, a.account, a.channel, a.port)
            if cmd == "via"
            else Client(keyfile(a.file), a.port)
        )
        data = (
            c.call("confirm", proof=keyfile(a.proof))
            if cmd == "confirm"
            else c.call(a.tool, **(json.load(sys.stdin) if a.stdin else {}))
        )
        print(json.dumps(data, ensure_ascii=False))
        return
    if cmd == "restore":
        return restore(a.file, a.db)
    if cmd == "backup":
        return restore(a.db, a.file)
    if cmd == "migrate":
        require(Path(a.db).is_file())
    from .vectors import configured, drain

    store = Store(a.db, configured() if cmd in ("serve", "drain") else None)
    if cmd == "drain":
        print(drain(store))
        return
    if cmd == "init":
        return
    if cmd == "serve":
        with serve(store, a.port, "0.0.0.0" if a.container else "127.0.0.1") as server:
            server.serve_forever()
        return
    if cmd == "migrate":
        print(json.dumps(migrate(store, a.folder, a.agent, a.person, a.backup)))
        return
    fields = [getattr(a, k) for k in commands[cmd].split()]
    if cmd in ("issue", "invite"):
        fields.append(a.room)
    if cmd == "publish":
        text = sys.stdin.read(8193).strip()
        require(0 < len(text) <= 8192)
        fields.append(text)
    if hasattr(a, "out"):
        with a.out.open("x") as stream:
            result, secret = getattr(store, cmd)(*fields)
            stream.write(secret + "\n")
    else:
        result = getattr(store, cmd)(*fields)
    if result is not None:
        print(result)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        sys.exit("operation rejected: " + type(error).__name__)
