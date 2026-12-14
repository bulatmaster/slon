#!/usr/bin/env python3
"""Temporary TLS endpoint for one SLON device invitation.

Control messages use stdin/stdout as newline-delimited JSON. The caller must
install SSH access after the approval event before sending the finish message.
"""
import argparse
import base64
import hashlib
import hmac
import ipaddress
import json
import select
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from .pairing import Invitation, PairingError
except ImportError:
    from pairing import Invitation, PairingError

MAX_BODY = 8192


class PairingEndpoint:
    def __init__(self, address, certificate, private_key, *, lifetime=120, events=None):
        ip = ipaddress.ip_address(address)
        if ip.version != 4 or ip.is_unspecified or ip.is_multicast:
            raise ValueError('Pairing requires a specific IPv4 address')
        self.invitation = Invitation(lifetime=lifetime)
        self.deadline = time.monotonic() + lifetime
        self.events = events or (lambda event: None)
        self.payload = None
        self.acked = False
        self.cancelled = False
        self.peer = None
        self.lock = threading.Lock()
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def log_message(self, *_):
                pass

            def do_POST(self):
                try:
                    if self.headers.get('Transfer-Encoding') is not None:
                        raise PairingError('Invalid request')
                    size = int(self.headers.get('Content-Length', '-1'))
                    if size < 0 or size > MAX_BODY:
                        raise PairingError('Invalid request')
                    self.connection.settimeout(4)
                    request = json.loads(self.rfile.read(size))
                    if not isinstance(request, dict):
                        raise PairingError('Invalid request')
                    response = endpoint.request(self.path, request, self.client_address[0])
                    status = 200
                except (ValueError, KeyError, TypeError, TimeoutError, OSError):
                    response, status = {'error': 'Invalid or expired invitation'}, 400
                data = json.dumps(response, separators=(',', ':')).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Connection', 'close')
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

        class LimitedServer(ThreadingHTTPServer):
            def get_request(self):
                connection, peer = super().get_request()
                connection.settimeout(4)
                try:
                    return context.wrap_socket(connection, server_side=True), peer
                except (OSError, ssl.SSLError):
                    connection.close()
                    raise

        self.server = LimitedServer((address, 0), Handler)
        self.server.daemon_threads = True
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certificate, private_key)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self.server.server_address[1]

    def close(self):
        self.invitation.cancel()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, body, peer):
        if path == '/begin':
            with self.lock:
                result = self.invitation.begin(body['secret'], body['name'], body['public_key'])
                self.peer = peer
                return result
        if self.peer != peer:
            raise PairingError('Address changed')
        if path == '/prove':
            result = self.invitation.prove(body['secret'], body['signature'])
            self.events({'event': 'approval', 'address': peer, **result})
            return {'code': result['code']}
        if path == '/result':
            with self.lock:
                self.invitation.check_pending(body['secret'])
                if self.payload is None:
                    return {'pending': True}
                return {'pending': False, 'profile': self.payload}
        if path == '/cancel':
            with self.lock:
                if self.acked or self.cancelled:
                    if not isinstance(body['secret'], str) or not hmac.compare_digest(body['secret'], self.invitation.secret):
                        raise PairingError('Invalid invitation')
                    return {'cancelled': self.cancelled, 'committed': self.acked}
                self.invitation.check_pending(body['secret'])
                # Do not acknowledge cancellation until the local helper has
                # confirmed removal of the provisional key and network rule.
                self.events({'event': 'cancelled'})
                self.invitation.cancel()
                self.cancelled = True
            return {'cancelled': True, 'committed': False}
        if path == '/ack':
            with self.lock:
                if self.payload is None:
                    raise PairingError('Profile is not ready')
                if self.acked:
                    # Permit retries when the confirmation response was lost.
                    if not isinstance(body['secret'], str) or not hmac.compare_digest(body['secret'], self.invitation.secret):
                        raise PairingError('Invalid invitation')
                    return {'ok': True}
                self.invitation.check_pending(body['secret'])
                self.events({'event': 'paired'})
                self.invitation.complete(body['secret'])
                self.acked = True
                return {'ok': True}
        raise PairingError('Invalid request')

    def approve(self):
        return self.invitation.approve()

    def finish(self, profile):
        if not isinstance(profile, dict):
            raise ValueError('Invalid profile')
        with self.lock:
            self.invitation.ensure_approved()
            self.payload = profile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--address', required=True)
    parser.add_argument('--managed', action='store_true')
    args = parser.parse_args()
    output_lock = threading.Lock()
    def emit(event):
        with output_lock:
            print(json.dumps(event, ensure_ascii=False), flush=True)
    with tempfile.TemporaryDirectory(prefix='slon-pairing-') as directory:
        cert, key = str(Path(directory) / 'cert.pem'), str(Path(directory) / 'key.pem')
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                        '-keyout', key, '-out', cert, '-days', '1', '-subj', '/CN=SLON pairing'],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        der = ssl.PEM_cert_to_DER_cert(Path(cert).read_text())
        fingerprint = hashlib.sha256(der).hexdigest()
        manager = None
        def on_event(event):
            if event.get('event') == 'paired' and manager is not None:
                manager.commit()
            if event.get('event') == 'cancelled' and manager is not None:
                manager.cancel()
            emit(event)
        endpoint = PairingEndpoint(args.address, cert, key, events=on_event)
        if args.managed:
            try:
                from .pairing_manager import ManagedPairing
            except ImportError:
                from pairing_manager import ManagedPairing
            manager = ManagedPairing(endpoint, args.address, emit)
        port = endpoint.start()
        emit({'event': 'ready', 'version': 1, 'address': args.address, 'port': port,
              'certificate_sha256': fingerprint, 'secret': endpoint.invitation.secret, 'lifetime': 120})
        try:
            while time.monotonic() < endpoint.deadline:
                ready, _, _ = select.select([sys.stdin], [], [], min(1, max(0, endpoint.deadline - time.monotonic())))
                if not ready:
                    continue
                line = sys.stdin.readline()
                if not line:
                    break
                try:
                    command = json.loads(line)
                    if command.get('action') == 'approve':
                        if manager is not None:
                            threading.Thread(target=manager.prepare, daemon=True).start()
                        else:
                            emit({'event': 'approved', **endpoint.approve()})
                    elif command.get('action') == 'finish':
                        if manager is not None:
                            raise ValueError('Managed pairing controls its own profile')
                        endpoint.finish(command['profile'])
                        emit({'event': 'ready_for_device'})
                    elif command.get('action') == 'cancel':
                        break
                except (ValueError, KeyError, TypeError):
                    emit({'event': 'error', 'message': 'Invalid pairing operation'})
        finally:
            if manager is not None:
                manager.close()
            endpoint.close()


if __name__ == '__main__':
    main()
