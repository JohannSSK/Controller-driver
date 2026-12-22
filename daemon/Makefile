CFLAGS ?= -O2 -Wall -Wextra
BIN := shanwan-ffd
UNIT := shanwan-ffd.service
BINDIR := /usr/local/bin
UNITDIR := /etc/systemd/system

all: $(BIN)

$(BIN): shanwan-ffd.c
	$(CC) $(CFLAGS) -o $@ $<

test: tests.c shanwan-ffd.c
	$(CC) $(CFLAGS) -Wno-unused-function -o tests tests.c
	./tests

# Run "make" first, as your own user; then "sudo make install".
install:
	install -Dm755 $(BIN) $(BINDIR)/$(BIN)
	install -Dm644 $(UNIT) $(UNITDIR)/$(UNIT)
	systemctl daemon-reload
	systemctl enable $(UNIT)
	systemctl restart $(UNIT)

uninstall:
	-systemctl disable --now $(UNIT)
	rm -f $(BINDIR)/$(BIN) $(UNITDIR)/$(UNIT)
	systemctl daemon-reload

clean:
	rm -f $(BIN) tests

.PHONY: all test install uninstall clean
