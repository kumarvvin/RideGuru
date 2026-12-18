# SPDX-License-Identifier: AGPL-3.0-only
import copy
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from backend.local_routing import POINTS
from backend.return_routing import fetch_matrix, MatrixCache, modeled, zone_index
from backend.return_assignment import optimize

class MatrixTests(unittest.TestCase):
    def test_loopback_matrix_and_failures(self):
        n=len(POINTS)
        valid={"code":"Ok","distances":[[0 if i==j else 1609.344 for j in range(n)] for i in range(n)],
               "durations":[[0 if i==j else 601 for j in range(n)] for i in range(n)]}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                self.server.paths.append(self.path)
                if self.server.mode=="redirect":
                    self.send_response(302);self.send_header("Location","http://127.0.0.1:1/");self.end_headers();return
                self.send_response(200);self.end_headers();self.wfile.write(json.dumps(self.server.payload).encode())
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            server.paths=[];server.mode="ok";server.payload=valid
            worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
            try:
                m=fetch_matrix(server.server_port)
                self.assertEqual(m.source,"OSRM_LOCAL_MATRIX")
                self.assertEqual(m.leg("IAH","Katy"),(10,11))
                self.assertIn("/table/v1/driving/",server.paths[0])
                self.assertTrue(server.paths[0].endswith("?annotations=duration,distance"))
                self.assertNotIn("Katy",server.paths[0])
                null=copy.deepcopy(valid);i=list(POINTS).index("IAH");j=list(POINTS).index("Katy")
                null["distances"][i][j]=null["durations"][i][j]=None
                server.payload=null
                self.assertIsNone(fetch_matrix(server.server_port).leg("IAH","Katy"))
                bad=copy.deepcopy(valid);bad["distances"][0][1]=None;server.payload=bad
                self.assertEqual(fetch_matrix(server.server_port).source,"MODELED_CORRIDOR_FALLBACK")
                for value in (-1, float("nan"), True, 1000001):
                    bad=copy.deepcopy(valid);bad["distances"][0][1]=value;server.payload=bad
                    self.assertEqual(fetch_matrix(server.server_port).source,"MODELED_CORRIDOR_FALLBACK")
                server.payload={"code":"Ok","distances":[],"durations":[]}
                self.assertEqual(fetch_matrix(server.server_port).source,"MODELED_CORRIDOR_FALLBACK")
                server.mode="redirect"
                self.assertEqual(fetch_matrix(server.server_port).source,"MODELED_CORRIDOR_FALLBACK")
            finally:server.shutdown();worker.join()
    def test_cache_retry_and_no_configuration(self):
        calls=[];now=[0]
        cache=MatrixCache(5000,clock=lambda:now[0],fetch=lambda p:(calls.append(p) or modeled(True)))
        self.assertIs(cache.get(),cache.get())
        now[0]=29;cache.get();self.assertEqual(len(calls),1)
        now[0]=30;cache.get();self.assertEqual(len(calls),2)
        self.assertEqual(fetch_matrix(None).source,"MODELED_CORRIDOR")
        with self.assertRaises(ValueError):fetch_matrix("https://invalid")
    def test_h3_optional_actual_adapter(self):
        result=zone_index("IAH","Katy",["West Houston"])
        if result["source"]=="H3_UNAVAILABLE":
            if os.getenv("AERO_REQUIRE_OPT_DEPS")=="1":self.fail("H3 required in optional-dependency CI")
            self.assertEqual(result["zones"],{})
        else:
            import h3
            self.assertEqual(set(result["zones"]),{"IAH","Katy","West Houston"})
            self.assertTrue(all(h3.is_valid_cell(c) and h3.get_resolution(c)==7 for c in result["zones"].values()))
    def test_h3_adapter_failure(self):
        class Broken:
            def latlng_to_cell(self,*args):raise ValueError("invalid")
        self.assertEqual(zone_index("IAH","Katy",[],Broken())["source"],"H3_UNAVAILABLE")

class AssignmentTests(unittest.TestCase):
    edges=[{"driver":"a","return":"x","incremental_value_cents":8000},
           {"driver":"a","return":"y","incremental_value_cents":7000},
           {"driver":"b","return":"x","incremental_value_cents":7500}]
    def test_exact_benchmark_beats_greedy_and_is_not_bookable(self):
        x=optimize(self.edges,engine="python")
        self.assertEqual(x["total_incremental_value_cents"],14500)
        self.assertFalse(x["bookable"])
        self.assertEqual(x, optimize(list(reversed(self.edges)),engine="python"))
        self.assertEqual(optimize([],engine="python")["total_incremental_value_cents"],0)
    def test_ortools_matches_exact_when_installed(self):
        try:import ortools
        except ImportError:
            if os.getenv("AERO_REQUIRE_OPT_DEPS")=="1":self.fail("OR-Tools required in optional-dependency CI")
            self.assertEqual(optimize(self.edges)["solver"],"PYTHON_EXACT")
        else:
            result=optimize(self.edges,engine="ortools")
            self.assertEqual(result["solver"],"ORTOOLS_CP_SAT")
            self.assertEqual(result["total_incremental_value_cents"],14500)
    def test_invalid_or_duplicate_edges(self):
        with self.assertRaises(ValueError):optimize(self.edges+[self.edges[0]])
        with self.assertRaises(ValueError):optimize([{**self.edges[0],"incremental_value_cents":True}])
        with self.assertRaises(ValueError):optimize([{**self.edges[0],"incremental_value_cents":-1}])
