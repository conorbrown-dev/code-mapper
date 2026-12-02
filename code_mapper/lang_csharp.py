"""Reads C# and .NET web apps: ASP.NET Core, Razor Pages, Blazor and
Entity Framework Core.

For each .cs file it finds:
* every method and constructor (one shape each, named Type.Method), and the
  calls between them, worked out from the types of fields, parameters and
  local variables, including the interface -> class pairs the app registers
  with dependency injection;
* top-level startup code (Program.cs) as one shape;
* web routes: controllers ([Route], [HttpGet] ... and the conventional
  {controller}/{action}/{id?} pattern), minimal APIs (app.MapGet and
  MapGroup), Razor Pages handlers (OnGet, OnPostAsync ...);
* tables from Entity Framework Core (DbSet<T> on a DbContext) and which
  methods read or write them, plus SQL in strings (Dapper, ADO.NET);
* views a controller returns, redirects, and outside services.

.cshtml views are split into pieces by lang_templates; this file adds what
only a .NET reader knows (tag helpers like asp-action, layouts from
_ViewStart, partials). .razor files become Blazor components.

Like the other readers it works on the text and never builds or runs the code.
"""
import os
import re

from . import externals
from .model import humanize, sql_table_uses

KEYWORDS = {
    "if", "else", "for", "foreach", "while", "do", "switch", "case", "return", "throw", "new", "typeof", "sizeof",
    "nameof", "using", "lock", "catch", "try", "finally", "default", "await", "async", "var", "base", "this",
    "is", "as", "in", "out", "ref", "params", "checked", "unchecked", "fixed", "stackalloc", "when", "where",
    "select", "from", "operator", "implicit", "explicit", "get", "set", "init", "value", "yield", "with", "and",
    "or", "not", "global", "delegate", "event", "unsafe", "goto", "break", "continue", "static", "public",
    "private", "protected", "internal", "class", "struct", "record", "interface", "enum", "namespace", "void",
}
MODIFIERS = {"public", "private", "protected", "internal", "static", "virtual", "override", "abstract", "sealed",
             "async", "readonly", "extern", "unsafe", "new", "partial", "required", "volatile", "const", "file"}
VERBS = {"HttpGet": "GET", "HttpPost": "POST", "HttpPut": "PUT", "HttpPatch": "PATCH", "HttpDelete": "DELETE",
         "HttpHead": "HEAD", "HttpOptions": "OPTIONS"}
MAP_VERBS = {"MapGet": "GET", "MapPost": "POST", "MapPut": "PUT", "MapPatch": "PATCH", "MapDelete": "DELETE"}
EF_WRITES = re.compile(r"\.\s*(Add|AddRange|AddAsync|AddRangeAsync|Remove|RemoveRange|Update|UpdateRange|Attach|"
                       r"ExecuteUpdate|ExecuteUpdateAsync|ExecuteDelete|ExecuteDeleteAsync)\s*\(")
TYPE_RE = re.compile(r"\b(class|record\s+struct|record\s+class|record|struct|interface|enum)\s+([A-Za-z_]\w*)")

# Words in the code -> an outside service. (regex, external id, detail)
MARKERS = [
    (r"\bUseSqlite\b|\bSqliteConnection\b", "db", "SQLite"),
    (r"\bUseSqlServer\b|\bSqlConnection\b|\bUseAzureSql\b", "db", "SQL Server"),
    (r"\bUseNpgsql\b|\bNpgsqlConnection\b|\bNpgsqlDataSource\b", "db", "PostgreSQL (Npgsql)"),
    (r"\bUseMySql\b|\bMySqlConnection\b", "db", "MySQL"),
    (r"\bUseOracle\b|\bOracleConnection\b", "db", "Oracle"),
    (r"\bUseCosmos\b|\bCosmosClient\b", "azure", "Cosmos DB"),
    (r"\bUseInMemoryDatabase\b", "db", "EF Core in-memory database"),
    (r"\bHttpClient\b|\bIHttpClientFactory\b|\bRestClient\b|\bAddHttpClient\b", "web", "HttpClient"),
    (r"\bSmtpClient\b|\bMimeMessage\b|\bMailKit\b", "email", "SMTP"),
    (r"\bSendGridClient\b", "email", "SendGrid"),
    (r"\bBlobServiceClient\b|\bBlobContainerClient\b|\bBlobClient\b", "azure", "Blob Storage"),
    (r"\bSecretClient\b|\bAddAzureKeyVault\b", "azure", "Key Vault"),
    (r"\bServiceBusClient\b", "azure", "Service Bus"),
    (r"\bQueueClient\b|\bTableClient\b", "azure", "Storage queues and tables"),
    (r"\bDefaultAzureCredential\b", "azure", "Azure.Identity"),
    (r"\bGraphServiceClient\b|\bAddMicrosoftGraph\b", "m365", "Microsoft Graph"),
    (r"\bAddMicrosoftIdentityWebApp\b|\bAddMicrosoftIdentityWebApi\b", "m365", "Microsoft Entra sign-in"),
    (r"\bAmazonS3Client\b|\bIAmazonS3\b|\bAmazon\w+Client\b", "aws", "AWS SDK"),
    (r"\bStorageClient\.Create\b|\bGoogle\.Cloud\b", "gcp", "Google Cloud"),
    (r"\bStripeClient\b|\bPaymentIntentService\b|\bStripeConfiguration\b|\bSessionService\b(?=.*Stripe)", "stripe", "Stripe.net"),
    (r"\bOpenAIClient\b|\bAzureOpenAIClient\b", "openai", "OpenAI"),
    (r"\bAnthropicClient\b", "claude", "Anthropic"),
    (r"\bConnectionMultiplexer\b|\bAddStackExchangeRedisCache\b", "redis", "StackExchange.Redis"),
    (r"\bTwilioClient\b|\bMessageResource\.Create", "twilio", "Twilio"),
    (r"\bMongoClient\b|\bIMongoCollection\b|\bIMongoDatabase\b", "mongo", "MongoDB driver"),
    (r"\bFile\.(?:Write|Append|ReadAll|Open|Create|Delete|Copy|Move)\w*\(|\bFileStream\b|\bStreamWriter\b", "files", None),
]
HTTP_CALL_RE = re.compile(r"\.(?:GetFromJsonAsync|PostAsJsonAsync|PutAsJsonAsync|PatchAsJsonAsync|GetAsync|PostAsync|"
                          r"PutAsync|PatchAsync|DeleteAsync|GetStringAsync|GetStreamAsync|DeleteFromJsonAsync)"
                          r"\s*(?:<[^>()]*>)?\s*\(\s*\$?@?\"([^\"]*)\"")


# ------------------------------------------------------------------ text
# Method names that .NET's own types have too, so a call to one on a variable of
# unknown type is not guessed to be the app's own.
COMMON_CALLS = set("""Add AddRange Remove RemoveAt RemoveAll Clear Contains ContainsKey Insert IndexOf
Get GetValue Set TryGetValue TryParse Parse ToString Equals GetHashCode CompareTo Dispose DisposeAsync
Count Any All First FirstOrDefault Single SingleOrDefault Last LastOrDefault Where Select SelectMany
OrderBy OrderByDescending ThenBy GroupBy Sum Min Max Average ToList ToListAsync ToArray ToDictionary
Skip Take Distinct Concat Join Include ThenInclude AsNoTracking FindAsync Find Update Save SaveChanges
SaveChangesAsync Read ReadAsync Write WriteAsync Close Open Send SendAsync Start Stop Run Wait Invoke
Trim Split Replace Substring StartsWith EndsWith Format Append AppendLine Map Validate Execute
ExecuteAsync Create Delete Load Reset Next Copy CopyTo Flush Log LogInformation LogWarning LogError
GetAsync PostAsync PutAsync DeleteAsync GetFromJsonAsync PostAsJsonAsync ReadFromJsonAsync""".split())


def mask(text):
    """Blank C# strings, chars and comments, keeping every offset and newline.
    Handles "...", @"...", $"...{x}...", $@"...", raw \"\"\"...\"\"\" strings and 'c'."""
    out = list(text)
    i, n = 0, len(text)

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
        elif c in "$@" or c == '"':
            k = i
            prefix = ""
            while k < n and text[k] in "$@" and len(prefix) < 4:
                prefix += text[k]
                k += 1
            if k >= n or text[k] != '"':
                i += 1
                continue
            if text.startswith('"""', k):                 # raw string literal
                q = k
                while q < n and text[q] == '"':
                    q += 1
                quotes = text[k:q]
                j = text.find(quotes, q)
                j = n if j < 0 else j
                blank(q, j)
                i = j + len(quotes)
                continue
            verbatim = "@" in prefix
            interp = "$" in prefix
            j, depth = k + 1, 0
            while j < n:
                ch = text[j]
                if verbatim and ch == '"' and text[j + 1:j + 2] == '"':
                    j += 2
                    continue
                if not verbatim and ch == "\\":
                    j += 2
                    continue
                if interp and ch == "{":
                    if text[j + 1:j + 2] == "{":
                        j += 2
                        continue
                    depth += 1
                elif interp and ch == "}" and depth:
                    depth -= 1
                elif ch == '"' and not depth:
                    break
                elif ch == "\n" and not verbatim and not depth:
                    break
                j += 1
            blank(k + 1, min(j, n))
            i = j + 1
        elif c == "'":
            j = i + 1
            while j < n and text[j] != "'" and text[j] != "\n" and j - i < 12:
                j += 2 if text[j] == "\\" else 1
            if j < n and text[j] == "'":
                blank(i + 1, j)
                i = j + 1
            else:
                i += 1
        else:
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


def split_top(text, sep=","):
    """Split on `sep` outside (), [], {} and <>."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


def line_of(text, idx):
    return text.count("\n", 0, idx) + 1


def base_type(t):
    """'IEnumerable<Report>?' -> 'IEnumerable'; 'MyApp.Data.AppDbContext' -> 'AppDbContext'."""
    t = re.sub(r"<.*", "", (t or "").strip()).rstrip("?[] ").strip()
    return t.split(".")[-1]


def generic_arg(t):
    m = re.search(r"<\s*([\w.]+)\s*>", t or "")
    return m.group(1).split(".")[-1] if m else None


def parse_params(text):
    """'[FromBody] ReportDto dto, int id = 0' -> [('dto', 'ReportDto'), ('id', 'int')]."""
    out = []
    for p in split_top(text):
        p = re.sub(r"\[[^\]]*\]", " ", p).split("=")[0].strip()
        p = re.sub(r"^(?:this|ref|out|in|params|scoped|readonly)\s+", "", p)
        m = re.match(r"(.+?)\s+@?([A-Za-z_]\w*)\s*$", p, re.S)
        if m:
            out.append((m.group(2), " ".join(m.group(1).split())))
    return out


def string_args(src_args):
    """The plain string literals among a call's arguments, in order."""
    return [m.group(1) for m in re.finditer(r'(?<![\w$])@?"((?:[^"\\\n]|\\.)*)"', src_args)]


def is_skipped(rel):
    parts = rel.split("/")
    name = parts[-1]
    if any(p in ("Migrations", "migrations", "tests", "test", "Tests", "Test") or
           re.search(r"\.(?:Unit|Integration|Functional|E2E)?Tests?$", p) for p in parts[:-1]):
        return True
    return (name.endswith((".Designer.cs", ".g.cs", ".g.i.cs", "AssemblyInfo.cs", "ModelSnapshot.cs"))
            or name in ("GlobalUsings.cs",))


# ------------------------------------------------------------------ model
class CsType:
    def __init__(self, cs, kind, name, start, header_end, body_open, end):
        self.cs = cs
        self.kind = kind                       # class / record / struct / interface / enum
        self.name = name
        self.start = start                     # offset of the first attribute or modifier
        self.body_open = body_open             # offset of "{" (or None for "record X(...);")
        self.end = end
        self.header = cs.masked[start:header_end]
        self.attrs = []                        # [(name, args source)]
        self.bases = []
        self.fields = {}                       # name -> type text
        self.ctor_params = []
        self.methods = {}                      # name -> [node id]
        self.ns = ""                           # namespace, so same-named types stay apart
        self.static = "static" in self.header.split()
        self.abstract = "abstract" in self.header.split()


class CsFile:
    def __init__(self, rel, src):
        self.rel = rel
        self.src = src
        self.masked = mask(src)
        self.lines = src.split("\n")
        self.types = []
        self.usings = re.findall(r"^\s*(?:global\s+)?using\s+(?:static\s+)?([\w.]+)\s*;", self.masked, re.M)
        self.members = []          # (start, end, node id, CsType or None, scope dict) for linking
        self.program = None        # node id of top-level statements

    def snippet(self, start_line, end_line):
        return "\n".join(self.lines[start_line - 1:end_line])

    def lit(self, a, b):
        return self.src[a:b]


class CSharpAnalyzer:
    def __init__(self, builder):
        self.b = builder
        self.files = {}
        self.types = {}            # simple name -> CsType (first seen)
        self.partials = {}         # (namespace, name) -> [CsType] (partial classes in several files)
        self.impl = {}             # interface name -> class name
        self.ext_methods = {}      # name -> [node id] (static extension methods)
        self.contexts = {}         # DbContext type name -> {set name: entity name}
        self.entities = {}         # entity class name -> table node id
        self.inline_routes = []    # (node id, container id)
        self.conventional = False
        self.razor_pages = {}      # page rel -> {"route": ..., "model": type name}
        self.components = {}       # component name -> node id
        self.method_owners = {}    # method name -> [node id], one per type that has it

    # ------------------------------------------------------------ reading
    def load(self):
        skip = self.b.config.get("diagram_exclude", [])
        for rel in sorted(self.b.files.files):
            if not rel.endswith(".cs") or is_skipped(rel) or any(rel.startswith(s.rstrip("/") + "/") or rel == s for s in skip):
                continue
            src = self.b.files.source(rel)
            if src is None or len(src) > 400_000:
                continue
            self.files[rel] = CsFile(rel, src)

    def namespaces(self, cs):
        """[(start, end, name)] for block namespaces, or one span for a file-scoped one."""
        out = []
        for m in re.finditer(r"\bnamespace\s+([\w.]+)\s*([;{])", cs.masked):
            if m.group(2) == ";":
                out.append((m.end(), len(cs.masked), m.group(1)))
            else:
                out.append((m.end() - 1, match_close(cs.masked, m.end() - 1), m.group(1)))
        return out

    def parts(self, t):
        """Every piece of a (possibly partial) type, kept apart from same-named types elsewhere."""
        return self.partials.get((t.ns, t.name), [t])

    def find_types(self, cs):
        m_text = cs.masked
        spaces = self.namespaces(cs)
        for m in TYPE_RE.finditer(m_text):
            kind = m.group(1).split()[0]
            name = m.group(2)
            # the declaration starts at its line (modifiers) or at attributes above it
            ls = m_text.rfind("\n", 0, m.start()) + 1
            before = m_text[ls:m.start()]
            if before.strip() and not re.fullmatch(r"\s*(?:(?:\[[^\]]*\]\s*)*)(?:\w+\s+)*", before):
                continue                                # 'class' used as a word inside code, e.g. where T : class
            if re.search(r"\bwhere\b[^{;]*$", m_text[max(0, m.start() - 80):m.start()]):
                continue
            start = ls
            while True:                                 # attributes on the lines above
                prev_end = start - 1
                if prev_end <= 0:
                    break
                ps = m_text.rfind("\n", 0, prev_end) + 1
                line = m_text[ps:prev_end].strip()
                if line.startswith("[") and line.endswith("]"):
                    start = ps
                else:
                    break
            k = m.end()
            depth = 0
            body_open = None
            while k < len(m_text):
                ch = m_text[k]
                if ch in "(<[":
                    depth += 1
                elif ch in ")>]":
                    depth -= 1
                elif ch == "{" and depth <= 0:
                    body_open = k
                    break
                elif ch == ";" and depth <= 0:
                    break
                k += 1
            if body_open is None:
                if kind != "record":
                    continue
                end = k
                header_end = k
            else:
                end = match_close(m_text, body_open)
                header_end = body_open
            t = CsType(cs, kind, name, start, header_end, body_open, end)
            t.ns = ".".join(n for a, z, n in spaces if a <= m.start() < z)
            self.read_header(cs, t, m.end(), header_end)
            cs.types.append(t)
            self.types.setdefault(name, t)
            self.partials.setdefault((t.ns, name), []).append(t)

    def read_header(self, cs, t, after_name, header_end):
        for am in re.finditer(r"\[\s*([\w.]+)\s*(?:\((.*?)\))?\s*[\],]", cs.src[t.start:after_name], re.S):
            t.attrs.append((am.group(1).split(".")[-1].replace("Attribute", ""), am.group(2) or ""))
        rest = cs.masked[after_name:header_end]
        k = 0
        if rest.lstrip().startswith("<"):
            k = rest.index("<")
            k = match_close(rest, k, "<", ">") + 1
        if rest[k:].lstrip().startswith("("):
            p = k + rest[k:].index("(")
            close = match_close(rest, p, "(", ")")
            t.ctor_params = parse_params(rest[p + 1:close])
            k = close + 1
        cm = re.search(r":(.*?)(?:\bwhere\b|$)", rest[k:], re.S)
        if cm:
            t.bases = [base_type(re.sub(r"\(.*", "", x)) for x in split_top(cm.group(1)) if x.strip()]

    # ------------------------------------------------------------ members
    def segments(self, cs, t):
        """Member declarations in a type's body: (start, end) offsets."""
        m_text = cs.masked
        i = t.body_open + 1
        stop = t.end
        seg_start = i
        depth = 0
        while i < stop:
            ch = m_text[i]
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
            elif ch == "{":
                if depth == 0:
                    close = match_close(m_text, i)
                    j = close + 1
                    while j < stop and m_text[j] in " \t\r\n":
                        j += 1
                    if j < stop and m_text[j] == "=" and m_text[j + 1:j + 2] != ">":
                        k = m_text.find(";", j)
                        i = (k if 0 <= k < stop else stop)
                    elif j < stop and m_text[j] == ";":
                        i = j
                    else:
                        i = close
                    yield seg_start, i + 1
                    seg_start = i + 1
                    i += 1
                    continue
                depth += 1
            elif ch == "}":
                depth -= 1
            elif ch == ";" and depth == 0:
                yield seg_start, i + 1
                seg_start = i + 1
            i += 1

    def collect_members(self, cs):
        for t in cs.types:
            if t.kind == "enum" or t.body_open is None:
                continue
            for s, e in self.segments(cs, t):
                self.member(cs, t, s, e)

    def member(self, cs, t, s, e):
        m_text = cs.masked
        seg = m_text[s:e]
        while True:                                     # blank lines and #region / #pragma lines
            lead = len(seg) - len(seg.lstrip())
            s += lead
            seg = seg.lstrip()
            if not seg.startswith("#"):
                break
            nl = seg.find("\n")
            if nl < 0:
                return
            s += nl
            seg = seg[nl:]
        if not seg:
            return
        # attributes
        attrs = []
        k = 0
        while seg[k:].startswith("["):
            close = match_close(seg, k, "[", "]")
            attr_src = cs.src[s + k + 1:s + close]
            for part in split_top(attr_src):
                am = re.match(r"\s*([\w.]+)\s*(?:\((.*)\))?\s*$", part, re.S)
                if am:
                    attrs.append((am.group(1).split(".")[-1].replace("Attribute", ""), am.group(2) or ""))
            k = close + 1
            while k < len(seg) and seg[k] in " \t\r\n":
                k += 1
        decl = seg[k:]
        if TYPE_RE.match(re.sub(r"^(?:\w+\s+)*?(?=(?:class|record|struct|interface|enum)\b)", "", decl)) and \
                re.match(r"^(?:(?:\w+)\s+)*(?:class|record|struct|interface|enum)\b", decl):
            return                                      # a nested type: read on its own
        # where the header stops
        brace = decl.find("{")
        arrow = decl.find("=>")
        paren = decl.find("(")
        ends = [x for x in (brace, arrow) if x >= 0]
        head_end = min(ends) if ends else len(decl.rstrip().rstrip(";"))
        head = decl[:head_end]
        if paren < 0 or paren > head_end or "=" in re.sub(r"<[^<>]*>", "", head[:paren]) or "(" not in head:
            self.field(t, head, decl)
            return
        before = head[:paren]
        nm = re.search(r"(~?)([A-Za-z_]\w*)\s*(?:<[^()<>]*(?:<[^()<>]*>[^()<>]*)*>)?\s*$", before)
        if not nm or nm.group(1) or nm.group(2) in KEYWORDS:
            return
        name = nm.group(2)
        rest_words = [w for w in re.findall(r"[\w.<>\[\],?]+", before[:nm.start()]) if w not in MODIFIERS]
        is_ctor = name == t.name and not rest_words
        pclose = match_close(head, paren, "(", ")")
        params = parse_params(head[paren + 1:pclose])
        if brace < 0 and arrow < 0:
            return                                      # abstract, extern or interface member: no body
        if t.kind == "interface":
            return
        if brace >= 0 and (arrow < 0 or brace < arrow):
            body_end = match_close(decl, brace)
        else:
            body_end = len(decl.rstrip()) - 1
        start_off = s
        end_off = s + k + body_end
        if is_ctor:
            t.ctor_params = t.ctor_params or params
            body = decl[brace + 1:body_end] if brace >= 0 else ""
            stmts = [x.strip() for x in body.split(";") if x.strip()]
            if all(re.fullmatch(r"(?:this\.)?\w+\s*=\s*\w+(?:\s*\?\?\s*throw.*)?", x, re.S) for x in stmts):
                return                                  # only stores what it was handed
        self.add_method(cs, t, name, attrs, params, start_off, end_off, decl, is_ctor,
                        static="static" in before.split(), modifiers=before)

    def field(self, t, head, decl):
        head = re.sub(r"\s+", " ", head).strip()
        words = head.split("=")[0].strip()
        m = re.match(r"^(?:(?:%s)\s+)*(.+?)\s+@?([A-Za-z_]\w*)\s*$" % "|".join(MODIFIERS), words)
        if m and not m.group(1).startswith(("event", "delegate")):
            ftype = m.group(1).strip()
            t.fields[m.group(2)] = ftype
            if base_type(ftype) == "DbSet" and generic_arg(ftype):
                self.contexts.setdefault(t.name, {})[m.group(2)] = generic_arg(ftype)

    def add_method(self, cs, t, name, attrs, params, start_off, end_off, decl, is_ctor, static, modifiers):
        s_line = line_of(cs.src, start_off)
        e_line = line_of(cs.src, end_off)
        doc_start, doc = self.doc_comment(cs, s_line)
        nid = f"cs:{cs.rel}:{t.name}.{name}"
        if nid in self.b.nodes:
            nid = f"{nid}@{s_line}"
        args = ", ".join(p[0] for p in params if not p[1].startswith("this "))
        title = f"new {t.name}({args})" if is_ctor else f"{t.name}.{name}({args})"
        node = {"id": nid, "layer": "logic", "kind": "function", "name": name, "title": title, "file": cs.rel,
                "start": doc_start, "end": e_line, "lang": "csharp", "code": cs.snippet(doc_start, e_line),
                "route": None, "methods": None, "doc": doc, "server": True}
        self.b.add_node(node)
        node["_cs"] = {"type": t.name, "attrs": attrs, "params": params, "static": static, "ctor": is_ctor,
                       "public": "public" in modifiers.split(), "async": "async" in modifiers.split(),
                       "nargs": len(params)}
        t.methods.setdefault(".ctor" if is_ctor else name, []).append(nid)
        if not is_ctor:
            owners = self.method_owners.setdefault(name, [])
            if all(self.b.nodes[o]["_cs"]["type"] != t.name for o in owners):
                owners.append(nid)
        if t.static and params and re.match(r"\s*this\b", cs.masked[start_off:end_off][cs.masked[start_off:end_off].find("(") + 1:]):
            self.ext_methods.setdefault(name, []).append(nid)
        cs.members.append((start_off, end_off, nid, t))

    def doc_comment(self, cs, line):
        """/// summary lines above a member (and the line they start on)."""
        i = line - 2
        while i >= 0 and cs.lines[i].strip().startswith("["):
            i -= 1
        top = i
        while top >= 0 and cs.lines[top].strip().startswith("///"):
            top -= 1
        if top == i:
            return line, ""
        text = " ".join(l.strip()[3:] for l in cs.lines[top + 1:i + 1])
        m = re.search(r"<summary>(.*?)</summary>", text, re.S)
        text = m.group(1) if m else text
        text = re.sub(r"<see\s+cref=\"(?:\w:)?([\w.]+)\"\s*/>", r"\1", text)
        text = re.sub(r"<[^>]+>", "", text)
        return top + 2, " ".join(text.split())

    # ------------------------------------------------------------ program
    def top_level(self, cs):
        """Top-level statements (Program.cs in new .NET templates)."""
        m_text = list(cs.masked)
        for t in cs.types:
            for k in range(t.start, t.end + 1):
                if m_text[k] != "\n":
                    m_text[k] = " "
        rest = "".join(m_text)
        rest = re.sub(r"^\s*(?:global\s+)?using\s+[^;(]*;", lambda mm: re.sub(r"[^\n]", " ", mm.group(0)), rest, flags=re.M)
        rest = re.sub(r"^\s*namespace\s+[\w.]+\s*[;{]", lambda mm: re.sub(r"[^\n]", " ", mm.group(0)), rest, flags=re.M)
        if not re.search(r"\w\s*\(.*\)\s*;|=\s*[^;]+;", rest):
            return
        lines = [i for i, l in enumerate(rest.split("\n")) if l.strip() and l.strip() != "}"]
        if not lines:
            return
        first, last = lines[0] + 1, lines[-1] + 1
        while first > 1 and cs.lines[first - 2].strip().startswith("//"):
            first -= 1
        name = cs.rel.rsplit("/", 1)[-1]
        nid = f"cs:{cs.rel}:<program>"
        self.b.add_node({"id": nid, "layer": "logic", "kind": "startup", "name": "<program>",
                         "title": f"{name} (runs at startup)", "file": cs.rel, "start": first, "end": last,
                         "lang": "csharp", "code": cs.snippet(first, last), "route": None, "methods": None,
                         "server": True,
                         "explain": "The code that runs first when the app starts. It sets up the app's services "
                                    "(handed to the rest of the code by dependency injection), the database "
                                    "connection and which code answers each address, then starts the web server."})
        cs.program = nid
        starts = [len("\n".join(cs.masked.split("\n")[:first - 1])) + (1 if first > 1 else 0)]
        cs.members.append((starts[0], len(cs.masked), nid, None))

    # ------------------------------------------------------------ scope
    def type_named(self, name):
        name = base_type(name)
        if name in self.impl and self.impl[name] in self.types:
            return self.types[self.impl[name]]
        t = self.types.get(name)
        if t and t.kind == "interface":
            impl = self.impl.get(name)
            return self.types.get(impl) if impl else None
        return t

    def all_fields(self, t, seen=None):
        seen = seen or set()
        if t is None or t.name in seen:
            return {}
        seen.add(t.name)
        out = {}
        for b in t.bases:
            out.update(self.all_fields(self.types.get(b), seen))
        for part in self.parts(t):
            out.update(dict(part.ctor_params))
            out.update(part.fields)
        return out

    def find_method(self, t, name, nargs=None, seen=None):
        seen = seen or set()
        if t is None or t.name in seen:
            return None
        seen.add(t.name)
        cands = []
        for part in self.parts(t):
            cands += part.methods.get(name, [])
        if cands:
            if nargs is not None and len(cands) > 1:
                exact = [c for c in cands if self.b.nodes[c]["_cs"]["nargs"] == nargs]
                if exact:
                    return exact[0]
            return cands[0]
        for b in t.bases:
            hit = self.find_method(self.type_named(b), name, nargs, seen)
            if hit:
                return hit
        return None

    def locals_in(self, body_m, body_src):
        scope = {}
        for m in re.finditer(r"(?<![\w.])([A-Z][\w.]*(?:<[^;=(){}]*>)?\??)\s+([a-z_]\w*)\s*(?==[^=>]|;|\bin\b|,)", body_m):
            if m.group(1).split(".")[0] not in ("return", "await"):
                scope.setdefault(m.group(2), m.group(1))
        for m in re.finditer(r"\bvar\s+([A-Za-z_]\w*)\s*=\s*(?:await\s+)?new\s+([A-Z][\w.]*(?:<[^;=(){}]*>)?)", body_m):
            scope[m.group(1)] = m.group(2)
        return scope

    def ctx_sets(self, ctype):
        """Set name -> entity for a DbContext type (and the ones it inherits from)."""
        out = {}
        t = self.types.get(base_type(ctype))
        seen = set()
        while t and t.name not in seen:
            seen.add(t.name)
            for k, v in self.contexts.get(t.name, {}).items():
                out.setdefault(k, v)
            t = self.types.get(t.bases[0]) if t.bases else None
        return out

    # ------------------------------------------------------------ linking
    def link_member(self, cs, start, end, nid, t, extra_scope=None, skip=()):
        b = self.b
        node = b.nodes[nid]
        body_m = cs.masked[start:end + 1]
        body_src = cs.src[start:end + 1]
        for a, z in skip:                               # lambdas that are shapes of their own
            a, z = a - start, z - start
            if 0 <= a < len(body_m):
                body_m = body_m[:a] + re.sub(r"[^\n]", " ", body_m[a:z + 1]) + body_m[z + 1:]
                body_src = body_src[:a] + re.sub(r"[^\n]", " ", body_src[a:z + 1]) + body_src[z + 1:]
        scope = {}
        if t is not None:
            scope.update(self.all_fields(t))
        meta = node.get("_cs") or {}
        scope.update(dict(meta.get("params", [])))
        scope.update(extra_scope or {})
        scope.update(self.locals_in(body_m, body_src))
        is_razor = node.get("kind") == "component"

        # calls
        for m in re.finditer(r"(?<![\w.])((?:@?[A-Za-z_]\w*\s*\??\.\s*)*)([A-Za-z_]\w*)\s*"
                             r"(?:<[^<>();{}]*(?:<[^<>();{}]*>[^<>();{}]*)*>)?\s*\(", body_m):
            name = m.group(2)
            if name in KEYWORDS:
                continue
            chain = [c.strip().lstrip("@") for c in m.group(1).replace("?", "").split(".") if c.strip()]
            if re.search(r"\bnew\s*$", body_m[max(0, m.start() - 8):m.start()]):
                continue
            pclose = match_close(body_m, m.end() - 1, "(", ")")
            nargs = len([a for a in split_top(body_m[m.end():pclose]) if a.strip()])
            target = None
            if not chain or chain in (["this"], ["base"]):
                target = self.find_method(t, name, nargs) if t is not None else None
                if target is None and is_razor:
                    target = self.find_method(self.types.get(node["name"]), name, nargs)
            elif len(chain) == 1 and chain[0] in scope:
                target = self.find_method(self.type_named(scope[chain[0]]), name, nargs)
            elif len(chain) >= 2 and chain[0] in ("this",) and chain[1] in scope:
                target = self.find_method(self.type_named(scope[chain[1]]), name, nargs)
            elif chain and chain[-1] in self.types:
                target = self.find_method(self.types[chain[-1]], name, nargs)
            if target is None and chain and len(self.ext_methods.get(name, [])) == 1:
                target = self.ext_methods[name][0]
            if (target is None and len(chain) == 1 and chain[0][:1].islower() and name not in COMMON_CALLS
                    and base_type(scope.get(chain[0], "var")) in ("var", "dynamic")):
                # a local whose type we can't see (var x = await repo.GetAsync(...)):
                # if only one class in the repo has a method of that name, it's that one
                owners = self.method_owners.get(name, [])
                if len(owners) == 1:
                    target = owners[0]
            if target and target != nid:
                b.edge(nid, target, "calls")
        for m in re.finditer(r"\bnew\s+([A-Z][\w.]*)\s*(?:<[^<>();{}]*>)?\s*[({]", body_m):
            tt = self.types.get(m.group(1).split(".")[-1])
            if tt is None:
                continue
            ctor = self.find_method(tt, ".ctor")
            if ctor and ctor != nid:
                b.edge(nid, ctor, "calls")
            elif tt.name in self.entities:
                pass                                     # a new row: the write shows up below
            elif f"cs:type:{tt.name}" in b.nodes:
                b.edge(nid, f"cs:type:{tt.name}", "uses")

        # Entity Framework: ctx.Reports..., ctx.Set<Report>(), ctx.Add(report)
        for var, vtype in list(scope.items()):
            sets = self.ctx_sets(vtype)
            if not sets:
                continue
            ent_vars = {}
            for lm in re.finditer(r"\bvar\s+(\w+)\s*=\s*(?:await\s+)?(?:this\.)?%s\s*\.\s*(\w+)\b" % re.escape(var), body_m):
                if lm.group(2) in sets:
                    ent_vars[lm.group(1)] = sets[lm.group(2)]
            for lv, lt in scope.items():
                if base_type(lt) in self.entities:
                    ent_vars.setdefault(lv, base_type(lt))
            for um in re.finditer(r"(?<![\w.])(?:this\.)?%s\s*\.\s*(\w+)\s*(<\s*(\w+)\s*>)?" % re.escape(var), body_m):
                member = um.group(1)
                stmt_end = body_m.find(";", um.end())
                stmt = body_m[um.start():stmt_end if stmt_end >= 0 else len(body_m)]
                entity = None
                if member in sets:
                    entity = sets[member]
                elif member == "Set" and um.group(3):
                    entity = um.group(3)
                elif member in ("Add", "AddAsync", "Remove", "Update", "Attach", "AddRange", "RemoveRange", "UpdateRange"):
                    am = re.match(r"\s*\(\s*(?:new\s+(\w+)|(\w+))", body_m[um.end():])
                    if am:
                        entity = am.group(1) or ent_vars.get(am.group(2))
                    if entity:
                        self.ef_edge(nid, entity, "writes")
                    continue
                if not entity:
                    continue
                self.ef_edge(nid, entity, "writes" if EF_WRITES.search(stmt) else "reads")

        # SQL in strings (Dapper, ADO.NET)
        lits = re.findall(r'@?"((?:[^"\\]|\\.|"")*)"', body_src)
        strings = "\n;\n".join(lits)
        if strings:
            for table, verb in sql_table_uses(strings, b.tables).items():
                b.edge(nid, table, verb)

        # pages, redirects, addresses
        self.web_facts(cs, nid, t, body_m, body_src)

        # outside services and settings
        for rx, ext, detail in MARKERS:
            if re.search(rx, body_m):
                if ext == "web" and not re.search(r"https?://|\bBaseAddress\b|\bAddHttpClient\b|IHttpClientFactory|RestClient", body_src) \
                        and HTTP_CALL_RE.search(body_src):
                    continue                             # only talks to this app's own API
                externals.link(b, nid, ext, detail)
        for m in re.finditer(r"Environment\.GetEnvironmentVariable\(\s*\"([^\"]+)\"", body_src):
            externals.link(b, nid, "env", m.group(1))
        for m in re.finditer(r"\b\w*[Cc]onfig\w*\s*\[\s*\"([^\"]+)\"\s*\]", body_src):
            externals.link(b, nid, "env", m.group(1))
        for m in re.finditer(r"\bGetConnectionString\(\s*\"([^\"]+)\"", body_src):
            externals.link(b, nid, "env", "ConnectionStrings:" + m.group(1))
        for m in re.finditer(r"\b\w*[Cc]onfig\w*\s*\.\s*(?:GetValue\s*<[^>]*>|GetSection|GetRequiredSection)\(\s*\"([^\"]+)\"", body_src):
            externals.link(b, nid, "env", m.group(1))

    def ef_edge(self, nid, entity, verb):
        table = self.entities.get(base_type(entity))
        if table:
            self.b.edge(nid, table, verb)

    def web_facts(self, cs, nid, t, body_m, body_src):
        b = self.b
        ctl = t.name[:-len("Controller")] if t is not None and t.name.endswith("Controller") else None
        for m in re.finditer(r"\bRedirectToAction(?:Permanent)?\s*\(\s*(?:nameof\((?:\w+\.)?(\w+)\)|\"(\w+)\")"
                             r"(?:\s*,\s*(?:nameof\((\w+?)(?:Controller)?\)|\"(\w+)\"))?", body_src):
            action = m.group(1) or m.group(2)
            controller = m.group(3) or m.group(4) or ctl
            if action:
                b.fact("endpoint", nid, f"{controller}.{action}" if controller else action, verb="redirects to")
        for m in re.finditer(r"\b(?:Redirect|LocalRedirect|RedirectPermanent|Results\.Redirect|TypedResults\.Redirect|"
                             r"Results\.LocalRedirect)\s*\(\s*\$?\"(/[^\"]*)\"", body_src):
            b.fact("url", nid, re.sub(r"\{[^}]*\}", "x", m.group(1)), verb="redirects to")
        for m in re.finditer(r"\bRedirectToPage\s*\(\s*\"([^\"]*)\"", body_src):
            url = self.page_url(cs.rel, m.group(1))
            if url:
                b.fact("url", nid, url, verb="redirects to")
        for m in re.finditer(r"\bNavigateTo\s*\(\s*\$?\"([^\"]*)\"", body_src):
            url = "/" + re.sub(r"\{[^}]*\}", "x", m.group(1)).lstrip("/")
            b.fact("url", nid, url, verb="goes to")
        for m in HTTP_CALL_RE.finditer(body_src):
            url = m.group(1)
            if url.startswith(("http://", "https://")):
                continue
            b.fact("url", nid, "/" + re.sub(r"\{[^}]*\}", "x", url).lstrip("/"), verb="requests")
        # Views a controller action returns
        if ctl and b.nodes[nid].get("route"):
            action = b.nodes[nid]["name"]
            for m in re.finditer(r"(?<![\w.])(View|PartialView)\s*\(([^;]*)", body_src):
                args = m.group(2)
                sm = re.match(r"\s*\"([^\"]+)\"", args)
                view = sm.group(1) if sm else re.sub(r"Async$", "", action)
                names = ["Model"] if (args.strip() not in (")", "") and not (sm and args.strip().startswith('"' + view + '")'))) else []
                rel = self.view_path(cs.rel, ctl, view)
                if rel:
                    vb = set(re.findall(r"\b(ViewBag|ViewData)\b", body_src))
                    b.fact("template", nid, rel, verb="renders", names=names + sorted(vb))
                    self.mvc_views = True

    def view_path(self, from_rel, ctl, view):
        if view.startswith("~/") or view.startswith("/") or view.endswith(".cshtml"):
            want = view.lstrip("~/")
            want = want if want.endswith(".cshtml") else want + ".cshtml"
            hits = [r for r in self.b.pages if r == want or r.endswith("/" + want)]
            return hits[0] if hits else None
        for cand in (f"Views/{ctl}/{view}.cshtml", f"Views/Shared/{view}.cshtml"):
            hits = [r for r in self.b.pages if r == cand or r.endswith("/" + cand)]
            if hits:
                root = from_rel.split("/")[0]
                hits.sort(key=lambda r: (0 if r.split("/")[0] == root else 1, len(r)))
                return hits[0]
        return None

    # ------------------------------------------------------------ controllers
    def is_controller(self, t):
        if t.kind != "class" or t.abstract or t.static:
            return False
        names = {a for a, _ in t.attrs}
        if "NonController" in names:
            return False
        chain, cur, seen = [], t, set()
        while cur and cur.name not in seen:
            seen.add(cur.name)
            chain += cur.bases
            cur = self.types.get(cur.bases[0]) if cur.bases else None
        if any(x in ("Controller", "ControllerBase") for x in chain) or names & {"ApiController", "Controller"}:
            return True
        return t.name.endswith("Controller") and bool(chain)

    def controllers(self):
        b = self.b
        for cs in self.files.values():
            for t in cs.types:
                if not self.is_controller(t):
                    continue
                b.frameworks.add("ASP.NET Core")
                ctl = t.name[:-len("Controller")] if t.name.endswith("Controller") else t.name
                class_routes = [self.first_str(a) for n, a in self.all_attrs(t) if n == "Route"]
                api = any(n == "ApiController" for n, _a in self.all_attrs(t))
                for name, ids in list(t.methods.items()):
                    for mid in ids:
                        node = b.nodes[mid]
                        meta = node["_cs"]
                        if name == ".ctor" or meta["static"] or not meta["public"]:
                            continue
                        attrs = meta["attrs"]
                        if any(n == "NonAction" for n, _ in attrs):
                            continue
                        action = re.sub(r"Async$", "", name)
                        for n, a in attrs:
                            if n == "ActionName" and self.first_str(a):
                                action = self.first_str(a)
                        verbs, templates, names = [], [], [f"{ctl}.{action}", f"{t.name}.{action}"]
                        for n, a in attrs:
                            if n in VERBS:
                                verbs.append(VERBS[n])
                                tpl = self.first_str(a)
                                if tpl is not None:
                                    templates.append(tpl)
                            elif n == "AcceptVerbs":
                                verbs += [v.upper() for v in string_args(a)]
                            elif n == "Route" and self.first_str(a) is not None:
                                templates.append(self.first_str(a))
                            nm = re.search(r"\bName\s*=\s*\"([^\"]+)\"", a)
                            if nm and (n in VERBS or n == "Route"):
                                names.append(nm.group(1))
                        if class_routes or templates:
                            paths = []
                            for tpl in templates or [""]:
                                if tpl.startswith(("/", "~/")):
                                    paths.append("/" + tpl.lstrip("~/"))
                                else:
                                    for cr in class_routes or [""]:
                                        paths.append("/" + "/".join(x.strip("/") for x in (cr, tpl) if x.strip("/")))
                            path = paths[0]
                        elif api:
                            continue
                        else:
                            self.conventional = True
                            if ctl == "Home" and action == "Index":
                                path = "/"
                            elif action == "Index":
                                path = f"/{ctl}"
                            else:
                                path = f"/{ctl}/{action}"
                            if any(p[0].lower() == "id" for p in meta["params"]):
                                path += "/{id?}"
                        path = (path.replace("[controller]", ctl).replace("[action]", action)
                                .replace("[area]", ""))
                        path = re.sub(r"/+", "/", path) or "/"
                        methods = list(dict.fromkeys(verbs)) or ["GET"]
                        node.update(layer="route", route=path, methods=methods)
                        b.fact("route", mid, path, methods=methods, names=names, ci=True)

    def all_attrs(self, t):
        out = []
        for part in self.parts(t):
            out += part.attrs
        return out

    @staticmethod
    def first_str(args):
        m = re.match(r'\s*@?"([^"]*)"', args or "")
        return m.group(1) if m else None

    # ------------------------------------------------------------ minimal APIs
    def minimal_apis(self, cs):
        b = self.b
        m_text = cs.masked
        prefixes = {}
        for m in re.finditer(r"\b(?:var|RouteGroupBuilder)\s+(\w+)\s*=\s*(\w+)\s*\.\s*MapGroup\s*\(", m_text):
            p = string_args(cs.src[m.end():match_close(m_text, m.end() - 1, "(", ")")])
            prefixes[m.group(1)] = prefixes.get(m.group(2), "").rstrip("/") + "/" + (p[0].strip("/") if p else "")
        found = []
        for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\.\s*(Map(?:Get|Post|Put|Patch|Delete|Methods))\s*\(", m_text):
            owner, fn = m.group(1), m.group(2)
            open_at = m.end() - 1
            close = match_close(m_text, open_at, "(", ")")
            args_m = split_top(m_text[open_at + 1:close])
            args_src = cs.src[open_at + 1:close]
            lits = string_args(args_src)
            if not lits or len(args_m) < 2:
                continue
            path = lits[0]
            if fn == "MapMethods":
                methods = [v.upper() for v in lits[1:]] or ["ALL"]
                handler = args_m[-1]
            else:
                methods = [MAP_VERBS[fn]]
                handler = args_m[1]
            pre = prefixes.get(owner, "")
            full = (pre.rstrip("/") + "/" + path.strip("/")) if pre else "/" + path.lstrip("/")
            full = re.sub(r"/+", "/", full).rstrip("/") or "/"
            stmt_end = close
            k = close + 1
            while k < len(m_text) and m_text[k] in " \t\r\n.":
                if m_text[k] == ".":
                    nm = re.match(r"\.\s*\w+\s*(?:<[^>]*>)?\s*\(", m_text[k:])
                    if not nm:
                        break
                    stmt_end = match_close(m_text, k + nm.end() - 1, "(", ")")
                    k = stmt_end + 1
                    continue
                k += 1
            tail = cs.src[close:stmt_end + 1]
            names = [x for x in re.findall(r"\.WithName\(\s*\"([^\"]+)\"", tail)]
            container = self.container(cs, m.start())
            hstrip = handler.strip()
            b.frameworks.add("ASP.NET Core")
            target = None
            if re.fullmatch(r"[A-Za-z_][\w.]*", hstrip):
                parts = hstrip.split(".")
                if len(parts) == 1:
                    target = self.find_method(container[1], parts[0]) if container and container[1] else None
                    if target is None:
                        target = next((ids[0] for t in cs.types for n, ids in t.methods.items() if n == parts[0]), None)
                elif parts[-2] in self.types:
                    target = self.find_method(self.types[parts[-2]], parts[-1])
            if target:
                node = b.nodes[target]
                node.update(layer="route", route=full, methods=methods)
                b.fact("route", target, full, methods=methods, names=names + [node["name"]], ci=True)
                if container:
                    b.edge(container[0], target, "sends requests to")
                continue
            s_line, e_line = line_of(cs.src, m.start()), line_of(cs.src, stmt_end)
            nid = f"cs:{cs.rel}:{methods[0]} {full}@{s_line}"
            code = cs.snippet(s_line, e_line)
            b.add_node({"id": nid, "layer": "route", "kind": "function", "name": f"{methods[0]} {full}",
                        "title": f'{owner}.{fn}("{path}")', "file": cs.rel, "start": s_line, "end": e_line,
                        "lang": "csharp", "code": code, "route": full, "methods": methods, "doc": "",
                        "server": True, "_cs": {"params": [], "nargs": 0}})
            b.fact("route", nid, full, methods=methods, names=names or [f"{methods[0]} {full}"], ci=True)
            hoff = open_at + 1 + m_text[open_at + 1:close].find(handler) if handler in m_text[open_at + 1:close] else open_at
            lp = re.match(r"\s*(?:async\s+)?(?:static\s+)?\(([^)]*)\)\s*=>", m_text[hoff:hoff + 600])
            if lp:
                params = parse_params(cs.src[hoff + lp.start(1):hoff + lp.end(1)])
                b.nodes[nid]["_cs"]["params"] = params
            found.append((m.start(), stmt_end, nid, container))
            if container:
                b.edge(container[0], nid, "sends requests to")
        for start, end, nid, container in found:
            self.inline_routes.append((cs, start, end, nid, container))

    def container(self, cs, offset):
        """(node id, CsType) of the method or startup code holding this offset."""
        best = None
        for start, end, nid, t in cs.members:
            if start <= offset <= end and (best is None or start >= best[0]):
                best = (start, end, nid, t)
        return (best[2], best[3]) if best else None

    # ------------------------------------------------------------ EF Core
    def ef_tables(self):
        b = self.b
        if not self.contexts:
            return
        b.frameworks.add("Entity Framework Core")
        names = {}
        # .ToTable("x") in OnModelCreating, [Table("x")] on the entity
        for cs in self.files.values():
            for m in re.finditer(r"\bEntity\s*<\s*(\w+)\s*>\s*\(", cs.masked):
                close = match_close(cs.masked, m.end() - 1, "(", ")")
                stop = cs.masked.find(";", m.end())
                span = cs.src[m.end():max(close, stop)]
                tm = re.search(r"\.ToTable\(\s*\"([^\"]+)\"", span)
                if tm:
                    names.setdefault(m.group(1), tm.group(1))
        for ctx, sets in self.contexts.items():
            for set_name, entity in sets.items():
                t = self.types.get(entity)
                if t is None or entity in self.entities:
                    continue
                table = names.get(entity)
                for n, a in t.attrs:
                    if n == "Table" and self.first_str(a):
                        table = self.first_str(a)
                table = table or set_name
                cs = t.cs
                s_line, e_line = line_of(cs.src, t.start), line_of(cs.src, t.end)
                cols, refs = [], []
                for f, ftype in t.fields.items():
                    bt = base_type(ftype)
                    if bt in ("ICollection", "List", "IList", "IEnumerable", "HashSet", "ISet"):
                        continue
                    if bt in self.contexts.get(ctx, {}).values() or (bt in self.types and self.types[bt].kind == "class"
                                                                     and bt in sets.values()):
                        refs.append(bt)
                        continue
                    cols.append(f)
                node = b.add_table(table, file=cs.rel, start=s_line, end=e_line, lang="csharp",
                                   code=cs.snippet(s_line, e_line), columns=cols, refs=[],
                                   model=entity,
                                   explain=f"A database table described as a C# class ({entity}). Each property is "
                                           f"a column, and Entity Framework Core turns this class into SQL for you.")
                node["lang"] = "csharp"
                node["_refs_entities"] = refs
                self.entities[entity] = node["id"]
        for ent, tid in self.entities.items():
            node = b.nodes[tid]
            node["refs"] = [b.nodes[self.entities[r]]["name"] for r in node.pop("_refs_entities", []) if r in self.entities]

    # ------------------------------------------------------------ dependency injection
    def di_pairs(self):
        for cs in self.files.values():
            for m in re.finditer(r"\bAdd(?:Scoped|Transient|Singleton|HttpClient)\s*<\s*([\w.]+)\s*,\s*([\w.]+)\s*>", cs.masked):
                self.impl[m.group(1).split(".")[-1]] = m.group(2).split(".")[-1]
        for t in self.types.values():
            if t.kind in ("class", "record"):
                for base in t.bases:
                    bt = self.types.get(base)
                    if bt is not None and bt.kind == "interface":
                        self.impl.setdefault(base, t.name)
                    elif bt is None and base.startswith("I") and base[1:2].isupper():
                        self.impl.setdefault(base, t.name)

    def plain_types(self):
        """Records and classes with no methods (data the app passes around) get
        a shape only if some code makes one; unused ones are removed later."""
        b = self.b
        for t in self.types.values():
            if t.kind in ("interface", "enum") or t.name in self.entities or t.name in self.contexts:
                continue
            if any(p.methods for p in self.parts(t)):
                continue
            if t.name.endswith(("Options", "Settings", "Extensions", "Program", "Startup")) or t.static:
                continue
            cs = t.cs
            s_line, e_line = line_of(cs.src, t.start), line_of(cs.src, t.end)
            if e_line - s_line > 80:
                continue
            word = t.kind.split()[0]
            b.add_node({"id": f"cs:type:{t.name}", "layer": "logic", "kind": "class", "name": t.name,
                        "title": f"{word} {t.name}", "file": cs.rel, "start": s_line, "end": e_line,
                        "lang": "csharp", "code": cs.snippet(s_line, e_line), "route": None, "methods": None,
                        "server": True, "_plain": True,
                        "explain": f"A {word}: a bundle of values with names, used to pass data around. "
                                   f"It holds no logic of its own."})

    # ------------------------------------------------------------ Razor views
    def page_url(self, from_rel, page):
        """RedirectToPage("/Reports/Edit") or asp-page="./Edit" -> the page's address."""
        if not page:
            return None
        base = ""
        if not page.startswith("/"):
            m = re.search(r"(?:^|/)Pages(/.*)?/[^/]+$", from_rel)
            base = (m.group(1) or "") if m else ""
            page = re.sub(r"^\./", "", page)
            while page.startswith("../"):
                page = page[3:]
                base = base.rsplit("/", 1)[0]
            page = base + "/" + page
        for rel, info in self.razor_pages.items():
            if re.sub(r"\.cshtml$", "", rel).endswith("Pages" + page):
                return re.sub(r"\{[^}]*\}", "x", info["route"])
        url = re.sub(r"/Index$", "", page) or "/"
        return url

    def razor_views(self):
        b = self.b
        start_layouts = {}
        for rel in sorted(b.files.files):
            name = rel.rsplit("/", 1)[-1]
            if name == "_ViewStart.cshtml":
                text = b.files.source(rel) or ""
                m = re.search(r"\bLayout\s*=\s*\"([^\"]+)\"", text)
                if m:
                    start_layouts[rel.rsplit("/", 1)[0] if "/" in rel else ""] = m.group(1)
        cshtml = [r for r in b.pages if r.endswith(".cshtml")]
        for rel in cshtml:
            text = b.files.source(rel) or ""
            pm = re.match(r"\s*@page\b[ \t]*(?:\"([^\"]*)\")?", text)
            if pm:
                m2 = re.search(r"(?:^|/)Pages(/.*)\.cshtml$", rel)
                route = m2.group(1) if m2 else "/" + rel[:-7]
                route = re.sub(r"/Index$", "", route) or "/"
                tpl = pm.group(1)
                if tpl:
                    route = tpl if tpl.startswith("/") else route.rstrip("/") + "/" + tpl
                route = re.sub(r"/+", "/", route)
                model = re.search(r"^\s*@model\s+([\w.]+)", text, re.M)
                self.razor_pages[rel] = {"route": route, "model": model.group(1).split(".")[-1] if model else None}
                b.frameworks.add("Razor Pages")
        for rel in cshtml:
            page = b.pages[rel]
            text = b.files.source(rel) or ""
            if not page["pieces"]:
                continue
            first = page["pieces"][0]
            folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
            ctl = None
            vm = re.search(r"(?:^|/)Views/(\w+)/[^/]+$", rel)
            if vm and vm.group(1) != "Shared":
                ctl = vm.group(1)
            # layout
            lm = re.search(r"\bLayout\s*=\s*(null|\"([^\"]+)\")", text)
            layout = None
            if lm:
                layout = lm.group(2)
            elif not rel.rsplit("/", 1)[-1].startswith("_"):
                d = folder
                while True:
                    if d in start_layouts:
                        layout = start_layouts[d]
                        break
                    if not d:
                        break
                    d = d.rsplit("/", 1)[0] if "/" in d else ""
            if layout:
                b.fact("template_ref", first, layout.lstrip("~/"), verb="extends")
            for pid in page["pieces"]:
                code = b.nodes[pid]["code"]
                layer = b.nodes[pid]["layer"]
                self.tag_helpers(rel, pid, code, ctl, layer)

    def tag_helpers(self, rel, pid, code, ctl, layer):
        b = self.b
        for tm in re.finditer(r"<(\w[\w-]*)\b([^>]*)>", code, re.S):
            tag, attrs = tm.group(1).lower(), tm.group(2)
            vals = dict((k.lower(), v) for k, v in re.findall(r"\b(asp-[\w-]+)\s*=\s*\"([^\"]*)\"", attrs))
            verb = "submits to" if tag == "form" or "formaction" in attrs or tag == "button" else "links to"
            if "asp-action" in vals or "asp-controller" in vals:
                action = vals.get("asp-action") or "Index"
                c = vals.get("asp-controller") or ctl
                b.fact("endpoint", pid, f"{c}.{action}" if c else action, verb=verb)
            elif "asp-page" in vals:
                url = self.page_url(rel, vals["asp-page"])
                if url:
                    b.fact("url", pid, url, verb=verb)
            if tag == "partial":
                nm = re.search(r"\bname\s*=\s*\"([^\"]+)\"", attrs)
                if nm:
                    b.fact("template_ref", pid, nm.group(1).lstrip("~/"), verb="includes")
        for m in re.finditer(r"\bHtml\.(?:Partial|PartialAsync|RenderPartial|RenderPartialAsync)\(\s*\"([^\"]+)\"", code):
            b.fact("template_ref", pid, m.group(1).lstrip("~/"), verb="includes")
        for m in re.finditer(r"\bUrl\.Action\(\s*\"(\w+)\"(?:\s*,\s*\"(\w+)\")?", code):
            c = m.group(2) or ctl
            b.fact("endpoint", pid, f"{c}.{m.group(1)}" if c else m.group(1), verb="requests" if layer == "browser" else "links to")
        for m in re.finditer(r"\bHtml\.ActionLink\(\s*[^,]+,\s*\"(\w+)\"(?:\s*,\s*\"(\w+)\")?", code):
            c = m.group(2) or ctl
            b.fact("endpoint", pid, f"{c}.{m.group(1)}" if c else m.group(1), verb="links to")
        for m in re.finditer(r"\bHtml\.BeginForm\(\s*\"(\w+)\"(?:\s*,\s*\"(\w+)\")?", code):
            c = m.group(2) or ctl
            b.fact("endpoint", pid, f"{c}.{m.group(1)}" if c else m.group(1), verb="submits to")

    def razor_handlers(self):
        """OnGet / OnPostDeleteAsync on a PageModel answer the page's address."""
        b = self.b
        for rel, info in self.razor_pages.items():
            model = None
            cs_rel = rel + ".cs"
            near = [t for t in (self.files[cs_rel].types if cs_rel in self.files else [])
                    if not info["model"] or t.name == base_type(info["model"])]
            if near:
                model = near[0]
            elif info["model"] and base_type(info["model"]) in self.types:
                model = self.types[base_type(info["model"])]
            if model is None:
                continue
            handlers = {}
            for part in self.parts(model):
                for name, ids in part.methods.items():
                    hm = re.fullmatch(r"On(Get|Post|Put|Delete|Patch)(\w*?)(?:Async)?", name)
                    if not hm:
                        continue
                    verb, handler = hm.group(1).upper(), hm.group(2)
                    for mid in ids:
                        node = b.nodes[mid]
                        node.update(layer="route", route=info["route"], methods=[verb])
                        b.fact("route", mid, info["route"], methods=[verb],
                               names=[f"page:{info['route']}:{verb}:{handler}"], ci=True)
                        handlers[(verb, handler.lower())] = mid
                        if verb == "GET" or re.search(r"\bPage\s*\(\s*\)", node["code"]):
                            b.fact("template", mid, rel, verb="renders", names=["Model"])
            # forms on the page post back to the page's own handlers
            for pid in b.pages[rel]["pieces"]:
                code = b.nodes[pid]["code"]
                for fm in re.finditer(r"<(?:form|button|input)\b[^>]*>", code, re.I):
                    tag = fm.group(0)
                    is_form = tag.lower().startswith("<form")
                    if is_form and not re.search(r"method\s*=\s*\"post\"", tag, re.I):
                        continue
                    if re.search(r"\b(?:action|asp-page|asp-action|asp-controller)\s*=", tag) and not re.search(r"asp-page-handler", tag):
                        continue
                    if not is_form and "asp-page-handler" not in tag:
                        continue
                    hm = re.search(r"asp-page-handler\s*=\s*\"(\w+)\"", tag)
                    target = handlers.get(("POST", hm.group(1).lower() if hm else ""))
                    if target:
                        b.edge(pid, target, "submits to")

    # ------------------------------------------------------------ Blazor
    def blazor(self):
        b = self.b
        files = [r for r in sorted(b.files.files) if r.endswith(".razor") and not is_skipped(r)]
        if not files:
            return
        default_layout = None
        layouts = {}
        for rel in files:
            text = b.files.source(rel) or ""
            m = re.search(r"DefaultLayout\s*=\s*\"?@?(?:typeof\()?([\w.]+)\)?", text)
            if m and not default_layout:
                default_layout = m.group(1).split(".")[-1]
            name = os.path.splitext(rel.rsplit("/", 1)[-1])[0]
            lm = re.search(r"^\s*@layout\s+([\w.]+)", text, re.M)
            if name == "_Imports" and lm:
                layouts[rel.rsplit("/", 1)[0] if "/" in rel else ""] = lm.group(1).split(".")[-1]
        comps = {}
        for rel in files:
            name = os.path.splitext(rel.rsplit("/", 1)[-1])[0]
            if name.startswith("_"):
                continue
            text = b.files.source(rel)
            if text is None:
                continue
            lines = text.split("\n")
            routes = re.findall(r"^\s*@page\s+\"([^\"]+)\"", text, re.M)
            nid = f"razor:{rel}"
            node = b.add_node({"id": nid, "layer": "page", "kind": "component", "name": name, "title": f"<{name}>",
                               "file": rel, "start": 1, "end": len(lines), "lang": "xml", "code": text,
                               "route": None, "methods": None, "server": False,
                               "explain": ("A Blazor component: HTML mixed with C#. "
                                           + (f"It is the screen Blazor shows at {routes[0]}, swapped in without "
                                              "loading a whole new page. " if routes else "It draws one part of the screen. ")
                                           + "Its C# lives in the @code block" + (" and in its .razor.cs file." if rel + ".cs" in b.files.files else ".")),
                               "_cs": {"params": [], "nargs": 0}})
            comps[name] = (rel, text, routes, node)
            self.components[name] = nid
        if not comps:
            return
        b.frameworks.add("Blazor")
        for name, (rel, text, routes, node) in comps.items():
            masked = mask(text)
            scope = {}
            for m in re.finditer(r"^\s*@inject\s+([\w.<>]+)\s+(\w+)", text, re.M):
                scope[m.group(2)] = m.group(1)
            for m in re.finditer(r"\[\s*(?:Inject|Parameter|CascadingParameter)\s*\][^;{]*?\b([\w.<>?]+)\s+(\w+)\s*\{", text):
                scope[m.group(2)] = m.group(1)
            for comp in set(re.findall(r"<([A-Z]\w*)\b", text)):
                if comp in comps and comp != name:
                    b.edge(node["id"], comps[comp][3]["id"], "renders")
            for m in re.finditer(r"\b(?:href)\s*=\s*\"(/?[^\"#:]*)\"", text):
                url = m.group(1)
                if url.startswith("_") or url.endswith((".css", ".js", ".png", ".ico", ".svg")) or "://" in url:
                    continue
                url = "/" + re.sub(r"@\(?[\w.]+\)?|\{[^}]*\}", "x", url).lstrip("/")
                b.fact("url", node["id"], url, verb="links to")
            cs = CsFile(rel, text)
            cs.masked = masked
            self.link_member(cs, 0, len(text) - 1, node["id"], None, extra_scope=scope)
            for r in routes:
                route = "/" + r.lstrip("/")
                if not node.get("route"):
                    node.update(route=route, methods=["GET"], client=True, blazor=True)
                b.fact("route", node["id"], route, methods=["GET"], client=True, names=[name], ci=True)
                folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
                shells = []
                lay = re.search(r"^\s*@layout\s+([\w.]+)", text, re.M)
                lay = lay.group(1).split(".")[-1] if lay else None
                d = folder
                while lay is None:
                    if d in layouts:
                        lay = layouts[d]
                        break
                    if not d:
                        break
                    d = d.rsplit("/", 1)[0] if "/" in d else ""
                lay = lay or default_layout
                seen = set()
                while lay and lay in comps and lay not in seen:
                    seen.add(lay)
                    shells.append(comps[lay][3]["id"])
                    lm = re.search(r"^\s*@layout\s+([\w.]+)", comps[lay][1], re.M)
                    lay = lm.group(1).split(".")[-1] if lm else None
                for s in shells:
                    b.edge(s, node["id"], "renders")
                key = "screen:" + route
                page = b.pages.setdefault(key, {
                    "title": humanize(re.sub(r"(Page|Screen|View)$", "", name) or name), "pieces": [node["id"]],
                    "react": True, "screen": node["id"], "shells": [], "routes": [node["id"]], "full": False})
                for s in shells:
                    if s not in page["shells"]:
                        page["shells"].append(s)

    # ------------------------------------------------------------ run
    def run(self):
        self.load()
        self.mvc_views = False
        for cs in self.files.values():
            self.find_types(cs)
        has_razor = any(r.endswith(".razor") for r in self.b.files.files)
        if not self.files and not has_razor:
            return
        self.di_pairs()
        for cs in self.files.values():
            self.collect_members(cs)
            self.top_level(cs)
        self.ef_tables()
        self.plain_types()
        self.razor_views()
        self.controllers()
        self.razor_handlers()
        for cs in self.files.values():
            self.minimal_apis(cs)
            if re.search(r"\bMap(?:ControllerRoute|DefaultControllerRoute)\b|UseMvcWithDefaultRoute", cs.masked):
                self.conventional = True
            if re.search(r"\bWebApplication\.Create(?:Slim)?Builder\b|\bWebHost\b|\bUseStartup\b", cs.masked):
                self.b.frameworks.add("ASP.NET Core")
        inline = {}
        for cs, start, end, nid, container in self.inline_routes:
            inline.setdefault(cs.rel, []).append((start, end))
            open_at = cs.masked.find("(", start)
            t = container[1] if container else None
            extra = {}
            if container and container[0] in self.b.nodes and self.b.nodes[container[0]].get("_cs"):
                extra = dict(self.b.nodes[container[0]]["_cs"].get("params", []))
            self.link_member(cs, open_at, end, nid, t, extra_scope=extra)
        for cs in self.files.values():
            for start, end, nid, t in cs.members:
                skip = [(a, z) for a, z in inline.get(cs.rel, []) if start <= a <= end]
                self.link_member(cs, start, end, nid, t, skip=skip)
        self.blazor()
        if self.mvc_views:
            self.b.frameworks.add("ASP.NET Core MVC")
        # Data shapes nobody makes are only clutter.
        used = {c for (_a, c) in self.b.edges}
        for nid in [i for i, n in self.b.nodes.items() if n.get("_plain") and i not in used]:
            del self.b.nodes[nid]
        for n in self.b.nodes.values():
            n.pop("_cs", None)
            n.pop("_plain", None)
