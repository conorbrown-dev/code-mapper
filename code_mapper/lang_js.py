"""Reads JavaScript and TypeScript (including React .jsx/.tsx) without running it.

There is no JavaScript parser in Python's standard library, so this works in
two steps:

1. "Masking": a copy of each file where everything inside strings, template
   literals, comments and regular expressions is blanked out (line breaks are
   kept, so line numbers still match). In the masked copy every { and } is
   real code, so counting them finds where a function ends.
2. Patterns on the masked copy find functions, classes, arrow functions,
   imports, calls, Express/Next.js routes and React components.

Strings are read from the original text when they matter: URLs passed to
fetch(), SQL, template names.
"""
import os
import re

from . import externals
from .model import humanize, sql_table_uses

JS_EXT = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts")
RESOLVE_EXT = ["", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", "/index.js", "/index.ts", "/index.tsx", "/index.jsx"]
SERVER_PKGS = ("express", "fastify", "koa", "@koa/router", "koa-router", "hono", "@hono/", "restify", "@nestjs/", "next/server", "http", "node:http")
NOT_ROUTERS = {"axios", "$", "jQuery", "http", "https", "request", "superagent", "client", "api", "fetch", "ky", "got",
               "localStorage", "sessionStorage", "map", "params", "searchParams", "headers", "cache", "store", "Object", "Reflect",
               "formData", "url", "res", "req", "response", "this", "document", "window", "el", "node", "e"}
REGEX_BEFORE = set("(,=:[!&|?{};+-*%<>~^")
KEYWORDS = {"if", "for", "while", "switch", "catch", "function", "return", "typeof", "new", "await", "super", "import",
            "require", "console", "setTimeout", "setInterval", "Promise", "Array", "Object", "JSON", "String", "Number",
            "Boolean", "Date", "Math", "Error", "Set", "Map", "parseInt", "parseFloat", "fetch", "constructor", "else", "do",
            "try", "with", "delete", "void", "in", "of", "async", "yield", "this", "default", "case", "export", "class"}


def mask(text):
    """Blank strings, comments, template literals and regex literals."""
    out = list(text)
    i, n = 0, len(text)
    last = ""                      # last significant character in code

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif c == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
        elif c in "'\"" and not (last.isalnum() or last == "_"):
            # (after a letter it's an apostrophe in JSX text, like Don't, not a string)
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            blank(i + 1, min(j, n))
            i = j + 1
            last = c
        elif c == "`":
            j, depth = i + 1, 0
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "$" and j + 1 < n and text[j + 1] == "{":
                    depth += 1
                    j += 2
                    continue
                if text[j] == "}" and depth:
                    depth -= 1
                elif text[j] == "`" and not depth:
                    break
                j += 1
            blank(i + 1, min(j, n))
            i = j + 1
            last = "`"
        elif c == "/" and nxt != ">" and text[i - 1:i] != "<" and (last in REGEX_BEFORE or last == "" or re.search(r"\b(return|typeof|case|in|of)\s*$", text[max(0, i - 8):i])):
            j, in_class = i + 1, False
            while j < n and text[j] != "\n":
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "[":
                    in_class = True
                elif text[j] == "]":
                    in_class = False
                elif text[j] == "/" and not in_class:
                    break
                j += 1
            if j < n and text[j] == "/":
                blank(i + 1, j)
                i = j + 1
                last = "/r"
            else:
                i += 1
                last = c
        else:
            if not c.isspace():
                last = c
            i += 1
    return "".join(out)


def match_close(masked, i, open_ch="{", close_ch="}"):
    depth = 0
    for j in range(i, len(masked)):
        ch = masked[j]
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return j
    return len(masked) - 1


def expr_end(masked, i):
    """End of an expression starting at i: the first ; or newline at depth 0."""
    depth = 0
    for j in range(i, len(masked)):
        ch = masked[j]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                return j - 1
            depth -= 1
        elif depth == 0 and (ch == ";" or (ch == "\n" and j > i and masked[i:j].strip())):
            # a newline ends it unless the expression clearly continues
            rest = masked[j:j + 40].lstrip()
            if ch == ";" or not rest[:1] in (".", "?", ":", "+", "-", "*", "&", "|", ")"):
                return j
    return len(masked) - 1


DEF_PATTERNS = [
    ("function", re.compile(r"^[ \t]*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\(", re.M)),
    ("class", re.compile(r"^[ \t]*(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)", re.M)),
    ("arrow", re.compile(r"^[ \t]*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=\s*(?:async\s+)?(?:function\b[^(]*\(|(?:<[^>]*>)?\([^)]*\)\s*(?::\s*[^=]+?)?=>|[A-Za-z_$][\w$]*\s*=>|(?:React\.)?(?:memo|forwardRef|useCallback)\()", re.M)),
]


def line_of(text, idx):
    return text.count("\n", 0, idx) + 1


class JsFile:
    def __init__(self, rel, src):
        self.rel = rel
        self.src = src
        self.lines = src.split("\n")
        self.masked = mask(src)
        self.defs = {}           # name -> node id
        self.ranges = []         # (start_idx, end_idx, name, kind)
        self.imports = {}        # local -> (resolved rel or None, imported name or '*' or 'default', package)
        self.ext_aliases = {}    # local -> external id
        self.jsx = bool(re.search(r"<[A-Z][\w.]*[\s/>]|return\s*\(\s*<|=>\s*\(?\s*<[a-zA-Z]", self.masked)) or rel.endswith((".jsx", ".tsx"))
        self.server = False
        self.routes = []         # (node id, path, methods)
        self.client_routes = []  # (component node id, path, [layout component ids])
        self.prefix_uses = []    # (prefix, local name)


class JsAnalyzer:
    def __init__(self, builder):
        self.b = builder
        self.files = {}

    def load(self):
        skip = self.b.config.get("diagram_exclude", [])
        for rel in sorted(self.b.files.files):
            low = rel.lower()
            name = low.rsplit("/", 1)[-1]
            if not low.endswith(JS_EXT) or ".min." in name or name.endswith(".d.ts"):
                continue
            if re.search(r"\.(test|spec|stories|config)\.[cm]?[jt]sx?$", name) or "/__tests__/" in "/" + low:
                continue
            if any(rel.startswith(s.rstrip("/") + "/") or rel == s for s in skip):
                continue
            src = self.b.files.source(rel)
            if src is None or len(src) > 200_000:
                continue
            # skip bundled / generated files: very long lines
            if max((len(l) for l in src.split("\n")), default=0) > 2000:
                continue
            self.files[rel] = JsFile(rel, src)

    # ------------------------------------------------------------ imports
    def resolve_path(self, jf, spec):
        if spec.startswith("."):
            base = os.path.normpath(os.path.join(os.path.dirname(jf.rel), spec)).replace(os.sep, "/")
        elif spec.startswith("@/") or spec.startswith("~/"):
            base = "src/" + spec[2:]
        elif spec.startswith("/"):
            base = spec.lstrip("/")
        else:
            return None
        for ext in RESOLVE_EXT:
            cand = base + ext
            if cand in self.files:
                return cand
        if spec.startswith("@/") and not base.startswith("src/"):
            return None
        for ext in RESOLVE_EXT:                      # "@/x" without a src folder
            cand = spec[2:] + ext if spec.startswith(("@/", "~/")) else None
            if cand and cand in self.files:
                return cand
        return None

    def collect_imports(self, jf):
        src = jf.src
        pkgs = []
        for m in re.finditer(r"^\s*import\s+(?:type\s+)?(.*?)\s+from\s+['\"]([^'\"]+)['\"]", src, re.M | re.S):
            clause, spec = m.group(1), m.group(2)
            if len(clause) > 400:
                continue
            target = self.resolve_path(jf, spec)
            pkgs.append(spec)
            default = re.match(r"^([A-Za-z_$][\w$]*)", clause)
            if default:
                jf.imports[default.group(1)] = (target, "default", spec)
            ns = re.search(r"\*\s+as\s+([A-Za-z_$][\w$]*)", clause)
            if ns:
                jf.imports[ns.group(1)] = (target, "*", spec)
            br = re.search(r"\{([^}]*)\}", clause)
            if br:
                for part in br.group(1).split(","):
                    part = part.strip().replace("type ", "")
                    if not part:
                        continue
                    name, _, alias = part.partition(" as ")
                    jf.imports[(alias or name).strip()] = (target, name.strip(), spec)
        for m in re.finditer(r"(?:const|let|var)\s+(\{[^}]*\}|[A-Za-z_$][\w$]*)\s*=\s*require\(\s*['\"]([^'\"]+)['\"]\s*\)", src):
            lhs, spec = m.group(1), m.group(2)
            target = self.resolve_path(jf, spec)
            pkgs.append(spec)
            if lhs.startswith("{"):
                for part in lhs.strip("{}").split(","):
                    name, _, alias = part.partition(":")
                    if name.strip():
                        jf.imports[(alias or name).strip()] = (target, name.strip(), spec)
            else:
                jf.imports[lhs] = (target, "*", spec)
        for m in re.finditer(r"require\(\s*['\"]([^'\"]+)['\"]\s*\)|^\s*import\s+['\"]([^'\"]+)['\"]", src, re.M):
            pkgs.append(m.group(1) or m.group(2))
        for local, (target, _name, spec) in jf.imports.items():
            ext = externals.js_external(spec) if target is None else None
            if ext:
                jf.ext_aliases[local] = (ext, spec)
        path = "/" + jf.rel
        jf.server = (any(p == s or p.startswith(s) for p in pkgs for s in SERVER_PKGS)
                     or "/pages/api/" in path or bool(re.search(r"/app/.*/route\.[jt]sx?$", path))
                     or ("process.env" in src and "document." not in src and "window." not in src and not jf.jsx and "module.exports" in src))
        if any(p.startswith("express") for p in pkgs):
            self.b.frameworks.add("Express")
        if "/pages/api/" in path or re.search(r"/app/.*/(route|page)\.[jt]sx?$", path) or any(p.startswith("next") for p in pkgs):
            self.b.frameworks.add("Next.js")
        if any(p == "react" or p.startswith("react-dom") for p in pkgs) or jf.rel.endswith((".jsx", ".tsx")):
            self.b.frameworks.add("React")

    # ------------------------------------------------------------ shapes
    def collect_defs(self, jf):
        m_text = jf.masked
        found = []
        for kind, rx in DEF_PATTERNS:
            for m in rx.finditer(m_text):
                name = m.group(1)
                start = m.start() + (len(m.group(0)) - len(m.group(0).lstrip()))
                if kind == "arrow":
                    arrow = m_text.find("=>", m.start(), m.end() + 1)
                    if arrow >= 0 and m_text[m.end() - 1] != "(":
                        k = arrow + 2
                        while k < len(m_text) and m_text[k] in " \t\r\n":
                            k += 1
                        end = match_close(m_text, k) if k < len(m_text) and m_text[k] == "{" else expr_end(m_text, k)
                    else:
                        op = m.end() - 1 if m_text[m.end() - 1] == "(" else m_text.find("(", m.start())
                        end = match_close(m_text, op, "(", ")")
                        # function expression: body is the next { }
                        if "function" in m.group(0):
                            br = m_text.find("{", end)
                            end = match_close(m_text, br) if br >= 0 else end
                else:
                    if kind == "function":
                        close_params = match_close(m_text, m.end() - 1, "(", ")")
                        br = m_text.find("{", close_params)
                    else:
                        br = m_text.find("{", m.end())
                    if br < 0:
                        continue
                    end = match_close(m_text, br)
                found.append((start, end, name, kind))
        found.sort(key=lambda t: (t[0], -t[1]))
        kept = []
        for f in found:
            if any(f[0] >= k[0] and f[1] <= k[1] for k in kept):
                continue                               # nested inside another shape
            kept.append(f)
        jf.ranges = kept
        for start, end, name, kind in kept:
            s_line, e_line = line_of(jf.src, start), line_of(jf.src, end)
            code = "\n".join(jf.lines[s_line - 1:e_line])
            is_component = False
            if name[:1].isupper() and jf.jsx and kind != "class" and re.search(r"return\s*\(?\s*<|=>\s*\(?\s*<", code):
                is_component = True
            nid = f"js:{jf.rel}:{name}"
            if nid in self.b.nodes:
                continue
            params = re.search(r"\(([^)]*)\)", jf.masked[start:end][:400])
            args = ", ".join(a.split("=")[0].split(":")[0].strip() for a in (params.group(1).split(",") if params else []) if a.strip())
            title = f"<{name}>" if is_component else (f"class {name}" if kind == "class" else f"{name}({args})")
            doc = self.doc_comment(jf, s_line)
            self.b.add_node({
                "id": nid, "layer": "page" if is_component else ("logic" if jf.server else "browser"),
                "kind": "component" if is_component else ("class" if kind == "class" else "function"),
                "name": name, "title": title, "file": jf.rel, "start": s_line, "end": e_line,
                "lang": "typescript" if jf.rel.endswith((".ts", ".tsx", ".mts", ".cts")) else "javascript",
                "code": code, "doc": doc, "route": None, "methods": None, "server": jf.server,
            })
            jf.defs[name] = nid
        self.leftover_node(jf)

    def doc_comment(self, jf, line):
        """A /** ... */ or // comment right above a function explains it."""
        k = line - 2
        out = []
        while k >= 0 and jf.lines[k].strip().startswith(("//", "*", "/*", "*/")):
            out.append(jf.lines[k].strip().lstrip("/*").rstrip("*/").strip())
            k -= 1
        return " ".join(reversed([o for o in out if o and not o.startswith("@")]))

    def leftover_node(self, jf):
        """Code at the top level of the file, outside every function: setup that
        runs as soon as the file loads (event listeners, app.listen, ...)."""
        covered = set()
        for start, end, _n, _k in jf.ranges:
            covered.update(range(line_of(jf.src, start), line_of(jf.src, end) + 1))
        keep = []
        for i, line in enumerate(jf.lines, 1):
            s = line.strip()
            if i in covered or not s or s.startswith(("//", "*", "/*", "import ", "'use strict'", '"use strict"')):
                continue
            if re.match(r"^(?:const|let|var)\s+\w+\s*=\s*require\(", s) or s in ("})();", "})()", "(function () {", "(function() {", "(() => {", "})", "});"):
                continue
            keep.append(i)
        if not jf.ranges or len(keep) >= 4:
            if not jf.ranges:
                keep = list(range(1, len(jf.lines) + 1))
            if not keep:
                return
            chunks, prev = [], None
            for i in keep:
                if prev is not None and i != prev + 1:
                    chunks.append("    // …")
                chunks.append(jf.lines[i - 1])
                prev = i
            nid = f"js:{jf.rel}:<file>"
            name = jf.rel.rsplit("/", 1)[-1]
            whole = not jf.ranges
            self.b.add_node({
                "id": nid, "layer": "logic" if jf.server else "browser", "kind": "jsfile" if whole else "module",
                "name": name, "title": name if whole else f"{name} (runs when loaded)", "file": jf.rel,
                "start": keep[0], "end": keep[-1],
                "lang": "typescript" if jf.rel.endswith((".ts", ".tsx")) else "javascript",
                "code": "\n".join(chunks), "route": None, "methods": None, "server": jf.server,
                "explain": ("This whole file runs when it is loaded." if whole else
                            "The lines of this file that sit outside any function. They run once, as soon as the file "
                            "loads: setting things up and connecting functions to events such as clicks."),
            })
            jf.defs.setdefault("<file>", nid)

    # ------------------------------------------------------------ routes
    def collect_routes(self, jf):
        m_text = jf.masked
        # Express / Koa / Fastify style: app.get('/path', handler)
        if jf.server:
            for m in re.finditer(r"\b([A-Za-z_$][\w$]*)\.(get|post|put|patch|delete|all|route)\s*\(", m_text):
                owner, verb = m.group(1), m.group(2)
                if owner in NOT_ROUTERS:
                    continue
                open_at = m.end() - 1
                close = match_close(m_text, open_at, "(", ")")
                args_src = jf.src[open_at + 1:close]
                pm = re.match(r"\s*['\"`](/[^'\"`]*)['\"`]", args_src)
                if not pm:
                    continue
                path = pm.group(1)
                methods = ["ALL" if verb in ("all", "route") else verb.upper()]
                # last argument: a handler name, or an inline function
                last = self.split_args(m_text[open_at + 1:close])[-1].strip() if self.split_args(m_text[open_at + 1:close]) else ""
                target = None
                hm = re.match(r"^([A-Za-z_$][\w$]*)(?:\.([A-Za-z_$][\w$]*))?$", last)
                if hm:
                    target = self.resolve_call(jf, hm.group(0))
                if target:
                    node = self.b.nodes[target]
                    node.update(layer="route", route=path, methods=methods)
                    jf.routes.append((target, path, methods))
                else:
                    s_line, e_line = line_of(jf.src, m.start()), line_of(jf.src, close)
                    nid = f"js:{jf.rel}:{methods[0]} {path}@{s_line}"
                    covering = [r for r in jf.ranges if r[0] <= m.start() <= r[1]]
                    code = "\n".join(jf.lines[s_line - 1:e_line])
                    self.b.add_node({"id": nid, "layer": "route", "kind": "function", "name": f"{methods[0]} {path}",
                                     "title": f"{owner}.{verb}('{path}')", "file": jf.rel, "start": s_line, "end": e_line,
                                     "lang": "typescript" if jf.rel.endswith((".ts", ".tsx")) else "javascript",
                                     "code": code, "route": path, "methods": methods, "doc": "", "server": True,
                                     "inside": covering[0][2] if covering else None})
                    jf.routes.append((nid, path, methods))
                    jf.ranges.append((m.start(), close, nid, "route"))
            for m in re.finditer(r"\.use\(\s*['\"`](/[^'\"`]*)['\"`]\s*,\s*([A-Za-z_$][\w$]*)", jf.src):
                jf.prefix_uses.append((m.group(1), m.group(2)))
        # Next.js app router: app/api/users/[id]/route.ts exports GET/POST
        nm = re.search(r"(?:^|/)app(/.*)?/route\.[jt]sx?$", jf.rel)
        if nm:
            path = re.sub(r"\[\.\.\.(\w+)\]", r"*", re.sub(r"\[(\w+)\]", r":\1", nm.group(1) or "/"))
            path = re.sub(r"/\([^)]*\)", "", path) or "/"
            for verb in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                if verb in jf.defs:
                    self.b.nodes[jf.defs[verb]].update(layer="route", route=path, methods=[verb])
                    jf.routes.append((jf.defs[verb], path, [verb]))
        pm = re.search(r"(?:^|/)pages(/api/.*)\.[jt]sx?$", jf.rel)
        if pm:
            path = re.sub(r"\[(\w+)\]", r":\1", re.sub(r"/index$", "", pm.group(1)))
            dm = re.search(r"export\s+default\s+(?:async\s+)?function\s+(\w+)|export\s+default\s+(\w+)", jf.masked)
            target = jf.defs.get((dm.group(1) or dm.group(2))) if dm else None
            if target:
                self.b.nodes[target].update(layer="route", route=path, methods=["ALL"])
                jf.routes.append((target, path, ["ALL"]))

    # ------------------------------------------------------- React pages
    def collect_client_routes(self, jf):
        """Screens a React app shows for an address: React Router's <Route>
        tags and route objects, and Next.js page files."""
        if not jf.server:
            if re.search(r"<Route\b", jf.masked):
                self._jsx_routes(jf)
            for m in re.finditer(r"\b(?:create(?:Browser|Hash|Memory)Router|useRoutes)\s*\(", jf.masked):
                self._object_routes(jf, m.end())
        self._next_pages(jf)

    def _component(self, jf, name):
        if not name:
            return None
        target = self.resolve_call(jf, name)
        if target and self.b.nodes[target]["kind"] == "component":
            return target
        return None

    def _add_screen(self, jf, comp, path, shells):
        path = "/" + path.strip("/") if path not in ("", "/") else "/"
        path = re.sub(r"/+", "/", path)
        shells = [s for s in dict.fromkeys(shells) if s and s != comp]
        jf.client_routes.append((comp, path, shells))

    def _router_shell(self, jf, at):
        """The component whose code holds the route list (usually App)."""
        covering = [r for r in jf.ranges if r[0] <= at <= r[1] and r[3] != "route"]
        if covering:
            return jf.defs.get(covering[0][2])
        return None

    def _jsx_routes(self, jf):
        m_text, src = jf.masked, jf.src
        stack = []                                   # (path, layout component) of open <Route>s
        for m in re.finditer(r"<Route\b|</Route\s*>", m_text):
            if m.group(0).startswith("</"):
                if stack:
                    stack.pop()
                continue
            # the end of this tag: the first > outside { }
            i, depth = m.end(), 0
            while i < len(m_text):
                ch = m_text[i]
                if ch in "{([":
                    depth += 1
                elif ch in "})]":
                    depth -= 1
                elif ch == ">" and depth == 0:
                    break
                i += 1
            tag = src[m.start():i + 1]
            closed = m_text[i - 1:i] == "/"
            pm = re.search(r"\bpath\s*=\s*\{?\s*[\"'`]([^\"'`]*)[\"'`]", tag)
            em = (re.search(r"\belement\s*=\s*\{\s*<\s*([A-Z][\w$.]*)", tag)
                  or re.search(r"\b(?:component|Component)\s*=\s*\{\s*([A-Z][\w$.]*)\s*\}", tag))
            parent = stack[-1][0] if stack else ""
            if pm:
                p = pm.group(1)
                path = p if p.startswith("/") else parent.rstrip("/") + "/" + p
            else:
                path = parent                            # an index route or a layout with no path
            comp = self._component(jf, em.group(1) if em else None)
            shells = [s[1] for s in stack] + [self._router_shell(jf, m.start())]
            if comp and closed and (pm or re.search(r"\bindex\b", tag)):
                self._add_screen(jf, comp, path or "/", shells)
            if not closed:
                stack.append((path, comp))

    def _object_routes(self, jf, open_paren):
        m_text = jf.masked
        i = open_paren
        while i < len(m_text) and m_text[i] in " \t\r\n":
            i += 1
        if i < len(m_text) and m_text[i] != "[":
            # a variable that holds the list: useRoutes(routes)
            vm = re.match(r"([A-Za-z_$][\w$]*)", m_text[i:])
            if not vm:
                return
            dm = re.search(r"(?:const|let|var)\s+" + re.escape(vm.group(1)) + r"\s*(?::[^=]+)?=\s*\[", m_text)
            if not dm:
                return
            i = dm.end() - 1
        if i >= len(m_text) or m_text[i] != "[":
            return
        self._route_array(jf, i, "", [self._router_shell(jf, open_paren)])

    def _route_array(self, jf, open_bracket, parent, shells, depth=0):
        if depth > 8:
            return
        m_text, src = jf.masked, jf.src
        close = match_close(m_text, open_bracket, "[", "]")
        k = open_bracket + 1
        while k < close:
            if m_text[k] == "{":
                end = match_close(m_text, k)
                self._route_object(jf, k, end, parent, shells, depth)
                k = end + 1
            elif m_text[k] in "([":
                k = match_close(m_text, k, m_text[k], ")" if m_text[k] == "(" else "]") + 1
            else:
                k += 1

    def _route_object(self, jf, start, end, parent, shells, depth):
        m_text, src = jf.masked, jf.src
        props, k, level, key_at = {}, start + 1, 0, start + 1
        # split the object's own properties at its top-level commas
        parts, seg = [], start + 1
        while k < end:
            ch = m_text[k]
            if ch in "{([":
                level += 1
            elif ch in "})]":
                level -= 1
            elif ch == "," and level == 0:
                parts.append((seg, k))
                seg = k + 1
            k += 1
        parts.append((seg, end))
        for a, b2 in parts:
            km = re.match(r"\s*([A-Za-z_$][\w$]*)\s*:", m_text[a:b2])
            if km:
                props[km.group(1)] = (a + km.end(), b2)
        def value(key):
            if key not in props:
                return ""
            a, b2 = props[key]
            return src[a:b2].strip()
        pv = re.match(r"[\"'`]([^\"'`]*)[\"'`]", value("path"))
        p = pv.group(1) if pv else None
        path = parent if p is None else (p if p.startswith("/") else parent.rstrip("/") + "/" + p)
        name = None
        em = re.match(r"\(?\s*<\s*([A-Z][\w$.]*)", value("element"))
        if em:
            name = em.group(1)
        else:
            cm = re.match(r"([A-Z][\w$.]*)\s*$", value("Component") or value("component"))
            name = cm.group(1) if cm else None
        comp = self._component(jf, name)
        if comp and "children" not in props and (p is not None or value("index").startswith("true")):
            self._add_screen(jf, comp, path or "/", shells)
        if "children" in props:
            a, _b = props["children"]
            while a < end and m_text[a] in " \t\r\n":
                a += 1
            if m_text[a:a + 1] == "[":
                self._route_array(jf, a, path, shells + [comp], depth + 1)

    def _next_pages(self, jf):
        """Next.js: app/reports/[id]/page.tsx and pages/reports/[id].tsx."""
        rel = jf.rel
        if "Next.js" not in self.b.frameworks:
            return
        am = re.search(r"(?:^|/)app((?:/[^/]+)*)/page\.[jt]sx?$", rel)
        pm = re.search(r"(?:^|/)pages(/.*)\.[jt]sx?$", rel)
        if am:
            raw = am.group(1) or "/"
        elif pm and not pm.group(1).startswith("/api/") and not re.search(r"/_(app|document|error)$", pm.group(1)):
            raw = re.sub(r"/index$", "", pm.group(1)) or "/"
        else:
            return
        path = re.sub(r"/\([^)]*\)", "", raw)                       # (group) folders aren't in the address
        path = re.sub(r"\[\[?\.\.\.\w+\]?\]", "*", path)            # [...slug] catches the rest
        path = re.sub(r"\[(\w+)\]", r":\1", path) or "/"
        if re.search(r"/@\w+|/\(\.", path):                          # parallel and intercepting routes
            return
        dm = re.search(r"export\s+default\s+(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)|export\s+default\s+([A-Za-z_$][\w$]*)\s*;?\s*$",
                       jf.masked, re.M)
        name = (dm.group(1) or dm.group(2)) if dm else None
        comp = jf.defs.get(name) if name else None
        if not comp or self.b.nodes[comp]["kind"] != "component":
            return
        shells = []
        if am:
            # every layout.tsx in this folder or above wraps the page
            folder = rel.rsplit("/", 1)[0]
            top = rel[:rel.find("app/") + 4] if "app/" in rel else ""
            while folder and len(folder) + 1 >= len(top):
                for ext in (".tsx", ".jsx", ".js", ".ts"):
                    lf = self.files.get(folder + "/layout" + ext)
                    if lf:
                        lm = re.search(r"export\s+default\s+(?:async\s+)?function\s+([A-Za-z_$][\w$]*)|export\s+default\s+([A-Za-z_$][\w$]*)", lf.masked)
                        lname = (lm.group(1) or lm.group(2)) if lm else None
                        if lname in lf.defs:
                            shells.insert(0, lf.defs[lname])
                folder = folder.rsplit("/", 1)[0] if "/" in folder else ""
        else:
            base = rel[:rel.find("pages/") + 6] if "pages/" in rel else ""
            for ext in (".tsx", ".jsx", ".js", ".ts"):
                af = self.files.get(base + "_app" + ext)
                if af:
                    am2 = re.search(r"export\s+default\s+(?:function\s+)?([A-Za-z_$][\w$]*)", af.masked)
                    if am2 and am2.group(1) in af.defs:
                        shells.append(af.defs[am2.group(1)])
        self.b.nodes[comp]["next"] = True
        self._add_screen(jf, comp, path, shells)

    def split_args(self, masked_args):
        parts, depth, cur = [], 0, ""
        for ch in masked_args:
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        if cur.strip():
            parts.append(cur)
        return parts

    # ------------------------------------------------------------ links
    def resolve_call(self, jf, name):
        parts = name.split(".")
        if len(parts) == 1 and parts[0] in jf.defs:
            return jf.defs[parts[0]]
        if parts[0] in jf.imports:
            target, imported, _spec = jf.imports[parts[0]]
            if not target or target not in self.files:
                return None
            tf = self.files[target]
            if imported == "*":
                return tf.defs.get(parts[1]) if len(parts) > 1 else None
            if imported == "default":
                dm = re.search(r"export\s+default\s+(?:async\s+)?(?:function|class)?\s*([A-Za-z_$][\w$]*)", tf.masked)
                if dm and dm.group(1) in tf.defs:
                    return tf.defs[dm.group(1)]
                if len(parts) > 1:
                    return tf.defs.get(parts[1])
                return None
            return tf.defs.get(imported)
        return None

    def link(self, jf):
        b = self.b
        globals_ = self.global_names
        spans = [(jf.defs.get(name) if kind != "route" else name, name, jf.masked[s:e + 1], jf.src[s:e + 1])
                 for s, e, name, kind in jf.ranges]
        if "<file>" in jf.defs and (b.nodes[jf.defs["<file>"]]["kind"] == "module" or not jf.ranges):
            code = b.nodes[jf.defs["<file>"]]["code"]
            spans.append((jf.defs["<file>"], "<file>", mask(code), code))
        for nid, name, body_m, body in spans:
            if not nid or nid not in b.nodes:
                continue
            node = b.nodes[nid]
            seen = set()
            for cm in re.finditer(r"(?<![\w$.])((?:[A-Za-z_$][\w$]*\.)?[A-Za-z_$][\w$]*)\s*\(", body_m):
                call = cm.group(1)
                if call in seen or call.split(".")[-1] in KEYWORDS or call == name:
                    continue
                seen.add(call)
                target = self.resolve_call(jf, call)
                if not target and "." not in call and not jf.imports and call in globals_ and not jf.server:
                    target = globals_[call]
                if target and target != nid:
                    b.edge(nid, target, "calls")
            for comp in set(re.findall(r"<([A-Z][\w$]*)[\s/>]", body)):
                target = self.resolve_call(jf, comp)
                if target and b.nodes[target]["kind"] == "component":
                    b.edge(nid, target, "renders")
            if not jf.server or node["layer"] == "route":
                for _fn, url in re.findall(r"\b(fetch|axios(?:\.\w+)?|\$\.(?:get|post|ajax|getJSON)|\.open|useSWR|useFetch|ky(?:\.\w+)?)\(\s*(?:['\"]\w+['\"]\s*,\s*)?[`'\"](/[^`'\"]*)[`'\"]", body):
                    b.fact("url", nid, re.sub(r"\$\{[^}]*\}", "x", url), verb="requests")
                for url in re.findall(r"\burl\s*:\s*[`'\"](/[^`'\"]*)[`'\"]", body):
                    b.fact("url", nid, re.sub(r"\$\{[^}]*\}", "x", url), verb="requests")
                for url in re.findall(r"(?:location\.href\s*=|location\.assign\(|navigate\(|router\.push\(|redirect\()\s*[`'\"](/[^`'\"]*)[`'\"]", body):
                    b.fact("url", nid, re.sub(r"\$\{[^}]*\}", "x", url), verb="redirects to" if jf.server else "goes to")
                if jf.jsx:
                    # <Link to="/reports">, <NavLink to=...>, <a href="/...">, Next's <Link href=...>
                    for url in re.findall(r"<(?:Link|NavLink|a)\b[^>]*?\b(?:to|href)\s*=\s*\{?\s*[`'\"](/[^`'\"]*)[`'\"]", body):
                        b.fact("url", nid, re.sub(r"\$\{[^}]*\}", "x", url), verb="links to")
            for tm in re.finditer(r"\.render\(\s*['\"`]([^'\"`]+)['\"`]\s*(?:,\s*\{([^}]*)\})?", body):
                names = [re.split(r"[:\s]", p.strip())[0] for p in (tm.group(2) or "").split(",") if p.strip()]
                b.fact("template", nid, tm.group(1), verb="renders", names=[n for n in names if n])
            lits = re.findall(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"|`((?:[^`\\]|\\.)*)`", body)
            strings = "\n;\n".join("".join(g) for g in lits)
            if strings:
                for table, verb in sql_table_uses(strings, b.tables).items():
                    b.edge(nid, table, verb)
            for model, op in re.findall(r"\bprisma\.(\w+)\.(\w+)\(", body):
                table = b.tables.get(model.lower())
                if table:
                    b.edge(nid, table, "writes" if re.match(r"(create|update|delete|upsert)", op) else "reads")
            for var in re.findall(r"process\.env\.([A-Z_][A-Z0-9_]*)|process\.env\[['\"]([^'\"]+)['\"]\]|import\.meta\.env\.(\w+)", body):
                externals.link(b, nid, "env", next(v for v in var if v))
            for local, (ext, spec) in jf.ext_aliases.items():
                if re.search(r"(?<![\w$.])" + re.escape(local) + r"\b", body_m):
                    externals.link(b, nid, ext, spec)

    # ------------------------------------------------------------ run
    def run(self):
        self.load()
        if not self.files:
            return
        for jf in self.files.values():
            self.collect_imports(jf)
        for jf in self.files.values():
            self.collect_defs(jf)
        for jf in self.files.values():
            self.collect_routes(jf)
        for jf in self.files.values():
            self.collect_client_routes(jf)
        # Plain <script>-tag files share one global scope: a name defined once
        # in any browser file can be called from the others.
        counts = {}
        for jf in self.files.values():
            if not jf.server:
                for name, nid in jf.defs.items():
                    if name != "<file>":
                        counts.setdefault(name, []).append(nid)
        self.global_names = {k: v[0] for k, v in counts.items() if len(v) == 1}
        for jf in self.files.values():
            self.link(jf)
        # Prefixes: app.use('/api', usersRouter) where usersRouter comes from ./routes/users
        prefix_for = {}
        for jf in self.files.values():
            for prefix, local in jf.prefix_uses:
                if local in jf.imports and jf.imports[local][0]:
                    prefix_for[jf.imports[local][0]] = prefix.rstrip("/")
        for jf in self.files.values():
            pre = prefix_for.get(jf.rel, "")
            for nid, path, methods in jf.routes:
                full = (pre + path) if pre else path
                if full != path:
                    self.b.nodes[nid]["route"] = full
                self.b.fact("route", nid, full, methods=methods, names=[self.b.nodes[nid]["name"]])
        # React screens: each becomes a page of its own, and a route the
        # browser's address can be matched against.
        for jf in self.files.values():
            for comp, path, shells in jf.client_routes:
                node = self.b.nodes[comp]
                if not node.get("route"):
                    node.update(route=path, methods=["GET"], client=True)
                    self.b.fact("route", comp, path, methods=["GET"], client=True)
                key = "screen:" + path
                page = self.b.pages.setdefault(key, {
                    "title": humanize(re.sub(r"(Page|Screen|View|Route)$", "", node["name"]) or node["name"]),
                    "pieces": [comp], "react": True, "screen": comp, "shells": [], "routes": [comp], "full": False})
                for s in shells:
                    if s not in page["shells"]:
                        page["shells"].append(s)
                if "React Router" not in self.b.frameworks and not node.get("next"):
                    self.b.frameworks.add("React Router")
        self.browser_globals = self.global_names
