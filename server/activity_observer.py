#!/usr/bin/env python3
"""Observe new tmux output while all SLON clients are disconnected."""
import os
import json
from pathlib import Path
import subprocess
import sys
import time

import slon


class CleanupScheduler:
    """Retry durable relay cleanup without blocking terminal observation."""

    def __init__(self, *, home=None, launch=subprocess.Popen, interval=60):
        self.home = Path(home or Path.home())
        self.launch = launch
        self.interval = interval
        self.next_attempt = 0
        self.process = None

    def tick(self, now):
        if now < self.next_attempt or (self.process is not None and self.process.poll() is None):
            return
        self.next_attempt = now + self.interval
        state = self.home / '.local/state/slon'
        try:
            queue = state / 'relay-removals.json'
            registry = state / 'devices.json'
            pending = json.loads(queue.read_text()) if queue.is_file() else []
            devices = json.loads(registry.read_text()).get('devices', []) if registry.is_file() else []
            rotations = self.home / '.config/slon/relays'
            needed = (bool(pending) or any(isinstance(item, dict) and item.get('provisional') for item in devices)
                      or any(rotations.glob('*.rotation.json')) or any(state.glob('revoke-*.json')))
        except (OSError, ValueError, TypeError, AttributeError):
            # Do not let a corrupt or temporarily inaccessible file stop observation.
            return
        if not needed:
            return
        try:
            self.process = self.launch(
                [sys.executable, str(Path(__file__).with_name('relay_cleanup.py'))],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True,
            )
        except OSError:
            # A later tick retries; an unavailable helper must not affect tmux.
            self.process = None


def main():
    # The inherited descriptor holds the per-session flock for this process.
    lock_fd = int(sys.argv[1])
    cleanup = CleanupScheduler()
    try:
        while True:
            cleanup.tick(time.monotonic())
            try:
                rows = slon.windows(include_activity=False, include_panes=True)
                panes = []
                for row in rows:
                    sizes = row.get('activityPaneSizes', {})
                    for pane in row.get('activityPanes', [row['pane']]):
                        entry = dict(id=row['id'], pane=pane)
                        if pane in sizes:
                            entry['size'] = sizes[pane]
                        panes.append(entry)
                slon.terminal_activity(panes, slon.tmux, slon.SOCKET, slon.SESSION,
                                       instance=slon.activity_instance())
            except OSError:
                return
            except RuntimeError:
                # A pane may disappear during a snapshot. Stop only when the
                # session itself is gone; otherwise retry on the next poll.
                try:
                    result = subprocess.run(
                        ['tmux', '-L', slon.SOCKET, 'has-session', '-t', '=' + slon.SESSION],
                        capture_output=True, timeout=5,
                    )
                    if result.returncode:
                        return
                except subprocess.TimeoutExpired:
                    pass
                except OSError:
                    return
            except subprocess.TimeoutExpired:
                # A busy tmux server should not permanently lose its observer.
                pass
            time.sleep(5)
    finally:
        os.close(lock_fd)


if __name__ == '__main__':
    main()
