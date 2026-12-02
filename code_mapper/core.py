"""The part every way of running Code Mapper shares: settings, the file index,
the cached graph, and the answers to the viewer's requests.

Everything the viewer asks for lives under one prefix (``/__codemap`` by
default), so it never collides with the app's own addresses:

    /__codemap/                 the viewer on its own (no app needed)
    /__codemap/window           the popped-out window
    /__codemap/code-mapper.js   the viewer's script and styles
    /__codemap/code-mapper.css
    /__codemap/api/tree         the folders and files
    /__codemap/api/file?path=   one file's text (only files in the tree)
    /__codemap/api/raw?path=    one image, for the code view
    /__codemap/api/graph        the shapes and arrows

It only ever serves files from the repo that pass the checks in files.py, and
the graph built from them. It never reads environment variable values,
.env files or rows from a database.
"""
import json
import os
import threading
import time
from urllib.parse import parse_qs, quote

from . import __version__, graph
from .files import FileIndex

PREFIX = "/__codemap"
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
CONFIG_NAMES = ("code-mapper.json", "codemap.json")


def load_config(root, path=None):
    """Settings from code-mapper.json at the repo root, if there is one."""
    candidates = [path] if path else [os.path.join(root, n) for n in CONFIG_NAMES]
    for p in candidates:
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError(f"{p} should hold a JSON object")
            return data
    return {}


class CodeMap:
    """One repo, read on demand and read again when its files change."""

    def __init__(self, root=".", config=None, exclude=(), prefix=PREFIX):
        self.root = os.path.realpath(root)
        self.config = dict(config if config is not None else load_config(self.root))
        self.prefix = prefix.rstrip("/")
        patterns = list(self.config.get("exclude", [])) + list(exclude)
        self.files = FileIndex(self.root, exclude=patterns)
        self._graph = None
        self._checked = 0.0
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- data
    def _fresh(self):
        """Walk the repo again at most every two seconds."""
        now = time.monotonic()
        if now - self._checked < 2:
            return False
        self._checked = now
        return self.files.refresh()

    def graph(self):
        with self._lock:
            if self._fresh() or self._graph is None:
                self._graph = graph.build(self.files, self.config)
            return self._graph

    def tree(self):
        with self._lock:
            self._fresh()
            return self.files.tree(self.config.get("name"))

    # ------------------------------------------------------------- answers
    def handle(self, path, query="", script_root=""):
        """Answer a request under the prefix.

        Returns (status, content_type, body_bytes, extra_headers), or None
        when the path isn't Code Mapper's.
        """
        if path != self.prefix and not path.startswith(self.prefix + "/"):
            return None
        sub = path[len(self.prefix):] or "/"
        q = {k: v[0] for k, v in parse_qs(query).items()}
        base = script_root.rstrip("/") + self.prefix
        try:
            if sub in ("/", "/index.html"):
                return self._page("standalone", base)
            if sub == "/window":
                return self._page("popup", base)
            if sub in ("/code-mapper.js", "/code-mapper.css"):
                return self._static(sub[1:])
            if sub == "/api/tree":
                return self._json(self.tree())
            if sub == "/api/graph":
                return self._json(self.graph())
            if sub == "/api/file":
                return self._file(q.get("path", ""), base)
            if sub == "/api/raw":
                return self._raw(q.get("path", ""))
            if sub == "/api/info":
                return self._json({"name": self.config.get("name") or os.path.basename(self.root),
                                   "version": __version__})
        except Exception as e:  # keep the app running whatever happens here
            return self._json({"error": f"Code Mapper hit a problem: {type(e).__name__}: {e}"}, 500)
        return self._json({"error": "Not found"}, 404)

    def _json(self, data, status=200):
        body = json.dumps(data, default=list).encode("utf-8")
        return status, "application/json; charset=utf-8", body, {"Cache-Control": "no-cache"}

    def _static(self, name):
        with open(os.path.join(WEB_DIR, name), "rb") as f:
            body = f.read()
        ctype = "text/css; charset=utf-8" if name.endswith(".css") else "text/javascript; charset=utf-8"
        return 200, ctype, body, {"Cache-Control": "no-cache"}

    def _file(self, rel, base):
        try:
            info, text = self.files.read_text(rel)
        except (KeyError, OSError):
            return self._json({"error": "That file isn't available in Code Mapper."}, 404)
        out = {"path": info["path"], "size": info["size"], "lang": info["lang"]}
        if text is None:
            out["binary"] = True
            if self._is_image(rel):
                out["image"] = f"{base}/api/raw?path={quote(rel)}"
        else:
            out["text"] = text
        return self._json(out)

    def _is_image(self, rel):
        try:
            return bool(self.files.read_image(rel))
        except (KeyError, OSError):
            return False

    def _raw(self, rel):
        try:
            img = self.files.read_image(rel)
        except (KeyError, OSError):
            img = None
        if not img:
            return self._json({"error": "Only images can be opened this way."}, 404)
        ctype, body = img
        # An SVG could carry script; this stops it running if opened directly.
        return 200, ctype, body, {"Cache-Control": "no-cache", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
                                  "X-Content-Type-Options": "nosniff"}

    def _page(self, mode, base):
        name = self.config.get("name") or os.path.basename(self.root)
        cfg = {"base": base, mode: True}
        html = PAGE_HTML.format(
            title=_esc(f"{name} · Code Mapper" if mode == "standalone" else "Code Mapper"),
            base=_esc(base), cfg=json.dumps(cfg).replace("</", "<\\/"))
        return 200, "text/html; charset=utf-8", html.encode("utf-8"), {"Cache-Control": "no-cache"}

    # ----------------------------------------------------- page injection
    def snippet(self, script_root=""):
        """The tags added to the end of each of the app's pages."""
        base = script_root.rstrip("/") + self.prefix
        cfg = {"base": base, "root": script_root.rstrip("/")}
        cfg.update({k: v for k, v in (self.config.get("viewer") or {}).items() if k in ("button",)})
        return (f'\n<!-- Code Mapper -->\n<link rel="stylesheet" href="{_esc(base)}/code-mapper.css">\n'
                f'<script>window.CODEMAP = {json.dumps(cfg)};</script>\n'
                f'<script src="{_esc(base)}/code-mapper.js" defer></script>\n').encode("utf-8")

    def inject(self, body, script_root=""):
        """Put the viewer into an HTML page, just before </body>."""
        low = body.lower()
        if b"/code-mapper.js" in body:
            return body
        at = low.rfind(b"</body>")
        if at < 0:
            at = low.rfind(b"</html>")
        snip = self.snippet(script_root)
        return body + snip if at < 0 else body[:at] + snip + body[at:]


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="color-scheme" content="dark">
<title>{title}</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%23ff9138'/%3E%3Ctext x='16' y='21' font-family='monospace' font-size='13' font-weight='700' text-anchor='middle' fill='%23121212'%3E%26lt;/%26gt;%3C/text%3E%3C/svg%3E">
<link rel="stylesheet" href="{base}/code-mapper.css">
<style>html, body {{ margin: 0; height: 100%; background: #0e1014; color: #ebedf2; }}</style>
<script>window.CODEMAP = {cfg};</script>
<script src="{base}/code-mapper.js" defer></script>
</head>
<body></body>
</html>
"""
