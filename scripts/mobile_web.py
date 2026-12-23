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

Phone browsers only share their location with secure (https) pages. Add --https
for a self-signed test certificate (needs `pip install cryptography`); the phone
warns once that it isn't trusted. The web app is at /app on the same address.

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
            # Preserve the backend's map worker policy and resource headers through the local relay.
            for name in ("Content-Security-Policy", "X-Content-Type-Options", "Cross-Origin-Resource-Policy", "Cache-Control"):
                value = res.getheader(name)
                if value:
                    self.send_header(name, value)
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


def self_signed(folder):
    """A test-only certificate so a phone browser treats the page as secure (needed for its location)."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
    except ImportError:
        raise SystemExit("--https needs: python -m pip install cryptography")
    import datetime
    import ipaddress
    import socket
    folder.mkdir(parents=True, exist_ok=True)
    cert, key = folder / "cert.pem", folder / "key.pem"
    if cert.exists() and key.exists():
        return cert, key
    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "RideGuru local test")])
    names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.0.2.1", 9))  # no packet is sent; this only picks the Wi-Fi address
        names.append(x509.IPAddress(ipaddress.ip_address(probe.getsockname()[0])))
        probe.close()
    except OSError:
        pass
    now = datetime.datetime.now(datetime.timezone.utc)
    built = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(private.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
             .not_valid_after(now + datetime.timedelta(days=30))
             .add_extension(x509.SubjectAlternativeName(names), critical=False).sign(private, hashes.SHA256()))
    cert.write_bytes(built.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    return cert, key


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--backend", default="http://127.0.0.1:8081")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--dist", default=str(ROOT / "mobile" / "dist"))
    parser.add_argument("--lan", action="store_true", help="also accept connections from phones on your network")
    parser.add_argument("--https", action="store_true",
                        help="serve over https with a self-signed test certificate, so the phone can share its location")
    args = parser.parse_args()
    server = serve(args.dist, args.backend, args.port, args.lan)
    scheme = "http"
    if args.https:
        import ssl
        cert, key = self_signed(ROOT / ".local-https")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        scheme = "https"
        print("Test certificate: your phone will warn that it isn't trusted. Tap Advanced / Show details and continue.")
    if args.lan:
        print("Listening on your network. Use a trusted Wi-Fi, synthetic data only, and stop with Ctrl+C when done.")
    print(f"Mobile app on {scheme}://127.0.0.1:{args.port} (web app at /app) -> {args.backend}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
