"""Coordinate a temporary invitation with local device authorization."""
import json
import os
from pathlib import Path
import pwd
import select
import subprocess
import threading

try:
    from .devices import DeviceRegistry
    from . import relay_manager
    from .relay_cleanup import PendingRelayRemovals
except ImportError:
    from devices import DeviceRegistry
    import relay_manager
    from relay_cleanup import PendingRelayRemovals

HELPER = '/usr/local/lib/slon/device_admin.py'


def host_fingerprint(path):
    result = subprocess.run(['/usr/bin/ssh-keygen', '-lf', str(path), '-E', 'sha256'],
                            text=True, capture_output=True, check=True, timeout=5)
    fields = result.stdout.split()
    if len(fields) < 2 or not fields[1].startswith('SHA256:'):
        raise ValueError('Не удалось проверить ключ SSH-сервера')
    return fields[1]


class ManagedPairing:
    def __init__(self, endpoint, address, emit, *, helper=HELPER, registry=None,
                 relay=relay_manager, pending=None):
        self.endpoint, self.address, self.emit = endpoint, address, emit
        self.helper = helper
        self.registry = registry or DeviceRegistry(Path.home() / '.local/state/slon/devices.json')
        self.relay = relay
        self.relay_snapshot = self.relay.current()
        self.pending = pending or PendingRelayRemovals()
        self.session_fd = self.pending.session_lock()
        self.relay_added = False
        self.process = None
        self.record = None
        self.committed = False
        self.cancelled = False
        self.helper_ready = False
        self.helper_cancelled = False
        self.lock = threading.RLock()

    def prepare(self):
        try:
            device = self.endpoint.approve()
            with self.lock:
                if self.cancelled:
                    return
                self.record = self.registry.add(device['name'], device['public_key'], provisional=True)
                self.record = self.registry.set_relay(self.record['id'], self.relay_snapshot)
                self.process = subprocess.Popen(['/usr/bin/pkexec', self.helper], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
                process = self.process
                process.stdin.write(json.dumps({'action': 'register', 'id': self.record['id'],
                    'key': device['public_key'], 'address': self.endpoint.peer,
                    'hostAddress': self.address}) + '\n')
                process.stdin.flush()
            ready, _, _ = select.select([process.stdout], [], [], 120)
            if not ready:
                raise TimeoutError('Не удалось подтвердить системные настройки')
            response = json.loads(process.stdout.readline())
            if response.get('pending') is not True:
                raise ValueError('Не удалось разрешить доступ устройству')
            with self.lock:
                self.helper_ready = True
                if self.cancelled:
                    return
            user = pwd.getpwuid(os.getuid()).pw_name
            host_key = Path.home() / '.ssh/slon/ssh_host_ed25519_key.pub'
            profile = {'localHost': self.address, 'localPort': 2222, 'host': self.address,
                       'port': 2222, 'user': user, 'hostFingerprint': host_fingerprint(host_key),
                       'jumpHost': '', 'jumpPort': 22, 'jumpUser': '', 'jumpFingerprint': ''}
            try:
                from .local_route import local_hostname
            except ImportError:
                from local_route import local_hostname
            name = local_hostname()
            if name:
                profile['localHostname'] = name
            if response.get('addressRecoveryPort') == 2223:
                profile['addressRecoveryPort'] = 2223
            with self.lock:
                if self.cancelled:
                    return
                if self.relay_snapshot:
                    try:
                        # Record the planned cleanup before contacting the remote host.
                        self.pending.add(self.record['id'], self.relay_snapshot, purpose='registration')
                        self.relay.change_key('add', self.record['id'], device['public_key'], relay=self.relay_snapshot)
                        self.relay_added = True
                        route = self.relay.route(relay=self.relay_snapshot)
                        self.record = self.registry.set_route(self.record['id'], self.relay_snapshot, route)
                        profile.update(route)
                    except Exception:
                        self._remove_relay()
                        self.emit({'event': 'local_only'})
                self.endpoint.finish(profile)
            self.emit({'event': 'ready_for_device'})
        except Exception as error:
            self.emit({'event': 'error', 'message': str(error)})
            self.cancel()

    def commit(self):
        with self.lock:
            if self.committed:
                self.record = self.registry.confirm(self.record['id'])
                if self.relay_added:
                    self.pending.remove(self.record['id'], self.relay_snapshot)
                return
            if self.cancelled or not self.process or not self.record:
                raise ValueError('Регистрация устройства отменена')
            process = self.process
            process.stdin.write(json.dumps({'action': 'commit'}) + '\n')
            process.stdin.flush()
            ready, _, _ = select.select([process.stdout], [], [], 10)
            if not ready:
                raise TimeoutError('Нет ответа системной службы')
            response = json.loads(process.stdout.readline())
            if response.get('ok') is not True:
                raise ValueError('Не удалось завершить регистрацию')
            self.committed = True
            self.record = self.registry.confirm(self.record['id'])
            if self.relay_added:
                self.pending.remove(self.record['id'], self.relay_snapshot)
            process.stdin.close()
            process.wait(timeout=5)
            process.stdout.close()
            process.stderr.close()

    def cancel(self):
        with self.lock:
            if self.committed:
                raise ValueError('Устройство уже подтверждено')
            if self.cancelled:
                return
            if self.process and self.process.stdin:
                if not self.process.stdin.closed:
                    self.process.stdin.close()
                if self.helper_ready and not self.helper_cancelled:
                    ready, _, _ = select.select([self.process.stdout], [], [], 6)
                    if not ready:
                        raise TimeoutError('Системный откат ещё не завершён')
                    try:
                        response = json.loads(self.process.stdout.readline())
                    except (ValueError, TypeError) as error:
                        raise ValueError('Не удалось подтвердить системный откат') from error
                    if response.get('cancelled') is not True:
                        raise ValueError('Не удалось подтвердить системный откат')
                    try:
                        self.process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        pass
                    if self.process.returncode not in (0, None):
                        raise ValueError('Системный откат завершился с ошибкой')
                    # The helper emits this only after revoke() has returned.
                    self.helper_cancelled = True
                    self.process.stdout.close()
                    self.process.stderr.close()
            if self.record:
                # Remote cleanup is durable and retried in the background; a
                # temporarily unreachable relay must not delay the phone's ack.
                if self.relay_snapshot:
                    self.pending.add(self.record['id'], self.relay_snapshot, purpose='remove')
                try:
                    self.registry.remove(self.record['id'])
                except KeyError:
                    pass
            self.cancelled = True

    def _remove_relay(self):
        if not self.record:
            return
        try:
            self.pending.add(self.record['id'], self.relay_snapshot, purpose='remove')
        except (OSError, ValueError):
            pass
        try:
            self.relay.change_key('remove', self.record['id'], relay=self.relay_snapshot)
            self.pending.remove(self.record['id'], self.relay_snapshot)
            self.relay_added = False
        except Exception:
            # The pending entry is retained for a future retry.
            pass

    def close(self):
        try:
            if not self.committed:
                self.cancel()
        finally:
            if self.session_fd is not None:
                os.close(self.session_fd)
                self.session_fd = None
