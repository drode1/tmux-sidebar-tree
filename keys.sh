#!/bin/sh
# Runs on configuration reload, never on a keypress. All state is per tmux server.
set -eu
socket=$1
t() { tmux -S "$socket" "$@"; }
opt() { t show-options -gqv "$1"; }
command_of() { t list-keys -T "$1" -F '#{key_command}' -- "$2" 2>/dev/null || :; }
actions='toggle focus close zoom left down up right'
stock_clear='send-keys C-l \; run-shell "sleep 0.2" \; clear-history'
stock_close='confirm-before -p "kill-pane #P? (y/n)" kill-pane'
settings() {
    table=prefix
    case $1 in
        toggle) fallback=e; native='' ;;
        focus) fallback=o; native='select-pane -t :.+' ;;
        close) fallback=x; native=$stock_close ;;
        zoom) fallback=z; native='resize-pane -Z' ;;
        left) table=root; fallback=C-h; native='select-pane -L' ;;
        down) table=root; fallback=C-j; native='select-pane -D' ;;
        up) table=root; fallback=C-k; native='select-pane -U' ;;
        right) table=root; fallback=C-l; native='select-pane -R' ;;
    esac
}

# 0.1.7 did not record displaced bindings. Retire only its exact defaults.
if [ -z "$(opt @sidebar-keys-managed)" ]; then
    for action in $actions; do
        settings "$action"
        old=$(command_of "$table" "$fallback")
        [ -n "$old" ] || continue
        case $action in
            toggle|focus|close|zoom) [ "$old" = "$(command_of sidebar-actions "$fallback")" ] || continue ;;
            left) [ "$old" = 'if-shell -F "#{?@sidebar-tree,0,#{P:#{?@sidebar-tree,1,}}}" "run-shell -C '\''#{E:@sidebar-enter}'\''" "send-keys C-h"' ] || continue; native='' ;;
            down|up) [ "$old" = "run-shell -C \"#{E:@sidebar-$action}\"" ] || continue; native='' ;;
            right) case $old in
                'if-shell -F "#{@sidebar-tree}" "run-shell -C '\''#{E:@sidebar-leave}'\''" "send-keys C-l"') native='' ;;
                'if-shell -F "#{@sidebar-tree}" "run-shell -C '\''#{E:@sidebar-leave}'\''" "if-shell -F '\''#{E:@sidebar-in-editor}'\'' { send-keys C-l } { send-keys C-l ; run-shell '\''sleep 0.2'\'' ; clear-history }"') native='send-keys C-l ; run-shell "sleep 0.2" ; clear-history' ;;
                *) continue ;;
            esac ;;
        esac
        if [ -n "$native" ]; then t bind-key -T "$table" "$fallback" "$native"; else t unbind-key -T "$table" "$fallback"; fi
    done
    t set -g @sidebar-keys-managed 1
fi

# Release all previous assignments first, so options can swap keys on reload.
for action in $actions; do
    settings "$action"
    key=$(opt "@sidebar-bound-$action")
    [ -n "$key" ] || continue
    if [ "$(command_of "$table" "$key")" = "$(opt "@sidebar-installed-$action")" ]; then
        saved=$(opt "@sidebar-saved-$action")
        if [ -n "$saved" ]; then
            printf '%s\n' "$saved" | t source-file -
            note=$(opt "@sidebar-note-$action")
            if [ -n "$note" ]; then t bind-key -T "$table" -N "$note" -- "$key"; fi
        else
            t unbind-key -T "$table" -- "$key"
        fi
    fi
    t set -gu "@sidebar-bound-$action" ';' set -gu "@sidebar-installed-$action" ';' set -gu "@sidebar-saved-$action" ';' set -gu "@sidebar-note-$action"
done

# Explicit assignments reserve their keys before auto resolves the other actions.
claimed=' '
for mode in explicit auto; do
    for action in $actions; do
        settings "$action"
        key=$(opt "@sidebar-key-$action"); key=${key:-auto}
        case $mode:$key in *:off|explicit:auto) continue ;; auto:auto) ;; auto:*) continue ;; esac
        if [ "$key" = auto ]; then
            if [ -n "$(command_of "$table" Any)" ]; then continue; fi
            key=$fallback
            cmd=$(command_of "$table" "$key")
            if [ -n "$native" ] && [ "$cmd" != "$native" ]; then
                match=$(t list-keys -T "$table" -F '#{key_string} #{key_command}' | awk -v cmd="$native" -v action="$action" '{ k=$1; sub(/^[^ ]+ /, ""); if (k != "Any" && ($0 == cmd || (action == "close" && $0 == "kill-pane"))) { print k; exit } }')
                key=${match:-$key}
            fi
            cmd=$(command_of "$table" "$key")
            if [ -n "$cmd" ] && [ "$cmd" != "$native" ]; then
                case $action:$cmd in "right:$stock_clear"|close:kill-pane) ;; *) continue ;; esac
            fi
        fi
        saved=$(t list-keys -T "$table" -- "$key" 2>/dev/null) || saved=''
        canonical=$(t list-keys -T "$table" -F '#{key_string}' -- "$key" 2>/dev/null) || canonical=$key
        case $claimed in *" $table:$canonical "*)
            t display-message "tmux-sidebar-tree: $table $key already assigned, skipping $action"
            continue ;;
        esac
        note=$(t list-keys -T "$table" -F '#{key_note}' -- "$key" 2>/dev/null) || note=''
        case $table in
            prefix) cmd=$(command_of sidebar-actions "$fallback") ;;
            root) cmd="run-shell -C '#{E:@sidebar-$action}'"
                if [ "$action" = right ] && [ "$(command_of root "$key")" = "$stock_clear" ]; then
                    cmd="if-shell -F '#{&&:#{pane_at_right},#{&&:#{!:#{@sidebar-tree}},#{!:#{E:@sidebar-in-editor}}}}' { send-keys C-l ; run-shell 'sleep 0.2' ; clear-history } { $cmd }"
                fi ;;
        esac
        t bind-key -T "$table" -- "$key" "$cmd"
        claimed="$claimed$table:$canonical "
        t set -g "@sidebar-bound-$action" "$key" ';' set -g "@sidebar-saved-$action" "$saved" ';' set -g "@sidebar-note-$action" "$note" ';' set -g "@sidebar-installed-$action" "$(command_of "$table" "$key")"
    done
done

# The sidebar zoom uses floating panes. Restore the work layout before native
# splits, not in a layout hook after tmux has already split the overlay.
restore='sh #{q:@sidebar-script} restore #{q:socket_path} #{window_id} #{pane_id}'
for key in - _ '"' %; do
    cmd=$(command_of prefix "$key")
    case $cmd in
        split-window|'split-window -'[hv]|'split-window -c "#{pane_current_path}"'|'split-window -'[hv]' -c "#{pane_current_path}"') ;;
        *) continue ;;
    esac
    meta=$(t list-keys -T prefix -F '#{key_repeat}#{key_note}' -- "$key")
    set --
    case $meta in 1*) set -- -r ;; esac
    note=${meta#?}
    [ -z "$note" ] || set -- "$@" -N "$note"
    t bind-key -T prefix "$@" -- "$key" "if-shell -F '#{&&:#{@sidebar-view-pane},#{!:#{@sidebar-tree}}}' { if-shell '$restore' { $cmd } } { $cmd }"
done
