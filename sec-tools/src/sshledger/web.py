"""The web UI: a small HTTP server that only reads the database.

Under systemd it gets its listening socket from sshledger-web.socket
(socket activation, LISTEN_FDS) and exits after a while without requests;
the next connection starts it again. By hand, --listen gives it a TCP
address or a Unix socket path.

It is meant to be reached through an SSH LocalForward to the Unix socket,
so it only answers requests whose Host is localhost (a DNS rebinding page
in the browser would send its own host name), only GET and HEAD, and
every page carries a strict Content-Security-Policy.
"""

import gzip
import os
import re
import secrets
import socket
import stat
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import BaseServer, ThreadingMixIn

from . import db, pages

SD_LISTEN_FDS_START = 3
HOST_RE = re.compile(r"(localhost|127\.0\.0\.1|\[::1\])(:\d{1,5})?", re.I)


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True

    def __init__(self, sock, db_path, idle):
        # BaseServer, not TCPServer.__init__: that one creates an AF_INET
        # socket of its own, which RestrictAddressFamilies=AF_UNIX refuses
        BaseServer.__init__(self, None, Handler)
        self.socket = sock
        self.address_family = sock.family
        self.server_address = sock.getsockname()
        self.db_path = db_path
        self.idle = idle
        self.last = time.monotonic()
        self.active = 0
        self.lock = threading.Lock()

    def server_bind(self):
        pass

    def watch_idle(self):
        while True:
            time.sleep(5)
            with self.lock:
                idle = self.active == 0 and time.monotonic() - self.last > self.idle
            if idle:
                print(f"no requests for {self.idle} s, exiting", file=sys.stderr)
                self.shutdown()
                return


class Handler(BaseHTTPRequestHandler):
    server_version = "sshledger"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60    # an idle keep-alive connection is closed after this

    def address_string(self):
        return self.client_address[0] if isinstance(self.client_address, tuple) else "local"

    def log_message(self, fmt, *args):
        sys.stderr.write(f"{self.address_string()} {fmt % args}\n")

    def log_request(self, code="-", size="-"):
        if not (isinstance(code, int) and code < 400):
            super().log_request(code, size)

    def handle_one_request(self):
        s = self.server
        with s.lock:
            s.active += 1
        try:
            super().handle_one_request()
        finally:
            with s.lock:
                s.active -= 1
                s.last = time.monotonic()

    def do_GET(self):
        self.respond(head=False)

    def do_HEAD(self):
        self.respond(head=True)

    def _refuse(self):
        self.send_plain(405, "Method Not Allowed\n", {"Allow": "GET, HEAD"})

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse

    def send_plain(self, code, text, headers=None):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def respond(self, head):
        host = self.headers.get("Host", "")
        if not HOST_RE.fullmatch(host):
            # DNS rebinding: a page of evil.example that resolves to 127.0.0.1
            self.send_plain(421, "Misdirected Request: open it as http://localhost:<port>/\n")
            return
        nonce = secrets.token_urlsafe(16)
        parts = urllib.parse.urlsplit(self.path)
        path = parts.path
        params = pages.Params(urllib.parse.parse_qs(parts.query, keep_blank_values=True))
        code = 200
        conn = None
        try:
            conn = db.connect(self.server.db_path)
            if path == "/":
                html = pages.overview(conn, params, nonce)
            elif path == "/ips":
                html = pages.ips(conn, params, nonce)
            elif path == "/countries":
                html = pages.countries(conn, params, nonce)
            elif path == "/users":
                html = pages.users(conn, params, nonce)
            elif path == "/logins":
                html = pages.logins(conn, params, nonce)
            elif path == "/reports":
                html = pages.reports(conn, params, nonce)
            elif path.startswith("/ip/"):
                html = pages.ip_page(conn, urllib.parse.unquote(path[4:]), nonce)
            else:
                raise pages.NotFound()
        except pages.NotFound:
            code, html = 404, pages.not_found(nonce)
        except pages.BadRequest as e:
            code, html = 400, pages.error_page(nonce, str(e))
        except SystemExit as e:
            # db.connect() dies with a readable message (no database, no permission)
            code, html = 503, pages.error_page(nonce, str(e.code or "cannot open the database"))
        except Exception:  # noqa: BLE001 - one bad page must not kill the server
            traceback.print_exc()
            code, html = 500, pages.error_page(nonce, "Internal error, see the journal.")
        finally:
            if conn is not None:
                conn.close()

        body = html.encode()
        gz = "gzip" in self.headers.get("Accept-Encoding", "")
        if gz:
            body = gzip.compress(body, 6)
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
                         f"script-src 'nonce-{nonce}'; form-action 'self'; base-uri 'none'; "
                         "frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        if not head:
            self.wfile.write(body)


def systemd_socket():
    if os.environ.get("LISTEN_PID") != str(os.getpid()):
        return None
    n = int(os.environ.get("LISTEN_FDS", "0"))
    for k in ("LISTEN_PID", "LISTEN_FDS", "LISTEN_FDNAMES"):
        os.environ.pop(k, None)
    if n != 1:
        sys.exit(f"sshledger web: expected 1 socket from systemd, got {n}")
    return socket.socket(fileno=SD_LISTEN_FDS_START)


def listen_socket(addr):
    """A TCP host:port or a Unix socket path (anything with a /)."""
    if "/" in addr:
        try:
            if stat.S_ISSOCK(os.stat(addr).st_mode):
                os.unlink(addr)
        except FileNotFoundError:
            pass
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o117)
        try:
            s.bind(addr)
        finally:
            os.umask(old)
    else:
        host, _, port = addr.rpartition(":")
        host = host.strip("[]") or "127.0.0.1"
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        s = socket.socket(family, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, int(port)))
    s.listen(16)
    return s


def serve(db_path, listen=None, idle=None):
    sock = systemd_socket()
    if sock is None:
        if not listen:
            sys.exit("sshledger web: no socket from systemd; use --listen HOST:PORT or --listen PATH")
        sock = listen_socket(listen)
        idle = idle or 0
    elif idle is None:
        idle = 600
    server = Server(sock, db_path, idle)
    where = server.server_address
    print(f"sshledger web: serving {db_path} on "
          f"{where if isinstance(where, str) else 'http://%s:%d/' % where[:2]}"
          f"{f', exits after {idle} s without requests' if idle else ''}", file=sys.stderr)
    if idle:
        threading.Thread(target=server.watch_idle, daemon=True).start()
    try:
        server.serve_forever(poll_interval=1)
    except KeyboardInterrupt:
        pass
    finally:
        # the socket of a systemd unit is systemd's: closing our copy is enough
        server.server_close()
