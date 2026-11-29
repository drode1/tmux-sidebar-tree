#!/bin/sh
# The socket is explicit so a config reload cannot target another tmux server.
set -eu
socket=${1:?usage: sidebar.tmux SOCKET}
dir=$(dirname "$0")
if ! make -s -C "$dir" sidebar-tree; then
    tmux -S "$socket" display-message 'tmux-sidebar-tree: build failed (requires make, a C compiler and ncurses)'
    exit 1
fi
exec tmux -S "$socket" source-file "$dir/sidebar.conf"
