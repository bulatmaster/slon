#!/usr/bin/env python3
"""Seed the installed Tabby configuration once, keeping later user changes."""
from pathlib import Path
import os
import sys
import tempfile


def seed(runtime, previous, default):
    destination = Path(runtime) / 'config/tabby/config.yaml'
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        return
    previous = Path(previous)
    source = previous if previous.is_file() else Path(default)
    data = source.read_bytes()
    fd, temporary = tempfile.mkstemp(prefix='.tabby-', dir=destination.parent)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(temporary, destination)
        except FileExistsError:
            # Another installer already seeded it.
            pass
    finally:
        os.unlink(temporary)


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit('Expected runtime, previous configuration and default configuration')
    seed(*sys.argv[1:])
