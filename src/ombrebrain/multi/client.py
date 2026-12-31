import json
import http.client


class Client:
    def __init__(self, token, port=8765, timeout=4):
        self.token = token
        self.port = port
        self.timeout = timeout
        self.rpc(
            "initialize",
            {"protocolVersion": "2025-06-18", "clientInfo": {"name": "reference", "version": "1"}, "capabilities": {}},
        )
        self.rpc("notifications/initialized", {}, True)

    def post(self, path, payload):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        try:
            conn.request(
                "POST",
                path,
                json.dumps(payload),
                {
                    "Authorization": "Bearer " + self.token,
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
            )
            r = conn.getresponse()
            if r.status == 202:
                return {}
            if r.status != 200:
                raise PermissionError("not allowed")
            return json.loads(r.read())
        finally:
            conn.close()

    def rpc(self, method, params, notification=False):
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            payload["id"] = 1
        return self.post("/mcp", payload).get("result", {})

    def tools(self):
        return [t["name"] for t in self.rpc("tools/list", {})["tools"]]

    def call(self, name, **args):
        r = self.rpc("tools/call", {"name": name, "arguments": args})
        if r.get("isError", True):
            raise PermissionError("not allowed")
        return json.loads(r["content"][0]["text"])


def exchange(token, network, bot, account, channel, port=8765, timeout=4):
    gateway = Client.__new__(Client)
    gateway.token, gateway.port, gateway.timeout = token, port, timeout
    response = gateway.post("/v1/session", dict(network=network, bot=bot, account=account, channel=channel))
    return Client(response["access_token"], port, timeout)
