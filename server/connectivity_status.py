#!/usr/bin/env python3
"""Read-only connection status for the desktop settings screen."""
import json
import socket
import subprocess

import relay_config
from relay_setup import probe_running_tunnel


def status():
    result = {'local': False, 'relay': False}
    try:
        with socket.create_connection(('127.0.0.1', 2222), timeout=1):
            result['local'] = True
    except OSError:
        pass
    try:
        config = relay_config.load()
        result['relay'] = bool(config and probe_running_tunnel(config))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return result


if __name__ == '__main__':
    print(json.dumps(status()))
