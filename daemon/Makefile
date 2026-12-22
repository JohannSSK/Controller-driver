CFLAGS ?= -O2 -Wall -Wextra
BIN := shanwan-ffd
UNIT := shanwan-ffd.service
BINDIR := /usr/local/bin
UNITDIR := /etc/systemd/system
# The one unprivileged user allowed to use the control socket.
CONTROL_UID ?= $(or $(SUDO_UID),0)

all: $(BIN)

$(BIN): shanwan-ffd.c control.h settings.h actions.h keys.h
	$(CC) $(CFLAGS) -o $@ $< -lm

test: tests.c shanwan-ffd.c control.h settings.h actions.h keys.h
	$(CC) $(CFLAGS) -Wno-unused-function -o tests tests.c -lm
	./tests

# Run "make" first, as your own user; then "sudo make install".
install:
	install -Dm755 $(BIN) $(BINDIR)/$(BIN)
	sed 's/@UID@/$(CONTROL_UID)/' $(UNIT) > $(UNITDIR)/$(UNIT)
	chmod 644 $(UNITDIR)/$(UNIT)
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
