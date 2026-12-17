# SPDX-License-Identifier: AGPL-3.0-only
"""Local demo only. Synthetic identities; binds to localhost."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json, os
from backend.app import App, MemoryStore, Problem
app=App(MemoryStore())
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path=='/':
            data=(Path(__file__).parent/'web'/'index.html').read_bytes()
            self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.end_headers(); self.wfile.write(data); return
        self.handle_api()
    def do_POST(self): self.handle_api()
    def handle_api(self):
        actors={'passenger-a':('passenger-a','passenger'),'passenger-b':('passenger-b','passenger'),'driver-a':('driver-a','driver'),'driver-b':('driver-b','driver')}
        try:
            size=int(self.headers.get('Content-Length',0))
            if size>16384: raise Problem(413,'Request too large')
            body=json.loads(self.rfile.read(size) or '{}')
            if not isinstance(body,dict): raise Problem(400,'JSON object required')
            status,result=app.dispatch(self.command,self.path,actors.get(self.headers.get('X-Demo-Actor')),body)
        except Problem as e: status,result=e.status,{'error':e.message}
        except (ValueError,TypeError): status,result=400,{'error':'Invalid JSON'}
        self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(json.dumps(result).encode())
if __name__=='__main__':
    port=int(os.environ.get('AERO_PORT','8080'))
    print(f'Synthetic demo: http://127.0.0.1:{port}'); ThreadingHTTPServer(('127.0.0.1',port),Handler).serve_forever()
