"""Offline black-box smoke & measured workload. No ambient model settings."""

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from ombrebrain.multi.db import Store
from ombrebrain.multi.client import Client, exchange


def run(root):
    s = Store(root / "brain.db")
    w = s.workspace("space")
    a = s.agent(w, "agent")
    x, y = [s.person(w, "guest") for _ in range(2)]
    key, auth = s.gateway(a, "local", "bot")
    room = s.group(a, "lobby")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    def boot():
        proc = subprocess.Popen(
            [sys.executable, "-m", "ombrebrain.multi", "--db", s.path, "serve", "--port", str(port)],
            env={"PYTHONPATH": "src", "PATH": os.defpath},
        )
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("startup failed")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        return proc
                except OSError:
                    time.sleep(0.03)
            raise TimeoutError
        except BaseException:
            proc.terminate()
            proc.wait()
            raise

    def sample():
        p = Path("/proc") / str(proc.pid)
        if not p.is_dir():
            return None
        rss = int((p / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") // 1024
        ticks = sum(map(int, (p / "stat").read_text().split()[13:15]))
        return {
            "rss_kib": rss,
            "cpu_sec": ticks / os.sysconf("SC_CLK_TCK"),
            "children": len((p / "task" / str(proc.pid) / "children").read_text().split()),
            "disk_bytes": s.path.stat().st_size,
        }

    proc = boot()
    try:
        private = []
        shared = []
        unique = [secrets.token_hex(14), secrets.token_hex(14)]
        for p in (x, y):
            user = Client(s.issue(a, p)[1], port)
            private.append(user)
            s.join(room, p)
            _, code = s.invite(key, p, p, "room", room)
            user.call("confirm", proof=code)
            shared.append(exchange(auth, "local", "bot", p, "room", port))
        first = sample()
        time.sleep(0.2)
        idle = sample()
        for _ in range(100):
            s.person(w, "guest")
        count = 0
        errors = 0
        times = []

        def load(i):
            nonlocal count, errors
            a = private[i]
            g = shared[i]
            other = shared[1 - i]

            def request(c, name, **args):
                nonlocal count, errors
                start = time.monotonic()
                try:
                    return c.call(name, **args)
                except Exception:
                    errors += 1
                    raise
                finally:
                    if name == "breath_search":
                        times.append((time.monotonic() - start) * 1000)
                    count += 1

            for _ in range(20):
                e = request(a, "hold", content=unique[i])["id"]
                assert request(a, "read", id=e)["content"] == unique[i]
                assert request(a, "breath_search", query=unique[i])["items"]
                assert not request(a, "breath_search", query=unique[1 - i])["items"]
                assert not request(g, "breath_search", query=unique[i])["items"]
                common = secrets.token_hex(12)
                one = request(g, "hold", content=common)["id"]
                two = request(g, "hold", content="follow-up")["id"]
                request(g, "associate", id=two, other=one)
                assert request(other, "related", id=two)["items"][0]["content"] == common
                assert request(other, "breath_search", query=common)["items"][0]["id"] == one

        start = time.monotonic()
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(load, [0, 1]))
        elapsed = time.monotonic() - start
        final = sample()
        assert count == 400 and errors == 0
    finally:
        proc.terminate()
        proc.wait()
    proc = boot()
    try:
        for i, c in enumerate(private):
            assert c.call("breath_search", query=unique[i])["items"]
            assert not c.call("breath_search", query=unique[1 - i])["items"]
        s.reindex()
        assert not shared[0].call("breath_search", query=unique[0])["items"]
        print(
            json.dumps(
                dict(
                    workload_calls=count,
                    errors=errors,
                    seconds=round(elapsed, 3),
                    searches=len(times),
                    p50_ms=round(statistics.median(times), 2),
                    p95_ms=round(sorted(times)[int(len(times) * 0.95)], 2),
                    before=first,
                    idle_200ms=idle,
                    after=final,
                    restart=True,
                    added_people=100,
                ),
                sort_keys=True,
            )
        )
    finally:
        proc.terminate()
        proc.wait()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
