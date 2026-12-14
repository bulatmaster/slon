"""Disposable recovery endpoint that rejects an emulator's challenge."""
import json
from pathlib import Path
import socketserver
import sys

marker, port = sys.argv[1:]


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(2)
        line = self.rfile.readline(2049)
        if len(line) > 2048 or not line.endswith(b'\n'):
            return
        request = json.loads(line)
        if request.get('action') == 'challenge':
            Path(marker).write_text('challenge rejected')
        self.wfile.write(b'{"error":"Request rejected"}\n')


class Server(socketserver.TCPServer):
    allow_reuse_address = True


with Server(('127.0.0.1', int(port)), Handler) as server:
    server.serve_forever()
