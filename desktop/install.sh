#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "$0")" && pwd)
plugin="$HOME/.local/share/agent-terminal/tabby"
command -v alacritty >/dev/null
command -v tmux >/dev/null
if [[ ! -d "$plugin/.git" ]]; then
    git clone https://github.com/brendandebeasi/tabby.git "$plugin"
    git -C "$plugin" checkout f529ef79f2883ccae25e99a073aacbdc3d5e174e
fi
if [[ ! -x "$plugin/bin/tabby" ]]; then
    TABBY_RELEASE_BASE_URL=https://github.com/brendandebeasi/tabby/releases/download/v0.2.10 "$plugin/scripts/install.sh"
fi
"$root/build-tabby.sh"
mkdir -p "$HOME/.config/alacritty" "$HOME/.config/agent-terminal/tabby" "$HOME/.local/share/applications"
link_config() {
    local source=$1 target=$2
    if [[ -e "$target" && $(readlink -f "$target") != "$source" ]]; then
        cp -a -- "$target" "$target.backup-$(date +%Y%m%d-%H%M%S)"
    fi
    ln -sfn -- "$source" "$target"
}
link_config "$root/alacritty.toml" "$HOME/.config/alacritty/alacritty.toml"
link_config "$root/tmux.conf" "$HOME/.config/agent-terminal/tmux.conf"
link_config "$root/tabby.yaml" "$HOME/.config/agent-terminal/tabby/config.yaml"
cp "$root/agent-terminal.desktop" "$HOME/.local/share/applications/agent-terminal.desktop"
cp "$root/Alacritty.desktop" "$HOME/.local/share/applications/Alacritty.desktop"
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true

python3 "$root/install-notifications.py"

"$root/install-memory-helper.sh"
for unit in agent-terminal-memory-cleanup.service agent-terminal-memory-cleanup.timer; do
    ln -sfn "$root/systemd/$unit" "$HOME/.config/systemd/user/$unit"
done
systemctl --user daemon-reload
systemctl --user enable --now agent-terminal-memory-cleanup.timer
