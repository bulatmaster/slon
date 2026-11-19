#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
base="$HOME/.local/share/agent-terminal"
cache="$HOME/.cache/agent-terminal/tmuxy"
mkdir -p "$base" "$cache" "$HOME/.config/systemd/user" "$HOME/.local/share/applications"
if [[ ! -x "$base/tmuxy-app/usr/bin/tmuxy" ]]; then
    curl -fL 'https://github.com/flplima/tmuxy/releases/download/v0.1.6/tmuxy_0.1.6_amd64.AppImage' -o "$cache/tmuxy.AppImage"
    (cd "$cache" && printf '%s\n' 'ec2881750b4cff460a2c7384e7463b1722623a8503e4040cc726abd544d6ac16  tmuxy.AppImage' | sha256sum -c -)
    chmod +x "$cache/tmuxy.AppImage"
    (cd "$cache" && ./tmuxy.AppImage --appimage-extract > extract.log)
    cp -a "$cache/squashfs-root" "$base/tmuxy-app"
fi
./build.sh
ln -sfn "$PWD/agent-terminal-gui.service" "$HOME/.config/systemd/user/agent-terminal-gui.service"
ln -sfn "$PWD/agent-terminal-gui.desktop" "$HOME/.local/share/applications/agent-terminal-gui.desktop"
systemctl --user daemon-reload
