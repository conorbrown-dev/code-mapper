"""Reads Java web apps: Spring Boot and Spring MVC, Spring Data JPA, JDBC
and JAX-RS.

For each .java file it finds:
* every method and constructor (one shape each, named Type.method), and the
  calls between them, worked out from the types of fields, parameters and
  local variables, including interface -> class pairs (Spring injects the one
  class that implements an interface). Plain getters and setters, and
  constructors that only store what they're handed, get no shape: they would
  crowd the diagram without teaching anything;
* `public static void main` as the app's startup;
* web routes: @GetMapping, @PostMapping, @RequestMapping (with the class's
  prefix) and JAX-RS @Path with @GET / @POST ...;
* the Thymeleaf (or JSP, FreeMarker ...) view a controller returns, and
  "redirect:/..." addresses;
* tables from JPA @Entity classes, Spring Data repositories (calling
  ownerRepository.save() writes the owners table), SQL in strings (JdbcTemplate)
  and JPQL ("SELECT o FROM Owner o");
* outside services, and the names of settings it reads.

Like the other readers it works on the text and never builds or runs the code.
"""
import re

from . import externals
from .lang_csharp import base_type, generic_arg, line_of, mask, match_close, split_top
from .model import sql_table_uses

KEYWORDS = {
    "if", "else", "for", "while", "do", "switch", "case", "return", "throw", "new", "try", "catch", "finally",
    "synchronized", "assert", "default", "this", "super", "instanceof", "var", "yield", "break", "continue",
    "class", "interface", "enum", "record", "void", "static", "public", "private", "protected", "final",
    "abstract", "package", "import", "throws", "extends", "implements", "permits", "sealed", "goto", "const",
}
MODIFIERS = {"public", "private", "protected", "static", "final", "abstract", "synchronized", "native",
             "transient", "volatile", "strictfp", "default", "sealed", "non-sealed"}
MAPPINGS = {"GetMapping": "GET", "PostMapping": "POST", "PutMapping": "PUT", "PatchMapping": "PATCH",
            "DeleteMapping": "DELETE", "RequestMapping": None}
JAXRS = {"GET": "GET", "POST": "POST", "PUT": "PUT", "DELETE": "DELETE", "PATCH": "PATCH", "HEAD": "HEAD"}
TYPE_RE = re.compile(r"(?<![\w.@])(class|interface|enum|record|@interface)\s+([A-Za-z_$][\w$]*)")
REPO_BASES = {"Repository", "CrudRepository", "ListCrudRepository", "PagingAndSortingRepository",
              "ListPagingAndSortingRepository", "JpaRepository", "JpaSpecificationExecutor", "MongoRepository",
              "ReactiveCrudRepository", "R2dbcRepository", "JdbcRepository", "RevisionRepository"}
REPO_WRITES = re.compile(r"^(save|delete|remove|update|insert|persist|merge|flush|create|set|add|modify|purge|"
                         r"truncate|deactivate|activate|mark|increment|decrement)", re.I)

# Words in the code -> an outside service. (regex, external id, detail)
MARKERS = [
    (r"\bRestTemplate\b|\bWebClient\b|\bRestClient\b|\bHttpClient\b|\bHttpURLConnection\b|\bOkHttpClient\b|"
     r"@FeignClient\b", "web", None),
    (r"\bJavaMailSender\b|\bSimpleMailMessage\b|\bMimeMessage\b|\bTransport\.send\b", "email", "JavaMail"),
    (r"\bSendGrid\b", "email", "SendGrid"),
    (r"\bS3Client\b|\bAmazonS3\b|\bDynamoDbClient\b|\bSqsClient\b|\bSnsClient\b|\bAmazon\w+Client\b", "aws", "AWS SDK"),
    (r"\bBlobServiceClient\b|\bBlobContainerClient\b|\bSecretClient\b|\bServiceBusClient\b|\bDefaultAzureCredential\b",
     "azure", "Azure SDK"),
    (r"\bStorageOptions\b|\bcom\.google\.cloud\b|\bPubSub\w*\b", "gcp", "Google Cloud"),
    (r"\bGraphServiceClient\b", "m365", "Microsoft Graph"),
    (r"\bStripe\.apiKey\b|\bPaymentIntent\.create\b|\bStripeClient\b|\bSession\.create\b(?=.*stripe)", "stripe", "stripe-java"),
    (r"\bOpenAIClient\b|\bOpenAiChatModel\b|\bOpenAiService\b", "openai", "OpenAI"),
    (r"\bAnthropicClient\b|\bAnthropicChatModel\b", "claude", "Anthropic"),
    (r"\bRedisTemplate\b|\bStringRedisTemplate\b|\bJedis\b|\bLettuce\w*\b|\bRedissonClient\b", "redis", None),
    (r"\bTwilio\.init\b|\bMessage\.creator\b", "twilio", "Twilio"),
    (r"\bMongoTemplate\b|\bMongoClient\b|\bMongoCollection\b", "mongo", None),
    (r"\bJdbcTemplate\b|\bNamedParameterJdbcTemplate\b|\bJdbcClient\b|\bDriverManager\.getConnection\b|"
     r"\bDataSource\b", "db", None),
    (r"\bFiles\.(?:write|writeString|readString|readAllLines|readAllBytes|newBufferedWriter|newBufferedReader|"
     r"copy|move|delete|createFile)\b|\bFileWriter\b|\bFileOutputStream\b|\bFileInputStream\b|\bFileReader\b",
     "files", None),
]
# Method names that Java's own classes have too, so a call to one on a variable
# of unknown type is not guessed to be the app's own.
COMMON_CALLS = set("""get set add addAll put putAll remove clear contains containsKey size isEmpty isPresent
equals hashCode toString compareTo valueOf of ofNullable orElse orElseGet orElseThrow ifPresent map flatMap
filter collect stream forEach reduce sorted limit skip findFirst findAny anyMatch allMatch noneMatch count
toList toArray iterator next hasNext close open read write flush append length trim split replace substring
startsWith endsWith format parse build builder apply accept test run call execute start stop join wait notify
getId setId getName setName getValue setValue name values ordinal info debug warn error trace log print println
save delete findAll findById update create send""".split())


def is_skipped(rel):
    parts = rel.split("/")
    if any(p in ("test", "tests", "it", "testFixtures", "generated", "generated-sources") for p in parts[:-1]):
        return True
    return parts[-1] in ("package-info.java", "module-info.java")


def snake(name):
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def decap(name):
    return name[:1].lower() + name[1:] if name else name


def ann_string(args, keys=("value", "path", "name")):
    """'"/x"' or 'value = "/x"' or '{"/a", "/b"}' or 'path = {"/a"}' -> ["/x"] (strings for those keys)."""
    if not args:
        return []
    out = []
    for part in split_top(args):
        km = re.match(r"\s*(\w+)\s*=\s*(.*)$", part, re.S)
        if km and km.group(1) not in keys:
            continue
        val = km.group(2) if km else part
        out += re.findall(r'"((?:[^"\\]|\\.)*)"', val)
    return out


def ann_value(args, key):
    m = re.search(r"\b%s\s*=\s*([^,)]+)" % key, args or "")
    return m.group(1).strip() if m else None


def read_annotations(src_text):
    """'@GetMapping("/x") @ResponseBody public' -> [("GetMapping", '"/x"'), ("ResponseBody", "")]."""
    out = []
    i = 0
    masked = mask(src_text)
    while True:
        m = re.compile(r"@([A-Za-z_][\w.]*)").search(masked, i)
        if not m or m.group(1) == "interface":
            break
        j = m.end()
        while j < len(masked) and masked[j] in " \t\r\n":
            j += 1
        args = ""
        if j < len(masked) and masked[j] == "(":
            close = match_close(masked, j, "(", ")")
            args = src_text[j + 1:close]
            j = close + 1
        else:
            j = m.end()
        out.append((m.group(1).split(".")[-1], args))
        i = j
    return out


def strip_annotations(masked):
    """Length of the leading annotations in a declaration (so the rest can be read)."""
    k = 0
    while True:
        while k < len(masked) and masked[k] in " \t\r\n":
            k += 1
        m = re.match(r"@(?!interface\b)[A-Za-z_][\w.]*", masked[k:])
        if not m:
            return k
        k += m.end()
        j = k
        while j < len(masked) and masked[j] in " \t\r\n":
            j += 1
        if j < len(masked) and masked[j] == "(":
            k = match_close(masked, j, "(", ")") + 1


def parse_params(text):
    """'@PathVariable("id") final int id, @Valid Owner owner' -> [('id', 'int'), ('owner', 'Owner')]."""
    out = []
    for p in split_top(text):
        p = p[strip_annotations(mask(p)):]
        p = re.sub(r"^\s*final\s+", "", p.strip()).replace("...", "[] ")
        m = re.match(r"(.+?)\s+([A-Za-z_$][\w$]*)\s*$", p, re.S)
        if m:
            out.append((m.group(2), " ".join(m.group(1).split())))
    return out


# ------------------------------------------------------------------ model
class JType:
    def __init__(self, jf, kind, name, start, header_end, body_open, end):
        self.jf = jf
        self.kind = kind                    # class / interface / enum / record / @interface
        self.name = name
        self.start = start
        self.body_open = body_open
        self.end = end
        self.annotations = []
        self.extends = []
        self.implements = []
        self.record_params = []
        self.fields = {}                    # name -> type text
        self.field_anns = {}                # name -> [(annotation, args)]
        self.consts = {}                    # static final String NAME = "..." -> value
        self.methods = {}                   # name -> [node id]
        self.abstract_methods = {}          # name -> annotations (interfaces: Spring Data query methods)
        self.ns = jf.package

    @property
    def bases(self):
        return self.extends + self.implements

    def ann(self, name):
        return next((a for n, a in self.annotations if n == name), None)

    def has(self, *names):
        return any(n in names for n, _ in self.annotations)


class JFile:
    def __init__(self, rel, src):
        self.rel = rel
        self.src = src
        self.masked = mask(src)
        self.lines = src.split("\n")
        pm = re.search(r"^\s*package\s+([\w.]+)\s*;", self.masked, re.M)
        self.package = pm.group(1) if pm else ""
        self.imports = re.findall(r"^\s*import\s+(?:static\s+)?([\w.*]+)\s*;", self.masked, re.M)
        self.types = []
        self.members = []                   # (start, end, node id, JType)

    def snippet(self, a, b):
        return "\n".join(self.lines[a - 1:b])


class JavaAnalyzer:
    def __init__(self, builder):
        self.b = builder
        self.files = {}
        self.types = {}                     # simple name -> JType (first seen)
        self.by_key = {}                    # (package, name) -> JType
        self.impl = {}                      # interface -> the one class that implements it
        self.repos = {}                     # repository interface -> entity name
        self.entities = {}                  # entity class -> table node id
        self.method_owners = {}             # method name -> [node id], one per type
        self.views = False

    # ------------------------------------------------------------ reading
    def load(self):
        skip = self.b.config.get("diagram_exclude", [])
        for rel in sorted(self.b.files.files):
            if not rel.endswith(".java") or is_skipped(rel) or \
                    any(rel.startswith(s.rstrip("/") + "/") or rel == s for s in skip):
                continue
            src = self.b.files.source(rel)
            if src is None or len(src) > 400_000:
                continue
            self.files[rel] = JFile(rel, src)

    def find_types(self, jf):
        m_text = jf.masked
        for m in TYPE_RE.finditer(m_text):
            kind, name = m.group(1), m.group(2)
            # The declaration starts after the previous ; { or } (annotations and modifiers before it).
            prev = max(m_text.rfind(";", 0, m.start()), m_text.rfind("{", 0, m.start()), m_text.rfind("}", 0, m.start()))
            head = m_text[prev + 1:m.start()]
            if re.search(r"[=(,.<]\s*$", head) or (head.strip() and not re.fullmatch(
                    r"(?:\s*@[\w.]+\s*(?:\((?:[^()]|\([^()]*\))*\))?)*(?:\s*(?:%s))*\s*" % "|".join(MODIFIERS), head)):
                continue                        # 'class' as a word inside code
            start = prev + 1 + (len(head) - len(head.lstrip()))
            k, depth, body_open = m.end(), 0, None
            while k < len(m_text):
                ch = m_text[k]
                if ch in "(<":
                    depth += 1
                elif ch in ")>":
                    depth -= 1
                elif ch == "{" and depth <= 0:
                    body_open = k
                    break
                elif ch == ";" and depth <= 0:
                    break
                k += 1
            if body_open is None:
                continue
            t = JType(jf, kind, name, start, body_open, body_open, match_close(m_text, body_open))
            t.annotations = read_annotations(jf.src[start:m.start()])
            rest = m_text[m.end():body_open]
            r = 0
            if rest.lstrip().startswith("<"):
                r = rest.index("<")
                r = match_close(rest, r, "<", ">") + 1
            if kind == "record" and rest[r:].lstrip().startswith("("):
                p = r + rest[r:].index("(")
                close = match_close(rest, p, "(", ")")
                t.record_params = parse_params(jf.src[m.end() + p + 1:m.end() + close])
                for pn, pt in t.record_params:
                    t.fields[pn] = pt
                r = close + 1
            src_rest = jf.src[m.end():body_open]
            em = re.search(r"\bextends\s+(.*?)(?=\bimplements\b|\bpermits\b|$)", rest[r:], re.S)
            if em:
                raw = src_rest[r + em.start(1):r + em.end(1)]
                t.extends = [x.strip() for x in split_top(raw) if x.strip()]
            im = re.search(r"\bimplements\s+(.*?)(?=\bpermits\b|$)", rest[r:], re.S)
            if im:
                raw = src_rest[r + im.start(1):r + im.end(1)]
                t.implements = [x.strip() for x in split_top(raw) if x.strip()]
            jf.types.append(t)
            self.types.setdefault(name, t)
            self.by_key[(jf.package, name)] = t

    def type_named(self, name, jf=None):
        name = base_type(name)
        if name in self.impl:
            return self.types.get(self.impl[name])
        if jf is not None and (jf.package, name) in self.by_key:
            return self.by_key[(jf.package, name)]
        return self.types.get(name)

    # ------------------------------------------------------------ members
    def segments(self, jf, t):
        m_text = jf.masked
        i = t.body_open + 1
        stop = t.end
        if t.kind == "enum":                    # skip the constants: A, B("x"), C;
            depth = 0
            while i < stop:
                ch = m_text[i]
                if ch in "({":
                    depth += 1
                elif ch in ")}":
                    depth -= 1
                elif ch == ";" and depth == 0:
                    i += 1
                    break
                i += 1
        seg_start, depth = i, 0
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
                    seg = m_text[seg_start:i]
                    if "=" in re.sub(r"\([^()]*\)", "", seg[strip_annotations(seg):]) or (j < stop and m_text[j] == ";"):
                        k = m_text.find(";", close)          # field = new X() { ... }; or array initialiser
                        i = k if 0 <= k < stop else stop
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

    def collect_members(self, jf):
        for t in jf.types:
            if t.kind == "@interface":
                continue
            for s, e in self.segments(jf, t):
                self.member(jf, t, s, e)

    def member(self, jf, t, s, e):
        seg = jf.masked[s:e]
        lead = len(seg) - len(seg.lstrip())
        s += lead
        seg = seg.lstrip()
        if not seg or seg == ";":
            return
        k = strip_annotations(seg)
        anns = read_annotations(jf.src[s:s + k])
        decl = seg[k:]
        if re.match(r"(?:(?:%s)\s+)*(?:class|interface|enum|record|@interface)\b" % "|".join(MODIFIERS), decl):
            return                                      # a nested type: read on its own
        if re.match(r"(?:static\s*)?\{", decl):
            return                                      # an initialiser block
        brace = decl.find("{")
        paren = decl.find("(")
        semi = decl.find(";")
        head_end = brace if brace >= 0 and (semi < 0 or brace < semi) else (semi if semi >= 0 else len(decl))
        head = decl[:head_end]
        if paren < 0 or paren > head_end or "=" in re.sub(r"<[^<>]*>", "", head[:paren]):
            self.field(jf, t, s + k, decl, anns)
            return
        before = head[:paren]
        nm = re.search(r"([A-Za-z_$][\w$]*)\s*$", before)
        if not nm or nm.group(1) in KEYWORDS:
            return
        name = nm.group(1)
        lead_words = re.sub(r"^((?:\s*(?:%s)\s)*)\s*<[^()]*?>" % "|".join(MODIFIERS), r"\1", before[:nm.start()])
        words = [w for w in re.findall(r"[\w$.<>\[\],?]+", lead_words) if w not in MODIFIERS]
        is_ctor = name == t.name and not words
        pclose = match_close(head, paren, "(", ")")
        params = parse_params(jf.src[s + k + paren + 1:s + k + pclose])
        if brace < 0 or (semi >= 0 and semi < brace):
            if t.kind == "interface":
                t.abstract_methods[name] = anns
            return                                      # abstract or interface method: no body
        body_end = match_close(decl, brace)
        body = decl[brace + 1:body_end]
        stmts = [x.strip() for x in body.split(";") if x.strip()]
        if is_ctor and all(re.fullmatch(r"(?:this\.)?\w+\s*=\s*[\w.]+|super\s*\([\w\s,]*\)|this\.\w+\s*=\s*"
                                        r"Objects\.requireNonNull\([^;]*\)", x, re.S) for x in stmts):
            return                                      # only stores what it was handed
        if not is_ctor and len(stmts) == 1 and len(params) <= 1 and \
                re.fullmatch(r"return\s+(?:this\.)?\w+|(?:this\.)?\w+\s*=\s*\w+", stmts[0]) and \
                re.match(r"(get|set|is|has)[A-Z]", name):
            return                                      # a plain getter or setter
        self.add_method(jf, t, name, anns, params, s, s + k + body_end, is_ctor,
                        modifiers=before[:nm.start()])

    def field(self, jf, t, off, decl, anns):
        head = " ".join(decl.split("=")[0].rstrip(";").split())
        m = re.match(r"^(?:(?:%s)\s+)*(.+?)\s+([A-Za-z_$][\w$]*)\s*(?:\[\s*\])?$" % "|".join(MODIFIERS), head)
        if not m:
            return
        ftype, fname = m.group(1).strip(), m.group(2)
        t.fields[fname] = ftype
        t.field_anns[fname] = anns
        if "=" in decl and "static" in head.split() and "final" in head.split():
            eq = decl.index("=")
            sm = re.match(r'\s*"((?:[^"\\]|\\.)*)"\s*;', jf.src[off + eq + 1:off + len(decl) + 1])
            if sm:
                t.consts[fname] = sm.group(1)

    def add_method(self, jf, t, name, anns, params, start_off, end_off, is_ctor, modifiers):
        s_line = line_of(jf.src, start_off)
        e_line = line_of(jf.src, end_off)
        doc_start, doc = self.doc_comment(jf, s_line)
        nid = f"java:{jf.rel}:{t.name}.{name}"
        if nid in self.b.nodes:
            nid = f"{nid}@{s_line}"
        mods = modifiers.split()
        is_main = name == "main" and "static" in mods and re.search(r"\bvoid\b", modifiers) is not None
        args = ", ".join(p[0] for p in params)
        title = f"new {t.name}({args})" if is_ctor else f"{t.name}.{name}({args})"
        node = {"id": nid, "layer": "logic", "kind": "startup" if is_main else "function", "name": name,
                "title": "Start the app (main)" if is_main else title, "file": jf.rel,
                "start": doc_start, "end": e_line, "lang": "java", "code": jf.snippet(doc_start, e_line),
                "route": None, "methods": None, "doc": doc, "server": True}
        self.b.add_node(node)
        node["_java"] = {"type": t.name, "anns": anns, "params": params, "ctor": is_ctor,
                         "static": "static" in mods, "nargs": len(params),
                         "returns": " ".join(w for w in modifiers.split() if w not in MODIFIERS)}
        t.methods.setdefault("<init>" if is_ctor else name, []).append(nid)
        if not is_ctor:
            owners = self.method_owners.setdefault(name, [])
            if all(self.b.nodes[o]["_java"]["type"] != t.name for o in owners):
                owners.append(nid)
        jf.members.append((start_off, end_off, nid, t))

    def doc_comment(self, jf, line):
        """The first sentence of the /** Javadoc */ above a member, and the line it starts on."""
        i = line - 2
        while i >= 0 and (jf.lines[i].strip().startswith("@") or not jf.lines[i].strip()):
            if not jf.lines[i].strip():
                return line, ""
            i -= 1
        if i < 0 or not jf.lines[i].strip().endswith("*/"):
            return line, ""
        top = i
        while top >= 0 and not jf.lines[top].strip().startswith("/**"):
            if jf.lines[top].strip().startswith("/*") or top < i - 60:
                return line, ""
            top -= 1
        if top < 0:
            return line, ""
        text = " ".join(l.strip().lstrip("/*").rstrip("*/").strip() for l in jf.lines[top:i + 1])
        text = re.split(r"\s@(?:param|return|throws|author|see|since)\b", " " + text)[0]
        text = re.sub(r"\{@(?:link|code)\s+([^}]+)\}", r"\1", text)
        text = re.sub(r"<[^>]+>", "", text)
        return top + 1, " ".join(text.split())

    # ------------------------------------------------------------ scope and calls
    def all_fields(self, t, seen=None):
        seen = seen or set()
        if t is None or t.name in seen:
            return {}
        seen.add(t.name)
        out = {}
        for b in t.extends:
            out.update(self.all_fields(self.types.get(base_type(b)), seen))
        out.update(t.fields)
        return out

    def find_method(self, t, name, nargs=None, seen=None):
        seen = seen or set()
        if t is None or t.name in seen:
            return None
        seen.add(t.name)
        cands = t.methods.get(name, [])
        if cands:
            if nargs is not None and len(cands) > 1:
                exact = [c for c in cands if self.b.nodes[c]["_java"]["nargs"] == nargs]
                if exact:
                    return exact[0]
            return cands[0]
        for b in t.bases:
            hit = self.find_method(self.type_named(b), name, nargs, seen)
            if hit:
                return hit
        return None

    def locals_in(self, body_m, body_src):
        out = {}
        for m in re.finditer(r"(?<![\w.])([A-Z][\w$]*(?:\s*<[^;=()]*?>)?(?:\s*\[\s*\])?)\s+([a-z_$][\w$]*)\s*(?=[=;:)])",
                             body_m):
            out[m.group(2)] = " ".join(m.group(1).split())
        for m in re.finditer(r"\bvar\s+([a-z_$][\w$]*)\s*=\s*new\s+([A-Z][\w$.]*)", body_m):
            out[m.group(1)] = m.group(2)
        return out

    def repo_entity(self, vtype):
        """'OwnerRepository' (a Spring Data repository) -> 'Owner'."""
        return self.repos.get(base_type(vtype))

    def table_edge(self, nid, entity, verb):
        tid = self.entities.get(base_type(entity or ""))
        if tid:
            self.b.edge(nid, tid, verb)

    def link_member(self, jf, start, end, nid, t):
        b = self.b
        node = b.nodes[nid]
        body_m = jf.masked[start:end + 1]
        body_src = jf.src[start:end + 1]
        brace = body_m.find("{")
        meta = node["_java"]
        scope = {}
        scope.update(self.all_fields(t))
        scope.update(dict(meta["params"]))
        scope.update(self.locals_in(body_m[brace:], body_src[brace:]))

        # calls
        for m in re.finditer(r"(?<![\w$.])((?:[A-Za-z_$][\w$]*\s*(?:\(\s*\))?\s*\.\s*)*)([A-Za-z_$][\w$]*)\s*\(",
                             body_m[brace:]):
            name = m.group(2)
            if name in KEYWORDS:
                continue
            at = brace + m.start()
            if re.search(r"\bnew\s*$", body_m[max(0, at - 6):at]):
                continue
            chain = [c.strip() for c in re.sub(r"\(\s*\)", "", m.group(1)).split(".") if c.strip()]
            pclose = match_close(body_m, brace + m.end() - 1, "(", ")")
            nargs = len([a for a in split_top(body_m[brace + m.end():pclose]) if a.strip()])
            target = None
            var = chain[1] if chain[:1] == ["this"] and len(chain) == 2 else (chain[0] if len(chain) == 1 else None)
            if not chain or chain in (["this"], ["super"]):
                target = self.find_method(t, name, nargs)
            elif var is not None and var in scope:
                vtype = scope[var]
                entity = self.repo_entity(vtype)
                if entity:
                    q = self.types[base_type(vtype)].abstract_methods.get(name) or []
                    query = "\n;\n".join(x for a, args in q if a in ("Query", "NativeQuery")
                                                                    for x in ann_string(args, ("value",)))
                    if query:                                # @Query("...") says which tables it touches
                        for table, verb in sql_table_uses(query, b.tables).items():
                            b.edge(nid, table, verb)
                        self.jpql_edges(nid, query)
                    else:
                        writes = bool(REPO_WRITES.match(name)) or any(a == "Modifying" for a, _ in q)
                        self.table_edge(nid, entity, "writes" if writes else "reads")
                    continue
                target = self.find_method(self.type_named(vtype, jf), name, nargs)
                if target is None and base_type(vtype) in ("EntityManager", "Session"):
                    self.entity_manager_call(nid, name, body_src[brace + m.end():brace + pclose], scope)
            elif chain and chain[-1][:1].isupper() and (len(chain) == 1 or chain[-1] in self.types):
                target = self.find_method(self.type_named(chain[-1], jf), name, nargs)
            if (target is None and var is not None and var[:1].islower() and name not in COMMON_CALLS
                    and base_type(scope.get(var, "var")) == "var"):
                owners = self.method_owners.get(name, [])
                if len(owners) == 1:
                    target = owners[0]
            if target and target != nid:
                b.edge(nid, target, "calls")
        for m in re.finditer(r"\bnew\s+([A-Z][\w$.]*)\s*(?:<[^<>();{}]*>)?\s*\(", body_m):
            tt = self.types.get(m.group(1).split(".")[-1])
            if tt is None:
                continue
            ctor = self.find_method(tt, "<init>")
            if ctor and ctor != nid:
                b.edge(nid, ctor, "calls")

        # SQL (JdbcTemplate, JDBC) and JPQL in strings
        lits = re.findall(r'"((?:[^"\\\n]|\\.)*)"', body_src) + re.findall(r'"""(.*?)"""', body_src, re.S)
        strings = "\n;\n".join(lits)
        if strings:
            for table, verb in sql_table_uses(strings, b.tables).items():
                b.edge(nid, table, verb)
            self.jpql_edges(nid, strings)

        self.web_facts(jf, nid, t, body_m, body_src, scope)

        used_types = " ".join(ft for fname, ft in self.all_fields(t).items()          # fields it uses
                              if re.search(r"(?<![\w$])%s\b" % re.escape(fname), body_m))
        for rx, ext, detail in MARKERS:
            if re.search(rx, body_m) or re.search(rx, used_types):
                externals.link(b, nid, ext, detail)
        for m in re.finditer(r"\bSystem\.getenv\(\s*\"([^\"]+)\"", body_src):
            externals.link(b, nid, "env", m.group(1))
        for m in re.finditer(r"\b\w*[Ee]nv\w*\s*\.\s*(?:getProperty|getRequiredProperty)\(\s*\"([^\"]+)\"", body_src):
            externals.link(b, nid, "env", m.group(1))
        for m in re.finditer(r"@Value\(\s*\"\$\{([^}:]+)", body_src):            # parameters
            externals.link(b, nid, "env", m.group(1))
        for fname, anns in self.all_field_anns(t).items():                        # fields it uses
            for a, args in anns:
                if a == "Value" and re.search(r"(?<![\w$])%s\b" % re.escape(fname), body_m[brace:]):
                    vm = re.search(r"\$\{([^}:]+)", args)
                    if vm:
                        externals.link(b, nid, "env", vm.group(1))

    def all_field_anns(self, t, seen=None):
        seen = seen or set()
        if t is None or t.name in seen:
            return {}
        seen.add(t.name)
        out = {}
        for b in t.extends:
            out.update(self.all_field_anns(self.types.get(base_type(b)), seen))
        out.update(t.field_anns)
        return out

    def entity_manager_call(self, nid, name, args, scope):
        if name in ("persist", "merge", "remove", "save", "update", "delete", "saveOrUpdate"):
            am = re.match(r"\s*(?:new\s+(\w+)|(\w+))", args)
            if am:
                self.table_edge(nid, am.group(1) or scope.get(am.group(2)), "writes")
        elif name in ("find", "getReference", "get", "load"):
            am = re.match(r"\s*(\w+)\.class", args)
            if am:
                self.table_edge(nid, am.group(1), "reads")

    def jpql_edges(self, nid, strings):
        for m in re.finditer(r"(?i)\b(from|join|update|delete\s+from|into)\s+([A-Z]\w*)\b", strings):
            entity = m.group(2)
            if entity in self.entities:
                verb = "writes" if m.group(1).lower().startswith(("update", "delete", "into")) else "reads"
                self.table_edge(nid, entity, verb)

    # ------------------------------------------------------------ Spring MVC / JAX-RS
    def is_controller(self, t):
        return t.has("Controller", "RestController") or (t.has("Path") and t.kind == "class")

    def routes(self):
        b = self.b
        for jf in self.files.values():
            for t in jf.types:
                if not self.is_controller(t):
                    continue
                if t.has("RestController", "Controller"):
                    b.frameworks.add("Spring MVC")
                prefixes = ann_string(t.ann("RequestMapping") or "", ("value", "path")) or [""]
                if t.has("Path"):
                    b.frameworks.add("JAX-RS")
                    prefixes = ann_string(t.ann("Path")) or [""]
                for name, ids in t.methods.items():
                    for mid in ids:
                        self.method_route(t, mid, prefixes)

    def method_route(self, t, mid, prefixes):
        b = self.b
        node = b.nodes[mid]
        anns = node["_java"]["anns"]
        paths, verbs = None, []
        for a, args in anns:
            if a in MAPPINGS:
                paths = ann_string(args, ("value", "path")) or [""]
                if MAPPINGS[a]:
                    verbs = [MAPPINGS[a]]
                else:
                    verbs = re.findall(r"RequestMethod\.(\w+)", args) or ["GET", "POST"]
            elif a in JAXRS:
                verbs.append(JAXRS[a])
                paths = paths or [""]
            elif a == "Path":
                paths = ann_string(args) or [""]
        if paths is None or (t.has("Path") and not verbs):
            return
        verbs = verbs or ["GET"]
        full = []
        for pre in prefixes:
            for p in paths:
                route = "/" + "/".join(x.strip("/") for x in (pre, p) if x.strip("/"))
                full.append(re.sub(r"\{(\w+):[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", r"{\1}", route))
        node.update(layer="route", route=full[0], methods=verbs)
        for route in dict.fromkeys(full):
            b.fact("route", mid, route, methods=verbs, names=[f"{t.name}.{node['name']}"])

    def web_facts(self, jf, nid, t, body_m, body_src, scope):
        """Views a Spring MVC controller hands back, and redirects."""
        b = self.b
        node = b.nodes[nid]
        if t is None or not t.has("Controller") or t.has("RestController"):
            return
        if any(a == "ResponseBody" for a, _ in node["_java"]["anns"]) or "ResponseBody" in node["_java"]["returns"]:
            return
        consts = {}
        for tt in (t, *[self.types.get(base_type(x)) for x in t.extends]):
            if tt is not None:
                consts = {**tt.consts, **consts}
        names = self.model_names(t, node, body_src, scope)

        def view(value, src_text):
            if value.startswith(("redirect:", "forward:")):
                url = value.split(":", 1)[1]
                tail = src_text[src_text.find(value) + len(value) + 1:] if value in src_text else ""
                if re.match(r'\s*\+', tail):
                    url += "x"                       # "redirect:/owners/" + owner.getId()
                url = re.sub(r"\{[^}]*\}", "x", url) or "/"
                if url.startswith("/"):
                    b.fact("url", nid, url.split("?")[0], verb="redirects to")
            elif value and not value.startswith(("/", "http")):
                b.fact("template", nid, value, verb="renders", names=names)
                self.views = True

        for m in re.finditer(r"\breturn\s+([^;]+);", body_m):
            expr = body_src[m.start(1):m.end(1)]
            sm = re.match(r'\s*"((?:[^"\\]|\\.)*)"', expr)
            if sm:
                view(sm.group(1), expr)
            elif re.fullmatch(r"\s*[A-Z_][A-Z0-9_]*\s*", expr) and expr.strip() in consts:
                view(consts[expr.strip()], "")
            else:
                for part in re.findall(r"\?\s*\"([^\"]+)\"\s*:\s*\"([^\"]+)\"", expr):
                    for v in part:
                        view(v, expr)
        for m in re.finditer(r"\bnew\s+ModelAndView\(\s*(?:\"([^\"]+)\"|([A-Z_][A-Z0-9_]*))|"
                             r"\.setViewName\(\s*(?:\"([^\"]+)\"|([A-Z_][A-Z0-9_]*))", body_src):
            value = m.group(1) or m.group(3) or consts.get(m.group(2) or m.group(4) or "", "")
            if value:
                view(value, body_src)

    def model_names(self, t, node, body_src, scope):
        """Names a view can use: model.addAttribute("x", ...), @ModelAttribute methods, form objects."""
        names = set(re.findall(r"\.(?:addAttribute|addObject|put|addFlashAttribute)\(\s*\"(\w+)\"", body_src))
        for m in re.finditer(r"\.(?:addAttribute|addObject)\(\s*([a-z]\w*)\s*\)", body_src):
            names.add(decap(base_type(scope.get(m.group(1), m.group(1)))))
        for mids in t.methods.values():
            for mid in mids:
                for a, args in self.b.nodes[mid]["_java"]["anns"]:
                    if a == "ModelAttribute":
                        names.update(ann_string(args, ("value", "name")) or [decap(self.b.nodes[mid]["name"])])
        for pname, ptype in node["_java"]["params"]:
            if base_type(ptype) in self.entities or base_type(ptype) in self.types:
                names.add(decap(base_type(ptype)))
        return sorted(names)

    # ------------------------------------------------------------ data
    def jpa(self):
        b = self.b
        for jf in self.files.values():
            for t in jf.types:
                if not t.has("Entity", "Document"):
                    continue
                b.frameworks.add("JPA" if t.has("Entity") else "Spring Data MongoDB")
                tm = ann_string(t.ann("Table") or t.ann("Document") or "", ("name", "value", "collection"))
                table = tm[0] if tm else snake(t.name)
                cols, refs = [], []
                chain, cur = [], t
                while cur is not None and cur not in chain:
                    chain.append(cur)
                    cur = self.types.get(base_type(cur.extends[0])) if cur.extends else None
                for part in reversed(chain):
                    if part is not t and not part.has("MappedSuperclass", "Entity"):
                        continue
                    for fname, ftype in part.fields.items():
                        anns = dict(part.field_anns.get(fname, []))
                        if "Transient" in anns or fname in part.consts or "static" in ftype.split():
                            continue
                        if any(a in anns for a in ("OneToMany", "ManyToMany")):
                            continue
                        if any(a in anns for a in ("ManyToOne", "OneToOne")):
                            refs.append(base_type(ftype))
                            jc = ann_string(anns.get("JoinColumn", ""), ("name",))
                            cols.append(jc[0] if jc else snake(fname) + "_id")
                            continue
                        cn = ann_string(anns.get("Column", ""), ("name",))
                        cols.append(cn[0] if cn else snake(fname))
                s_line = line_of(jf.src, t.start)
                e_line = line_of(jf.src, t.end)
                existed = table.lower() in b.tables
                node = b.add_table(table, file=jf.rel, start=s_line, end=e_line, lang="java",
                                   code=jf.snippet(s_line, e_line), columns=cols, refs=[], model=t.name,
                                   explain=f"A database table described as a Java class ({t.name}). Each field is "
                                           f"a column, and JPA (Hibernate) turns this class into SQL for you.")
                if not existed:
                    node["lang"] = "java"
                node["_refs_entities"] = refs
                self.entities[t.name] = node["id"]
        for ent, tid in self.entities.items():
            node = b.nodes[tid]
            refs = [b.nodes[self.entities[r]]["name"] for r in node.pop("_refs_entities", []) if r in self.entities]
            if refs and not node.get("refs"):
                node["refs"] = refs

    def spring_data(self):
        """interface OwnerRepository extends JpaRepository<Owner, Integer> -> calls on it touch the owners table."""
        changed = True
        while changed:
            changed = False
            for t in self.types.values():
                if t.kind != "interface" or t.name in self.repos:
                    continue
                for base in t.extends:
                    bn = base_type(base)
                    ent = generic_arg(base) if bn in REPO_BASES else self.repos.get(bn)
                    if not ent and bn in REPO_BASES:
                        gm = re.match(r"[\w.]+\s*<\s*([\w.]+)", base)
                        ent = gm.group(1).split(".")[-1] if gm else None
                    if ent:
                        self.repos[t.name] = ent
                        changed = True
                        break
        if self.repos:
            self.b.frameworks.add("Spring Data")

    def di_pairs(self):
        impls = {}
        for t in self.types.values():
            if t.kind in ("class", "record", "enum"):
                for base in t.implements + t.extends:
                    impls.setdefault(base_type(base), []).append(t.name)
        for iface, classes in impls.items():
            bt = self.types.get(iface)
            if bt is not None and bt.kind == "interface" and len(classes) == 1:
                self.impl[iface] = classes[0]

    # ------------------------------------------------------------ run
    def run(self):
        self.load()
        if not self.files:
            return
        for jf in self.files.values():
            self.find_types(jf)
        self.di_pairs()
        for jf in self.files.values():
            self.collect_members(jf)
        self.jpa()
        self.spring_data()
        self.routes()
        for jf in self.files.values():
            if re.search(r"@SpringBootApplication\b|\bSpringApplication\.run\b", jf.masked):
                self.b.frameworks.add("Spring Boot")
            for start, end, nid, t in jf.members:
                self.link_member(jf, start, end, nid, t)
        for n in list(self.b.nodes.values()):
            if n.get("kind") == "startup" and n.get("lang") == "java":
                if not n.get("explain") and "SpringApplication.run" in n["code"]:
                    n["explain"] = ("Where the app starts. SpringApplication.run starts the web server and sets up every "
                                "@Controller, @Service and @Repository it finds, handing each one what it needs.")
                if self.entities or self.repos:
                    externals.link(self.b, n["id"], "db", "JPA / Hibernate" if self.entities else "Spring Data")
        if self.views and any(re.search(r"\bth:[\w-]+\s*=", self.b.files.source(r) or "") for r in self.b.pages
                              if r.endswith(".html")):
            self.b.frameworks.add("Thymeleaf")
        for n in self.b.nodes.values():
            n.pop("_java", None)
        for jf in self.files.values():
            jf.members = []
