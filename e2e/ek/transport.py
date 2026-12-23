"""Loopback observation of the synthetic two-player run. Never replay a response."""
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading
import time

from ek_evidence import canonical, check, sha

MAX_BYTES = 1 << 20
ROUTES = {"GET": {"/api/version", "/api/ps", "/api/tags"}, "POST": {"/api/generate", "/api/chat"}}
STORES = {"source", "destination", "other"}


def unique(pairs):
    check(len(dict(pairs)) == len(pairs), "Duplicate key in service data")
    return dict(pairs)


def project(request, response, status):
    """Hash original bytes in memory. Persist only bounded choices, bindings and digests."""
    row = {"time": time.time_ns(), "status": status, "inputSha256": sha(request),
           "outputSha256": sha(response), "inputBytes": len(request), "outputBytes": len(response)}
    try:
        wire = json.loads(request, object_pairs_hook=unique)
        properties = wire["format"]["properties"]
        if properties.get("capability", {}).get("enum") == ["cognitivecraft:deliver_logs"]:
            shape = properties["body"]["properties"]["loop"]["properties"]["body"]["properties"]
            choices = shape["prepare"]["items"]["enum"]
            content = json.loads(response, object_pairs_hook=unique)["message"]["content"]
            body = json.loads(content, object_pairs_hook=unique)["body"]
            order = body["loop"]["body"]
            before, wait, after = order["prepare"], order["wait"], order["finish"]
            check(len(before)==2 and len(after)==4 and 20 <= wait["count"] <= 30
                  and all(i in choices for i in before+[wait["primitive"]]+after)
                  and body["loop"]["count"] == body["result"] == {"param":"amount"}, "Invalid collection proposal")
            row.update(choices=choices, proposalSha256=sha(content.encode()), prepare=before,
                       observe=wait["primitive"], repeats=wait["count"], finish=after)
            return row
        if properties.get("capability", {}).get("enum") == ["cognitivecraft:craft_installed"]:
            shape = properties["body"]["properties"]
            options = shape["cycle"]["items"]["enum"]
            check(len(options) == len(set(options)) == 6 and all(re.fullmatch("cognitivecraft:[a-z_]+", name)
                  for name in options), "Bad craft vocabulary")
            content = json.loads(response, object_pairs_hook=unique)["message"]["content"]
            body = json.loads(content, object_pairs_hook=unique)["body"]
            check(body["preflight"] in shape["preflight"]["enum"] and len(body["cycle"]) == 6
                  and all(step in options for step in body["cycle"])
                  and body["result"] == {"param":"amount"}, "Invalid cycle")
            row.update(choices=options, proposalSha256=sha(content.encode()), preflight=body["preflight"],
                       cycle=body["cycle"])
            return row
        if "calls" not in properties:
            return row
        prompt = json.loads(wire["messages"][-1]["content"], object_pairs_hook=unique)
        choices = prompt["methods"]
        check(1 <= len(choices) <= 16, "Invalid choice envelope")
        aliases = ["m" + str(n) for n in range(len(choices))]
        check([m["choice"] for m in choices] == aliases, "Invalid alias contract")
        row["methods"] = [sha(canonical(m)) for m in choices]
        row["goals"] = sha(canonical(prompt["goals"]))
        content = json.loads(response, object_pairs_hook=unique)["message"]["content"]
        row["proposalSha256"] = sha(content.encode())
        proposed = json.loads(content, object_pairs_hook=unique)
        check(set(proposed) == {"calls"} and len(proposed["calls"]) == 2, "Invalid proposal")
        calls = proposed["calls"]
        for call in calls:
            check(set(call) == {"choice", "from", "to"} and call["choice"] in aliases
                  and call["from"] in STORES and call["to"] in STORES - {"source"}, "Unexpected method or binding")
        row["calls"] = calls
    except (ValueError, IndexError, KeyError, TypeError, AttributeError, RecursionError):
        row["unrecognized"] = True
    return row


def link(row, ir, permitted):
    """The response, including its order, determines every edge of the saved parent."""
    check(row["status"] == 200 and "calls" in row, "No successful recorded proposal")
    ids = sorted(permitted)
    check(len(ids) == len(row["methods"]) == len(set(ids)) and
          all(re.fullmatch("[a-f0-9]{64}", i) for i in ids), "Choice population changed")
    body = ir["body"]
    check(len(body) == 3 and body[-1] == {"op": "result", "value": {"param": "amount"}}, "Unexpected body")
    selected = []
    for call, node in zip(row["calls"], body[:2], strict=True):
        ident = ids[int(call["choice"][1:])]
        check(node["op"] == "call" and node["kind"] == "skill" and node["ref"]["sha256"] == ident
              and node["args"]["source"] == {"param": call["from"]}
              and node["args"]["destination"] == {"param": call["to"]}, "Provider and stored call disagree")
        selected.append(ident)
    check(len(set(selected)) == 2 and set(selected) == {r["sha256"] for r in ir["dependencies"]},
          "Missing or unexecuted reference")
    return {"irSha256": sha(canonical(ir)), "selected": selected, "response": row["outputSha256"]}


class ObservationServer(ThreadingHTTPServer):
    """Forward exact bodies to the one local fixture service. No configurable destination."""
    daemon_threads = False

    def __init__(self, path):
        self.path = path
        self.chats = []
        self.lock = threading.Lock()
        super().__init__(("127.0.0.1", 11434), Forward)
        self.worker = threading.Thread(target=self.serve_forever, daemon=True)

    def start(self):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        self.worker.start()

    def stop(self):
        if self.worker.is_alive():
            self.shutdown()
            self.worker.join()
        self.server_close()

    def record(self, entry):
        with self.lock:
            self.chats.append(entry)
            with self.path.open("ab") as stream:
                stream.write(canonical(entry) + b"\n")


class Forward(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def forward(self):
        if self.path not in ROUTES[self.command] or "Transfer-Encoding" in self.headers:
            return self.send_error(400)
        link = HTTPConnection("127.0.0.1", 11435, timeout=600)
        data = b""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= MAX_BYTES:
                return self.send_error(413)
            data = self.rfile.read(length)
            if len(data) != length:
                return self.send_error(400)
            link.request(self.command, self.path, body=data or None,
                         headers={"Content-Type": "application/json", "Accept-Encoding": "identity"})
            response = link.getresponse()
            answer = response.read(MAX_BYTES + 1)
            if len(answer) > MAX_BYTES:
                raise ValueError("Out of bounds service reply")
            status = response.status
        except (ValueError, OSError, HTTPException):
            status, answer = 502, b""
        finally:
            link.close()
        if self.path == "/api/chat":
            self.server.record(project(data, answer, status))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    do_GET = do_POST = forward
