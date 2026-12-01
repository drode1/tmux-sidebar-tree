#ifdef __APPLE__
#define _DARWIN_C_SOURCE 1
#endif
#define _XOPEN_SOURCE 700
#include <curses.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <locale.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
#include <wchar.h>

/* Missing levels use -1. A linked window has one branch per session. */
struct key { long s, w, p; };
struct pane {
    struct key key;
    char *session, *window, *index, *command;
    char *alert_marks, *alert_style;
    int score; /* active window, then active pane, then last working pane */
    bool auto_name;
};
struct row {
    struct key key;
    size_t target, parent, windows_seen;
    bool branch, open, last, work_name;
};
struct fold { struct key key; bool open; };

/* Keep private codes clear of ncurses' extended terminfo keys. */
enum { DIGIT_KEYS = 10, META_KEYS = 26, META_A = 0x1000, PAINT_ACK = META_A + META_KEYS };

static const char *script, *self, *meta_shortcuts;
static char *socket_path, *data;
static struct key source;
static long preview_session, preview_ticket, pending_ack, painted_ticket;
static bool windows_open, panes_open, shortcuts_enabled;
static struct pane *panes;
static struct row *rows;
static struct fold *folds;
static size_t npanes, nrows, nfolds, cursor, top;
static size_t data_cap, pane_cap, row_cap, fold_cap;
static size_t nshortcuts, direct_keys, jump_number;
static int overflow_digits, jump_left;
static int wake_pipe[2];
static const size_t root = SIZE_MAX;
static const char *error;
/* Each entry points into the current snapshot, not a terminal-supplied label. */
enum colour_role { BACKGROUND, GUIDE, SESSION_FG, WINDOW_FG, PANE_FG, SELECTED, NCOLOURS };
static char *palette[NCOLOURS];

/* Coalescing is safe: a single byte requests a full snapshot and resize. */
static void wake_tree(int signo)
{
    int saved = errno;
    char byte = (char)signo;
    (void)write(wake_pipe[1], &byte, 1);
    errno = saved;
}

static bool subscribe(void)
{
    struct sigaction sa = {0};
    if (pipe(wake_pipe) == -1) return false;
    for (int i = 0; i < 2; i++) {
        if (fcntl(wake_pipe[i], F_SETFL, O_NONBLOCK) == -1 ||
            fcntl(wake_pipe[i], F_SETFD, FD_CLOEXEC) == -1) return false;
    }
    sa.sa_handler = wake_tree;
    sa.sa_flags = SA_RESTART;
    sigemptyset(&sa.sa_mask);
    return sigaction(SIGUSR1, &sa, NULL) == 0 && sigaction(SIGWINCH, &sa, NULL) == 0;
}

/* Capacity is reused across snapshots and cursor movement never allocates. */
static void *reserve(void *old, size_t *cap, size_t count, size_t width)
{
    if (count <= *cap) return old;
    size_t next = *cap ? *cap : 16;
    while (next < count && next <= SIZE_MAX / 2) next *= 2;
    void *p = (next >= count && next <= SIZE_MAX / width) ? realloc(old, next * width) : NULL;
    if (!p) {
        endwin();
        fputs("sidebar-tree: out of memory\n", stderr);
        exit(1);
    }
    *cap = next;
    return p;
}

static bool same(struct key a, struct key b)
{
    return a.s == b.s && a.w == b.w && a.p == b.p;
}

static long object_id(const char *s, char type)
{
    if (!s || s[0] != type || s[1] < '0' || s[1] > '9') return -1;
    char *end;
    errno = 0;
    long n = strtol(s + 1, &end, 10);
    return errno || *end ? -1 : n;
}

/* Command arguments, including socket and script paths, never pass through shell parsing. */
static pid_t start(char *const argv[], int output, int close_fd)
{
    pid_t pid = fork();
    if (pid != 0) return pid;
    if (close_fd >= 0) close(close_fd);
    int null_fd = open("/dev/null", O_RDWR);
    if (null_fd == -1 || dup2(null_fd, STDIN_FILENO) == -1 ||
        dup2(null_fd, STDERR_FILENO) == -1 ||
        dup2(output >= 0 ? output : null_fd, STDOUT_FILENO) == -1) _exit(126);
    if (output >= 0) close(output);
    close(null_fd);
    execvp(argv[0], argv);
    _exit(127);
}

static bool succeeded(pid_t pid)
{
    if (pid == -1) return false;
    int status;
    while (waitpid(pid, &status, 0) == -1) if (errno != EINTR) return false;
    return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

/* Remove record delimiters in tmux before they reach the line protocol. */
#define LABEL(field) "#{s/[\t\r\n]/ /:" field "}"
/* Let tmux expand nested formats and convert theme, named, indexed and RGB
   colours to SGR. Only generated SGR, never raw option text, reaches paint. */
#define COLOUR(sgr, component, option) \
    "#{c" sgr ":#{s|^.*" component "=([^, ]+).*$|\\1|:#{E:" option "}}}"
#define ATTR(option, name, code) \
    "#{?#{m/ri:(^|[#, ])(" name ")([#, ]|$),#{E:" option "}},\033[" code "m,}"
#define STYLE(option) \
    COLOUR("f", "fg", option) COLOUR("b", "bg", option) \
    ATTR(option, "bold|bright", "1") ATTR(option, "dim", "2") \
    ATTR(option, "italics", "3") ATTR(option, "underscore", "4") \
    ATTR(option, "blink", "5") ATTR(option, "reverse", "7") \
    ATTR(option, "hidden", "8") ATTR(option, "strikethrough", "9") \
    ATTR(option, "overline", "53")
#define BELL_STYLE "window-status-bell-style"
#define ACTIVITY_STYLE "window-status-activity-style"
#define ALERT_MARKS "#{?window_activity_flag,##,}#{?window_bell_flag,!,}"
/* Match the status line's priority: a non-default bell style wins. */
#define ALERT_STYLE \
    "#{?#{&&:#{window_bell_flag},#{!=:#{E:" BELL_STYLE "},default}}," \
    STYLE(BELL_STYLE) ",#{?window_activity_flag," STYLE(ACTIVITY_STYLE) ",}}"

static bool snapshot(bool announce)
{
    int fds[2];
    if (pipe(fds) == -1) return false;
    char *cmd[32];
    int n = 0;
    cmd[n++] = "tmux"; cmd[n++] = "-S"; cmd[n++] = socket_path;
    if (announce) {
        cmd[n++] = "set-option"; cmd[n++] = "-p"; cmd[n++] = "-t";
        cmd[n++] = (char *)self; cmd[n++] = "@sidebar-ready"; cmd[n++] = "1"; cmd[n++] = ";";
    }
    cmd[n++] = "display-message"; cmd[n++] = "-p"; cmd[n++] = "-t"; cmd[n++] = (char *)self;
    cmd[n++] = "#{session_id}\t#{window_id}\t#{?#{==:#{@sidebar-expand-windows},off},0,1}"
               "\t#{?#{==:#{@sidebar-expand-panes},off},0,1}"
               "\t#{?#{==:#{@sidebar-shortcuts},on},1,0}\t#{@sidebar-meta-shortcuts}"
               "\t#{@sidebar-visit-session}\t#{@sidebar-preview}\t#{pane_width}\t#{pane_height}\n"
               COLOUR("b", "bg", "tree-mode-border-style") "\t"
               COLOUR("f", "fg", "tree-mode-border-style") "\t#{cf:themegreen}\t"
               COLOUR("f", "fg", "window-status-style") "\t#{cf:themelightgrey}\t"
               STYLE("tree-mode-selection-style");
    /* Consume the activation in the same tmux queue as the snapshot. Ordinary
       refreshes (renames, layout changes) must not move a manually placed cursor. */
    cmd[n++] = ";"; cmd[n++] = "set-option"; cmd[n++] = "-wqu"; cmd[n++] = "-t";
    cmd[n++] = (char *)self; cmd[n++] = "@sidebar-visit-session";
    cmd[n++] = ";"; cmd[n++] = "list-panes"; cmd[n++] = "-a";
    cmd[n++] = "-f"; cmd[n++] = "#{?@sidebar-tree,0,1}";
    cmd[n++] = "-F";
    cmd[n++] = "#{session_id}\t#{window_id}\t#{pane_id}\t#{window_active}#{pane_active}#{pane_last}#{automatic-rename}"
               "\t" LABEL("session_name") "\t" LABEL("window_name") "\t#{pane_index}\t" LABEL("pane_current_command")
               "\t" ALERT_MARKS "\t" ALERT_STYLE;
    cmd[n] = NULL;
    pid_t pid = start(cmd, fds[1], fds[0]);
    close(fds[1]);
    FILE *stream = fdopen(fds[0], "r");
    bool ok = stream && getdelim(&data, &data_cap, '\0', stream) > 0 && !ferror(stream);
    if (stream) fclose(stream); else close(fds[0]);
    if (!succeeded(pid) || !ok) return false;
    return true;
}

static bool fields(char *line, char **out, int count)
{
    for (int i = 0; i < count; i++) {
        out[i] = line;
        line = strchr(line, '\t');
        if (!line) return i == count - 1;
        *line++ = '\0';
    }
    return false;
}

static bool load(bool announce, long *visit_session)
{
    npanes = 0;
    if (!snapshot(announce)) return false;
    char *save, *line = strtok_r(data, "\n", &save);
    char *f[10];
    if (!line || !fields(line, f, 10)) return false;
    source = (struct key){object_id(f[0], '$'), object_id(f[1], '@'), -1};
    if (source.s < 0 || source.w < 0) return false;
    windows_open = !strcmp(f[2], "1");
    panes_open = !strcmp(f[3], "1");
    shortcuts_enabled = !strcmp(f[4], "1");
    if (!shortcuts_enabled) jump_left = 0;
    meta_shortcuts = f[5];
    direct_keys = DIGIT_KEYS + strlen(meta_shortcuts);
    *visit_session = object_id(f[6], '$');
    if (sscanf(f[7], "$%ld:%ld", &preview_session, &preview_ticket) != 2) preview_ticket = 0;
    int cols = atoi(f[8]), lines = atoi(f[9]);
    /* Otherwise getch() may clear our frame before returning the paint ACK. */
    if (cols && lines && (cols != COLS || lines != LINES) && resizeterm(lines, cols) != ERR)
        refresh();
    line = strtok_r(NULL, "\n", &save);
    if (!line || !fields(line, palette, NCOLOURS)) return false;
    while ((line = strtok_r(NULL, "\n", &save))) {
        if (!fields(line, f, 10)) return false;
        if (!strcmp(f[2], self)) continue; /* split-window can precede the marker. */
        struct key key = {object_id(f[0], '$'), object_id(f[1], '@'), object_id(f[2], '%')};
        if (key.s < 0 || key.w < 0 || key.p < 0 || strlen(f[3]) != 4) return false;
        int score = 4 * (f[3][0] == '1') + 2 * (f[3][1] == '1') + (f[3][2] == '1');
        panes = reserve(panes, &pane_cap, npanes + 1, sizeof *panes);
        panes[npanes++] = (struct pane){key, f[4], f[5], f[6], f[7], f[8], f[9],
                                       score, f[3][3] == '1'};
    }
    return true;
}

static size_t fold_index(struct key key)
{
    for (size_t i = 0; i < nfolds; i++) if (same(folds[i].key, key)) return i;
    return nfolds;
}

static void set_fold(struct key key, bool open)
{
    size_t i = fold_index(key);
    if (i == nfolds) {
        folds = reserve(folds, &fold_cap, nfolds + 1, sizeof *folds);
        nfolds++;
    }
    folds[i] = (struct fold){key, open};
}

static size_t add(struct key key, size_t target, size_t parent, bool branch)
{
    bool open = false;
    if (branch) {
        size_t i = fold_index(key);
        open = i < nfolds ? folds[i].open : (key.w < 0 ? windows_open : panes_open);
    }
    rows = reserve(rows, &row_cap, nrows + 1, sizeof *rows);
    /* The count increases only at window rows, so jump can binary-search it. */
    if (key.w >= 0 && key.p < 0) nshortcuts++;
    rows[nrows] = (struct row){.key=key, .target=target, .parent=parent,
                               .windows_seen=nshortcuts, .branch=branch, .open=open};
    return nrows++;
}

/* list-panes -a emits each session's windows contiguously, even for linked windows. */
static void build(struct key wanted, bool reveal_window)
{
    nrows = nshortcuts = 0;
    for (size_t s = 0; s < npanes;) {
        size_t end = s + 1, active = s;
        while (end < npanes && panes[end].key.s == panes[s].key.s) {
            if (panes[end].score > panes[active].score) active = end;
            end++;
        }
        size_t parent = add((struct key){panes[s].key.s, -1, -1}, active, root, true);
        if (reveal_window && wanted.s == panes[s].key.s && !rows[parent].open) {
            set_fold(rows[parent].key, true);
            rows[parent].open = true;
        }
        if (!rows[parent].open) { s = end; continue; }
        for (size_t w = s; w < end;) {
            size_t next = w + 1, last = w;
            while (next < end && panes[next].key.w == panes[w].key.w) {
                if (panes[next].score > panes[last].score) last = next;
                next++;
            }
            struct key k = panes[w].key;
            k.p = -1;
            size_t win = add(k, last, parent, next - w > 1);
            rows[win].last = next == end;
            /* Automatic rename follows the focused pane, even when that is the sidebar. */
            rows[win].work_name = rows[win].branch && panes[last].auto_name && !(panes[last].score & 2);
            if (rows[win].open) {
                for (size_t p = w; p < next; p++) {
                    size_t leaf = add(panes[p].key, p, win, false);
                    rows[leaf].last = p + 1 == next;
                }
            }
            w = next;
        }
        s = end;
    }
    overflow_digits = 0;
    if (nshortcuts > direct_keys)
        for (size_t n = nshortcuts - 1; n; n /= 10) overflow_digits++;
    if (cursor >= nrows) cursor = nrows ? nrows - 1 : 0;
    /* On a disappearing/collapsed node, retain the closest visible ancestor. */
    for (size_t i = 0; i < nrows; i++) {
        struct key k = rows[i].key;
        if (same(k, wanted)) { cursor = i; break; }
        if (k.s == wanted.s && k.p < 0 && (k.w < 0 || k.w == wanted.w)) cursor = i;
    }
}

static void reload(bool announce, bool follow_visit)
{
    struct key wanted = nrows ? rows[cursor].key : (struct key){-1, -1, -1};
    long visit_session;
    if (!load(announce, &visit_session)) {
        nrows = npanes = 0;
        jump_left = 0;
        error = "tmux error";
        return;
    }
    error = NULL;
    if (preview_ticket) visit_session = preview_session;
    bool reveal = follow_visit && visit_session >= 0;
    if (reveal) wanted = (struct key){visit_session, source.w, -1};
    build(wanted.s < 0 ? source : wanted, reveal);
}

static void toggle(struct row r)
{
    set_fold(r.key, !r.open);
    build(r.key, false);
}

/* Clip by terminal columns without splitting a UTF-8 sequence. */
static int label(const char *s, int columns)
{
    int used = 0;
    mbstate_t state = {0};
    while (*s && used < columns) {
        wchar_t wc;
        size_t n = mbrtowc(&wc, s, MB_CUR_MAX, &state);
        int cells = -1;
        if (n == (size_t)-1 || n == (size_t)-2) { n = 1; state = (mbstate_t){0}; }
        else cells = wcwidth(wc);
        if (cells < 0) {
            putchar('?');
            cells = 1;
        } else {
            if (cells > columns - used) break;
            fwrite(s, 1, n, stdout);
        }
        used += cells;
        s += n;
    }
    return used;
}

static void paint_shortcut(const struct row *r, int width)
{
    char hint[sizeof(size_t) * CHAR_BIT + 4] = "";
    if (r->key.w >= 0 && r->key.p < 0) {
        size_t i = r->windows_seen - 1;
        if (i < DIGIT_KEYS) snprintf(hint, sizeof hint, "[%zu]", i);
        else if (i < direct_keys) snprintf(hint, sizeof hint, "[M-%c]", meta_shortcuts[i - DIGIT_KEYS]);
        else snprintf(hint, sizeof hint, "[/%0*zu]", overflow_digits, i);
    }
    printf("%-*.*s", width, width, hint);
}

static void paint(void)
{
    /* Use absolute tmux cell coordinates: a font glyph must not shift the next row.
       curses handles input and terminal modes, not the output cursor. */
    fputs("\033[0m\033[H", stdout);
    if (error || !nrows) {
        fputs("\033[J", stdout);
        label(error ? error : "No panes", COLS);
        fflush(stdout);
        return;
    }
    if (cursor < top) top = cursor;
    if (cursor - top >= (size_t)LINES) top = cursor - (size_t)LINES + 1;
    int gutter = 0;
    if (shortcuts_enabled) {
        gutter = overflow_digits ? overflow_digits + 4 : nshortcuts > DIGIT_KEYS ? 6 : 4;
        if (gutter > COLS) gutter = COLS;
    }
    for (size_t i = top; i < nrows && i - top < (size_t)LINES; i++) {
        struct row r = rows[i];
        struct pane *p = &panes[r.target];
        bool selected = i == cursor;
        printf("\033[%zu;1H\033[0m%s", i - top + 1, palette[BACKGROUND]);
        fputs(selected ? (*palette[SELECTED] ? palette[SELECTED] : "\033[7m") : palette[GUIDE], stdout);
        fputs("\033[2K", stdout);
        if (gutter) paint_shortcut(&r, gutter);
        int space = COLS - gutter;
        const char *window = r.work_name ? p->command : p->window;
        if (r.parent != root) {
            if (r.key.p >= 0)
                space -= label(rows[r.parent].last ? "  " : "│ ", space);
            space -= label(r.last ? "└─" : "├─", space);
        }
        if (r.branch) {
            space -= label(r.open ? "▾ " : "▸ ", space);
        } else if (r.key.p >= 0) {
            space -= label(p->index, space);
            space -= label(":", space);
        }
        const char *text = r.key.w < 0 ? p->session : r.key.p < 0 ? window : p->command;
        if (!selected) {
            enum colour_role role = r.key.w < 0 ? SESSION_FG : r.key.p < 0 ? WINDOW_FG : PANE_FG;
            fputs(*palette[role] ? palette[role] : "\033[39m", stdout);
        }
        /* tmux clears the destination's alerts when the client enters it. */
        bool arriving = preview_ticket && r.key.s == preview_session && r.key.w == source.w;
        if (r.key.w >= 0 && r.key.p < 0 && *p->alert_marks && !arriving) {
            /* Leave room for the marks even when the window name is clipped. */
            fputs(p->alert_style, stdout);
            int used = label(*text ? text : "?", space - (int)strlen(p->alert_marks) - 1);
            if (used) used += label(" ", space - used);
            label(p->alert_marks, space - used);
        } else {
            label(*text ? text : "?", space);
        }
    }
    if (nrows - top < (size_t)LINES)
        printf("\033[%zu;1H\033[0m%s\033[J", nrows - top + 1, palette[BACKGROUND]);
    fputs("\033[0m", stdout);
    if (preview_ticket && !pending_ack && preview_ticket != painted_ticket) {
        /* tmux replies after parsing the preceding output into the pane grid. */
        pending_ack = preview_ticket;
        fputs("\033[5n", stdout);
    }
    fflush(stdout);
}

static void acknowledge_paint(void)
{
    if (!pending_ack) return;
    painted_ticket = pending_ack;
    pending_ack = 0;
    char event[64];
    snprintf(event, sizeof event, "@sidebar-painted-%ld", painted_ticket);
    char *cmd[] = {"tmux", "-S", socket_path, "set-hook", "-E", event, NULL};
    (void)succeeded(start(cmd, -1, -1));
}

static void activate(char *action, const char *failure)
{
    if (!nrows) { reload(false, true); return; }
    struct key selected = rows[cursor].key;
    char from[32], sid[32], wid[32], pid[32];
    char *cmd[] = {"sh", (char *)script, action, socket_path, from, sid, NULL, NULL, NULL};
    if (!strcmp(action, "pick")) {
        /* Verify the choice against a fresh snapshot without moving the
           cursor to a visit that arrived after the key was pressed. */
        reload(false, false);
        if (!nrows || !same(selected, rows[cursor].key)) return;
        struct key k = panes[rows[cursor].target].key;
        snprintf(wid, sizeof wid, "@%ld", k.w);
        snprintf(pid, sizeof pid, "%%%ld", k.p);
        cmd[6] = wid; cmd[7] = pid;
    }
    snprintf(from, sizeof from, "@%ld", source.w);
    snprintf(sid, sizeof sid, "$%ld", selected.s);
    if (!succeeded(start(cmd, -1, -1))) error = failure;
}

static bool jump(int ch)
{
    if (!shortcuts_enabled) return false;
    size_t slot;
    if (ch == '/' && overflow_digits) {
        jump_number = 0;
        jump_left = overflow_digits;
        return true;
    }
    if (ch >= '0' && ch <= '9') {
        slot = (size_t)(ch - '0');
        if (jump_left) {
            jump_number = 10 * jump_number + slot;
            if (--jump_left || jump_number < direct_keys) return true;
            slot = jump_number;
        }
    } else {
        jump_left = 0;
        if (ch < META_A || ch >= META_A + META_KEYS) return false;
        const char *key = strchr(meta_shortcuts, 'a' + ch - META_A);
        if (!key) return true;
        slot = DIGIT_KEYS + (size_t)(key - meta_shortcuts);
    }
    if (slot >= nshortcuts) return true;
    size_t lo = 0, hi = nrows;
    while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2;
        if (rows[mid].windows_seen <= slot) lo = mid + 1;
        else hi = mid;
    }
    cursor = lo; /* Only a window row can increase windows_seen past slot. */
    activate("pick", "Pick failed");
    return true;
}

static void confirm_close(struct key key)
{
    char target[32];
    if (key.p >= 0) snprintf(target, sizeof target, "%%%ld", key.p);
    else if (key.w >= 0) snprintf(target, sizeof target, "@%ld", key.w);
    else snprintf(target, sizeof target, "$%ld", key.s);
    char *cmd[] = {"sh", (char *)script, "close", socket_path, (char *)self, target, NULL};
    if (!succeeded(start(cmd, -1, -1))) error = "Close failed";
}

static void keypress(int ch)
{
    error = NULL;
    if (nrows && jump(ch)) return;
    if (ch == 'r') { reload(false, true); return; }
    if (ch == '\n' || ch == '\r' || ch == KEY_ENTER) { activate("pick", "Pick failed"); return; }
    if (ch == 'n') { activate("new-window", "Window failed"); return; }
    if (ch == 'N') { activate("new-session", "Session failed"); return; }
    if (!nrows) return;
    struct row r = rows[cursor];
    switch (ch) {
    case 0x18: confirm_close(r.key); break; /* prefix x sends Ctrl-X */
    case KEY_DOWN: case 'j': if (cursor + 1 < nrows) cursor++; break;
    case KEY_UP: case 'k': if (cursor) cursor--; break;
    case KEY_LEFT: case 'h':
        if (r.open) toggle(r);
        else if (r.parent != root) cursor = r.parent;
        break;
    case KEY_RIGHT: case 'l':
        if (r.branch && !r.open) toggle(r);
        else if (r.open) cursor++;
        break;
    }
}

int main(int argc, char **argv)
{
    const char *tmux = getenv("TMUX");
    self = getenv("TMUX_PANE");
    if (argc != 2 || !tmux || object_id(self, '%') < 0) {
        fputs("usage (in tmux): sidebar-tree /path/to/sidebar.sh\n", stderr);
        return 2;
    }
    script = argv[1];
    socket_path = strdup(tmux);
    if (!socket_path) return 1;
    /* TMUX=<socket>,<server pid>,<session number>; the socket itself may contain commas. */
    for (int i = 0; i < 2; i++) {
        char *comma = strrchr(socket_path, ',');
        if (!comma) return 2;
        *comma = '\0';
    }
    if (!setlocale(LC_CTYPE, "") || MB_CUR_MAX == 1) setlocale(LC_CTYPE, "en_US.UTF-8");
    initscr();
    cbreak(); noecho(); keypad(stdscr, TRUE); nodelay(stdscr, TRUE); curs_set(0);
    for (int i = 0; i < META_KEYS; i++) {
        char seq[] = {'\033', (char)('a' + i), '\0'};
        if (define_key(seq, META_A + i) == ERR) {
            endwin();
            fputs("sidebar-tree: cannot register Meta keys\n", stderr);
            return 1;
        }
    }
    if (define_key("\033[0n", PAINT_ACK) == ERR) {
        endwin();
        fputs("sidebar-tree: cannot register paint acknowledgement\n", stderr);
        return 1;
    }
    refresh();
    if (!subscribe()) { endwin(); perror("sidebar-tree: signals"); return 1; }
    reload(true, true);
    paint();
    struct pollfd fds[] = {{STDIN_FILENO, POLLIN, 0}, {wake_pipe[0], POLLIN, 0}};
    for (;;) {
        if (poll(fds, 2, -1) == -1) { if (errno == EINTR) continue; break; }
        if (fds[0].revents & (POLLERR | POLLHUP | POLLNVAL)) break;
        if (fds[0].revents & POLLIN) {
            int ch;
            bool input = false;
            while ((ch = getch()) != ERR) {
                if (ch == PAINT_ACK) acknowledge_paint();
                else { keypress(ch); input = true; }
            }
            if (input || (preview_ticket && preview_ticket != painted_ticket)) paint();
        }
        if (fds[1].revents & POLLIN) {
            char bytes[128];
            while (read(wake_pipe[0], bytes, sizeof bytes) > 0) {}
            reload(false, true);
            paint();
        }
    }
    endwin();
    return 0;
}
