"""Puts the analyzers' findings together into the diagram: shapes, arrows
between them, and the list of pages.

Order matters a little: tables are found first (so code that mentions them
can point at them), then Python, JavaScript and templates, then every fact
("this form submits to /reports/new") is matched to the shape it means.
"""
import os
import re

from . import externals, lang_csharp, lang_java, lang_js, lang_python, lang_sql, lang_templates
from .model import LAYERS, Builder, humanize, path_matches, route_regex

LANG_NAMES = {"python": "Python", "javascript": "JavaScript", "typescript": "TypeScript", "django": "HTML templates",
              "xml": "HTML", "sql": "SQL", "csharp": "C#", "java": "Java"}


def build(files, config):
    b = Builder(files, config)
    lang_sql.run(b)
    for rel in sorted(files.files):
        if rel.endswith((".py", ".cs", ".java") + lang_js.JS_EXT):
            text = files.source(rel)
            if text and re.search(r"CREATE\s+(?:TEMP\w*\s+)?TABLE", text, re.I):
                lang_sql.tables_from_text(b, rel, text)
    py = lang_python.PythonAnalyzer(b)
    py.run()
    js = lang_js.JsAnalyzer(b)
    js.run()
    lang_templates.run(b)
    lang_csharp.CSharpAnalyzer(b).run()
    lang_java.JavaAnalyzer(b).run()
    lang_sql.link_refs(b)
    browser_file_nodes(b, js)
    resolve(b, js)
    finish(b)
    return to_json(b)


def browser_file_nodes(b, js):
    """Give every browser script a shape of its own, so a page's <script src>
    has something to point at, and the file points at its functions."""
    for jf in js.files.values():
        if jf.server:
            continue
        nid = f"js:{jf.rel}:<file>"
        name = jf.rel.rsplit("/", 1)[-1]
        if nid not in b.nodes:
            head = []
            for line in jf.lines[:12]:
                head.append(line)
                if not line.strip() and len(head) > 3:
                    break
            b.add_node({"id": nid, "layer": "browser", "kind": "jsfile", "name": name, "title": name,
                        "file": jf.rel, "start": 1, "end": len(head), "lang": "javascript", "code": "\n".join(head),
                        "explain": "A JavaScript file the browser downloads and runs. Its functions are in their own "
                                   "boxes, linked from here."})
        for fname, fid in jf.defs.items():
            if fid != nid:
                b.edge(nid, fid, "contains")


def resolve_template(b, name):
    """'home.html' / 'reports/detail.html' / 'index' (Express) -> a template path in the repo."""
    name = name.lstrip("/")
    cands = []
    for rel in b.pages:
        if b.pages[rel].get("react"):
            continue
        base = rel
        if rel == name or rel.endswith("/" + name):
            cands.append(rel)
        elif "." not in name.rsplit("/", 1)[-1]:
            stem = os.path.splitext(base)[0]
            if stem == name or stem.endswith("/" + name):
                cands.append(rel)
    if not cands:
        return None
    cands.sort(key=lambda r: (0 if "/templates/" in "/" + r or "/views/" in "/" + r else 1, len(r)))
    return cands[0]


def resolve(b, js):
    routes = []                     # (node id, regex, methods)
    endpoints = {}
    for kind, src, value, extra in b.facts:
        if kind == "route":
            b.nodes[src]["regex"] = route_regex(value, extra.get("ci"))
            routes.append((src, b.nodes[src]["regex"], extra.get("methods") or ["GET"], bool(extra.get("client"))))
            for name in extra.get("names") or []:
                endpoints.setdefault(name, src)
                endpoints.setdefault(name.split(".")[-1], src)
                endpoints.setdefault(name.split(":")[-1], src)

    def match_url(path, verb):
        path = path.split("?")[0].split("#")[0] or "/"
        hits = [(rid, methods, client) for rid, rx, methods, client in routes if path_matches(rx, path)]
        # A fetch() or a form goes to the server; moving around the app goes
        # to a screen the browser draws, when there is one for that address.
        if verb in ("requests", "submits to"):
            hits = [h for h in hits if not h[2]]
        elif any(h[2] for h in hits) and verb in ("goes to", "links to"):
            hits = [h for h in hits if h[2]]
        hits = [h[:2] for h in hits]
        if len(hits) > 1:
            want = {"POST", "PUT", "PATCH", "DELETE"} if verb == "submits to" else {"GET"}
            better = [h for h in hits if set(h[1]) & want or "ALL" in h[1]]
            hits = better or hits
            # prefer the most specific pattern (the longest fixed text)
            hits.sort(key=lambda h: -len(re.sub(r"<[^>]+>|\{[^}]+\}|:\w+|\*", "", b.nodes[h[0]]["route"] or "")))
            hits = hits[:1]
        return [h[0] for h in hits]

    render_vars = {}
    for p in b.pages.values():
        p.setdefault("routes", [])
        p.setdefault("parents", [])
        p.setdefault("includes", [])
    for kind, src, value, extra in b.facts:
        verb = extra.get("verb")
        if kind == "endpoint":
            target = endpoints.get(value) or endpoints.get(value.split(".")[-1]) or endpoints.get(value.split(":")[-1])
            if target:
                b.edge(src, target, verb)
        elif kind == "url":
            if value.startswith(("/static/", "/__codemap")):
                continue
            for target in match_url(value, verb):
                b.edge(src, target, verb)
        elif kind == "template":
            rel = resolve_template(b, value)
            if rel and b.pages[rel]["pieces"]:
                b.edge(src, b.pages[rel]["pieces"][0], "renders")
                if src not in b.pages[rel]["routes"]:
                    b.pages[rel]["routes"].append(src)
                render_vars.setdefault(rel, {}).setdefault(src, set()).update(extra.get("names") or [])
        elif kind == "template_ref":
            rel = resolve_template(b, value)
            owner = b.nodes[src].get("page")
            if rel and b.pages[rel]["pieces"] and rel != owner:
                b.edge(src, b.pages[rel]["pieces"][0], verb)
                if owner in b.pages:
                    (b.pages[owner]["parents"] if verb == "extends" else b.pages[owner]["includes"]).append(rel)
        elif kind == "script":
            if value.startswith(("http://", "https://", "//")):
                continue
            want = value.split("?")[0].lstrip("~").lstrip("/")
            cands = [r for r in js.files if r == want or r.endswith("/" + want)]
            if not cands:
                base = want.rsplit("/", 1)[-1]
                cands = [r for r in js.files if r.rsplit("/", 1)[-1] == base]
            if len(cands) >= 1:
                b.edge(src, f"js:{cands[0]}:<file>", "loads")
        elif kind == "jscalls":
            for name, target in js.global_names.items() if hasattr(js, "global_names") else []:
                if len(name) >= 3 and re.search(r"(?<![\w$.])" + re.escape(name) + r"\s*\(", value):
                    b.edge(src, target, "calls")

    # A form with method="post" and no action posts back to the address that showed it.
    for kind, src, value, extra in b.facts:
        if kind == "self_post" and value in b.pages:
            for rid in b.pages[value]["routes"]:
                route = b.nodes[rid].get("route")
                if route:
                    path = re.sub(r"\{[^}]*\}|<[^>]*>|:\w+", "x", route)
                    for target in match_url(path, "submits to"):
                        if "POST" in (b.nodes[target].get("methods") or []):
                            b.edge(src, target, "submits to")

    # Which route hands each piece the values it shows?
    for rel, by_route in render_vars.items():
        text = b.files.source(rel) or ""
        for names in by_route.values():
            for alias, rhs in re.findall(r"\{%-?\s*set\s+(\w+)\s*=(.*?)%\}", text, re.S):
                if any(re.search(r"\b" + re.escape(v) + r"\b", rhs) for v in list(names)):
                    names.add(alias)
        for pid in b.pages[rel]["pieces"]:
            code = b.nodes[pid]["code"]
            pat = r"\{\{.*?\}\}|\{%.*?%\}|<%.*?%>" + (r"|[$*]\{.*?\}" if re.search(r"\bth:[\w-]+\s*=", code) else "")    # ${..} is Thymeleaf only
            jinja = code if rel.endswith(".cshtml") else " ".join(re.findall(pat, code, re.S))
            for rid, names in by_route.items():
                if any(re.search(r"\b" + re.escape(v) + r"\b", jinja) for v in names):
                    b.edge(pid, rid, "gets its data from")


def page_closure(b, rel, seen=None):
    """A page's own pieces plus those of the templates it extends or includes."""
    seen = seen or set()
    if rel in seen or rel not in b.pages:
        return []
    seen.add(rel)
    p = b.pages[rel]
    out = list(p["pieces"])
    for other in p.get("parents", []) + p.get("includes", []):
        out += [x for x in page_closure(b, other, seen) if x not in out]
    return out


def screen_closure(b, page, out_edges, screens):
    """A React screen's pieces: the screen, the layouts around it, and every
    component they draw, but not the other screens a layout can switch to."""
    mine = {page["screen"], *page["shells"]}
    out, queue = [], [page["screen"]] + list(page["shells"])
    while queue:
        nid = queue.pop(0)
        if nid in out or nid not in b.nodes:
            continue
        out.append(nid)
        for target, kind in out_edges.get(nid, []):
            if "renders" in kind.split(" & ") and b.nodes[target].get("kind") == "component" and (target not in screens or target in mine):
                queue.append(target)
    return out


def finish(b):
    nodes, edges = b.nodes, b.edges
    out_edges, in_edges = {}, {}
    for (a, c), k in edges.items():
        out_edges.setdefault(a, []).append((c, k))
        in_edges.setdefault(c, []).append((a, k))

    # Functions that talk to the database form the "data access" column.
    for nid, n in nodes.items():
        if n["layer"] in ("logic", "browser") and n.get("kind") in ("function", "class", "module") and not n.get("route"):
            if n["layer"] == "browser" and not n.get("server"):
                continue
            if any(nodes[c]["kind"] == "table" or c == "ext:db" or c == "ext:mongo" for c, _k in out_edges.get(nid, [])):
                n["layer"] = "data"

    # Top-of-file settings nobody reads would only be clutter.
    for nid in [i for i, n in nodes.items() if n["kind"] == "module" and n["id"].endswith(":<module>") and not in_edges.get(i)]:
        if not out_edges.get(nid):
            del nodes[nid]
    for key in [k for k in edges if k[0] not in nodes or k[1] not in nodes]:
        del edges[key]

    explain = b.config.get("explain", {})
    for nid, n in nodes.items():
        custom = (explain.get(nid) or explain.get(f"{n.get('file')}:{n.get('name')}")
                  or explain.get(f"{n.get('file')}:{n.get('title')}"))
        if custom:
            n["explain"] = custom
        elif not n.get("explain"):
            n["explain"] = lang_python.first_sentence(n.get("doc", "")) or default_explain(b, n, out_edges, in_edges)
        n.pop("doc", None)

    for nid, n in nodes.items():
        if n["kind"] == "external":
            details = sorted(n.pop("details", set()) or [])
            if n["name"] == "env":
                n["code"] = "# Names this app reads. The values are never shown.\n" + "\n".join(details)
                n["lang"] = "bash"
            elif details:
                n["code"] = "# Libraries used for this\n" + "\n".join(details)
            n["columns"] = None

    react_screens = {p["screen"] for p in b.pages.values() if p.get("react")}
    for p_rel, p in b.pages.items():
        p["own"] = list(p["pieces"])
        if p.get("react"):
            p["pieces"] = screen_closure(b, p, out_edges, react_screens)
        else:
            p["pieces"] = page_closure(b, p_rel)
    for n in nodes.values():
        if n.get("kind") == "component":
            n["page"] = n["file"]


def default_explain(b, n, out_edges, in_edges):
    nodes = b.nodes
    outs = out_edges.get(n["id"], [])
    ins = in_edges.get(n["id"], [])

    def names(items, want=None):
        picked = [nodes[i]["title"] for i, k in items if (want is None or want(nodes[i], k))]
        uniq = list(dict.fromkeys(picked))
        if not uniq:
            return ""
        if len(uniq) > 3:
            return ", ".join(uniq[:3]) + f" and {len(uniq) - 3} more"
        return uniq[0] if len(uniq) == 1 else ", ".join(uniq[:-1]) + " and " + uniq[-1]

    if n.get("client"):
        if n.get("next"):
            return f"The page Next.js shows at {n['route']}. It is a React component, drawn from the JSX it returns."
        where = ("no other screen matches the address" if n["route"] in ("*", "/*")
                 else f"the address is {n['route']}")
        return (f"The screen React shows when {where}. The browser swaps it in "
                "without loading a new page from the server.")
    if n.get("route"):
        text = f"Runs on the server when the browser asks for {' / '.join(n.get('methods') or ['GET'])} {n['route']}."
        page = names(outs, lambda m, k: k == "renders")
        if page:
            text += " It answers with a page, filled in on the server."
        elif any(k == "redirects to" for _i, k in outs):
            text += " When it's done it sends the browser on to another address."
        elif re.search(r"jsonify|JSONResponse|\.json\(|return\s*\{|res\.send|Response\(|\b(?:Ok|Json|CreatedAtAction|NotFound)\(|"
                       r"\bT?y?p?e?d?Results\.", n.get("code", "")):
            text += " It answers with data (usually JSON) rather than a whole page."
        return text
    if n["layer"] == "data":
        tables = names(outs, lambda m, k: m["kind"] == "table")
        return f"Talks to the database ({tables})." if tables else "Talks to the database."
    if n["kind"] == "component":
        return "A React component: a function that returns the HTML (written as JSX) for one part of the screen."
    if n["kind"] == "class":
        return "A class: a blueprint that bundles some data with the functions that work on it."
    callers = names(ins, lambda m, k: k in ("calls", "uses"))
    where = "in the browser" if n["layer"] == "browser" else "on the server"
    if callers:
        return f"A function that runs {where}. It is called by {callers}."
    return f"A function that runs {where}."


def to_json(b):
    nodes = list(b.nodes.values())
    for n in nodes:
        if n.get("layer") not in LAYERS:
            n["layer"] = "logic"
        n.pop("names", None) if n.get("kind") != "module" else None
        n.pop("refs", None)
        n.pop("added_later", None)
    langs = sorted({LANG_NAMES[n["lang"]] for n in nodes if n.get("lang") in LANG_NAMES and n.get("file")})
    name = b.config.get("name") or os.path.basename(b.files.root)
    pages = {}
    for rel, p in b.pages.items():
        routes = [r for r in p.get("routes", []) if r in b.nodes]
        pages[rel] = {
            "title": p["title"], "template": rel, "pieces": [x for x in p["pieces"] if x in b.nodes],
            "own": [x for x in p["own"] if x in b.nodes], "routes": routes,
            "route": routes[0] if routes else None,
            "full": p.get("full", False),
        }
        if p.get("react"):
            pages[rel]["react"] = True
    return {
        "name": name,
        "frameworks": sorted(b.frameworks),
        "languages": langs,
        "nodes": nodes,
        "edges": [{"from": a, "to": c, "kind": k} for (a, c), k in b.edges.items()],
        "pages": pages,
        "routes": [{"id": n["id"], "route": n["route"], "regex": n.get("regex") or route_regex(n["route"]),
                    "methods": n.get("methods") or ["GET"], "client": bool(n.get("client"))}
                   for n in nodes if n.get("route")],
    }
