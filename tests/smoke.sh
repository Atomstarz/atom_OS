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
if [ "${ATOM_TEST_DAMAGED:-}" = 1 ]; then
    mkdir -p "$XDG_CONFIG_HOME/atom-desktop"
    printf '{broken' > "$XDG_CONFIG_HOME/atom-desktop/profile.json"
else
    # Request a real background terminal on initial login. No external desktop entries.
    /usr/bin/python3 - <<'PYTHON'
import sys
sys.path.insert(0, "desktop")
import atom_profile as prefs
prefs.save(dict(prefs.defaults(), startup=[dict(app="terminal", background=True)]))
PYTHON
fi
if [ "${ATOM_INSTALLED:-}" = 1 ]; then
    atom-desktop terminal --info | grep -q 'Alt+Enter'
    atom-desktop live --help | grep -q -- '--ventoy'
    test -r /usr/share/bash-completion/completions/atom-desktop
    # Exercise offline fallback, never attempt to install packages during a smoke test.
    unset GH_TOKEN GITHUB_TOKEN
    export GH_CONFIG_DIR="$XDG_RUNTIME_DIR/gh-empty"
    atom-desktop start &
else ./atom session &
fi
nested=$!
export ATOM_RUNTIME="$XDG_RUNTIME_DIR/atom-$nested"
/usr/bin/python3 tests/check_session.py
wait "$nested"
nested=''
test ! -d "$ATOM_RUNTIME"
if [ "${ATOM_TEST_DAMAGED:-}" = 1 ]; then
    test "$(cat "$XDG_CONFIG_HOME/atom-desktop/profile.json")" = '{broken'
    test ! -f "$XDG_CONFIG_HOME/atom-desktop/previous.json"
    echo 'Recovery session exited with original profile intact'
fi
