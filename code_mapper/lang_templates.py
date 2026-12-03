"""Breaks HTML pages and templates (Jinja, Django, plain HTML, EJS, Handlebars)
into the pieces you can see on screen, with no hand-written map.

How a page is split: the template is read with Python's HTML parser, which
gives every element its first and last line. Starting from <body>, a big
element that holds other blocks is opened up and its children are looked at
instead; anything small enough to read in one box (or a landmark such as a
<header>, <nav>, <form> or <table>) becomes one piece. Each piece gets:

* a title, from its first heading or label (or its id, class or tag);
* a CSS selector, so the diagram can draw a box around it on the real page;
* the lines of the template it covers.

Inline <script> blocks become "browser code" pieces. Links, forms,
fetch() calls, url_for()/{% url %} calls, {% extends %}/{% include %} and
<script src> tags are noted as facts for graph.py to turn into arrows.
"""
import os
import re
from html.parser import HTMLParser

from .model import humanize

TEMPLATE_EXT = (".html", ".htm", ".jinja", ".jinja2", ".j2", ".njk", ".hbs", ".handlebars", ".ejs", ".cshtml")
RAZOR_EXPR = re.compile(r"@\((?:[^()]|\([^()]*\))*\)|@[A-Za-z_][\w.]*(?:\[[^\]]*\])?")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr", "param", "keygen"}
INLINE = {"a", "span", "strong", "em", "b", "i", "u", "img", "input", "label", "small", "code", "br", "svg", "path",
          "option", "abbr", "time", "sup", "sub", "mark", "kbd", "s", "q", "cite", "use", "circle", "rect", "g", "line", "polyline"}
TRANSPARENT = {"html", "body"}
LANDMARKS = {"header", "nav", "footer", "form", "table", "aside", "dialog", "canvas", "video", "iframe"}
SPLITTABLE_LANDMARKS = {"form", "aside", "dialog"}
SKIP = {"head", "style", "link", "meta", "title", "noscript", "template", "base"}
MAX_SPAN = 40           # lines; bigger blocks with blocks inside get opened up
MAX_LANDMARK_SPAN = 140
HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6", "legend", "caption", "summary", "figcaption")
TAG_WORDS = {"header": "Header", "nav": "Navigation", "footer": "Footer", "form": "Form", "table": "Table",
             "aside": "Side panel", "dialog": "Dialog", "section": "Section", "main": "Main area",
             "ul": "List", "ol": "List", "canvas": "Chart / drawing area", "button": "Button", "article": "Article",
             "video": "Video", "iframe": "Embedded page", "select": "Dropdown", "textarea": "Text box", "p": "Paragraph"}
JINJA_RE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}|<%.*?%>", re.S)
STATIC_EXT = (".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".woff", ".woff2", ".map", ".pdf")


class El:
    __slots__ = ("tag", "attrs", "start", "end", "children", "parent", "text", "heading")

    def __init__(self, tag, attrs, start, parent):
        self.tag, self.attrs, self.start, self.end = tag, attrs, start, start
        self.children, self.parent, self.text, self.heading = [], parent, "", None


class Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = El("#root", {}, 1, None)
        self.stack = [self.root]
        self.all = []
        self.title = ""

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0]
        el = El(tag, {k: (v or "") for k, v in attrs}, line, self.stack[-1])
        self.stack[-1].children.append(el)
        self.all.append(el)
        if tag not in VOID:
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        line = self.getpos()[0]
        el = El(tag, {k: (v or "") for k, v in attrs}, line, self.stack[-1])
        self.stack[-1].children.append(el)
        self.all.append(el)

    def handle_endtag(self, tag):
        line = self.getpos()[0]
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                for el in self.stack[i:]:
                    el.end = line
                del self.stack[i:]
                return

    def handle_data(self, data):
        el = self.stack[-1]
        if el.tag == "title":
            self.title += data
        clean = " ".join(JINJA_RE.sub(" ", data).split())
        if not clean:
            return
        # The first heading-like text inside an element names it.
        node = el
        while node is not None and node.tag != "#root":
            if len(node.text) < 200:
                node.text = (node.text + " " + clean).strip()
            if node.heading is None and (el.tag in HEADINGS or _looks_like_title(el)) and _inside(el, node) and re.search(r"[A-Za-z0-9]{2}", clean):
                node.heading = clean
            node = node.parent

    def close_all(self, last_line):
        for el in self.stack[1:]:
            el.end = max(el.end, last_line)


def _inside(el, ancestor):
    n = el
    while n is not None:
        if n is ancestor:
            return True
        n = n.parent
    return False


def _looks_like_title(el):
    cls = el.attrs.get("class", "")
    return bool(re.search(r"(^|[\s_-])(title|heading|header|headline|label)($|[\s_-])", cls)) and el.tag not in ("input", "label")


def _static_classes(el):
    return [c for c in el.attrs.get("class", "").split() if re.match(r"^[A-Za-z_][\w-]*$", c)]


def _static_id(el):
    v = el.attrs.get("id", "")
    return v if re.match(r"^[A-Za-z_][\w-]*$", v) else None


def razor_blank(text):
    """Razor's C# (directives, @{ } and @code { } blocks, @( ) expressions) as
    spaces, so generics like List<Report> aren't read as HTML tags. Offsets and
    line numbers stay the same."""
    out = list(text)

    def blank(a, b):
        for k in range(a, min(b, len(out))):
            if out[k] != "\n":
                out[k] = " "

    for m in re.finditer(r"^[ \t]*@(?:model|inject|using|inherits|implements|typeparam|attribute|layout|namespace|page|"
                         r"addTagHelper|removeTagHelper|preservewhitespace|rendermode)\b.*$", text, re.M):
        blank(m.start(), m.end())
    for m in re.finditer(r"@(?:code|functions)?\s*\{|@\(", text):
        open_ch = text[m.end() - 1]
        close_ch = "}" if open_ch == "{" else ")"
        depth, j = 0, m.end() - 1
        while j < len(text):
            if text[j] == open_ch:
                depth += 1
            elif text[j] == close_ch:
                depth -= 1
                if depth == 0:
                    break
            j += 1
        blank(m.start(), j + 1)
    return "".join(out)


class Page:
    def __init__(self, rel, text):
        self.rel = rel
        self.text = text
        self.lines = text.split("\n")
        self.tree = Tree()
        try:
            self.tree.feed(razor_blank(text) if rel.endswith((".cshtml", ".razor")) else text)
            self.tree.close()
        except Exception:                     # broken markup: keep what parsed
            pass
        self.tree.close_all(len(self.lines))
        self.jinja = bool(re.search(r"\{\{|\{%", text))
        self.title = self._title()

    def _title(self):
        m = re.search(r"ViewData\[\s*\"Title\"\s*\]\s*=\s*\"([^\"]+)\"", self.text)
        if m:
            return m.group(1)[:60]
        t = " ".join(RAZOR_EXPR.sub("", JINJA_RE.sub("", self.tree.title)).strip(" -|").split())
        if not t:
            m = re.search(r"\{%-?\s*block\s+title\s*-?%\}(.*?)\{%-?\s*endblock", self.text, re.S)
            if m:
                t = " ".join(JINJA_RE.sub("", m.group(1)).split())
        if not t:
            t = humanize(os.path.splitext(os.path.basename(self.rel))[0].lstrip("_"))
        return t[:60]

    # -------------------------------------------------- selectors
    def _count(self, tag, classes):
        return sum(1 for e in self.tree.all if e.tag == tag and set(classes) <= set(_static_classes(e)))

    def selector(self, el):
        sid = _static_id(el)
        if sid:
            return "#" + sid
        classes = _static_classes(el)[:2]
        base = el.tag + "".join("." + c for c in classes)
        if (classes or el.tag in LANDMARKS | {"main", "header", "footer", "nav"}) and self._count(el.tag, classes) == 1:
            return base
        parent = el.parent
        if parent is None or parent.tag in ("#root",):
            return base
        psel = self.selector(parent) if parent.tag not in ("html",) else "html"
        same = [c for c in parent.children if c.tag == el.tag]
        if len([c for c in same if set(classes) <= set(_static_classes(c))]) > 1:
            return f"{psel} > {base}:nth-of-type({same.index(el) + 1})"
        return f"{psel} > {base}"

    # -------------------------------------------------- pieces
    def piece_title(self, el):
        if el.tag == "script":
            return "Script on this page"
        name = el.heading or el.attrs.get("aria-label") or el.attrs.get("title") or el.attrs.get("placeholder")
        if not name and _static_id(el):
            name = humanize(_static_id(el))
        if not name and el.tag in ("button", "a"):
            name = el.text
        if not name:
            cls = _static_classes(el)
            name = humanize(cls[0]) if cls else None
        if name and self.rel.endswith(".cshtml"):
            name = RAZOR_EXPR.sub("", name).strip(" -:|")
        word = TAG_WORDS.get(el.tag)
        if el.tag in ("header", "footer") and el.parent is not None and el.parent.tag in ("body", "#root", "html"):
            return "Header bar" if el.tag == "header" else "Footer"
        name = " ".join((name or "").split())[:48]
        if not name:
            return word or f"<{el.tag}> block"
        if word and el.tag in ("form", "table", "nav", "dialog", "canvas") and word.lower() not in name.lower():
            return f"{name} {word.lower()}"
        return name

    def _is_heading(self, el):
        return (el.tag in HEADINGS or _looks_like_title(el)) and el.end - el.start <= 2 and bool(el.heading or el.text)

    def pieces(self):
        """The visible pieces, as dicts: {els, start, end, mode, title}."""
        out = []

        def is_block(c):
            if c.tag in SKIP or c.tag in VOID or c.tag == "script":
                return False
            return c.tag not in INLINE or c.end > c.start

        def visit(node):
            level = []                    # this node's children that became pieces, plus barriers
            for c in node.children:
                if c.tag in SKIP or c.tag == "script":
                    continue
                span = c.end - c.start + 1
                blocks = [k for k in c.children if is_block(k)]
                landmark = c.tag in LANDMARKS
                limit = MAX_LANDMARK_SPAN if landmark else MAX_SPAN
                opens = c.tag in TRANSPARENT or (span > limit and blocks and (not landmark or c.tag in SPLITTABLE_LANDMARKS))
                # A big wrapper with a single child adds nothing: look inside it.
                if not opens and len(blocks) == 1 and span > MAX_SPAN and not landmark and not _static_id(c):
                    opens = True
                if opens:
                    level.append(None)
                    if c.tag == "form" or (_static_id(c) and c.tag not in TRANSPARENT):
                        first = min((k.start for k in blocks), default=c.end)
                        if first > c.start:
                            out.append({"els": [c], "start": c.start, "end": first - 1, "mode": "open"})
                    visit(c)
                    continue
                if span == 1 and not (landmark or _static_id(c) or c.tag in ("button",) or self._is_heading(c)):
                    if c.tag in INLINE or not c.text:
                        continue
                if c.tag in INLINE and c.tag not in ("a", "button") and span < 3:
                    continue
                level.append({"els": [c], "start": c.start, "end": c.end, "mode": "piece"})
            out.extend(self._group(level))

        visit(self.tree.root)
        scripts = [e for e in self.tree.all if e.tag == "script" and not e.attrs.get("src") and e.end > e.start]
        return sorted(out, key=lambda t: t["start"]), scripts

    def _group(self, level):
        """Join a heading with the block under it, and runs of small look-alike
        siblings (four banners in a row) into one piece each."""
        done, i = [], 0
        while i < len(level):
            cur = level[i]
            nxt = level[i + 1] if i + 1 < len(level) else None
            if cur is None:
                i += 1
                continue
            el = cur["els"][0]
            if self._is_heading(el) and nxt is not None and not self._is_heading(nxt["els"][0]):
                done.append({"els": [el] + nxt["els"], "start": cur["start"], "end": nxt["end"], "mode": "piece",
                             "title": (el.heading or el.text)[:48]})
                i += 2
                continue
            sig = (el.tag, tuple(_static_classes(el)))
            run = [cur]
            while (i + len(run) < len(level) and level[i + len(run)] is not None
                   and (level[i + len(run)]["els"][0].tag, tuple(_static_classes(level[i + len(run)]["els"][0]))) == sig
                   and cur["end"] - cur["start"] <= 3 and level[i + len(run)]["end"] - level[i + len(run)]["start"] <= 3):
                run.append(level[i + len(run)])
            if len(run) > 1 and not _static_id(el):
                done.append({"els": [r["els"][0] for r in run], "start": run[0]["start"], "end": run[-1]["end"],
                             "mode": "piece", "title": f"{self.piece_title(el)} ({len(run)})"})
                i += len(run)
                continue
            done.append(cur)
            i += 1
        return done


def run(builder):
    pages = {}
    skip = builder.config.get("diagram_exclude", [])
    for rel in sorted(builder.files.files):
        if not rel.lower().endswith(TEMPLATE_EXT) or any(rel.startswith(s.rstrip("/") + "/") for s in skip):
            continue
        if rel.rsplit("/", 1)[-1] in ("_ViewStart.cshtml", "_ViewImports.cshtml"):
            continue                                   # settings for other views, nothing on screen
        parts = rel.split("/")
        if any(p in ("node_modules", "docs", "coverage", "htmlcov", "site") for p in parts[:-1]):
            continue
        text = builder.files.source(rel)
        if text is None or len(text) > 300_000:
            continue
        pages[rel] = Page(rel, text)
        add_page(builder, pages[rel])
    return pages


def add_page(b, page):
    rel = page.rel
    lang = "django" if page.jinja else "xml"
    pieces, scripts = page.pieces()
    ids = []
    first_start = min([p["start"] for p in pieces] + [s.start for s in scripts] + [len(page.lines) + 1])
    used = set()

    def nid_for(base):
        n, k = base, 2
        while n in used:
            n, k = f"{base}-{k}", k + 1
        used.add(n)
        return n

    # The frame: everything above the first piece (<head>, {% extends %}, imports).
    head_end = first_start - 1
    while head_end > 0 and not page.lines[head_end - 1].strip():
        head_end -= 1
    if head_end >= 1 and any(l.strip() for l in page.lines[:head_end]):
        nid = f"piece:{rel}#{nid_for('frame')}"
        title = "Page head and setup" if re.search(r"<head|<!DOCTYPE", "\n".join(page.lines[:head_end]), re.I) else "Template setup"
        b.add_node({"id": nid, "layer": "page", "kind": "piece", "name": "frame", "title": title, "file": rel,
                    "start": 1, "end": head_end, "lang": lang, "code": "\n".join(page.lines[:head_end]),
                    "page": rel, "selector": None,
                    "explain": _explain_frame(page, head_end)})
        ids.append(nid)
    covered = []
    for pc in pieces:
        el, start, end, mode = pc["els"][0], pc["start"], pc["end"], pc["mode"]
        title = pc.get("title") or page.piece_title(el)
        if rel.endswith(".cshtml") and "@" in title:
            title = RAZOR_EXPR.sub("", title).strip(" -:|") or TAG_WORDS.get(el.tag) or ("Heading" if el.tag in HEADINGS else f"<{el.tag}> block")
        if mode == "open":
            title += " (opening tag)"
        key = (_static_id(el) or (_static_classes(el) or [el.tag])[0]) + ("-open" if mode == "open" else "")
        nid = f"piece:{rel}#{nid_for(key)}"
        code = "\n".join(page.lines[start - 1:end])
        sels = list(dict.fromkeys(page.selector(x) for x in pc["els"]))
        b.add_node({"id": nid, "layer": "page", "kind": "piece", "name": key, "title": title, "file": rel,
                    "start": start, "end": end, "lang": lang, "code": code, "page": rel,
                    "selector": ", ".join(sels), "tag": el.tag,
                    "explain": _explain_piece(el, code, mode)})
        ids.append(nid)
        covered.append((start, end))
    # <script src> tags that aren't inside another piece get a piece of their own.
    loose = [e for e in page.tree.all if e.tag == "script" and e.attrs.get("src")
             and not any(s0 <= e.start <= e1 for s0, e1 in covered) and e.start > head_end]
    runs = []
    for e in loose:
        if runs and e.start - runs[-1][1] <= 3:
            runs[-1][1] = e.end
        else:
            runs.append([e.start, e.end])
    for start, end in runs:
        nid = f"piece:{rel}#{nid_for('script-tags')}"
        b.add_node({"id": nid, "layer": "page", "kind": "piece", "name": "script-tags", "title": "Scripts this page loads",
                    "file": rel, "start": start, "end": end, "lang": lang, "code": "\n".join(page.lines[start - 1:end]),
                    "page": rel, "selector": None,
                    "explain": "<script src> tags: each one tells the browser to download a JavaScript file and run it."})
        ids.append(nid)
    for sc in scripts:
        start, end = sc.start, sc.end
        code = "\n".join(page.lines[start - 1:end])
        nid = f"piece:{rel}#{nid_for('script')}"
        n_funcs = len(re.findall(r"\bfunction\s+\w+|\w+\s*=\s*(?:async\s*)?\([^)]*\)\s*=>", code))
        b.add_node({"id": nid, "layer": "browser", "kind": "script", "name": "script", "title": "Script on this page",
                    "file": rel, "start": start, "end": end, "lang": "javascript", "code": code, "page": rel,
                    "selector": None,
                    "explain": "JavaScript written right into this page. The browser runs it after loading the HTML"
                               + (f"; it defines {n_funcs} function{'s' if n_funcs != 1 else ''}." if n_funcs else ".")})
        ids.append(nid)
    ids.sort(key=lambda i: b.nodes[i]["start"])
    b.pages[rel] = {"title": page.title, "template": rel, "pieces": ids, "full": bool(re.search(r"<html|<body|\{%-?\s*extends", page.text, re.I))}

    for nid in ids:
        note_facts(b, nid, b.nodes[nid]["code"], b.nodes[nid]["layer"])


def _explain_frame(page, end):
    head = "\n".join(page.lines[:end])
    bits = []
    m = re.search(r"\{%-?\s*extends\s+['\"]([^'\"]+)", head)
    if m:
        bits.append(f"This page starts from {m.group(1)} and fills in its blocks, so shared parts like the header live in one place.")
    if re.search(r"<head", head, re.I):
        bits.append("The <head> holds the page title, styles and anything the browser should load first.")
    if page.jinja:
        bits.append("The {{ ... }} and {% ... %} parts are filled in on the server before the browser sees the HTML.")
    if page.rel.endswith(".cshtml"):
        if re.search(r"^\s*@page\b", head, re.M):
            bits.append("@page makes this file a Razor Page: it answers its own address.")
        if re.search(r"^\s*@model\b", head, re.M):
            bits.append("@model names the C# class that hands this page its data (Model).")
        bits.append("Lines starting with @ are C# that runs on the server while the page is built.")
    return " ".join(bits) or "The top of the template."


def _explain_piece(el, code, mode):
    if el.tag == "form":
        method = (el.attrs.get("method") or "GET").upper()
        return (f"A form. When it is submitted, the browser sends every field in it to the server as a {method} request, "
                "to the address in its action.")
    if el.tag == "table":
        if "@foreach" in code:
            return "A table. Rows inside its @foreach loop repeat once for each item the server handed the page."
        return "A table. Rows written with a {% for %} loop repeat once for each item the server handed the page." if "{%" in code and "for " in code else "A table on the page."
    if el.tag == "nav":
        return "Links for moving around the app."
    if el.tag == "header":
        return "The bar across the top of the page."
    if el.tag == "footer":
        return "The bottom of the page."
    if mode == "open":
        return "Where this block starts. Its pieces follow in their own boxes."
    if el.tag == "canvas":
        return "An empty drawing area that a script fills in, often with a chart."
    if "{% for" in code:
        return "Part of the page. Its {% for %} loop repeats the HTML inside once for each item the server sent."
    if "@foreach" in code:
        return "Part of the page. Its @foreach loop repeats the HTML inside once for each item the server sent."
    if re.search(r"@[A-Za-z(]", code) and not re.search(r"@media|@import|@keyframes", code):
        return "Part of the page. The @ parts are C# the server runs to fill in values before sending the HTML."
    if "{{" in code:
        return "Part of the page. The {{ ... }} parts are values the server fills in before sending the HTML."
    return "Part of the page."


# --- facts: what this piece links to -------------------------------------
URL_FOR_RE = re.compile(r"url_for\(\s*['\"]([\w.]+)['\"]")
DJANGO_URL_RE = re.compile(r"\{%-?\s*url\s+['\"]([\w:.-]+)['\"]")
ATTR_URL_RE = re.compile(r"\b(href|action|hx-get|hx-post|hx-put|hx-delete|hx-patch|data-url|formaction)\s*=\s*[\"'](/[^\"'\s{]*[^\"'\s]*)[\"']", re.I)
FETCH_RE = re.compile(r"\b(fetch|axios(?:\.\w+)?|\$\.(?:get|post|ajax|getJSON)|open)\(\s*(?:['\"]\w+['\"]\s*,\s*)?[`'\"](/[^`'\"]*)[`'\"]")
TPL_REF_RE = re.compile(r"\{%-?\s*(extends|include|import|from)\s+['\"]([^'\"]+)['\"]")
SCRIPT_SRC_RE = re.compile(r"<script[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
STATIC_FILENAME_RE = re.compile(r"url_for\(\s*['\"]static['\"]\s*,\s*filename\s*=\s*['\"]([^'\"]+)['\"]")


TH_URL_RE = re.compile(r"\bth:(href|action|src|formaction|hx-get|hx-post)\s*=\s*[\"']@\{\s*'?(/(?:__\$\{[^}]*\}__|\{[^}]*\}|[^'{}\s(])*)", re.I)
TH_REF_RE = re.compile(r"\bth:(replace|insert|include|decorate)\s*=\s*[\"'](?:~\{)?\s*([\w./-]+)\s*(?:::|\}|[\"'])")


def th_url(url):
    """'/owners/__${owner.id}__/edit' or '/owners/{ownerId}/edit' -> '/owners/x/edit'."""
    url = re.sub(r"__\$\{[^}]*\}__", "x", url)
    return re.sub(r"\{[^}]*\}", "x", url) or "/"


def thymeleaf_facts(b, nid, code):
    """Thymeleaf: th:href="@{/owners/new}", th:action, th:src, th:replace="~{fragments/layout :: layout}",
    and a form with method="post" but no action, which posts back to the address it came from."""
    for tag in re.finditer(r"<(\w+)\b[^>]*>", code):
        t = tag.group(0)
        for attr, url in TH_URL_RE.findall(t):
            attr = attr.lower()
            if attr == "src":
                if tag.group(1).lower() == "script":
                    b.fact("script", nid, url, verb="loads")
                continue
            if url.lower().split("?")[0].endswith(STATIC_EXT):
                continue
            verb = "submits to" if attr in ("action", "formaction", "hx-post") else (
                "requests" if attr.startswith("hx") else "links to")
            b.fact("url", nid, th_url(url).split("?")[0], verb=verb)
        for kind, name in TH_REF_RE.findall(t):
            if name.startswith(("this", "::")):
                continue
            verb = "extends" if tag.group(1).lower() == "html" or kind == "decorate" else "includes"
            b.fact("template_ref", nid, name, verb=verb)
        if tag.group(1).lower() == "form" and re.search(r"method\s*=\s*[\"']post", t, re.I) and \
                not re.search(r"\b(?:th:)?action\s*=", t, re.I):
            b.fact("self_post", nid, b.nodes[nid].get("page") or "", verb="submits to")


def note_facts(b, nid, code, layer):
    if "th:" in code:
        thymeleaf_facts(b, nid, code)
    for tag in re.finditer(r"<form\b[^>]*>", code, re.I):
        t = tag.group(0)
        for ep in URL_FOR_RE.findall(t):
            b.fact("endpoint", nid, ep, verb="submits to")
        for ep in DJANGO_URL_RE.findall(t):
            b.fact("endpoint", nid, ep, verb="submits to")
        m = re.search(r"action\s*=\s*[\"'](/[^\"'{]*)", t)
        if m:
            b.fact("url", nid, m.group(1), verb="submits to")
    rest = re.sub(r"<form\b[^>]*>", "", code, flags=re.I)
    verb = "requests" if layer == "browser" else "links to"
    for ep in URL_FOR_RE.findall(rest):
        if ep != "static":
            b.fact("endpoint", nid, ep, verb=verb)
    for ep in DJANGO_URL_RE.findall(rest):
        b.fact("endpoint", nid, ep, verb=verb)
    for attr, url in ATTR_URL_RE.findall(rest):
        if not url.lower().split("?")[0].endswith(STATIC_EXT) and not url.startswith("//"):
            v = "submits to" if attr.lower() in ("action", "hx-post", "hx-put", "hx-delete", "hx-patch", "formaction") else ("requests" if attr.lower().startswith("hx") else "links to")
            b.fact("url", nid, url, verb=v)
    for _fn, url in FETCH_RE.findall(code):
        b.fact("url", nid, re.sub(r"\$\{[^}]*\}", "x", url), verb="requests")
    for kind, name in TPL_REF_RE.findall(code):
        b.fact("template_ref", nid, name, verb={"extends": "extends", "include": "includes"}.get(kind, "uses"))
    for src in SCRIPT_SRC_RE.findall(code):
        sm = STATIC_FILENAME_RE.search(src)
        b.fact("script", nid, sm.group(1) if sm else src, verb="loads")
    for fname in STATIC_FILENAME_RE.findall(code):
        if fname.endswith((".js", ".mjs")):
            b.fact("script", nid, fname, verb="loads")
    b.fact("jscalls", nid, code)
