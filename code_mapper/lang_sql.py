"""Database tables from SQL: CREATE TABLE statements in .sql files and inside
strings in Python or JavaScript, extra columns from ALTER TABLE ... ADD
COLUMN, foreign keys between tables, and Prisma models. Only the schema is
ever read, never any rows."""
import re

CREATE_RE = re.compile(r"CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(?:\w+[`\"\]]?\.[`\"\[]?)?(\w+)[`\"\]]?\s*\(", re.I)
ALTER_RE = re.compile(r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?[`\"\[]?(\w+)[`\"\]]?\s+ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(\w+)", re.I)
REF_RE = re.compile(r"REFERENCES\s+[`\"\[]?(\w+)", re.I)
NOT_COLUMNS = {"PRIMARY", "FOREIGN", "UNIQUE", "CONSTRAINT", "CHECK", "KEY", "INDEX", "EXCLUDE"}


def _close_paren(text, i):
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    return len(text) - 1


def _split_top(body):
    parts, depth, cur = [], 0, ""
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def tables_from_text(builder, rel, text, refs=None):
    """Add a table shape for every CREATE TABLE in `text` (a file's contents)."""
    for m in CREATE_RE.finditer(text):
        name = m.group(1)
        open_at = m.end() - 1
        close = _close_paren(text, open_at)
        sql = text[m.start():close + 1]
        cols = []
        for part in _split_top(text[open_at + 1:close]):
            word = re.sub(r"[`\"\[\]]", "", part.split()[0]) if part.split() else ""
            if word and word.upper() not in NOT_COLUMNS and re.match(r"\w+$", word):
                cols.append(word)
        # tidy indentation so the box reads well
        lines = sql.split("\n")
        sql = "\n".join(l.strip() if k == 0 else "    " + l.strip() for k, l in enumerate(lines))
        sql = re.sub(r"\n\s+\)$", "\n)", sql) + ";"
        start = text.count("\n", 0, m.start()) + 1
        end = text.count("\n", 0, close) + 1
        existed = name.lower() in builder.tables
        node = builder.add_table(name, file=rel, start=start, end=end, code=sql, columns=cols,
                                 explain=f"A database table. Each row is one {name} record and each column "
                                         f"below is one value stored for it. This box shows the SQL that creates it.")
        if not existed:
            node["refs"] = sorted({r for r in REF_RE.findall(sql) if r.lower() != name.lower()})
        else:
            node.setdefault("refs", [])
            for r in REF_RE.findall(sql):
                if r not in node["refs"] and r.lower() != name.lower():
                    node["refs"].append(r)
    found = []
    for m in ALTER_RE.finditer(text):
        found.append((m.group(1), m.group(2)))
    # ALTER TABLE x ADD COLUMN {col} inside a loop over a list of column definitions
    for m in re.finditer(r"ALTER\s+TABLE\s+(\w+)\s+ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(?:\{\w+\}|%s|\?)", text, re.I):
        before = text[max(0, m.start() - 800):m.start()]
        lst = re.findall(r"\[([^\[\]]*)\]", before)
        if lst:
            for col in re.findall(r"['\"](\w+)\s+[A-Za-z]", lst[-1]):
                found.append((m.group(1), col))
    for table, col in found:
        if col.upper() in ("COLUMN", "IF", "CONSTRAINT", "PRIMARY", "FOREIGN", "UNIQUE", "INDEX", "CHECK"):
            continue
        nid = builder.tables.get(table.lower())
        if nid:
            node = builder.nodes[nid]
            if col not in node["columns"]:
                node["columns"].append(col)
                node.setdefault("added_later", []).append(col)


def prisma_models(builder, rel, text):
    for m in re.finditer(r"^model\s+(\w+)\s*\{", text, re.M):
        close = text.index("}", m.end())
        body = text[m.end():close]
        cols, refs = [], []
        for line in body.split("\n"):
            parts = line.split()
            if len(parts) >= 2 and re.match(r"\w+$", parts[0]) and not parts[0].startswith("@@"):
                cols.append(parts[0])
                t = parts[1].rstrip("[]?")
                if "@relation" in line:
                    refs.append(t)
        start = text.count("\n", 0, m.start()) + 1
        end = text.count("\n", 0, close) + 1
        builder.add_table(m.group(1), file=rel, start=start, end=end, lang="plaintext",
                          code=text[m.start():close + 1], columns=cols, refs=refs, model=m.group(1),
                          explain=f"A database table described in Prisma's schema language. Prisma turns this "
                                  f"into SQL and gives the code a prisma.{m.group(1)[0].lower() + m.group(1)[1:]} object to use it.")


def run(builder):
    for rel in sorted(builder.files.files):
        low = rel.lower()
        if low.endswith(".sql"):
            text = builder.files.source(rel)
            if text:
                tables_from_text(builder, rel, text)
        elif low.endswith(".prisma"):
            text = builder.files.source(rel)
            if text:
                prisma_models(builder, rel, text)


def link_refs(builder):
    """Foreign keys: an arrow from a table to the table it points at."""
    for nid, node in list(builder.nodes.items()):
        if node.get("kind") != "table":
            continue
        for r in node.get("refs") or []:
            target = builder.tables.get(r.lower())
            if target:
                builder.edge(nid, target, "points to")
        if node.get("added_later") and node.get("lang") == "sql":
            node["code"] += ("\n\n-- Added later with ALTER TABLE ... ADD COLUMN, so older\n"
                             "-- databases pick up new columns:\n-- " + ", ".join(node["added_later"]))
