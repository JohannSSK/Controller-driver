/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Control socket: newline-terminated text on an AF_UNIX stream. Never blocks
 * the daemon; a client that stops reading loses updates or is dropped.
 */
#ifndef SHANWAN_CONTROL_H
#define SHANWAN_CONTROL_H

#include <errno.h>
#include <poll.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#define MAX_CLIENTS	8
#define CTL_FDS		(1 + MAX_CLIENTS)

struct client {
	int fd;			/* -1 = free slot */
	bool subscribed;	/* status and events */
	bool wants_input;	/* and the live input stream */
	size_t len;
	char buf[16384];
};

static struct client clients[MAX_CLIENTS];
static int ctl_listener = -1;

/* Implemented by the daemon. */
static void control_command(struct client *c, char *line);
static void control_closed(struct client *c);

static void ctl_drop(struct client *c)
{
	if (c->fd < 0)
		return;
	close(c->fd);
	c->fd = -1;
	control_closed(c);
}

__attribute__((format(printf, 2, 3)))
static void ctl_send(struct client *c, const char *fmt, ...)
{
	char line[16400];
	va_list ap;
	ssize_t sent;
	int n;

	if (c->fd < 0)
		return;
	va_start(ap, fmt);
	n = vsnprintf(line, sizeof(line) - 1, fmt, ap);
	va_end(ap);
	if (n < 0 || n >= (int)sizeof(line) - 1)
		return;
	line[n++] = '\n';
	sent = send(c->fd, line, n, MSG_DONTWAIT | MSG_NOSIGNAL);
	if (sent == n || (sent < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)))
		return;		/* full buffer: skip this message */
	ctl_drop(c);		/* error, or half a line went out */
}

/* The socket is usable by root and by one user, chosen at install time. */
static void ctl_listen(const char *path, long uid)
{
	struct sockaddr_un addr = { .sun_family = AF_UNIX };
	int i, fd;

	for (i = 0; i < MAX_CLIENTS; i++)
		clients[i].fd = -1;
	if (!path || strlen(path) >= sizeof(addr.sun_path))
		return;
	strcpy(addr.sun_path, path);
	fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
	unlink(path);
	if (fd < 0 || bind(fd, (struct sockaddr *)&addr, sizeof(addr)) ||
	    chmod(path, 0600) ||
	    (uid >= 0 && chown(path, uid, (gid_t)-1)) ||
	    listen(fd, MAX_CLIENTS)) {
		/* the bridge itself works without the socket */
		fprintf(stderr, "no control socket at %s: %s\n", path,
			strerror(errno));
		if (fd >= 0)
			close(fd);
		return;
	}
	ctl_listener = fd;
}

static void ctl_pollfds(struct pollfd *fds)
{
	int i;

	fds[0] = (struct pollfd){ .fd = ctl_listener, .events = POLLIN };
	for (i = 0; i < MAX_CLIENTS; i++)
		fds[1 + i] = (struct pollfd){ .fd = clients[i].fd,
					      .events = POLLIN };
}

static void ctl_read(struct client *c)
{
	ssize_t n = recv(c->fd, c->buf + c->len, sizeof(c->buf) - 1 - c->len,
			 MSG_DONTWAIT);
	char *start = c->buf, *end;

	if (n < 0 && (errno == EAGAIN || errno == EINTR))
		return;
	if (n <= 0) {
		ctl_drop(c);
		return;
	}
	c->len += n;
	c->buf[c->len] = '\0';
	while (c->fd >= 0 && (end = strchr(start, '\n'))) {
		*end = '\0';
		control_command(c, start);
		start = end + 1;
	}
	c->len -= start - c->buf;
	memmove(c->buf, start, c->len);
	if (c->len >= sizeof(c->buf) - 1)
		ctl_drop(c);
}

static void ctl_service(const struct pollfd *fds)
{
	int i;

	for (i = 0; i < MAX_CLIENTS; i++)
		if (clients[i].fd >= 0 && fds[1 + i].fd == clients[i].fd &&
		    fds[1 + i].revents)
			ctl_read(&clients[i]);

	if (fds[0].fd >= 0 && (fds[0].revents & POLLIN)) {
		int fd = accept4(ctl_listener, NULL, NULL,
				 SOCK_NONBLOCK | SOCK_CLOEXEC);

		for (i = 0; fd >= 0 && i < MAX_CLIENTS; i++) {
			if (clients[i].fd < 0) {
				clients[i] = (struct client){ .fd = fd };
				return;
			}
		}
		if (fd >= 0)
			close(fd);
	}
}

#endif
