#!/bin/sh
# Все команды привязаны к сокету вызвавшего клиента.
set -eu
action=$1 socket=$2
dir=${0%/*}
t() { tmux -S "$socket" "$@"; }

# Evaluate the user's naming format against the work pane, not the viewer.
# Keep window overrides separate from the server-wide default.
work_name() {
    scope=$1; shift
    fmt=$(t show-options -wqv "$@" automatic-rename-format)
    [ -n "$fmt" ] || return 0
    base="@sidebar-$scope-name"
    wrapper="#{?@sidebar-tree,#{?#{P:#{?pane_last,1,}},#{P:#{?pane_last,#{E:$base},}},#{window_name}},#{E:$base}}"
    [ "$fmt" = "$wrapper" ] || t set-option -w "$@" "$base" "$fmt" ';' set-option -w "$@" automatic-rename-format "$wrapper"
}

notify() {
    for pid in $(t list-panes -a -f '#{&&:#{window_active_clients},#{&&:#{@sidebar-ready},#{==:#{pane_current_command},sidebar-tree}}}' -F '#{pane_pid}' | sort -u); do
        kill -USR1 "$pid" 2>/dev/null || :
    done
}

fit_width() {
    # resize-pane -x would cancel native zoom. Check in the same queue as
    # the resize so a zoom or pane close cannot invalidate the decision.
    t if-shell -F -t "$tree" \
        "#{&&:#{==:#{window_id},$window},#{&&:#{==:#{window_zoomed_flag},0},#{&&:#{!=:#{window_panes},1},#{!=:#{pane_width},$width}}}}" \
        "resize-pane -t $tree -x $width"
}

case $action in
    notify) notify; exit 0 ;;
    reload)
        sh "$dir/keys.sh" "$socket"
        # tmux handles root bindings before forwarding Alt keys to the tree.
        meta_shortcuts=$(t list-keys -T root -F '#{key_string}' | LC_ALL=C awk '
            /^M-[a-z]$/ { used[substr($0, 3)] = 1 }
            END {
                keys = "abcdefghijklmnopqrstuvwxyz"
                for (i = 1; i <= length(keys); i++) {
                    key = substr(keys, i, 1)
                    if (!used[key]) printf "%s", key
                }
            }')
        t set-option -g @sidebar-meta-shortcuts "$meta_shortcuts"
        work_name default -g
        if [ "$(t show-options -gv @sidebar-visibility-scope)" = window ]; then
            t set-option -gu @sidebar-server-hidden
        fi
        # Не трогать рабочие панели, в том числе в отсоединённых сессиях.
        for win in $(t list-panes -a -f '#{@sidebar-tree}' -F '#{window_id}' | sort -u); do
            sh "$0" update "$socket" "$win"
        done
        if [ "$(t show-options -gv @sidebar-auto)" = on ]; then
            for win in $(t list-windows -a -f '#{window_active_clients}' -F '#{window_id}' | sort -u); do
                sh "$0" auto "$socket" "$win"
            done
        fi
        notify; exit 0 ;;
esac

window=$3
if [ "$action" = visit ]; then
    case $(t display -pt "$window" '#{@sidebar-auto}:#{P:#{?@sidebar-ready,1,}}') in
        on:) action=auto ;;              # Нет готовой панели: проверить под блокировкой.
        *) notify; exit 0 ;;             # Для подсветки готового дерева layout не нужен.
    esac
fi
if [ "$action" = close ]; then
    # Имена выводятся только в prompt. Команда закрытия получает неизменяемый ID.
    target=$4
    case $target in
        '$'*) kind=session; fmt='#{session_name}' ;;
        '@'*) kind=window;  fmt='#{window_name}' ;;
        '%'*) kind=pane;    fmt='#{pane_current_command}' ;;
        *) exit 1 ;;
    esac
    case ${target#?} in ''|*[!0-9]*) exit 1 ;; esac
    client=$(t show-options -pqv -t "$TMUX_PANE" @sidebar-close-client)
    [ -n "$client" ] || exit 1
    t set-option -pu -t "$TMUX_PANE" @sidebar-close-client
    label=$(t display -pt "$target" "$fmt" | sed 's/#/##/g')
    t confirm-before -b -t "$client" -p "Close $kind $target ($label)? (y/n)" "kill-$kind -t '$target'"
    exit
fi
case $action in
pick|new-window|new-session)
    source=$3 session=$4
    # Pane input не содержит TTY клиента. Выбираем последний активный клиент
    # исходного окна, а не произвольный клиент на этом сервере.
    client=$(t list-clients -O activity -f "#{==:#{window_id},$source}" -F '#{client_name}' | head -n 1)
    [ -n "$client" ] || exit 1
    case $action in
        new-window)
            target=$(t new-window -dP -F '#{session_id}:#{window_id}.#{pane_id}' -t "$session:")
            t switch-client -c "$client" -t "$target"
            exit ;;
        new-session)
            # Получить текст отдельно от команды создания. Отмена и пустой ввод ничего не создают.
            name=$(t command-prompt -t "$client" -p 'Session name:' "display-message -lp -- '%%'")
            [ -n "$name" ] || exit 0
            # new-session -s разворачивает tmux-форматы даже в отдельном аргументе.
            literal=$(printf '%s' "$name" | sed 's/#/##/g')
            if ! target=$(t new-session -dP -F '#{session_id}' -s "$literal" 2>&1); then
                t display-message -l -c "$client" -- "$target"
                exit 1
            fi
            t switch-client -c "$client" -t "$target"
            exit ;;
        pick) window=$5 chosen=$6 ;;
    esac ;;
esac

# Serialize manual visibility changes across clients. Never hold a window lock
# while visiting another window: linked windows share their ID across sessions.
case $action in
toggle|focus)
    if [ "$(t show-options -gv @sidebar-visibility-scope)" = server ]; then
        t wait-for -L sidebar-visibility
        trap 't wait-for -U sidebar-visibility' EXIT
        if [ "$action" = toggle ] && [ -n "$(t list-panes -t "$window" -f '#{@sidebar-tree}' -F '#{pane_id}')" ]; then
            t set-option -g @sidebar-server-hidden 1
            # Sweep even windows without a tree: an earlier auto-open may
            # still hold their layout lock and not have marked its pane yet.
            for win in $(t list-windows -a -F '#{window_id}' | sort -u); do
                sh "$0" hide "$socket" "$win"
            done
        else
            sh "$0" open "$socket" "$window"
            t set-option -gu @sidebar-server-hidden
            # Manual opening includes detached windows even when auto-open is off.
            # split-window -d preserves the working pane outside the invoking window.
            for win in $(t list-windows -a -f '#{?#{P:#{?@sidebar-tree,1,}},0,1}' -F '#{window_id}' | sort -u); do
                sh "$0" auto "$socket" "$win"
            done
        fi
        exit
    fi ;;
esac

# Attach и смена сессии могут одновременно открыть одно окно.
lock="sidebar-$window"
t wait-for -L "$lock"
trap 't wait-for -U "$lock"' EXIT

if [ "$action" = resize ]; then sh "$dir/view.sh" resize "$socket" "$window"; exit; fi
if [ "$action" = restore ]; then
    sh "$dir/view.sh" restore "$socket" "$window"
    t select-pane -t "$4"
    exit
fi
if [ "$action" = zoom ]; then
    pane=$4
    if [ "$(t display -pt "$pane" '#{window_id}:#{@sidebar-tree}')" != "$window:" ]; then exit 0; fi
    if [ "$(t display -pt "$pane" '#{@sidebar-view-pane}')" = "$pane" ]; then
        sh "$dir/view.sh" restore "$socket" "$window"
        t select-pane -t "$pane"
    elif [ "$(t display -pt "$pane" '#{window_panes}')" -gt 2 ]; then
        sh "$dir/view.sh" show "$socket" "$window" "$pane"
    fi
    exit 0
fi

panes=$(t list-panes -t "$window" -F '#{pane_id} #{?@sidebar-tree,1,0} #{pane_active} #{pane_last}') || exit 0
tree= work= active=
while read -r pane marker is_active is_last; do
    case $marker in
        1) tree=$pane; active=$is_active ;;
        0) [ -n "$work" ] && [ "$is_last" != 1 ] || work=$pane ;;
    esac
done <<EOF
$panes
EOF

if [ "$action" = pick ]; then
    target="$session:$window.$chosen"
    [ "$(t display -pt "$target" '#{session_id}:#{window_id}.#{pane_id}#{@sidebar-tree}')" = "$target" ] || exit 1
    if [ "$(t display -pt "$window" '#{@sidebar-visibility-scope}:#{@sidebar-server-hidden}')" = server:1 ]; then
        t switch-client -c "$client" -t "$target"
        exit
    fi
fi
if [ "$action" = hide ] || { [ "$action" = toggle ] && [ -n "$tree" ]; }; then
    [ -n "$tree" ] || exit 0
    sh "$dir/view.sh" restore "$socket" "$window"
    if [ "$action" = toggle ]; then t set-option -w -t "$window" @sidebar-hidden 1; fi
    t kill-pane -t "$tree"
    exit
fi
if [ "$action" = focus ] && [ -n "$tree" ]; then
    if [ "$active" = 1 ]; then t select-pane -t "$work"; else t select-pane -t "$tree"; fi
    exit
fi
if [ "$action" = auto ] && [ -n "$tree" ]; then notify; exit 0; fi
if [ "$action" = auto ]; then
    case $(t display -pt "$window" '#{@sidebar-visibility-scope}:#{@sidebar-server-hidden}:#{@sidebar-hidden}') in
        server:1:*|window:*:1) exit 0 ;;
    esac
fi
case $action in
    update|fit) [ -n "$tree" ] && [ -n "$work" ] || exit 0 ;;
esac

read -r px cell columns <<EOF
$(t display -pt "$window" '#{@sidebar-width-px} #{?window_cell_width,#{window_cell_width},8} #{window_width}')
EOF
case $px in ''|0|*[!0-9]*) t display-message 'Sidebar: @sidebar-width-px must be a positive integer'; exit 1 ;; esac
case $cell in ''|0) cell=8 ;; esac
width=$(( (px + cell / 2) / cell ))
[ "$width" -ge 1 ] || width=1
[ "$width" -lt "$((columns - 1))" ] || width=$((columns - 2))
[ "$width" -ge 1 ] || exit 0
if [ "$action" = fit ]; then fit_width; exit; fi

if [ ! -x "$dir/sidebar-tree" ]; then
    t display-message "Sidebar: выполните make -C '$dir'"
    exit 1
fi
if [ -z "$tree" ]; then
    work_name window -t "$window"
    tree=$(t split-window -bdhf -l "$width" -t "$window" -P -F '#{pane_id}' '')
    t set-option -p -t "$tree" @sidebar-tree tree \; set-option -wu -t "$window" @sidebar-hidden
fi
# Пустая pane сначала получает маркер, только потом запускается UI.
# Это также переводит старый choose-tree в новый просмотрщик без смены ID.
if [ -z "$(t display -pt "$tree" '#{pane_pid}')" ]; then
    t respawn-pane -k -t "$tree" "$dir/sidebar-tree" "$0"
fi
case $action in
    update)
        work_name window -t "$window"
        if [ "$active" = 1 ]; then
            t select-pane -t "$tree" -T '#{P:#{?pane_last,#{pane_title},}}'
        fi
        fit_width ;;
    pick)
        sh "$dir/view.sh" show "$socket" "$window" "$chosen"
        t switch-client -c "$client" -t "$target" ;;
    toggle|focus|open) t select-pane -t "$tree" ;;
esac
