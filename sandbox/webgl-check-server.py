#!/usr/bin/python3
"""Local-only real WebGL probe; candidate mode uses an isolated Chrome profile."""
import argparse
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--candidate', action='store_true')
parser.add_argument('--port', type=int, default=18765)
args = parser.parse_args()
folder = Path(__file__).resolve().parent
done = threading.Event()
observed = {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path not in ('/', '/webgl-check.html'):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write((folder / 'webgl-check.html').read_bytes())
        self.wfile.flush()
        if args.candidate:
            done.wait(20)

    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0'))
        if self.path != '/result' or not 0 < length < 65536:
            self.send_error(400)
            return
        report = json.loads(self.rfile.read(length))
        report['mode'] = 'headed_candidate' if args.candidate else 'actual_user_browser'
        observed.update(report)
        target = folder / ('candidate-result.json' if args.candidate else 'browser-result.json')
        target.write_text(json.dumps(report, indent=2), encoding='utf-8')
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'ok')
        done.set()


server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
if args.candidate:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    environment = dict(os.environ, GALLIUM_DRIVER='d3d12', MESA_D3D12_DEFAULT_ADAPTER_NAME='NVIDIA')
    command = ['/usr/bin/google-chrome-stable', '--ozone-platform=x11', '--no-first-run', '--disable-background-networking',
               '--user-data-dir=' + str(folder / 'candidate-profile'),
               'http://127.0.0.1:' + str(server.server_port) + '/']
    with (folder / 'candidate.stderr.log').open('wb') as error:
        process = subprocess.Popen(command, env=environment, stdout=subprocess.DEVNULL, stderr=error)
        try:
            done.wait(22)
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
    server.shutdown()
    report = observed or {'passed': False, 'error': 'No probe report'}
    report['chrome_exit'] = process.returncode
    print(json.dumps(report))
    raise SystemExit(0 if report.get('passed') else 1)
else:
    print(json.dumps({'listening': '127.0.0.1', 'port': server.server_port}), flush=True)
    server.serve_forever()
