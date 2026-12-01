# tmux-sidebar-tree

**English** | [Русский](README_ru.md)

Browse tmux sessions, windows and panes in a sidebar. Moving through the tree does not switch panes. Press `Enter` to show the selected pane to the right of the tree. It is the original pane: its shell and other running processes keep their state. The plugin leaves `prefix w` (tmux's `choose-tree` by default) unchanged.

## Install

You need tmux 3.8, Git, GNU Make, a C11 compiler, ncurses development headers and libraries (`ncursesw` on Linux), and Perl with `JSON::PP`.

Clone the release into a directory named `tmux-sidebar-tree`:

```sh
mkdir -p "$HOME/.config/tmux/plugins"
git clone --branch 0.1.16 https://github.com/drode1/tmux-sidebar-tree.git \
  "$HOME/.config/tmux/plugins/tmux-sidebar-tree"
```

Add this block to your tmux configuration, for example `~/.tmux.conf`. The options show the defaults. Put any overrides **before** `run-shell`. The socket argument tells the plugin which tmux server to configure.

```tmux
set -g @sidebar-auto on
set -g @sidebar-visibility-scope server
set -g @sidebar-width-px 450
set -g @sidebar-expand-windows on
set -g @sidebar-expand-panes on
set -g @sidebar-shortcuts on
run-shell 'sh "$HOME/.config/tmux/plugins/tmux-sidebar-tree/sidebar.tmux" #{q:socket_path}'
```

Reload from a shell inside tmux. Use the path to the configuration file you edited:

```sh
tmux source-file ~/.tmux.conf
```

The first load builds `sidebar-tree` locally. Later loads rebuild it only when needed. If the executable changes, reloading replaces the running sidebar processes in place. Work panes and the tmux server stay running.

## Options

| Option | Default | Effect |
| --- | --- | --- |
| `@sidebar-auto` | `on` | Open the sidebar when you enter a window without taking focus, unless it was hidden manually. Set to `off` for manual opening. |
| `@sidebar-visibility-scope` | `server` | Toggling the tree changes its visibility in every existing window, including detached sessions. Focusing a hidden tree also opens it everywhere. Manual opening works with auto-open off and takes focus only in the invoking window. Set to `window` for independent visibility. |
| `@sidebar-width-px` | `450` | Width in pixels, excluding the divider. The plugin rounds to whole columns and uses 8 px per column if tmux has no cell size. |
| `@sidebar-expand-windows` | `on` | Expand each session to show its windows. |
| `@sidebar-expand-panes` | `on` | Expand each window to show its panes. This also applies when you expand a session manually. |
| `@sidebar-shortcuts` | `on` | Show and enable direct shortcuts for session and window rows. Set to `off` and reload the configuration to hide and disable them. |

The expansion options set the initial state. After changing them, reload the configuration and reopen the tree. A window with one work pane has no pane rows: select the window itself. A window with two or more work panes lists them as children. The sidebar does not count as a work pane.

The sidebar follows your tmux theme. The selected row uses `tree-mode-selection-style`, the background and branch lines use `tree-mode-border-style`, and window labels use the foreground of `window-status-style`. Sessions and panes use `themegreen` and `themelightgrey` from the active palette. Press `r` in the tree to apply a theme change.

Window rows show tmux's pending bell (`!`) and activity (`#`) flags within a second. The flags follow `monitor-bell` and `monitor-activity` and clear when tmux clears them. The rows use `window-status-bell-style` and `window-status-activity-style`, including `blink` on terminals that support it. The sidebar leaves tmux's sound and message settings unchanged.

## Keys

For a `prefix` binding, press your tmux prefix (normally `Ctrl-b`), release it, then press the key. The plugin does not change `prefix` or `prefix2`. A `root` binding needs no prefix.

| Option | tmux table | Fallback key | Action |
| --- | --- | --- | --- |
| `@sidebar-key-toggle` | `prefix` | `e` | Show or hide the tree. Hiding it restores the work pane layout. |
| `@sidebar-key-focus` | `prefix` | `o` | Switch focus between the tree and a work pane. Open the tree if hidden. |
| `@sidebar-key-close` | `prefix` | `x` | Ask before closing the selected tree item or the focused work pane. Press `y` to confirm. |
| `@sidebar-key-zoom` | `prefix` | `z` | Zoom or restore the focused work pane beside the tree. Without the sidebar, use normal tmux zoom. |
| `@sidebar-key-left` | `root` | `C-h` | Move to the adjacent pane on the left, including the tree. |
| `@sidebar-key-down` | `root` | `C-j` | Move down one tree row or to the pane below. |
| `@sidebar-key-up` | `root` | `C-k` | Move up one tree row or to the pane above. |
| `@sidebar-key-right` | `root` | `C-l` | Move to the adjacent pane on the right. From the tree, return to the visible work pane if it is zoomed. |

All eight options default to `auto`. The plugin first looks for a simple, compatible tmux command already bound in the same table. If it finds none, it tries the fallback key shown above. If that key has an unrelated binding, the plugin leaves it alone and does not bind the action.

Set an option to `off` to disable that plugin binding, or to a tmux key name to assign it explicitly, even if it is already in use. When you change or disable the key and reload, the plugin restores the previous binding unless you have replaced the plugin binding yourself.

For example, place these lines before `run-shell` and reload. Press your prefix followed by `F2` to focus the tree. Press `M-j` (Alt+j) without a prefix to move down. The plugin no longer handles the close key.

```tmux
set -g @sidebar-key-focus F2
set -g @sidebar-key-down M-j
set -g @sidebar-key-close off
```

In Neovim the four directions send `C-h`, `C-j`, `C-k` and `C-l`, respectively, even if you choose different tmux keys. This lets smart-splits handle editor navigation first. In other applications, if no navigation action applies at an edge, the application receives the key you actually pressed. The stock Oh My Tmux `C-l` still clears scrollback at the right edge outside Neovim.

From a zoomed work pane, standard tmux split keys (`"` and `%`) and Oh My Tmux split keys (`-` and `_`) restore the work layout before splitting. The new pane opens in the requested direction without rearranging the other panes.

The tree viewer itself handles the following keys when focused. These are not tmux bindings: the eight options above do not remap them.

| Keys | Action |
| --- | --- |
| `↑` / `↓` or `k` / `j` | Move the highlight without switching panes. |
| `→` or `l` | Expand a branch or move to its first child. |
| `←` or `h` | Collapse a branch or move to its parent. |
| `Enter` | Switch to the highlighted target. |
| Shown shortcut, such as `[2]` or `[M-a]` | Switch directly to that session or window without pressing `Enter`. |
| `n` | On a session or window row, create a window in that session and switch to it. |
| `N` | Create a named session and switch to it. `Enter` confirms the name, `Ctrl-c` cancels. |
| `r` | Refresh the tree. |

Shortcuts work only while the sidebar has focus and need no tmux prefix. Press `0` through `9` for the first ten session or window rows in tree order, then `Alt+a` through `Alt+z`. The sidebar skips Alt keys that tmux already handles without a prefix. For a hint such as `[/36]`, press `/` and the digits shown. Rows inside collapsed sessions and individual pane rows do not count. The hints are not tmux window indexes.

## Releases

Forgejo and the [GitHub mirror](https://github.com/drode1/tmux-sidebar-tree/releases) publish releases after CI passes. A tag must be `X.Y.Z` and match `VERSION` at the tagged commit. A push to `main` also restores missing Forgejo releases for version tags in that branch's history. Existing releases and tags are left unchanged.

## License

[MIT](LICENSE).
