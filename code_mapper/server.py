"""Code Mapper's own little web server.

Two ways to use it:

* On its own: ``code-mapper`` serves the viewer at http://127.0.0.1:7700/,
  with every page of the repo listed so you can pick one.

* In front of a running app: ``code-mapper --app http://127.0.0.1:5000``.
  Open http://127.0.0.1:7700/ instead of the app's own address. Every
  request goes through to the app untouched, and each HTML page that comes
  back gets the Dev mode button added just before </body>. Because the app
  and the viewer then share one address, "Point at the page" and the pop-out
  window work for any app, in any language, with no change to its code.

Only Python's standard library is used.
"""
import http.client
import re
import select
import socket
import ssl
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from .core import CodeMap

# Headers that belong to one connection, not to the request or response.
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
       "trailers", "transfer-encoding", "upgrade", "proxy-connection"}
CHUNK = 64 * 1024
MAX_HTML = 20 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    server_version = "CodeMapper"
    protocol_version = "HTTP/1.0"          # one request per connection keeps the proxy simple

    # The server object carries .codemap and .app (urlsplit result or None).
    def log_message(self, fmt, *args):
        if self.server.verbose:
            sys.stderr.write("  %s %s\n" % (self.command, self.path))

    def _send(self, status, ctype, body, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self):
        path, _, query = self.path.partition("?")
        cm = self.server.codemap
        if self.command in ("GET", "HEAD"):
            res = cm.handle(path, query)
            if res:
                self._send(*res)
                return
        if self.server.app and self.headers.get("Upgrade") and "upgrade" in self.headers.get("Connection", "").lower():
            self._tunnel()
        elif self.server.app:
            self._proxy()
        elif path in ("/", "") and self.command in ("GET", "HEAD"):
            self.send_response(302)
            self.send_header("Location", cm.prefix + "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self._send(404, "text/plain; charset=utf-8", b"Code Mapper has no app to send this to. "
                       b"Start it with --app http://127.0.0.1:PORT to put it in front of your app.\n")

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _handle

    # ---------------------------------------------------------------- proxy
    def _proxy(self):
        app = self.server.app
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {}
        for k, v in self.headers.items():
            if k.lower() in HOP or k.lower() in ("host", "accept-encoding", "content-length"):
                continue
            headers[k] = v
        headers["Host"] = app.netloc
        headers["Accept-Encoding"] = "identity"      # so HTML pages can be read and changed
        headers["X-Forwarded-Host"] = self.headers.get("Host", "")
        headers["X-Forwarded-Proto"] = "http"
        for k in [k for k in headers if k.lower() == "origin"]:
            # To the app, a page it sent is posting back to itself (Django and
            # ASP.NET check this before accepting a form).
            if headers[k].split("://", 1)[-1] == self.headers.get("Host", ""):
                headers[k] = f"{app.scheme}://{app.netloc}"
        if body is not None:
            headers["Content-Length"] = str(len(body))
        conn = _connect(app)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException) as e:
            self._send(502, "text/html; charset=utf-8", BAD_GATEWAY.format(app=app.geturl(), err=e).encode())
            return
        try:
            self._relay(resp)
        finally:
            conn.close()

    def _relay(self, resp):
        ctype = resp.getheader("Content-Type", "")
        is_html = ("text/html" in ctype.lower() and not resp.getheader("Content-Encoding")
                   and self.command != "HEAD" and resp.status not in (204, 304))
        out_headers = []
        for k, v in resp.getheaders():
            low = k.lower()
            if low in HOP or low == "content-length":
                continue
            if low in ("content-security-policy", "content-security-policy-report-only"):
                continue                               # the viewer's script must be allowed to run
            if low == "location":
                v = self._local(v)
            if low == "set-cookie":
                v = re.sub(r";\s*Domain=[^;]*", "", v, flags=re.I)
                v = re.sub(r";\s*Secure\b", "", v, flags=re.I)
                v = re.sub(r";\s*SameSite=None", "; SameSite=Lax", v, flags=re.I)
            out_headers.append((k, v))
        if is_html:
            body = resp.read(MAX_HTML + 1)
            if len(body) <= MAX_HTML:
                body = self.server.codemap.inject(body)
            self.send_response(resp.status, resp.reason)
            for k, v in out_headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(resp.status, resp.reason)
        for k, v in out_headers:
            self.send_header(k, v)
        length = resp.getheader("Content-Length")
        if length is not None:
            self.send_header("Content-Length", length)
        self.end_headers()
        if self.command == "HEAD":
            return
        # Stream anything else as it arrives (downloads, server-sent events).
        try:
            while True:
                chunk = resp.read1(CHUNK) if hasattr(resp, "read1") else resp.read(CHUNK)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ------------------------------------------------------------ websockets
    def _tunnel(self):
        """Pass a WebSocket (or other Upgrade) connection straight through, so a
        dev server's live reload (Vite, Next.js, webpack) keeps working."""
        app = self.server.app
        self.close_connection = True
        try:
            upstream = _raw_connect(app)
        except OSError as e:
            self._send(502, "text/plain; charset=utf-8", f"Code Mapper can't reach the app: {e}\n".encode())
            return
        lines = [f"{self.command} {self.path} HTTP/1.1"]
        mine = self.headers.get("Host", "")
        for k, v in self.headers.items():
            low = k.lower()
            if low == "host":
                v = app.netloc
            elif low == "origin" and mine and v.split("://", 1)[-1] == mine:
                v = f"{app.scheme}://{app.netloc}"       # to the app, the page came from itself
            elif low in ("proxy-connection", "proxy-authorization"):
                continue
            lines.append(f"{k}: {v}")
        try:
            upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
            client = self.connection
            client.settimeout(None)
            upstream.settimeout(None)
            _pipe(client, upstream)
        except OSError:
            pass
        finally:
            try:
                upstream.close()
            except OSError:
                pass

    def _local(self, location):
        """A redirect to the app's own address becomes one to this server."""
        app = self.server.app
        parts = urlsplit(location)
        if parts.netloc and parts.netloc == app.netloc:
            return parts._replace(scheme="", netloc="").geturl() or "/"
        return location


LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _tls(app):
    """TLS settings for the app. An app on this computer (such as ASP.NET's
    https://localhost:7001) usually has a self-signed development certificate,
    which can't be checked, so for localhost only it is accepted as is."""
    if app.hostname in LOCAL_HOSTS or (app.hostname or "").endswith(".localhost"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context()


def _connect(app):
    """A connection to the app, through the computer's web proxy when it has one
    and the app isn't on this machine."""
    secure = app.scheme == "https"
    port = app.port or (443 if secure else 80)
    proxy = getproxies().get(app.scheme)
    if proxy and not proxy_bypass(app.hostname):
        p = urlsplit(proxy if "://" in proxy else "http://" + proxy)
        if secure:
            conn = http.client.HTTPSConnection(p.hostname, p.port or 8080, timeout=300, context=_tls(app))
            conn.set_tunnel(app.hostname, port)
            return conn
    if secure:
        return http.client.HTTPSConnection(app.hostname, port, timeout=300, context=_tls(app))
    return http.client.HTTPConnection(app.hostname, port, timeout=300)


def _raw_connect(app):
    """A plain socket to the app (TLS for https), for tunnelled connections."""
    secure = app.scheme == "https"
    port = app.port or (443 if secure else 80)
    sock = socket.create_connection((app.hostname, port), timeout=30)
    if secure:
        sock = _tls(app).wrap_socket(sock, server_hostname=app.hostname)
    return sock


def _pipe(a, b):
    """Copy bytes both ways until either side closes."""
    peers = {a: b, b: a}
    while True:
        # TLS can hold bytes that select() can't see.
        ready = [s for s in (a, b) if isinstance(s, ssl.SSLSocket) and s.pending()]
        if not ready:
            ready, _, broken = select.select([a, b], [], [a, b], 300)
            if broken or not ready:
                return
        for s in ready:
            try:
                data = s.recv(CHUNK)
            except (ssl.SSLWantReadError, BlockingIOError):
                continue
            if not data:
                return
            peers[s].sendall(data)


BAD_GATEWAY = """<!DOCTYPE html><meta charset="utf-8"><title>App not answering</title>
<body style="font:15px/1.5 system-ui;background:#0e1014;color:#ebedf2;padding:40px;max-width:640px">
<h2 style="color:#ff9138">Code Mapper can't reach the app</h2>
<p>It tried <code>{app}</code> and got: <code>{err}</code></p>
<p>Make sure the app is running there, then reload this page.
You can still look at the code on its own at <a style="color:#ff9138" href="/__codemap/">/__codemap/</a>.</p>
</body>"""


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, codemap, app=None, verbose=False):
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, Handler)
        self.codemap = codemap
        self.app = urlsplit(app) if app else None
        self.verbose = verbose


def normalize_app(url):
    """'5000' or 'localhost:5000' or 'http://localhost:5000/' -> 'http://localhost:5000'."""
    url = url.strip()
    if url.isdigit():
        url = "127.0.0.1:" + url
    if "://" not in url:
        url = "http://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{url!r} doesn't look like an app address, such as http://127.0.0.1:5000")
    return f"{parts.scheme}://{parts.netloc}"
