"""Reads Python files with the standard `ast` module (Python's own parser).

For each file it finds:
* top-level functions and classes (one shape each);
* web routes: Flask (@app.route, @bp.get, add_url_rule), FastAPI
  (@app.get, @router.post) and Django (path() in urls.py);
* database tables declared as SQLAlchemy, SQLModel or Django models;
* calls between functions, resolved through the file's imports;
* SQL inside strings, templates being rendered, redirects, and outside
  services (from imports such as requests or boto3);
* the top-of-file settings a function reads.

It never imports or runs the code it reads.
"""
import ast
import os
import re

from . import externals
from .model import sql_table_uses

ROUTE_ATTRS = {"route", "get", "post", "put", "patch", "delete", "head", "options", "api_route", "websocket"}
RENDER_FUNCS = {"render_template", "render", "TemplateResponse", "render_to_response", "render_to_string"}
DB_CALL_RE = re.compile(
    r"\b(execute|executemany|executescript|fetchone|fetchall|fetchmany|cursor|commit|rollback|"
    r"session\.(add|query|delete|merge|get|scalars|scalar)|objects\.|\.query\.|select\(|insert\(|update\()", re.I)
TEMPLATE_EXT = (".html", ".htm", ".jinja", ".jinja2", ".j2", ".txt", ".xml")
WRITE_HINTS = re.compile(r"\.(add|add_all|save|delete|create|bulk_create|update|insert|merge|commit|update_or_create|get_or_create)\(")
READ_HINTS = re.compile(r"\.(query|filter|filter_by|get|all|first|one|scalars|objects|select|exclude|order_by|count)\b|select\(")


def is_test_path(rel):
    parts = rel.split("/")
    name = parts[-1]
    return (any(p in ("tests", "test", "__tests__", "migrations", "alembic") for p in parts[:-1])
            or name.startswith("test_") or name.endswith("_test.py") or name in ("conftest.py", "setup.py", "noxfile.py"))


def module_name(rel):
    mod = rel[:-3].replace("/", ".")
    if mod.endswith(".__init__"):
        mod = mod[: -len(".__init__")]
    return mod


def dotted(node):
    """a.b.c for Name/Attribute chains, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def const_str(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):       # f"/reports/{x}" -> "/reports/{}"
        out = ""
        for v in node.values:
            out += v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "{x}"
        return out
    return None


def strings_in(node):
    """Every string written in this piece of code, joined, for spotting SQL."""
    return "\n;\n".join(n.value for n in ast.walk(node)
                         if isinstance(n, ast.Constant) and isinstance(n.value, str))


def first_sentence(doc):
    doc = " ".join((doc or "").split())
    if not doc:
        return ""
    m = re.match(r"(.+?[.!?])(\s|$)", doc)
    return m.group(1) if m else doc


class PyFile:
    def __init__(self, rel, src):
        self.rel = rel
        self.src = src
        self.lines = src.split("\n")
        self.tree = ast.parse(src)
        self.module = module_name(rel)
        self.package = self.module if rel.endswith("__init__.py") else self.module.rpartition(".")[0]
        self.defs = {}          # name -> node id
        self.imports = {}       # local name -> (module, attr or None)
        self.ext_aliases = {}   # local name -> external id
        self.prefixes = {}      # blueprint/router variable -> url prefix
        self.bp_names = {}      # blueprint variable -> blueprint name (Flask endpoints)
        self.models = {}        # class name -> table node id

    def snippet(self, start, end):
        return "\n".join(self.lines[start - 1:end])


class PythonAnalyzer:
    def __init__(self, builder):
        self.b = builder
        self.files = {}          # rel -> PyFile
        self.by_module = {}      # module name -> PyFile
        self.routes = []         # (node id, path, methods, endpoint names)
        self.def_list = []       # (PyFile, ast node, node id) for every function/class shape

    # ------------------------------------------------------------ reading
    def load(self):
        skip = self.b.config.get("diagram_exclude", [])
        for rel in sorted(self.b.files.files):
            if not rel.endswith(".py") or is_test_path(rel) or any(rel.startswith(s.rstrip("/") + "/") or rel == s for s in skip):
                continue
            src = self.b.files.source(rel)
            if src is None:
                continue
            try:
                pf = PyFile(rel, src)
            except (SyntaxError, ValueError):
                continue
            self.files[rel] = pf
            self.by_module[pf.module] = pf
            for root in ("src.", "app."):
                if pf.module.startswith(root):
                    self.by_module.setdefault(pf.module[len(root):], pf)

    def resolve_from(self, pf, node):
        if node.level:
            base = pf.package.split(".") if pf.package else []
            base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
            return ".".join(base + ([node.module] if node.module else []))
        return node.module or ""

    def collect_imports(self, pf):
        for item in ast.walk(pf.tree):
            if isinstance(item, ast.Import):
                for a in item.names:
                    local = a.asname or a.name.split(".")[0]
                    pf.imports[local] = (a.name if a.asname else a.name.split(".")[0], None)
                    ext = externals.py_external(a.name)
                    if ext:
                        pf.ext_aliases[local] = (ext, a.name)
            elif isinstance(item, ast.ImportFrom):
                mod = self.resolve_from(pf, item)
                for a in item.names:
                    if a.name == "*":
                        continue
                    local = a.asname or a.name
                    pf.imports[local] = (mod, a.name)
                    ext = externals.py_external(mod) or externals.py_external(f"{mod}.{a.name}")
                    if ext:
                        pf.ext_aliases[local] = (ext, mod)

    # ------------------------------------------------------------ shapes
    def is_model(self, cls):
        """A class that describes a database table (Django, SQLAlchemy, SQLModel)."""
        bases = [dotted(b) or "" for b in cls.bases]
        kw = {k.arg: k.value for k in cls.keywords}
        if any(b.endswith("models.Model") for b in bases):
            return True
        if any(b.endswith("SQLModel") for b in bases):
            return isinstance(kw.get("table"), ast.Constant) and kw["table"].value is True
        for s in cls.body:
            if isinstance(s, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in s.targets):
                return True
        if any(b in ("Base", "db.Model", "Model") or b.endswith(".Model") for b in bases):
            return any(isinstance(s, (ast.Assign, ast.AnnAssign)) and s.value is not None
                       and re.search(r"Column|mapped_column", ast.unparse(s.value)) for s in cls.body)
        return False

    def model_table(self, pf, cls):
        name = cls.name
        for s in cls.body:
            if isinstance(s, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in s.targets):
                v = const_str(s.value)
                if v:
                    name = v
        cols = []
        for s in cls.body:
            target = None
            if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
                target, value = s.targets[0].id, s.value
            elif isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name):
                target, value = s.target.id, s.value
            if not target or target.startswith("_") or target in ("Meta", "objects"):
                continue
            text = ast.unparse(value) if value is not None else ""
            if (re.search(r"Column|Field|mapped_column|relationship|ForeignKey|models\.", text)
                    or (isinstance(s, ast.AnnAssign) and value is None)):
                cols.append(target)
        start = min([d.lineno for d in cls.decorator_list] + [cls.lineno])
        node = self.b.add_table(name, file=pf.rel, start=start, end=cls.end_lineno, lang="python",
                                code=pf.snippet(start, cls.end_lineno), columns=cols,
                                model=cls.name,
                                explain=first_sentence(ast.get_docstring(cls)) or
                                f"A database table described as a Python class ({cls.name}). Each attribute is a "
                                f"column, and the library turns this class into SQL for you.")
        node["model"] = cls.name
        node["lang"] = "python"
        pf.models[cls.name] = node["id"]
        pf.defs[cls.name] = node["id"]
        return node

    def route_info(self, pf, fn):
        """(path, methods, owner variable) if the function is a decorated route."""
        for d in fn.decorator_list:
            if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ROUTE_ATTRS):
                continue
            path = const_str(d.args[0]) if d.args else None
            for kw in d.keywords:
                if kw.arg in ("rule", "path") and const_str(kw.value) is not None:
                    path = const_str(kw.value)
            if path is None or not (path == "" or path.startswith("/")):
                continue
            owner = dotted(d.func.value) or ""
            attr = d.func.attr
            methods = [attr.upper()] if attr not in ("route", "api_route", "websocket") else ["GET"]
            if attr == "websocket":
                methods = ["WS"]
            for kw in d.keywords:
                if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
                    methods = [e.value for e in kw.value.elts if isinstance(e, ast.Constant)] or methods
            return path, methods, owner
        return None

    def add_def(self, pf, item, route=None, inside=None):
        start = min([d.lineno for d in getattr(item, "decorator_list", [])] + [item.lineno])
        end = item.end_lineno
        nid = f"py:{pf.rel}:{item.name}"
        is_class = isinstance(item, ast.ClassDef)
        if is_class:
            title = f"class {item.name}"
        else:
            args = [a.arg for a in item.args.args]
            if args and args[0] in ("self", "cls"):
                args = args[1:]
            title = f"{'async ' if isinstance(item, ast.AsyncFunctionDef) else ''}{item.name}({', '.join(args)})"
        node = {
            "id": nid, "layer": "logic", "kind": "class" if is_class else "function",
            "name": item.name, "title": title, "file": pf.rel, "start": start, "end": end,
            "lang": "python", "code": pf.snippet(start, end), "route": None, "methods": None,
            "doc": ast.get_docstring(item) or "",
        }
        if route:
            path, methods, owner = route
            prefix = pf.prefixes.get(owner, "")
            full = (prefix.rstrip("/") + path) if prefix else path
            node.update(layer="route", route=full or "/", methods=methods)
            names = {item.name}
            if owner in pf.bp_names:
                names.add(f"{pf.bp_names[owner]}.{item.name}")
            self.routes.append((nid, full or "/", methods, names))
        self.b.add_node(node)
        pf.defs[item.name] = nid
        self.def_list.append((pf, item, nid))
        return node

    def collect_defs(self, pf):
        # Blueprint / router prefixes and names, e.g. bp = Blueprint("admin", __name__, url_prefix="/admin")
        for st in pf.tree.body:
            if isinstance(st, ast.Assign) and isinstance(st.value, ast.Call) and len(st.targets) == 1:
                fname = dotted(st.value.func) or ""
                var = dotted(st.targets[0])
                if fname.endswith("Blueprint"):
                    self.b.frameworks.add("Flask")
                    if st.value.args and const_str(st.value.args[0]):
                        pf.bp_names[var] = const_str(st.value.args[0])
                    for kw in st.value.keywords:
                        if kw.arg == "url_prefix" and const_str(kw.value):
                            pf.prefixes[var] = const_str(kw.value)
                elif fname.endswith("APIRouter"):
                    self.b.frameworks.add("FastAPI")
                    for kw in st.value.keywords:
                        if kw.arg == "prefix" and const_str(kw.value):
                            pf.prefixes[var] = const_str(kw.value)
                elif fname.endswith("Flask"):
                    self.b.frameworks.add("Flask")
                elif fname.endswith("FastAPI"):
                    self.b.frameworks.add("FastAPI")
        for item in pf.tree.body:
            if isinstance(item, ast.ClassDef):
                if self.is_model(item):
                    self.model_table(pf, item)
                else:
                    self.add_def(pf, item)
            elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.add_def(pf, item, self.route_info(pf, item))
                # App factories: routes defined inside create_app()
                for inner in item.body:
                    if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        r = self.route_info(pf, inner)
                        if r:
                            self.add_def(pf, inner, r)
        self.settings_node(pf)

    def settings_node(self, pf):
        stmts = [st for st in pf.tree.body if isinstance(st, (ast.Assign, ast.AnnAssign))]
        names = set()
        for st in stmts:
            for t in (st.targets if isinstance(st, ast.Assign) else [st.target]):
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        names.add(n.id)
        if not stmts:
            return
        chunks = []
        for st in stmts:
            s0 = st.lineno
            while s0 > 1 and pf.lines[s0 - 2].lstrip().startswith("#"):
                s0 -= 1
            chunks.append(pf.snippet(s0, st.end_lineno))
        fname = pf.rel.split("/")[-1]
        nid = f"py:{pf.rel}:<module>"
        self.b.add_node({
            "id": nid, "layer": "logic", "kind": "module", "name": "<module>",
            "title": f"{fname} settings (top of file)", "file": pf.rel,
            "start": stmts[0].lineno, "end": stmts[-1].end_lineno, "lang": "python",
            "code": "\n\n".join(chunks), "names": sorted(names), "route": None, "methods": None,
            "explain": f"Values set once when {fname} is first loaded, then shared by the functions in it.",
        })

    # ------------------------------------------------------------ links
    def resolve_name(self, pf, name):
        """A dotted name used in pf -> node id, through local defs and imports."""
        parts = name.split(".")
        if parts[0] in pf.defs and len(parts) == 1:
            return pf.defs[parts[0]]
        if parts[0] in pf.defs and len(parts) == 2 and parts[0] in pf.models:
            return pf.defs[parts[0]]                 # Report.query -> the reports table
        if parts[0] not in pf.imports:
            return None
        mod, attr = pf.imports[parts[0]]
        chain = mod.split(".") + ([attr] if attr else []) + parts[1:]
        # Find the longest module prefix that is a file in this repo; the next part is the name.
        for cut in range(len(chain), 0, -1):
            target = self.by_module.get(".".join(chain[:cut]))
            if target is not None:
                rest = chain[cut:]
                if not rest:
                    return None
                return target.defs.get(rest[0])
        return None

    def link_function(self, pf, item, nid):
        b = self.b
        node = b.nodes[nid]
        body = item.body if hasattr(item, "body") else []
        mod = b.nodes.get(f"py:{pf.rel}:<module>")
        loads = {n.id for st in body for n in ast.walk(st) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        if mod and loads & (set(mod["names"]) - {"app", "bp", "router", "api", "logger", "log"}):
            b.edge(nid, mod["id"], "uses")
        called = set()
        for sub in (n for st in body for n in ast.walk(st)):
            if isinstance(sub, ast.Call):
                name = dotted(sub.func)
                if name and not name.startswith("self."):
                    target = self.resolve_name(pf, name)
                    if target:
                        called.add(target)
                        tnode = b.nodes[target]
                        b.edge(nid, target, "uses" if tnode["kind"] == "table" else "calls")
                last = name.rsplit(".", 1)[-1] if name else ""
                if last in RENDER_FUNCS:
                    self.render_fact(pf, item, nid, sub)
                if last == "redirect" or last == "RedirectResponse":
                    for c in ast.walk(sub):
                        if isinstance(c, ast.Call) and (dotted(c.func) or "").endswith("url_for") and c.args and const_str(c.args[0]):
                            b.fact("endpoint", nid, const_str(c.args[0]), verb="redirects to")
                    if sub.args and const_str(sub.args[0]) and const_str(sub.args[0]).startswith("/"):
                        b.fact("url", nid, const_str(sub.args[0]), verb="redirects to")
                if last in ("getenv",) or name in ("os.environ.get", "environ.get"):
                    if sub.args and const_str(sub.args[0]):
                        externals.link(b, nid, "env", const_str(sub.args[0]))
                if last == "open" and len(sub.args) > 1 and isinstance(sub.args[1], ast.Constant) and any(c in str(sub.args[1].value) for c in "wa"):
                    externals.link(b, nid, "files")
            elif isinstance(sub, ast.Subscript) and dotted(sub.value) in ("os.environ", "environ"):
                key = const_str(sub.slice)
                if key:
                    externals.link(b, nid, "env", key)
            elif isinstance(sub, (ast.Name, ast.Attribute)) and isinstance(getattr(sub, "ctx", None), ast.Load):
                name = dotted(sub)
                if name and not name.startswith("self."):
                    root = name.split(".")[0]
                    if root in pf.ext_aliases:
                        ext, detail = pf.ext_aliases[root]
                        externals.link(b, nid, ext, detail)
                    target = self.resolve_name(pf, name)
                    if target and target not in called and target != nid:
                        tnode = b.nodes[target]
                        if tnode["kind"] == "table":
                            code = node["code"]
                            w = bool(WRITE_HINTS.search(code))
                            r = bool(READ_HINTS.search(code))
                            b.edge(nid, target, "reads & writes" if w and r else "writes" if w else "reads")
                        elif tnode["kind"] in ("function", "class"):
                            b.edge(nid, target, "uses")
        # SQL in this function's strings
        text = strings_in(item)
        if text:
            for table, verb in sql_table_uses(text, b.tables).items():
                b.edge(nid, table, verb)
        if DB_CALL_RE.search(node.get("code", "")) and any(e in ("db",) for e, _d in pf.ext_aliases.values()):
            externals.link(b, nid, "db")

    def render_fact(self, pf, fn, nid, call):
        tpl = None
        for a in call.args[:2]:
            s = const_str(a)
            if s and (s.endswith(TEMPLATE_EXT) or "/" in s):
                tpl = s
                break
        for kw in call.keywords:
            if kw.arg in ("template_name", "name") and const_str(kw.value):
                tpl = const_str(kw.value)
        if not tpl:
            return
        names = {k.arg for k in call.keywords if k.arg and k.arg not in ("template_name", "status_code")}
        # Django/FastAPI pass a dict: render(request, "x.html", {"a": 1}) or a variable holding one.
        for a in list(call.args) + [k.value for k in call.keywords if k.arg == "context"]:
            d = a
            if isinstance(a, ast.Name):
                for st in ast.walk(fn):
                    if isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == a.id for t in st.targets) and isinstance(st.value, ast.Dict):
                        d = st.value
            if isinstance(d, ast.Dict):
                names |= {const_str(k) for k in d.keys if const_str(k)}
            if isinstance(d, ast.Call) and dotted(d.func) == "dict":
                names |= {k.arg for k in d.keywords if k.arg}
        names.discard("request")
        self.b.fact("template", nid, tpl, verb="renders", names=sorted(names))

    def django_urls(self, pf):
        """path("reports/<int:id>/", views.detail, name="detail") in urls.py files."""
        if not pf.rel.endswith("urls.py"):
            return
        self.b.frameworks.add("Django")
        for call in ast.walk(pf.tree):
            if not (isinstance(call, ast.Call) and (dotted(call.func) or "").split(".")[-1] in ("path", "re_path", "url")):
                continue
            if len(call.args) < 2 or const_str(call.args[0]) is None:
                continue
            route = "/" + const_str(call.args[0]).lstrip("^").rstrip("$")
            view = call.args[1]
            if isinstance(view, ast.Call) and isinstance(view.func, ast.Attribute) and view.func.attr == "as_view":
                view = view.func.value
            name = dotted(view)
            target = self.resolve_name(pf, name) if name else None
            if not target:
                continue
            node = self.b.nodes[target]
            endpoint = None
            for kw in call.keywords:
                if kw.arg == "name" and const_str(kw.value):
                    endpoint = const_str(kw.value)
            node.update(layer="route", route=route, methods=node.get("methods") or ["GET"])
            self.routes.append((target, route, node["methods"], {endpoint} if endpoint else set()))
            self.b.edge(f"py:{pf.rel}:<module>", target, "sends requests to")

    def flask_add_url_rule(self, pf):
        for call in ast.walk(pf.tree):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "add_url_rule":
                rule = const_str(call.args[0]) if call.args else None
                endpoint = const_str(call.args[1]) if len(call.args) > 1 else None
                view = call.args[2] if len(call.args) > 2 else None
                for kw in call.keywords:
                    if kw.arg == "view_func":
                        view = kw.value
                    if kw.arg == "endpoint" and const_str(kw.value):
                        endpoint = const_str(kw.value)
                name = dotted(view) if view is not None else None
                target = self.resolve_name(pf, name) if name else None
                if rule and target:
                    node = self.b.nodes[target]
                    owner = dotted(call.func.value) or ""
                    full = pf.prefixes.get(owner, "").rstrip("/") + rule
                    node.update(layer="route", route=full, methods=["GET"])
                    self.routes.append((target, full, ["GET"], {endpoint or node["name"], node["name"]}))

    # ------------------------------------------------------------ run
    def run(self):
        self.load()
        if not self.files:
            return
        for pf in self.files.values():
            self.collect_imports(pf)
            if "django" in pf.src and ("models.Model" in pf.src or "urlpatterns" in pf.src):
                self.b.frameworks.add("Django")
        for pf in self.files.values():
            self.collect_defs(pf)
        for pf in self.files.values():
            self.django_urls(pf)
            self.flask_add_url_rule(pf)
        # SQL CREATE TABLE statements anywhere in Python strings
        for pf, item, nid in self.def_list:
            self.link_function(pf, item, nid)
        for pf in self.files.values():
            # module-level code that uses outside services (e.g. a client made at import time)
            mod_id = f"py:{pf.rel}:<module>"
            if mod_id in self.b.nodes:
                for st in pf.tree.body:
                    if isinstance(st, (ast.Assign, ast.AnnAssign)):
                        for n in ast.walk(st):
                            if isinstance(n, ast.Name) and n.id in pf.ext_aliases:
                                ext, detail = pf.ext_aliases[n.id]
                                externals.link(self.b, mod_id, ext, detail)
                            if isinstance(n, ast.Call) and (dotted(n.func) or "").endswith("getenv") and n.args and const_str(n.args[0]):
                                externals.link(self.b, mod_id, "env", const_str(n.args[0]))
                            if isinstance(n, ast.Subscript) and dotted(n.value) in ("os.environ", "environ") and const_str(n.slice):
                                externals.link(self.b, mod_id, "env", const_str(n.slice))
                            if isinstance(n, ast.Call) and (dotted(n.func) or "") in ("os.environ.get", "environ.get") and n.args and const_str(n.args[0]):
                                externals.link(self.b, mod_id, "env", const_str(n.args[0]))
        for nid, path, methods, names in self.routes:
            self.b.fact("route", nid, path, methods=methods, names=sorted(names))
