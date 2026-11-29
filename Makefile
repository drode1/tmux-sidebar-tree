CFLAGS ?= -O2
ifeq ($(shell uname -s),Linux)
LDLIBS = -lncursesw
else
LDLIBS = -lncurses
endif

sidebar-tree: tree.c
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -Wall -Wextra $(LDFLAGS) -o $@ $< $(LDLIBS)

.PHONY: clean
clean:
	$(RM) sidebar-tree
