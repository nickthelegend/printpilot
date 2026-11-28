"""Small fake printers (HTTP) for the tests: just enough of each API to exercise the drivers."""
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Fake:
    """Records every request; answers from a routes table {(method, path): callable(handler, query, body) -> (code, obj)}."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self):
                u = urllib.parse.urlsplit(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                q = dict(urllib.parse.parse_qsl(u.query))
                fake.calls.append((self.command, u.path, q, body, dict(self.headers)))
                fn = fake.routes.get((self.command, u.path))
                if fn is None:
                    for (m, p), f in fake.routes.items():
                        if m == self.command and p.endswith("*") and u.path.startswith(p[:-1]):
                            fn = f
                            break
                code, obj = fn(self, q, body) if fn else (404, {"error": "no route"})
                data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = _do

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()

    def called(self, method, path):
        return [c for c in self.calls if c[0] == method and c[1] == path]


def moonraker(state="standby"):
    st = {"state": state}

    def query(h, q, b):
        return 200, {"result": {"status": {
            "print_stats": {"state": st["state"], "filename": "a.gcode" if st["state"] != "standby" else "",
                            "print_duration": 100.0, "message": ""},
            "virtual_sdcard": {"progress": 0.5 if st["state"] == "printing" else 0.0},
            "extruder": {"temperature": 210.0, "target": 210.0}, "heater_bed": {"temperature": 60.0, "target": 60.0}}}}

    def upload(h, q, b):
        return 201, {"item": {"path": "part.gcode", "root": "gcodes"}, "print_started": False, "action": "create_file"}

    def start(h, q, b):
        st["state"] = "printing"
        return 200, {"result": "ok"}

    f = Fake({("GET", "/printer/objects/query"): query, ("POST", "/server/files/upload"): upload,
              ("POST", "/printer/print/start"): start,
              ("POST", "/printer/print/cancel"): lambda h, q, b: (200, {"result": "ok"}),
              ("GET", "/server/files/list"): lambda h, q, b: (200, {"result": [{"path": "part.gcode"}, {"path": ".hidden/x.gcode"}]})})
    f.state = st
    return f
