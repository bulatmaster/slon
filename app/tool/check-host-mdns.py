#!/usr/bin/env python3
"""Check whether this computer answers an mDNS hostname query on one interface."""
import argparse
import ipaddress
import json
import socket
import struct
import subprocess
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('interface', help='local network interface, e.g. wlan0')
args = parser.parse_args()


def read_name(data, offset):
    labels, end, seen = [], None, set()
    while True:
        if offset >= len(data) or offset in seen or len(seen) > 32:
            raise ValueError('Invalid DNS name')
        seen.add(offset)
        size = data[offset]
        if size & 0xc0 == 0xc0:
            if offset + 1 >= len(data):
                raise ValueError('Invalid DNS pointer')
            if end is None:
                end = offset + 2
            offset = ((size & 0x3f) << 8) | data[offset + 1]
            continue
        if size & 0xc0 or offset + 1 + size > len(data):
            raise ValueError('Invalid DNS label')
        offset += 1
        if not size:
            return b'.'.join(labels).lower(), end or offset
        labels.append(data[offset:offset + size])
        offset += size


def matches_answer(data, name, address):
    try:
        _, flags, questions, answers, _, _ = struct.unpack_from('!HHHHHH', data)
        if not flags & 0x8000 or questions > 16 or answers > 64:
            return False
        offset = 12
        for _ in range(questions):
            _, offset = read_name(data, offset)
            offset += 4
        for _ in range(answers):
            owner, offset = read_name(data, offset)
            kind, record_class, _, size = struct.unpack_from('!HHIH', data, offset)
            offset += 10
            if offset + size > len(data):
                return False
            if (owner == name and kind == 1 and record_class & 0x7fff == 1
                    and size == 4 and data[offset:offset + size] == address.packed):
                return True
            offset += size
    except (ValueError, struct.error):
        pass
    return False


result = subprocess.run(['/usr/bin/ip', '-j', '-4', 'address', 'show', 'dev', args.interface],
                        check=True, capture_output=True, text=True, timeout=5)
interfaces = json.loads(result.stdout)
addresses = [entry['local'] for interface in interfaces for entry in interface.get('addr_info', [])
             if entry.get('family') == 'inet' and entry.get('scope') == 'global']
if len(addresses) != 1:
    raise SystemExit('Expected one active IPv4 address on the selected interface')
address = ipaddress.IPv4Address(addresses[0])
hostname = socket.gethostname().lower()
labels = (hostname + '.local').split('.')
if len(labels) != 2 or not all(0 < len(label) <= 63 and label.isascii() for label in labels):
    raise SystemExit('Unsupported local hostname')
question = b''.join(bytes([len(label)]) + label.encode('ascii') for label in labels) + b'\0'
# QU requests a unicast answer, allowing an unprivileged ephemeral listener.
packet = struct.pack('!HHHHHH', 0, 0, 1, 0, 0, 0) + question + struct.pack('!HH', 1, 0x8001)
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as channel:
    channel.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, address.packed)
    channel.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
    channel.bind((str(address), 0))
    deadline = time.monotonic() + 3
    channel.sendto(packet, ('224.0.0.251', 5353))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SystemExit('No matching mDNS response')
        channel.settimeout(remaining)
        try:
            response, peer = channel.recvfrom(4096)
        except TimeoutError:
            raise SystemExit('No matching mDNS response') from None
        if peer[0] == str(address) and matches_answer(response, (hostname + '.local').encode('ascii'), address):
            print(f'{hostname}.local responds on {args.interface} with this computer’s IPv4 address')
            break
