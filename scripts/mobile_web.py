# SPDX-License-Identifier: AGPL-3.0-only
"""Serve the exported mobile app (mobile/dist) and forward its API calls to a local RideGuru server.

The phone app's web build lives on its own port, so its calls to /requests,
/itineraries and so on are forwarded to the backend here. That keeps the
backend's same-origin rules unchanged.

    cd mobile && npx expo export --platform web --output-dir dist && cd ..
    python community_local.py                      # demo backend on 8081
    python scripts/mobile_web.py --backend http://127.0.0.1:8081 --port 8090
    # open http://127.0.0.1:8090

To try the app on a phone with Expo Go, the phone must reach this relay over
your Wi-Fi. That is opt-in: add --lan, use a trusted home network, and stop the
relay when you're done. The backend itself still only listens on 127.0.0.1.

    python scripts/mobile_web.py --backend http://127.0.0.1:8081 --port 8090 --lan
    # in the app's Account screen, set the server to http://<your computer's IP>:8090

Synthetic test data only. Never put real personal details through it.
"""
import argparse
import http.client
import mimetypes
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORWARD_HEADERS = ("Content-Type", "Authorization", "X-Demo-Actor")


def make_handler(dist, backend):
    target = urllib.parse.urlsplit(backend)
    if target.hostname not in ("127.0.0.1", "localhost"):
        raise SystemExit("Forward only to a local backend")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def static_file(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/":
                path = "/index.html"
            file = (dist / path.lstrip("/")).resolve()
            if dist in file.parents and file.is_file():
                return file
            return None

        def send_file(self, file):
            body = file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(file.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def forward(self, method):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            conn = http.client.HTTPConnection(target.hostname, target.port, timeout=20)
            headers = {k: self.headers[k] for k in FORWARD_HEADERS if self.headers.get(k)}
            headers["Host"] = f"{target.hostname}:{target.port}"
            try:
                conn.request(method, self.path, body=body, headers=headers)
                res = conn.getresponse()
                data = res.read()
            except OSError:
                self.send_error(502, "Backend unavailable")
                return
            finally:
                conn.close()
            self.send_response(res.status)
            self.send_header("Content-Type", res.getheader("Content-Type", "application/json"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            file = self.static_file()
            if file:
                self.send_file(file)
            else:
                self.forward("GET")

        def do_POST(self):
            self.forward("POST")

    return Handler


def serve(dist, backend, port, lan=False):
    server = ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", port), make_handler(Path(dist).resolve(), backend))
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--backend", default="http://127.0.0.1:8081")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--dist", default=str(ROOT / "mobile" / "dist"))
    parser.add_argument("--lan", action="store_true", help="also accept connections from phones on your network")
    args = parser.parse_args()
    server = serve(args.dist, args.backend, args.port, args.lan)
    if args.lan:
        print("Listening on your network. Use a trusted Wi-Fi, synthetic data only, and stop with Ctrl+C when done.")
    print(f"Mobile app on http://127.0.0.1:{args.port} -> {args.backend}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
