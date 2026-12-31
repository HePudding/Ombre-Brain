import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .contract import describe
from .db import require

VERSIONS = ("2025-03-26", "2025-06-18", "2025-11-25")


class Server(ThreadingHTTPServer):
    request_queue_size = 32

    def __init__(self, store, port, bind):
        self.store = store
        self.slots = threading.BoundedSemaphore(16)
        super().__init__((bind, port), Handler)

    def process_request(self, request, addr):
        request.settimeout(8)
        if not self.slots.acquire(False):
            return self.shutdown_request(request)
        super().process_request(request, addr)

    def process_request_thread(self, *args):
        try:
            super().process_request_thread(*args)
        finally:
            self.slots.release()

    def handle_error(self, *args):
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data=None):
        body = b"" if data is None else json.dumps(data, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply(405)

    def do_POST(self):
        try:
            h = self.headers
            if h.get("MCP-Protocol-Version", VERSIONS[-1]) not in VERSIONS:
                return self.reply(400)
            require("Origin" not in h and self.path in ("/mcp", "/v1/session"))
            require(len(h.get_all("Authorization", [])) == 1 and h["Authorization"].startswith("Bearer "))
            require(
                h.get_content_type() == "application/json"
                and "Transfer-Encoding" not in h
                and len(h.get_all("Content-Length", [])) == 1
            )
            size = int(h["Content-Length"])
            require(0 < size <= 131072)
            token = h["Authorization"][7:]
            store = self.server.store
            if self.path == "/v1/session":
                return self.reply(200, store.exchange(token, **json.loads(self.rfile.read(size))))
            with store.tx() as db:
                store.auth(db, token)
            payload = json.loads(self.rfile.read(size))
            require(isinstance(payload, dict) and payload.get("jsonrpc") == "2.0")
            method = payload["method"]
            params = payload.get("params", {})
            if "id" not in payload and method.startswith("notifications/"):
                return self.reply(202)
            r = {"jsonrpc": "2.0", "id": payload["id"]}
            if method == "initialize":
                version = params.get("protocolVersion")
                r["result"] = {
                    "protocolVersion": version if version in VERSIONS else VERSIONS[-1],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "ombre-multi", "version": "1.0.0"},
                }
            elif method == "ping":
                r["result"] = {}
            elif method == "tools/list":
                r["result"] = {"tools": describe()}
            elif method == "tools/call":
                try:
                    data = store.call(token, params["name"], params.get("arguments", {}))
                    r["result"] = {
                        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                        "isError": False,
                    }
                except Exception:
                    r["result"] = {"content": [{"type": "text", "text": "not allowed"}], "isError": True}
            else:
                r["error"] = {"code": -32601, "message": "unknown method"}
            self.reply(200, r)
        except PermissionError:
            self.reply(403)
        except Exception:
            self.reply(400)


def serve(store, port=8765, bind="127.0.0.1"):
    return Server(store, port, bind)
