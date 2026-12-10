#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "$0")" && pwd)
plugin="$HOME/.local/share/agent-terminal/tabby"
go_bin=${GO_BIN:-$HOME/.cache/agent-terminal/toolchain/go/bin/go}
if [[ ! -x "$go_bin" ]]; then
    go_bin=$(command -v go) || { echo 'Для сборки Tabby нужен Go >= 1.24 (можно указать GO_BIN).' >&2; exit 1; }
fi
if git -C "$plugin" apply --reverse --check "$root/native-sidebar.patch" 2>/dev/null; then
    git -C "$plugin" apply --reverse "$root/native-sidebar.patch"
fi
if git -C "$plugin" apply --reverse --check "$root/chat-tags.patch" 2>/dev/null; then
    git -C "$plugin" apply --reverse "$root/chat-tags.patch"
fi
if git -C "$plugin" apply --reverse --check "$root/manual-scroll.patch" 2>/dev/null; then
    git -C "$plugin" apply --reverse "$root/manual-scroll.patch"
elif git -C "$plugin" apply --reverse --check "$root/manual-scroll-legacy.patch" 2>/dev/null; then
    git -C "$plugin" apply --reverse "$root/manual-scroll-legacy.patch"
fi
if git -C "$plugin" apply --check "$root/tabby-ui.patch" 2>/dev/null; then
    git -C "$plugin" apply "$root/tabby-ui.patch"
else
    git -C "$plugin" apply --reverse --check "$root/tabby-ui.patch"
fi
if git -C "$plugin" apply --check "$root/manual-scroll.patch" 2>/dev/null; then
    git -C "$plugin" apply "$root/manual-scroll.patch"
else
    git -C "$plugin" apply "$root/manual-scroll-legacy.patch"
fi
git -C "$plugin" apply "$root/chat-tags.patch"
if git -C "$plugin" apply --check "$root/native-sidebar.patch" 2>/dev/null; then
    git -C "$plugin" apply "$root/native-sidebar.patch"
else
    git -C "$plugin" apply --reverse --check "$root/native-sidebar.patch"
fi
if git -C "$plugin" apply --unidiff-zero --check "$root/newwindow-native-sidebar.patch" 2>/dev/null; then
    git -C "$plugin" apply --unidiff-zero "$root/newwindow-native-sidebar.patch"
else
    git -C "$plugin" apply --unidiff-zero --reverse --check "$root/newwindow-native-sidebar.patch"
fi
if git -C "$plugin" apply --check "$root/slon-click-focus.patch" 2>/dev/null; then
    git -C "$plugin" apply "$root/slon-click-focus.patch"
else
    git -C "$plugin" apply --reverse --check "$root/slon-click-focus.patch"
fi
mkdir -p "$HOME/.cache/agent-terminal/go-tmp"
cd "$plugin"
GOPATH="$HOME/.cache/agent-terminal/gopath" GOCACHE="$HOME/.cache/agent-terminal/go-build" \
GOTMPDIR="$HOME/.cache/agent-terminal/go-tmp" GOMAXPROCS=2 \
    nice -n 10 "$go_bin" build -p 2 -o bin/tabby.new ./cmd/tabby
mv -f bin/tabby.new bin/tabby
