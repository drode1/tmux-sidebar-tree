# tmux-sidebar-tree

**English** | [Русский](README_ru.md)

Browse tmux sessions, windows and panes in a sidebar. Moving through the tree does not switch panes. Press `Enter` to show the selected pane to the right of the tree. It is the original pane: its shell and other running processes keep their state. The plugin leaves `prefix w` (tmux's `choose-tree` by default) unchanged.

## Install

You need tmux 3.8, Git, GNU Make, a C11 compiler, ncurses development headers and libraries (`ncursesw` on Linux), and Perl with `JSON::PP`.

Clone the release into a directory named `tmux-sidebar-tree`:

```sh
mkdir -p "$HOME/.config/tmux/plugins"
git clone --branch 0.1.7 https://github.com/drode1/-tmux-sidebar-tree.git \
  "$HOME/.config/tmux/plugins/tmux-sidebar-tree"
```

Add this block to your tmux configuration, for example `~/.tmux.conf`. The options show the defaults. Put any overrides **before** `run-shell`. The socket argument tells the plugin which tmux server to configure.

```tmux
set -g @sidebar-auto on
set -g @sidebar-visibility-scope server
set -g @sidebar-width-px 450
set -g @sidebar-expand-windows on
set -g @sidebar-expand-panes on
run-shell 'sh "$HOME/.config/tmux/plugins/tmux-sidebar-tree/sidebar.tmux" #{q:socket_path}'
```

Reload from a shell inside tmux. Use the path to the configuration file you edited:

```sh
tmux source-file ~/.tmux.conf
```

The first load builds `sidebar-tree` locally. Later loads run `make` again, which rebuilds the binary only when needed. You do not need to restart the tmux server. Press `prefix o` to focus the tree.

## Options

| Option | Default | Effect |
| --- | --- | --- |
| `@sidebar-auto` | `on` | Open the sidebar when you enter a window without taking focus, unless it was hidden manually. Set to `off` for manual opening. |
| `@sidebar-visibility-scope` | `server` | `prefix e` opens or hides the tree in every existing window, including detached sessions. `prefix o` also opens it everywhere if hidden. Manual opening works with auto-open off and takes focus only in the invoking window. Set to `window` for independent visibility. |
| `@sidebar-width-px` | `450` | Width in pixels, excluding the divider. The plugin rounds to whole columns and uses 8 px per column if tmux has no cell size. |
| `@sidebar-expand-windows` | `on` | Expand each session to show its windows. |
| `@sidebar-expand-panes` | `on` | Expand each window to show its panes. This also applies when you expand a session manually. |

The expansion options set the initial state. After changing them, reload the configuration and reopen the tree. A window with one work pane has no pane rows: select the window itself. A window with two or more work panes lists them as children. The sidebar does not count as a work pane.

The sidebar follows your tmux theme. The selected row uses `tree-mode-selection-style`, the background and branch lines use `tree-mode-border-style`, and window labels use the foreground of `window-status-style`. Sessions and panes use `themegreen` and `themelightgrey` from the active palette. Press `r` in the tree to apply a theme change.

## Keys

`prefix` means your tmux prefix (default: `Ctrl-b`).

| Keys | Action |
| --- | --- |
| `prefix e` | Toggle the tree. Hiding it restores the work pane layout. |
| `prefix o` | Switch focus between the tree and a work pane. Open the tree if hidden. |
| `Ctrl-h` in a work pane | In Neovim, use the editor's left-split mapping first. With tmux-aware navigation, the left edge leads to the adjacent tmux pane. In other applications, focus the open tree. If hidden, pass `Ctrl-h` through. `prefix o` focuses the tree directly. Existing `root` bindings take precedence. |
| `Ctrl-j` / `Ctrl-k` | Move down or up: select a row in the tree, let Neovim handle its splits, or select the adjacent tmux pane. With no pane in that direction, the application receives the key. |
| `prefix z` | Zoom or restore the focused work pane beside the tree. Does nothing in the tree. Without the sidebar, uses tmux's normal zoom. |
| `prefix x` | In the tree, ask before closing the selected session, window or pane. Press `y` to confirm. In a work pane, ask before killing that pane. |

With the tree focused, use these keys without a prefix:

| Keys | Action |
| --- | --- |
| `↑` / `↓` or `k` / `j` | Move the highlight without switching panes. |
| `→` or `l` | Expand a branch or move to its first child. |
| `←` or `h` | Collapse a branch or move to its parent. |
| `Enter` | Switch to the highlighted target. |
| `Ctrl-l` | Return to the work pane. The plugin preserves custom root bindings and `Any`. It recognizes the stock Oh My Tmux `Ctrl-l`: in Neovim the key goes to the editor, elsewhere the original scrollback-clearing action remains. |
| `n` | On a session or window row, create a window in that session and switch to it. |
| `N` | Create a named session and switch to it. `Enter` confirms the name, `Ctrl-c` cancels. |
| `r` | Refresh the tree. |

## Releases

Forgejo and the [GitHub mirror](https://github.com/drode1/-tmux-sidebar-tree/releases) publish releases after CI passes. A tag must be `X.Y.Z` and match `VERSION` at the tagged commit. A push to `main` also restores missing Forgejo releases for version tags in that branch's history. Existing releases and tags are left unchanged.

## License

[MIT](LICENSE).
