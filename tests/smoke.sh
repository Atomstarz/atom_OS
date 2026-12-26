#!/bin/sh
# Run in CI as an unprivileged user. Only use sockets within our temporary directory.
set -eu
cd "$(dirname "$0")/.."
XDG_RUNTIME_DIR="$(mktemp -d)"
export XDG_RUNTIME_DIR
export XDG_CONFIG_HOME="$XDG_RUNTIME_DIR/conf"
unset SWAYSOCK I3SOCK ATOM_RUNTIME WAYLAND_DISPLAY DISPLAY
export WLR_RENDERER=pixman
parent=''
nested=''
finish() {
    if [ -n "$nested" ]; then kill "$nested" 2>/dev/null || true; fi
    if [ -n "$parent" ]; then kill "$parent" 2>/dev/null || true; fi
    rm -rf -- "$XDG_RUNTIME_DIR"
}
trap finish EXIT
printf 'xwayland disable\n' > "$XDG_RUNTIME_DIR/host.conf"
WLR_BACKENDS=headless sway -c "$XDG_RUNTIME_DIR/host.conf" &
parent=$!
i=0
while ! test -S "$XDG_RUNTIME_DIR/wayland-1" && ! test -S "$XDG_RUNTIME_DIR/wayland-0"; do
    i=$((i + 1))
    [ "$i" -lt 100 ] || exit 1
    sleep .1
done
export WAYLAND_DISPLAY="$(find "$XDG_RUNTIME_DIR" -type s -name 'wayland-*' -printf '%f\n' | head -n1)"
./atom session &
nested=$!
export ATOM_RUNTIME="$XDG_RUNTIME_DIR/atom-$nested"
i=0
while :; do
    for sock in "$XDG_RUNTIME_DIR"/sway-ipc.*.sock; do
        if [ -S "$sock" ] && swaymsg -s "$sock" -r -t get_version 2>/dev/null | grep -q "atom-$nested/sway.conf"; then
            export SWAYSOCK="$sock"
            if swaymsg -r -t get_tree | grep -q atom-settings; then break 2; fi
        fi
    done
    i=$((i+1))
    [ "$i" -lt 200 ] || { echo "No nested settings window" >&2; exit 1; }
    sleep .2
done
swaymsg 'exec atom-ui files'
swaymsg 'exec foot'
sleep 3
swaymsg -r -t get_tree | grep -q atom-files
swaymsg -r -t get_tree | grep -q foot
for mode in 'Тайлинг' 'Гибридный' 'Свободный'; do
    desktop/atom-ui cycle
    grep -q "$mode" "$ATOM_RUNTIME/mode"
done
swaymsg exit || true
wait "$nested"
nested=''
test ! -d "$ATOM_RUNTIME"
