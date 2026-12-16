#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
[[ $(uname -m) == x86_64 && $HOME =~ ^/[a-zA-Z0-9_./-]+$ ]] || { echo 'Requires Linux x86_64 and a simple HOME path'; exit 1; }
sha256sum --quiet -c SHA256SUMS
case ${1:-} in
  --files-only) ;;
  '')
    [[ $EUID != 0 ]] || { echo 'Run as the desktop user, without sudo'; exit 1; }
    source /etc/os-release
    [[ $ID == ubuntu && ${VERSION_ID%%.*} -ge 24 ]] || { echo 'Supported target: Ubuntu 24.04+ amd64'; exit 1; }
    sudo apt-get update
    sudo apt-get install -y --no-install-recommends python3 tmux libvte-2.91-0 libsecret-1-0 libsecret-tools \
      gnome-keyring libpam-gnome-keyring pkexec polkitd policykit-1-gnome openssh-server openssh-client \
      nftables iproute2 openssl xclip wl-clipboard ffmpeg curl ca-certificates fonts-dejavu-core \
      libnotify-bin xdg-utils dbus-user-session libcap2-bin libgl1 libegl1 libegl-mesa0 libgl1-mesa-dri jq procps psmisc
    ;;
  *) echo 'Usage: ./install.sh [--files-only]'; exit 2 ;;
esac
app/tool/install-linux
mkdir -p "$HOME/Projects" "$HOME/.local/bin"
install -m755 doctor "$HOME/.local/opt/slon-flutter/doctor"
if [[ ! -e "$HOME/.local/bin/slon" && ! -L "$HOME/.local/bin/slon" ]]; then
  ln -s "$HOME/.local/opt/slon-flutter/launch" "$HOME/.local/bin/slon"
fi
if [[ ${1:-} != --files-only ]]; then
  sudo install -D -o root -g "$(id -gn)" -m 0750 app/prebuilt/pageout /usr/local/libexec/agent-terminal-pageout
  sudo setcap cap_sys_nice=ep /usr/local/libexec/agent-terminal-pageout
  mkdir -p "$HOME/.config/systemd/user"
  cp desktop/systemd/agent-terminal-memory-cleanup.* "$HOME/.config/systemd/user/"
  systemctl --user daemon-reload
  systemctl --user enable --now agent-terminal-memory-cleanup.timer
  "$HOME/.local/opt/slon-flutter/doctor"
fi
