#!/usr/bin/env bash
# Dedicated, phone-only SSH endpoint. Does not alter the normal sshd listener.
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Run with sudo'; exit 1; }
cat > /etc/ssh/sshd_config.d/12-slon-keepalive.conf <<'ALIVE'
# Reap abandoned mobile channels even when the outer reverse tunnel stays alive.
ClientAliveInterval 15
ClientAliveCountMax 3
ALIVE
/usr/bin/sshd -t
systemctl reload sshd
install -m 600 /home/bulat/keys/slon_phone_ed25519.pub /etc/ssh/slon_phone_authorized_keys
cat > /etc/ssh/sshd_config_slon <<'CONF'
Port 2222
ListenAddress 192.168.0.100
HostKey /etc/ssh/ssh_host_ed25519_key
PidFile /run/sshd-slon.pid
AllowUsers bulat@192.168.0.102 bulat@192.168.0.104
AuthorizedKeysFile /etc/ssh/slon_phone_authorized_keys
AuthenticationMethods publickey
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM yes
PermitRootLogin no
AllowTcpForwarding no
AllowAgentForwarding no
X11Forwarding no
PermitTunnel no
PermitUserRC no
PermitTTY yes
ClientAliveInterval 15
ClientAliveCountMax 3
LoginGraceTime 15
MaxAuthTries 2
ForceCommand /usr/bin/python3 /home/bulat/Projects/_environment/slon/server/slon.py
CONF
# sshd reads authorized_keys after switching uid; public key is not a secret.
chmod 644 /etc/ssh/slon_phone_authorized_keys
/usr/bin/sshd -t -f /etc/ssh/sshd_config_slon
cat > /etc/ssh/slon-lan.nft <<'NFT'
table inet slon_lan {
    chain input {
        type filter hook input priority -10; policy accept;
        tcp dport 2222 ip saddr != { 192.168.0.102, 192.168.0.104 } drop
        meta nfproto ipv6 tcp dport 2222 drop
    }
}
NFT
cat > /etc/systemd/system/slon-lan-ssh.service <<'UNIT'
[Unit]
Description=SLON SSH restricted to Redmi address and device key
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
ExecStartPre=-/usr/bin/nft delete table inet slon_lan
ExecStartPre=/usr/bin/nft -f /etc/ssh/slon-lan.nft
ExecStartPre=/usr/bin/sshd -t -f /etc/ssh/sshd_config_slon
ExecStart=/usr/bin/sshd -D -f /etc/ssh/sshd_config_slon
ExecStopPost=-/usr/bin/nft delete table inet slon_lan
Restart=on-failure
RestartSec=5
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now slon-lan-ssh.service
