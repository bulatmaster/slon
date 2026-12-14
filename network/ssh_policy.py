"""Update the dedicated SLON SSH endpoint's IPv4 allow lists.

These transformations do not execute privileged commands or touch live files.
They fail closed if the expected installed configuration has changed.
"""
import ipaddress
import re


def allow_address(sshd_config, firewall_config, user, address):
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', user):
        raise ValueError('Invalid user')
    ip = ipaddress.ip_address(address)
    if ip.version != 4 or ip.is_unspecified or ip.is_multicast or ip.is_loopback:
        raise ValueError('Expected a local network IPv4 address')
    address = str(ip)
    directive = re.compile(r'^(\s*AllowUsers\s+)([^\n#]+)(\s*)$', re.MULTILINE)
    matches = list(directive.finditer(sshd_config))
    if len(matches) != 1:
        raise ValueError('Unexpected SSH AllowUsers configuration')
    match = matches[0]
    users = match.group(2).split()
    entry = f'{user}@{address}'
    if entry not in users:
        users.append(entry)
    sshd = sshd_config[:match.start()] + match.group(1) + ' '.join(users) + match.group(3) + sshd_config[match.end():]
    expose = re.compile(r'^\s*ExposeAuthInfo\s+[^\s#]+[^\n]*$', re.MULTILINE | re.IGNORECASE)
    if len(expose.findall(sshd)) > 1:
        raise ValueError('Unexpected SSH ExposeAuthInfo configuration')
    if expose.search(sshd):
        sshd = expose.sub('ExposeAuthInfo yes', sshd, count=1)
    else:
        sshd += ('\n' if not sshd.endswith('\n') else '') + 'ExposeAuthInfo yes\n'
    pattern = re.compile(r'(tcp\s+dport\s+2222\s+ip\s+saddr\s*!=\s*\{)([^}]*)(\}\s*drop)')
    matches = list(pattern.finditer(firewall_config))
    if len(matches) != 1:
        raise ValueError('Unexpected SLON firewall configuration')
    match = matches[0]
    addresses = [part.strip() for part in match.group(2).split(',') if part.strip()]
    try:
        if any(ipaddress.ip_address(part).version != 4 for part in addresses):
            raise ValueError('Expected IPv4')
    except ValueError as exc:
        raise ValueError('Unexpected firewall address') from exc
    if address not in addresses:
        addresses.append(address)
    firewall = firewall_config[:match.start()] + match.group(1) + ' ' + ', '.join(addresses) + ' ' + match.group(3) + firewall_config[match.end():]
    return sshd, firewall
