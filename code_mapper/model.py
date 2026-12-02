"""The shared shapes the analyzers fill in.

Each analyzer reads one kind of file and adds two things to a Builder:

* nodes: the shapes in the diagram (a function, a piece of a page, a table);
* facts: things it noticed that point at something it can't see from its own
  file, such as "this form submits to /reports/new" or "this function renders
  home.html". graph.py turns those facts into arrows once every analyzer has
  had its turn, because the route behind /reports/new may live in a Python
  file while the form is in a template.
"""
import re

# The diagram's columns, left to right, in the order a request travels.
LAYERS = ["page", "browser", "route", "logic", "data", "storage"]

# Words that change data, for telling "reads" from "writes".
SQL_WRITE = ("INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "REPLACE", "UPSERT", "MERGE", "DROP", "TRUNCATE")
SQL_TABLE_RE = re.compile(
    r"\b(FROM|JOIN|INTO|UPDATE|DELETE\s+FROM|TABLE(?:\s+IF\s+(?:NOT\s+)?EXISTS)?|ALTER\s+TABLE)\s+[`\"\[]?(\w+)", re.I)


def sql_table_uses(text, known_tables):
    """{table: 'reads' | 'writes' | 'reads & writes'} for SQL in `text`."""
    found = {}
    for stmt in re.split(r";", text):
        verb_m = re.search(r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|REPLACE|UPSERT|MERGE|DROP|TRUNCATE|WITH)\b", stmt, re.I)
        if not verb_m:
            continue
        writes = verb_m.group(1).upper() in SQL_WRITE
        for kw, name in SQL_TABLE_RE.findall(stmt):
            key = name.lower()
            if key not in known_tables:
                continue
            table = known_tables[key]
            verb = "writes" if writes and kw.upper().split()[0] != "FROM" and kw.upper() != "JOIN" else "reads"
            prev = found.get(table)
            found[table] = verb if prev in (None, verb) else "reads & writes"
    return found


def route_regex(path, ci=False):
    """'/reports/<int:id>' or '/items/{id}' or '/users/:id' -> a regex for a real path.
    ci: ignore upper and lower case (ASP.NET does), written as a leading (?i)."""
    out, i = "", 0
    for m in re.finditer(r"<[^<>]+>|\{[^{}]+\}|:\w+|\*", path):
        out += re.escape(path[i:m.start()])
        tok = m.group(0)
        if tok == "*" or tok.endswith(":path>") or tok.endswith(":path}") or tok.startswith("{*"):
            out += ".*"                                    # the rest of the address
        elif tok.startswith("{") and tok.endswith("?}") and out.endswith("/"):
            out = out[:-1] + "(?:/[^/]+)?"                 # ASP.NET's optional {id?}
        else:
            out += "[^/]+"
        i = m.end()
    out += re.escape(path[i:])
    out = out.rstrip("/") if out not in ("", "/") else out
    return ("(?i)" if ci else "") + "^" + out + "/?$"


def path_matches(regex, path):
    try:
        return re.match(regex, path.split("?")[0].split("#")[0]) is not None
    except re.error:
        return False


def humanize(word):
    word = re.sub(r"[_\-]+", " ", word or "").strip()
    word = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", word)
    return word[:1].upper() + word[1:] if word else word


class Builder:
    def __init__(self, files, config):
        self.files = files          # FileIndex
        self.config = config
        self.nodes = {}
        self.facts = []              # (kind, from_id, value, extra dict)
        self.edges = {}              # (from, to) -> kind
        self.frameworks = set()
        self.tables = {}             # lowercase table name -> node id
        self.pages = {}              # template path -> {title, pieces, ...}

    # -- nodes
    def add_node(self, node):
        node.setdefault("explain", "")
        node.setdefault("kind", "function")
        self.nodes[node["id"]] = node
        return node

    def add_table(self, name, **fields):
        key = name.lower()
        if key in self.tables:
            node = self.nodes[self.tables[key]]
            for c in fields.get("columns") or []:
                if c not in node.setdefault("columns", []):
                    node["columns"].append(c)
            return node
        nid = f"table:{name}"
        node = {"id": nid, "layer": "storage", "kind": "table", "name": name,
                "title": f"{name} table", "lang": "sql", "columns": [], **fields}
        self.tables[key] = nid
        return self.add_node(node)

    # -- facts and edges
    def fact(self, kind, src, value, **extra):
        self.facts.append((kind, src, value, extra))

    def edge(self, a, b, kind):
        if a not in self.nodes or b not in self.nodes or a == b:
            return
        key = (a, b)
        if key in self.edges and self.edges[key] != kind:
            kinds = set(self.edges[key].split(" & ")) | set(kind.split(" & "))
            if {"reads", "writes"} <= kinds:
                kinds -= {"reads", "writes"}
                kinds.add("reads & writes")
            self.edges[key] = " & ".join(sorted(kinds))
        else:
            self.edges[key] = kind
