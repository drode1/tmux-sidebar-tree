"""Integration test: isolated tmux socket and a real attached terminal. Build with make first."""

import fcntl
import json
import os
from pathlib import Path
import pty
import re
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, 'TERM': 'xterm-256color', 'SHELL': '/bin/sh'}
for key in ('TMUX', 'TMUX_PANE'):
    ENV.pop(key, None)


def until(read, check, label):
    deadline = time.monotonic() + 3
    while True:
        result = read()
        if check(result):
            return result
        if time.monotonic() >= deadline:
            raise AssertionError(f'{label}: {result!r}')
        time.sleep(.025)


def smoke(socket):
    base = ['tmux', '-S', socket]

    def tmux(*args):
        return subprocess.check_output([*base, *args], text=True, env=ENV, timeout=4).rstrip()

    def prop(target, fmt):
        return tmux('display-message', '-p', '-t', target, fmt)

    def binding(table, key):
        return tmux('list-keys', '-T', table, key)

    def reload_config():
        tmux('source-file', str(ROOT / 'sidebar.conf'))

    main = 'alpha:work'

    def tree(window=main):
        return tmux('list-panes', '-t', window, '-f', '#{@sidebar-ready}', '-F', '#{pane_id}')

    def capture(pane):
        return '\n'.join(line.rstrip() for line in tmux('capture-pane', '-p', '-t', pane).splitlines()).rstrip()

    def selected_row(painted):
        for line in painted.splitlines():
            if '48;2;18;52;86m' in line:
                return re.sub(r'\x1b\[[0-9;]*m', '', line).rstrip()
        return None

    def highlighted(pane):
        return selected_row(tmux('capture-pane', '-ep', '-t', pane))

    def open_tree():
        return until(tree, bool, 'sidebar started')

    def prefix(key):
        os.write(master, b'\x11' + key)

    def choose(side, label, key='Enter'):
        until(lambda: capture(side), lambda s: label in s, 'label ' + label)
        tmux('send-keys', '-t', side, '-N', '20', 'Up')
        rows = capture(side).splitlines()
        index = next(i for i, row in enumerate(rows) if label in row)
        if index:
            tmux('send-keys', '-t', side, '-N', str(index), 'Down')
        if key is not None:
            tmux('send-keys', '-t', side, key)

    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 32, 100, 800, 512))
    output = bytearray()

    def drain():
        try:
            while buf := os.read(master, 8192):
                output.extend(buf)
        except OSError:
            pass

    threading.Thread(target=drain, daemon=True).start()
    client = None
    try:
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'alpha', '-n', 'work', '/bin/sleep', '120')
        p0 = prop(main, '#{pane_id}')
        tmux('move-window', '-s', main, '-t', 'alpha:5')
        p1 = tmux('split-window', '-t', main, '-vP', '-F', '#{pane_id}', '/usr/bin/tail', '-f', '/dev/null')
        editor_pane = tmux('new-window', '-dP', '-F', '#{pane_id}', '-t', 'alpha:6', '-n', 'editor',
                           'stty -echo; exec /bin/cat')
        tmux('new-session', '-d', '-s', 'beta', '-n', 'solo', '/bin/cat')
        legacy = tmux('split-window', '-bdhfP', '-F', '#{pane_id}', '-t', 'beta:solo', '')
        tmux('set', '-p', '-t', legacy, '@sidebar-tree', 'tree')
        tmux('select-pane', '-t', p0, '-T', 'sleep')
        tmux('select-pane', '-t', p1, '-T', 'tail')
        tmux('set', '-g', 'prefix', 'C-q')
        tmux('set', '-g', 'prefix2', 'C-a')
        tmux('bind-key', '-', 'split-window', '-v', '-c', '#{pane_current_path}')
        tmux('bind-key', '_', 'split-window', '-h')
        stock_focus = binding('prefix', 'o')
        stock_chooser = binding('prefix', 'w')
        tmux('set', '-g', '@selection-bg', '#123456')
        tmux('set', '-g', 'tree-mode-selection-style', 'fg=#abcdef,bold,bg=#{@selection-bg}')
        tmux('set', '-g', 'tree-mode-border-style', 'bg=#151617,fg=colour208')
        tmux('set', '-g', 'window-status-style', 'fg=#56789a')
        subprocess.run(['sh', str(ROOT / 'sidebar.tmux'), socket], env=ENV, check=True, timeout=10)
        assert binding('prefix', 'w') == stock_chooser
        until(lambda: tree('beta:solo'), lambda s: s == legacy, 'upgrade empty sidebar in place')
        old_tree_pid = prop(legacy, '#{pane_pid}')
        work_pid = prop('beta:solo', '#{pane_pid}')
        # An already running viewer from a release with no build stamp.
        tmux('set', '-pu', '-t', legacy, '@sidebar-pane-build')
        reload_config()
        until(lambda: (tree('beta:solo'), prop(legacy, '#{pane_pid}')),
              lambda state: state[0] == legacy and state[1] and state[1] != old_tree_pid,
              'outdated sidebar process replaced in the same pane')
        assert prop('beta:solo', '#{pane_pid}') == work_pid
        client = subprocess.Popen([*base, 'attach-session', '-t', 'alpha'], env=ENV,
                                  stdin=slave, stdout=slave, stderr=slave)
        side = open_tree()
        assert prop(main, '#{pane_id}') == p1, 'automatic opening stole focus'
        cell = int(prop(main, '#{window_cell_width}') or '8') or 8
        assert int(prop(side, '#{pane_width}')) == (450 + cell // 2) // cell
        rows = until(lambda: capture(side), lambda s: 'tail' in s and 'solo' in s, 'expanded tree')
        assert 'sleep' in rows and 'work' in rows and 'cat' not in rows, rows
        assert rows.splitlines() == [
            '    ▾ alpha', '[0] ├─▾ work',
            '    │ ├─' + prop(p0, '#{pane_index}') + ':sleep',
            '    │ └─' + prop(p1, '#{pane_index}') + ':tail',
            '[1] └─editor', '    ▾ beta', '[2] └─solo',
        ], rows
        until(lambda: highlighted(side), lambda row: row == '[0] ├─▾ work', 'tmux selection background')
        painted = tmux('capture-pane', '-ep', '-t', side)
        assert all(s in painted for s in ('38;2;171;205;239m', '38;2;86;120;154m',
                                           '38;5;208m', '48;2;21;22;23m')), repr(painted)
        tmux('set', '-g', 'window-status-style', 'fg=#123abc')
        tmux('send-keys', '-t', side, 'r')
        until(lambda: tmux('capture-pane', '-ep', '-t', side), lambda s: '38;2;18;58;188m' in s,
              'theme refresh without restarting the pane')

        # Window flags are still set when tmux's sound and message actions are off.
        # Emit real output from a detached session, outside the visible window.
        target = 'beta:solo'
        tmux('set', '-t', 'beta', 'bell-action', 'none', ';', 'set', '-t', 'beta', 'activity-action', 'none')
        tmux('set', '-w', '-t', target, 'monitor-bell', 'off', ';',
             'set', '-w', '-t', target, 'monitor-activity', 'off', ';',
             'set', '-w', '-t', target, 'window-status-bell-style', 'blink, fg=#ffad14,bg=#571024', ';',
             'set', '-w', '-t', target, 'window-status-activity-style', 'fg=#13aaff')

        def solo_alert(suffix, *colours, blink=False):
            def row():
                return next((line for line in tmux('capture-pane', '-ep', '-t', side).splitlines()
                             if 'solo' in line), '')
            text = '[2] └─solo' + suffix
            painted = until(row, lambda s: re.sub(r'\x1b\[[0-9;]*m', '', s).rstrip() == text, text)
            assert ('\x1b[5m' in painted) == blink, repr(painted)
            assert all(code in painted for code in colours), repr(painted)

        bell_colours = ('38;2;255;173;20m', '48;2;87;16;36m')
        with open(prop(target, '#{pane_tty}'), 'wb', buffering=0) as terminal:
            terminal.write(b'\x07alerts disabled')
            until(lambda: capture(target), lambda s: 'alerts disabled' in s, 'background output delivered')
            assert prop(target, '#{window_bell_flag}#{window_activity_flag}') == '00'
            solo_alert('')
            tmux('set', '-w', '-t', target, 'monitor-bell', 'on')
            terminal.write(b'\x07')
            solo_alert(' !', *bell_colours, blink=True)
            tmux('kill-session', '-C', '-t', 'beta')
            solo_alert('')
            tmux('set', '-w', '-t', target, 'monitor-activity', 'on')
            terminal.write(b'\rbackground activity')
            solo_alert(' #', '38;2;19;170;255m')
            terminal.write(b'\x07')
            solo_alert(' #!', *bell_colours, blink=True)
        tmux('set', '-w', '-t', target, 'monitor-activity', 'off', ';', 'kill-session', '-C', '-t', 'beta')
        solo_alert('')

        decorated = '\ue0b0 工作'
        tmux('rename-window', '-t', 'beta:solo', decorated)
        until(lambda: capture(side), lambda s: '[2] └─' + decorated in s.splitlines(), 'wide window label')
        tmux('rename-window', '-t', 'beta:' + decorated, 'x')
        until(lambda: capture(side), lambda s: '[2] └─x' in s.splitlines(), 'short label without stale cells')
        tmux('rename-window', '-t', 'beta:x', 'solo')
        # Repeatable pane navigation must release the arrow keys on entry, not
        # after repeat-time. The layout lock must not gate focus in either direction.
        tmux('bind-key', '-r', 'h', 'select-pane', '-L')
        tmux('bind-key', '-r', 'Left', 'select-pane', '-L')
        tmux('set', '-g', 'repeat-time', '5000')
        lock = 'sidebar-' + prop(side, '#{window_id}')
        tmux('wait-for', '-L', lock)
        try:
            start = time.monotonic()
            prefix(b'h')
            until(lambda: prop(main, '#{pane_id}'), lambda p: p == side, 'enter sidebar via repeatable binding')
            os.write(master, b'\x1b[D')
            until(lambda: capture(side), lambda s: '▸ work' in s, 'first Left folds the window')
            print(f'Focus to first visible navigation (PTY): {(time.monotonic() - start)*1000:.0f} ms')
            os.write(master, b'\x1b[C')
            until(lambda: capture(side), lambda s: 'tail' in s, 'unfold window')
            selected = highlighted(side)
            os.write(master, b'\x0a')
            until(lambda: highlighted(side), lambda row: row and row != selected, 'Ctrl-j moves down in the sidebar')
            os.write(master, b'\x0b')
            until(lambda: highlighted(side), lambda row: row == selected, 'Ctrl-k moves back up in the sidebar')
            for target in (p1, side, p1):
                prefix(b'o')
                until(lambda: prop(main, '#{pane_id}'), lambda p: p == target, 'focus without layout lock')
            os.write(master, b'\x08\x1b[D')
            until(lambda: capture(side), lambda s: '▸ work' in s, 'Ctrl-h and first Left reach the tree')
            assert prop(main, '#{pane_id}') == side
            os.write(master, b'\x1b[C\x0c')
            until(lambda: prop(main, '#{pane_id}'), lambda p: p == p1, 'Ctrl-l returns to the same pane')
            os.write(master, b'\x0b')
            until(lambda: prop(main, '#{pane_id}'), lambda p: p == p0, 'Ctrl-k selects upper tmux pane')
            os.write(master, b'\x0a')
            until(lambda: prop(main, '#{pane_id}'), lambda p: p == p1, 'Ctrl-j selects lower tmux pane')
        finally:
            tmux('wait-for', '-U', lock)

        # Leave a different session highlighted with the current session folded.
        # Renaming elsewhere must not move the cursor. Re-entering window 5 must.
        prefix(b'o')
        until(lambda: prop(main, '#{pane_id}'), lambda p: p == side, 'focus before window switch')
        choose(side, '▾ alpha', 'Left')
        until(lambda: highlighted(side), lambda row: row == '    ▸ alpha', 'fold selected session')
        choose(side, '▾ beta', None)
        tmux('rename-window', '-t', 'beta:solo', 'renamed')
        until(lambda: capture(side).splitlines(),
              lambda lines: lines == ['    ▸ alpha', '    ▾ beta', '[0] └─renamed'],
              'only windows in expanded sessions are numbered')
        assert highlighted(side) == '    ▾ beta', 'rename does not move the selection'
        tmux('rename-window', '-t', 'beta:renamed', 'solo')
        prefix(b'6')
        editor_side = until(lambda: tree('alpha:6'), bool, 'window 6 opened')
        until(lambda: highlighted(editor_side), lambda row: row == '[1] └─editor', 'window 6 highlighted')

        # cat has echo disabled. A complete line on screen proves the process,
        # not the tty line discipline, received the byte immediately after exit.
        # Never release the layout lock between sending the keys and checking.
        editor_lock = 'sidebar-' + prop(editor_pane, '#{window_id}')
        def type_after_exit(keys, word):
            tmux('wait-for', '-L', editor_lock)
            try:
                os.write(master, b'\x08')
                until(lambda: prop('alpha:6', '#{pane_id}'), lambda p: p == editor_side, 'enter editor sidebar')
                os.write(master, keys + word.encode() + b'\r')
                until(lambda: capture(editor_pane).splitlines(), lambda lines: word in lines, 'typed ' + word)
                assert prop('alpha:6', '#{pane_id}') == editor_pane
            finally:
                tmux('wait-for', '-U', editor_lock)
        type_after_exit(b'\x0c', 'generic')
        type_after_exit(b'\x11o', 'prefix')

        target_fmt = '#{session_id}:#{window_id}.#{pane_id}'
        editor_target = prop(editor_pane, target_fmt)
        solo_target = prop('beta:solo', target_fmt)

        def client_target():
            return tmux('list-clients', '-F', target_fmt)

        def focus_for_jump(pane):
            prefix(b'o')
            until(client_target, lambda t: t.endswith('.' + pane), 'focus sidebar before shortcut')

        def jump(key, target):
            os.write(master, key)
            until(client_target, lambda t: t == target, f'{key!r} switches to {target}')

        focus_for_jump(editor_side)
        choose(editor_side, '└─editor', None)
        until(lambda: highlighted(editor_side), lambda row: row == '[1] └─editor', 'start on editor')
        os.write(master, b'3j')
        until(lambda: highlighted(editor_side), lambda row: row == '    ▾ beta', 'digit 3 does not select a session')
        assert client_target().endswith('.' + editor_side), 'unused digit switched clients'
        jump(b'0', prop(p1, target_fmt))
        # Picking a multi-pane window zooms its work area. Restore it for the later zoom check.
        prefix(b'z')
        until(lambda: prop(p1, '#{@sidebar-view-pane}'), lambda pane: not pane, 'restore work area after shortcut')
        focus_for_jump(side)
        jump(b'2', solo_target)
        focus_for_jump(legacy)
        jump(b'1', editor_target)  # the hint is 1, not the window index 6
        os.write(master, b'3 stays in the work pane\r')
        until(lambda: capture(editor_pane).splitlines(), lambda lines: '3 stays in the work pane' in lines,
              'unprefixed digit reaches the focused application')

        editor_tree_pid = prop(editor_side, '#{pane_pid}')
        tmux('set', '-g', '@sidebar-shortcuts', 'off')
        reload_config()
        until(lambda: capture(editor_side).splitlines(), lambda lines: '└─editor' in lines,
              'reload hides hints without restarting the sidebar')
        assert prop(editor_side, '#{pane_pid}') == editor_tree_pid
        focus_for_jump(editor_side)
        choose(editor_side, '└─editor', None)
        until(lambda: highlighted(editor_side), lambda row: row == '└─editor', 'window row with hints off')
        os.write(master, b'3j')
        until(lambda: highlighted(editor_side), lambda row: row == '▾ beta', 'navigation with hints off')
        assert client_target().endswith('.' + editor_side), 'disabled shortcut switched clients'
        prefix(b'o')
        until(client_target, lambda t: t == editor_target, 'exit sidebar with hints off')

        tmux('set', '-g', '@sidebar-shortcuts', 'on')
        tmux('bind-key', '-n', 'M-n', 'switch-client', '-t', solo_target)
        reload_config()
        extra_windows = [
            tmux('new-window', '-dP', '-F', '#{window_id}', '-t', 'beta:', '-n', f'jump-{i:02}',
                 '/bin/sleep', '120')
            for i in range(1, 34)
        ]
        until(lambda: capture(editor_side).splitlines(),
              lambda lines: {'[M-a] ├─jump-08', '[M-o] ├─jump-21'}.issubset(lines),
              'skip Alt+n because tmux already handles it')
        focus_for_jump(editor_side)
        jump(b'\x1bn', solo_target)
        focus_for_jump(legacy)
        until(lambda: capture(legacy).splitlines(), lambda lines: '[M-a] ├─jump-08' in lines,
              'shortcut hints refresh when entering the other session')
        jump(b'\x1ba', prop(extra_windows[7], target_fmt))
        jump_side = until(lambda: tree(extra_windows[7]), bool, 'sidebar at Alt shortcut target')
        focus_for_jump(jump_side)
        tmux('send-keys', '-t', jump_side, '-N', '60', 'Down')
        until(lambda: capture(jump_side).splitlines(), lambda lines: '[/35] └─jump-33' in lines,
              'numeric shortcut beyond the Alt keys')
        jump(b'/35', prop(extra_windows[-1], target_fmt))
        focus_for_jump(until(lambda: tree(extra_windows[-1]), bool, 'sidebar at numeric shortcut target'))
        # A pending visit must not replace the next explicit choice.
        tmux('set', '-wF', '-t', extra_windows[-1], '@sidebar-visit-session', '#{session_id}')
        jump(b'1', editor_target)
        for window in extra_windows:
            tmux('kill-window', '-t', window)

        # Adapt only the stock Oh My Tmux binding. A different binding must
        # survive reload unchanged.
        tmux('bind-key', '-n', 'C-l', 'display-message', 'custom')
        custom_right = binding('root', 'C-l')
        reload_config()
        assert binding('root', 'C-l') == custom_right
        original = "send-keys C-l ; run-shell 'sleep 0.2' ; clear-history"
        tmux('bind-key', '-n', 'C-l', original)
        reload_config()
        os.write(master, b'history\r' * 40 + b'end-history\r')
        until(lambda: capture(editor_pane).splitlines(), lambda lines: 'end-history' in lines, 'scrollback ready')
        type_after_exit(b'\x0c', 'custom')
        assert int(prop(editor_pane, '#{history_size}')) > 0, 'tree exit cleared working history'
        tmux('set', '-p', '-t', editor_pane, '@pane-is-vim', '1')
        os.write(master, b'\x0ceditor-input\r')
        until(lambda: capture(editor_pane), lambda text: 'editor-input' in text, 'editor receives Ctrl-l and input')
        assert int(prop(editor_pane, '#{history_size}')) > 0, 'Ctrl-l cleared editor history'
        tmux('set', '-pu', '-t', editor_pane, '@pane-is-vim')
        os.write(master, b'\x0c')
        until(lambda: prop(editor_pane, '#{history_size}'), lambda n: n == '0', 'original clear-history outside tree')

        # Three work panes in one row. The stock Oh My Tmux binding must
        # navigate too, and prefix-o makes the rightmost pane the last pane.
        # Let any queued zoom restore finish between the two direction keys.
        # Visiting a singleton in the tree must not change the split layout.
        tmux('wait-for', '-L', editor_lock)
        try:
            middle = tmux('split-window', '-hP', '-F', '#{pane_id}', '-t', editor_pane, '/bin/sleep', '120')
            right = tmux('split-window', '-hP', '-F', '#{pane_id}', '-t', middle, '/bin/sleep', '120')
            os.write(master, b'\x08')
            until(lambda: prop('alpha:6', '#{pane_id}'), lambda p: p == middle, 'Ctrl-h selects the adjacent work pane')
        finally:
            tmux('wait-for', '-U', editor_lock)
        until(lambda: prop(editor_pane, '#{@sidebar-view-pane}'), lambda p: not p, 'layout settled after split')
        for keys, pane, label in (
            (b'\x0c', right, 'Ctrl-l selects the adjacent work pane'),
            (b'\x11o', editor_side, 'prefix-o still focuses the tree directly'),
            (b'\x0c', editor_pane, 'Ctrl-l selects the pane beside the tree, not the last pane'),
            (b'\x08', editor_side, 'Ctrl-h enters the tree from its neighbour'),
            (b'\x0c', editor_pane, 'Ctrl-l leaves the tree for its neighbour'),
        ):
            os.write(master, keys)
            until(lambda: prop('alpha:6', '#{pane_id}'), lambda p: p == pane, label)
        tmux('kill-pane', '-t', right, ';', 'kill-pane', '-t', middle)

        # Reload in the same layout. Auto must find a user's plain pane binding
        # even though the previous load installed the fallback Ctrl-j.
        tmux('bind-key', '-n', 'F3', 'select-pane', '-D')
        tmux('bind-key', 'g', 'set-option', '-g', '@test-old-focus', 'fired')
        native_down = binding('root', 'F3')
        custom_focus = binding('prefix', 'g')
        tmux('set', '-g', '@sidebar-key-focus', 'g')
        reload_config()
        assert binding('prefix', 'o') == stock_focus, 'remap did not restore native focus'
        assert (tmux('show', '-gv', 'prefix'), tmux('show', '-gv', 'prefix2')) == ('C-q', 'C-a')
        os.write(master, b'\x01g')  # alternate prefix, same prefix table
        until(lambda: prop('alpha:6', '#{pane_id}'), lambda p: p == editor_side, 'remapped prefix focus')
        rows = until(lambda: capture(editor_side).splitlines(), lambda lines: len(lines) >= 2, 'rows before F3')
        tmux('send-keys', '-t', editor_side, '-N', '20', 'Up')
        until(lambda: highlighted(editor_side), lambda row: row == rows[0], 'first row before F3')
        os.write(master, b'\x1bOR')  # xterm F3, no prefix
        until(lambda: highlighted(editor_side), lambda row: row == rows[1], 'detected F3 moves down one row')
        assert prop('alpha:6', '#{pane_id}') == editor_side

        tmux('set', '-g', '@sidebar-key-down', 'J', ';', 'set', '-g', '@sidebar-key-focus', 'off')
        reload_config()
        assert binding('root', 'F3') == native_down, 'remap did not restore select-pane -D'
        assert binding('prefix', 'g') == custom_focus, 'off did not restore user binding'
        prefix(b'g')
        until(lambda: prop(editor_side, '#{@test-old-focus}'), lambda v: v == 'fired', 'restored prefix action')
        os.write(master, b'\x0c')
        until(lambda: prop('alpha:6', '#{pane_id}'), lambda p: p == editor_pane, 'leave tree after remap')

        # With no pane below cat, the literal J must reach the application.
        # With the editor marker it must instead terminate the line (Ctrl-j).
        os.write(master, b'\redge-J-input\r')
        until(lambda: capture(editor_pane).splitlines(), lambda lines: 'edge-J-input' in lines, 'literal edge key')
        tmux('set', '-p', '-t', editor_pane, '@pane-is-vim', '1')
        os.write(master, b'editor-downJ')
        until(lambda: capture(editor_pane).splitlines(), lambda lines: 'editor-down' in lines, 'logical editor key')
        tmux('set', '-g', '@sidebar-key-down', 'off')
        reload_config()
        os.write(master, b'off-J-input\r')
        until(lambda: capture(editor_pane).splitlines(), lambda lines: 'off-J-input' in lines, 'disabled root key')
        tmux('set', '-pu', '-t', editor_pane, '@pane-is-vim')
        tmux('unbind-key', '-n', 'F3')
        tmux('set', '-gu', '@sidebar-key-focus', ';', 'set', '-gu', '@sidebar-key-down')
        reload_config()

        prefix(b'5')
        until(lambda: tmux('list-clients', '-F', '#{window_index}'), lambda n: n == '5', 'return to window 5')
        until(lambda: highlighted(side), lambda row: row == '[0] ├─▾ work', 'window 5 highlighted after return')
        prefix(b'o')
        until(lambda: prop(main, '#{pane_id}'), lambda p: p == p1, 'return to work after window switch')
        geom = '#{pane_left},#{pane_top},#{pane_width},#{pane_height}'
        tree_geometry, work_geometry = prop(side, geom), prop(p1, geom)
        prefix(b'z')
        until(lambda: prop(p1, '#{pane_height}'), lambda h: int(h) > int(work_geometry.split(',')[3]), 'zoom work area')
        assert prop(side, geom) == tree_geometry and prop(main, '#{window_zoomed_flag}') == '0'
        prefix(b'o')
        until(lambda: prop(main, '#{pane_id}'), lambda p: p == side, 'tree focused during zoom')
        prefix(b'z')
        # The next binding is a barrier for the preceding key on the same client.
        tmux('bind-key', 'b', 'set-option', '-w', '@test-barrier', '1')
        prefix(b'b')
        until(lambda: prop(main, '#{@test-barrier}'), lambda v: v == '1', 'processed tree zoom key')
        assert prop(main, '#{pane_id} #{@sidebar-view-pane} #{window_zoomed_flag}') == f'{side} {p1} 0'
        assert prop(side, geom) == tree_geometry
        os.write(master, b'\x0c')
        until(lambda: prop(main, '#{pane_id}'), lambda p: p == p1, 'Ctrl-l returns to the zoomed work pane')
        prefix(b'z')
        until(lambda: prop(p1, geom), lambda v: v == work_geometry, 'restore work area')
        assert prop(side, geom) == tree_geometry

        # A selected work pane can be floating in the zoomed view. Split the
        # original work area, not the overlay, with four existing work panes.
        extra = [tmux('split-window', '-dhP', '-F', '#{pane_id}', '-t', p0, '/bin/sleep', '120')
                 for _ in range(2)]
        unaffected = {p: prop(p, geom) for p in (side, p0, *extra)}
        for key in (b'-', b'_', b'"', b'%'):
            tmux('select-pane', '-t', p1)
            x, y, w, h = map(int, prop(p1, geom).split(','))
            prefix(b'o')
            until(lambda: prop(main, '#{pane_id}'), lambda p: p == side, 'focus tree before split')
            choose(side, 'tail')
            until(lambda: prop(main, '#{pane_id} #{@sidebar-view-pane}'),
                  lambda state: state == f'{p1} {p1}', 'select zoomed work pane before split')
            prefix(key)
            created = until(lambda: prop(main, '#{pane_id}'),
                            lambda p: p and p != p1 and p not in unaffected, 'create split ' + repr(key))
            assert not prop(main, '#{@sidebar-view-pane}')
            assert prop(created, '#{pane_floating_flag}') == '0'
            a, b, c, d = map(int, prop(p1, geom).split(','))
            new_geom = tuple(map(int, prop(created, geom).split(',')))
            if key in (b'-', b'"'):
                assert (a, b, c) == (x, y, w) and d < h
                assert new_geom == (x, y + d + 1, w, h - d - 1), new_geom
            else:
                assert (a, b, d) == (x, y, h) and c < w
                assert new_geom == (x + c + 1, y, w - c - 1, h), new_geom
            assert {p: prop(p, geom) for p in unaffected} == unaffected
            tmux('kill-pane', '-t', created)
        for pane in extra:
            tmux('kill-pane', '-t', pane)
        tmux('select-pane', '-t', p1)
        pids = [prop(p, '#{pane_pid}') for p in (p0, p1)]
        for pane, name in ((p0, 'sleep'), (p1, 'tail')):
            prefix(b'o')
            until(lambda: prop(main, '#{pane_id}'), lambda p: p == side, 'focused tree')
            choose(side, name)
            until(lambda: prop(main, '#{pane_id}'), lambda p: p == pane, 'focus ' + name)
            left, right, top, bottom = map(int, prop(pane, '#{pane_left} #{pane_right} #{pane_top} #{pane_bottom}').split())
            edge = int(prop(side, '#{pane_right}'))
            w, h = map(int, prop(side, '#{window_width} #{window_height}').split())
            assert edge < left <= edge + 3 and right >= w - 2 and top <= 1 and bottom >= h - 2, (edge, left, right, top, bottom, w, h)
        assert [prop(p, '#{pane_pid}') for p in (p0, p1)] == pids
        prefix(b'e')
        until(lambda: prop(main, '#{window_panes}'), lambda s: s == '2', 'restore tiled panes')
        assert all(prop(p, '#{pane_floating_flag}') == '0' for p in (p0, p1))
        assert int(prop(p0, '#{pane_height}')) < int(prop(p0, '#{window_height}'))
        all_trees = lambda: tmux('list-panes', '-a', '-f', '#{@sidebar-tree}', '-F', '#{pane_id}')
        until(all_trees, lambda ids: not ids, 'server hide includes other sessions')
        hidden_win = tmux('new-window', '-P', '-F', '#{window_id}', '-t', 'alpha:', '-n', 'hidden')
        reload_config()
        assert not all_trees(), 'reload or new window reopened a globally hidden sidebar'
        tmux('kill-window', '-t', hidden_win)
        tmux('select-window', '-t', main)
        prefix(b'z')
        until(lambda: prop(main, '#{window_zoomed_flag}'), lambda v: v == '1', 'native zoom without tree')
        prefix(b'z')
        until(lambda: prop(main, '#{window_zoomed_flag}'), lambda v: v == '0', 'native unzoom')

        # Manual open is server-wide even with auto-open disabled. Do not visit
        # these targets: an on-visit hook would mask a lazy or partial reopen.
        other_windows = ('alpha:editor', 'beta:solo')
        other_focus = [prop(w, '#{pane_id}') for w in other_windows]
        tmux('set', '-g', '@sidebar-auto', 'off')
        for windows, panes in [('on', 'off'), ('off', 'on')]:
            tmux('set', '-g', '@sidebar-expand-windows', windows, ';', 'set', '-g', '@sidebar-expand-panes', panes)
            prefix(b'e' if windows == 'on' else b'o')
            side = open_tree()
            for w, active in zip(other_windows, other_focus):
                until(lambda: tree(w), bool, 'server-wide open in ' + w)
                assert prop(w, '#{pane_id}') == active, 'remote open stole focus in ' + w
            assert prop(main, '#{pane_id}') == side
            rows = until(lambda: capture(side), lambda s: 'alpha' in s and 'beta' in s, 'collapsed tree')
            assert all((name in rows) == (windows == 'on') for name in ('work', 'editor', 'solo')), rows
            assert 'tail' not in rows, rows
            if windows == 'off':
                tmux('send-keys', '-t', side, '-N', '20', 'Up')
                tmux('send-keys', '-t', side, 'Right')
                until(lambda: capture(side), lambda s: 'work' in s and 'tail' in s, 'independent pane expansion')
            prefix(b'e')
            until(tree, lambda s: not s, 'manual hide')
            until(all_trees, lambda ids: not ids, 'server-wide close after manual open')

        tmux('set', '-g', '@sidebar-auto', 'on')
        tmux('set', '-g', '@sidebar-expand-windows', 'on')
        prefix(b'o')
        side = open_tree()
        choose(side, 'solo')
        until(lambda: tmux('list-clients', '-F', '#{session_name}'), lambda s: s == 'beta', 'cross-session selection')
        tmux('set', '-g', '@sidebar-visibility-scope', 'window')
        prefix(b'e')
        until(lambda: tree('beta:solo'), lambda p: not p, 'per-window hide')
        assert tree(main), 'per-window hide affected another session'
        prefix(b'o')
        until(lambda: tree('beta:solo'), bool, 'manual reopen in window mode')
        prefix(b'o')
        until(lambda: prop('beta:solo', '#{@sidebar-tree}'), lambda s: not s, 'return from reopened tree')
        assert tree('beta:solo') and not prop('beta:solo', '#{@sidebar-tree}')
        side = tree('beta:solo')
        beta_win = prop(side, '#{window_id}')
        work_pane = prop(beta_win, '#{pane_id}')
        # A single tmux shell-command may leave sh in the foreground on Linux.
        # The source of the name matters, not the executable reported by the OS.
        work_tab = 'tab:' + prop(work_pane, '#{pane_current_command}')
        assert work_tab != 'tab:' + prop(side, '#{pane_current_command}')
        tmux('select-pane', '-t', work_pane, '-T', 'work-title')
        tmux('set-option', '-w', '-t', beta_win, 'automatic-rename-format', 'tab:#{pane_current_command}')
        tmux('source-file', str(ROOT / 'sidebar.conf'))
        tmux('set-option', '-w', '-t', beta_win, 'automatic-rename', 'on')
        prefix(b'o')
        until(lambda: prop(beta_win, '#{pane_id}'), lambda p: p == side, 'sidebar focused in beta')
        until(lambda: prop(side, '#{pane_title}'), lambda title: title == 'work-title', 'work title while browsing')
        until(lambda: capture(side), lambda s: '[2] └─' + work_tab in s.splitlines(), 'singleton uses work tab name')
        assert prop(side, '#{E:automatic-rename-format}') == work_tab

        for session, label in [('alpha', '▾ alpha'), ('beta', '└─' + work_tab)]:
            old = set(tmux('list-windows', '-t', session, '-F', '#{window_id}').splitlines())
            choose(side, label, None)
            until(lambda: highlighted(side), lambda row: row and row.endswith(label), 'exact row before n')
            os.write(master, b'n')
            until(lambda: tmux('list-clients', '-F', '#{session_name}'), lambda s: s == session, 'n switches session')
            win = tmux('list-clients', '-F', '#{window_id}')
            assert win not in old
            assert set(tmux('list-windows', '-t', session, '-F', '#{window_id}').splitlines()) == old | {win}
            side = until(lambda: tree(win), bool, 'new window opened')
            assert not prop(win, '#{@sidebar-tree}')
            prefix(b'o')
            until(lambda: prop(win, '#{pane_id}'), lambda p: p == side, 'focus new sidebar')
        def prompt():
            start = len(output)
            os.write(master, b'N')
            until(lambda: b'Session name:' in output[start:], bool, 'session name prompt')
        before = tmux('list-sessions', '-F', '#{session_id}')
        prompt()
        os.write(master, b'\x03')
        prompt()
        assert tmux('list-sessions', '-F', '#{session_id}') == before
        name = "team's #{host}"
        os.write(master, name.encode() + b'\r')
        until(lambda: tmux('list-clients', '-F', '#{session_name}'), lambda s: s == name, 'new named session selected')
        current = tmux('list-clients', '-F', '#{window_id}')
        side = until(lambda: tree(current), bool, 'new session sidebar')
        prefix(b'o')
        until(lambda: prop(current, '#{pane_id}'), lambda p: p == side, 'focus sidebar for closing')
        def confirm_close(label, kind, obj, answer):
            choose(side, label, None)
            until(lambda: highlighted(side), lambda row: row and row.endswith(label), 'selected ' + label)
            pos = len(output)
            prefix(b'x')
            prompt = f'Close {kind} {obj}'.encode()
            until(lambda: prompt in output[pos:], bool, 'confirmation for ' + obj)
            os.write(master, answer)
        editor = prop('alpha:editor', '#{window_id}')
        confirm_close('editor', 'window', editor, b'n')
        assert prop('alpha:editor', '#{window_id}') == editor
        confirm_close('editor', 'window', editor, b'y')
        until(lambda: tmux('list-windows', '-t', 'alpha', '-F', '#{window_id}').splitlines(), lambda ids: editor not in ids, 'only selected window closed')
        until(lambda: capture(side), lambda screen: 'editor' not in screen, 'closed window removed from sidebar')
        beta = prop(beta_win, '#{session_id}')
        confirm_close('▾ beta', 'session', beta, b'y')
        until(lambda: tmux('list-sessions', '-F', '#{session_id}').splitlines(), lambda ids: beta not in ids, 'selected session closed')
        assert tree(current) == side and prop(current, '#{session_name}') == name

        # Closing the only work pane must close its session and detach the TTY.
        # Reattach to a different window, then visit the surviving sidebar
        # with more columns and a different cell size.
        session = prop(current, '#{session_id}')
        other = tmux('new-window', '-dP', '-F', '#{window_id}', '-t', session + ':')
        work = next(p for p in tmux('list-panes', '-t', current, '-F', '#{pane_id}').splitlines() if p != side)
        tmux('select-pane', '-t', work)
        tmux('set', '-w', '-t', current, 'aggressive-resize', 'on')
        tmux('set', '-g', 'detach-on-destroy', 'on')
        closing, last = tmux('new-session', '-dP', '-F', '#{session_id} #{pane_id}',
                             '-s', 'closing', '/bin/sh').split()
        tmux('switch-client', '-t', closing)
        until(lambda: tree(closing), bool, 'sidebar in closing session')
        tmux('send-keys', '-t', last, 'exit', 'Enter')
        assert client.wait(timeout=3) == 0
        assert closing not in tmux('list-sessions', '-F', '#{session_id}').splitlines()

        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 32, 155, 1550, 512))
        client = subprocess.Popen([*base, 'attach-session', '-t', session + ':' + other], env=ENV,
                                  stdin=slave, stdout=slave, stderr=slave)
        until(lambda: tmux('list-clients', '-F', '#{window_id}'), lambda w: w == other, 'reattach in another window')
        tmux('select-window', '-t', session + ':' + current)

        def sidebar_fits(columns):
            until(lambda: prop(side, '#{window_width} #{pane_width}'),
                  lambda size: size == f'{columns} 45',
                  'sidebar width in the resized window')

        sidebar_fits(155)
        assert tree(current) == side and prop(current, '#{pane_id}') == work

        # Native zoom defers the width adjustment until the tiled layout is visible.
        tmux('resize-pane', '-Z', '-t', work, ';', 'resize-window', '-x', '120', '-t', current)
        until(lambda: prop(current, '#{window_width} #{window_zoomed_flag}'),
              lambda s: s == '120 1', 'window resizes without losing native zoom')
        tmux('resize-pane', '-Z', '-t', work)
        sidebar_fits(120)

        # Enter a detached, narrower session with an existing sidebar and two
        # work panes. The first frame must already use the new terminal geometry.
        preview, win, behind = tmux('new-session', '-dP', '-F', '#{session_id} #{window_id} #{pane_id}',
                                    '-x', '80', '-y', '24', '-s', 'preview', '-n', 'display',
                                    '/bin/sh', '-c', 'printf "UNDER_PREVIEW\\n"; exec /bin/sleep 120').split()
        front = tmux('split-window', '-hP', '-F', '#{pane_id}', '-t', win,
                     '/bin/sh', '-c', 'printf "FRONT_PREVIEW\\n"; exec /bin/sleep 120')
        tmux('set', '-t', preview, 'status', '2')
        tmux('set', '-w', '-t', win, 'pane-border-status', 'top')
        tmux('set', '-w', '-t', win, 'pane-scrollbars', 'on')
        subprocess.run(['sh', str(ROOT / 'sidebar.sh'), 'auto', socket, win], env=ENV, check=True, timeout=4)
        preview_side = until(lambda: tree(win), bool, 'sidebar ready in detached session')
        choose(preview_side, '▾ alpha', None)
        until(lambda: highlighted(preview_side), lambda row: row == '    ▾ alpha', 'old cursor in the detached tree')
        tmux('set-hook', '-g', 'client-session-changed[smoke]',
             "set-option -gF @test-enter-layout '#{window_layout}' ; "
             f"capture-pane -e -b sidebar-entry -t {preview_side}")
        prefix(b'o')
        until(lambda: prop(current, '#{pane_id}'), lambda p: p == side, 'focus tree for preview')
        start = len(output)
        choose(side, '▾ preview')
        until(client_target, lambda target: target == f'{preview}:{win}.{front}', 'switch to preview session')
        selected = selected_row(tmux('show-buffer', '-b', 'sidebar-entry'))
        assert selected and selected.endswith('▾ display'), ('first frame exposed the detached tree cursor', selected)
        until(lambda: b'FRONT_PREVIEW' in output[start:], bool, 'front pane shown in the PTY')
        assert b'UNDER_PREVIEW' not in output[start:], 'the PTY displayed the covered pane'

        def layout_geometry(layout):
            root = json.loads(layout)['L']
            panes = {p['I']: tuple(p[k] for k in ('x', 'y', 'w', 'h')) for p in root['c']}
            return root['w'], root['h'], panes[preview_side], panes[behind], panes[front]

        assert layout_geometry(tmux('show', '-gv', '@test-enter-layout')) == (
            155, 30, (0, 0, 45, 30), (46, 0, 109, 30), (46, 1, 108, 28),
        ), 'entering the session drew the layout at its old size'

        # A geometry update must fit the divider and overlay together. No
        # layout with the corrected divider may still show the old work area.
        tmux('set-hook', '-g', 'window-layout-changed[smoke]',
             "set-option -agF @test-fit-layout '#{window_layout}|'")
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 37, 180, 2160, 592))
        client.send_signal(signal.SIGWINCH)
        expected = (180, 35, (0, 0, 38, 35), (39, 0, 141, 35), (39, 1, 140, 33))
        until(lambda: layout_geometry(prop(win, '#{window_layout}')), lambda value: value == expected,
              'tree and work area fitted to the resized terminal')
        updates = [layout_geometry(layout) for layout in tmux('show', '-gv', '@test-fit-layout').split('|') if layout]
        assert [layout for layout in updates if layout[2][2] == 38] == [expected]
        assert client_target() == f'{preview}:{win}.{front}'

        # Navigation still works if an old or stopped viewer cannot paint.
        tmux('switch-client', '-t', f'{session}:{current}.{work}')
        focus_for_jump(side)
        preview_pid = int(prop(preview_side, '#{pane_pid}'))
        os.kill(preview_pid, signal.SIGSTOP)
        try:
            choose(side, '▾ preview')
            until(client_target, lambda target: target == f'{preview}:{win}.{front}',
                  'switch without waiting indefinitely for a stopped sidebar')
        finally:
            os.kill(preview_pid, signal.SIGCONT)
        print('PASS: sidebar navigation and shortcuts, singleton tab name, n creates window, N cancels or creates named session')
    finally:
        subprocess.run([*base, 'kill-server'], env=ENV, stderr=subprocess.DEVNULL)
        if client:
            client.wait(timeout=3)
        os.close(slave)
        os.close(master)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir='/tmp') as directory:
        smoke(directory + '/tmux.sock')
