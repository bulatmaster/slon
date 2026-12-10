#!/usr/bin/env bash
# Compatibility entry point: restore both LAN and relay services from Git.
set -euo pipefail
root=$(cd -- "$(dirname -- "$0")" && pwd)
exec /usr/bin/python3 "$root/network/install.py" "$@"
