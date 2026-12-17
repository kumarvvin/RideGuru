# SPDX-License-Identifier: AGPL-3.0-only
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from backend.local_routing import route_preview

RIDE={"zone":"Katy","airport":"IAH","direction":"TO_AIRPORT","distance_miles10":450,"duration_min":60}

class RoutingTests(unittest.TestCase):
    def test_default_modeled_no_network(self):
        result=route_preview(RIDE)
        self.assertEqual(result["source"],"MODELED_CORRIDOR")
        self.assertIsNone(result["geometry"])

    def test_osrm_local_and_explicit_degraded_mode(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_GET(self):
                self.server.paths.append(self.path)
                if self.server.mode=="redirect":
                    self.send_response(302);self.send_header("Location","http://127.0.0.1:1/");self.end_headers();return
                reply={"code":"Ok","routes":[{"distance":16093.44,"duration":1200,"geometry":{"type":"LineString","coordinates":[[-95.8,29.7],[-95.3,29.9]]}}]}
                self.send_response(200);self.end_headers();self.wfile.write(json.dumps(reply if self.server.mode=="ok" else []).encode())
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            server.paths=[];server.mode="ok";t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            try:
                response=route_preview(RIDE,server.server_port)
                self.assertEqual((response["source"],response["distance_miles10"],response["duration_min"]),("OSRM_LOCAL",100,20))
                self.assertIn("/route/v1/driving/",server.paths[0])
                for mode in ("bad","redirect"):
                    server.mode=mode;response=route_preview(RIDE,server.server_port)
                    self.assertEqual(response["source"],"MODELED_CORRIDOR")
                    self.assertIn("unavailable",response["notice"])
            finally:server.shutdown();t.join()
