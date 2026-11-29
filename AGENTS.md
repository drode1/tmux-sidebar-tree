# Working on tmux-sidebar-tree

- Target tmux 3.8 on Linux and macOS. `tree.c` is the C11 ncurses viewer. `sidebar.tmux` builds it with `make` and loads `sidebar.conf` into the caller's tmux server.
- Put plugin defaults and hooks in `sidebar.conf`, key registration in `keys.sh`, window and session actions in `sidebar.sh`, and layout changes in `view.sh`. Keep the user's config limited to public `@sidebar-*` options and the plugin entry point. Pass the socket to every tmux subprocess.
- Treat the tree as a control pane, not a work pane. Exclude it from pane counts and window labels. Use tmux IDs for action targets, not display names or row numbers.
- Run `make && python3 tests/smoke.py` for behavior changes. The test starts a separate tmux server and drives an attached PTY. Do not point it at a user's server. Assert on the actual work pane when checking titles or command names: the foreground process can differ across platforms.
- Keep `README.md` and `README_ru.md` in sync when changing public options or key behavior. Record release changes in `CHANGELOG.md`.
- Push to the Forgejo origin. GitHub is a mirror. Use the repository's configured Git author and committer, not the mirror account. Release tags use `X.Y.Z` and must match `VERSION` at the tagged commit. `.github/workflows/ci.yml` tests that commit before publishing the release.
