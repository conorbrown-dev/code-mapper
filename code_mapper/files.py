"""Which files Code Mapper may show, and reading them safely.

Code Mapper serves source code to a browser, so this module decides what is
allowed out. It walks the repo once and builds an index; only paths in that
index can ever be opened. Left out on purpose:

* secrets: .env files, keys and certificates, anything named like a secret
  or credentials file, and every other dotfile except a short allow list;
* data: databases, logs, and whatever the repo's .gitignore says to ignore
  (that is usually where local data and build output live);
* noise: .git, node_modules, virtual environments, caches, build output.

Nothing here runs the app's code or reads environment variable values.
"""
import fnmatch
import os
import re

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "bower_components", "__pycache__",
    "venv", ".venv", "env", ".env", "virtualenv", "site-packages",
    "dist", "build", ".next", ".nuxt", ".svelte-kit", ".output", "coverage",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".cache",
    ".idea", ".vscode", ".claude", "target", ".terraform", ".gradle",
    "bin", "obj", ".vs", "packages", "TestResults",
}
ALLOWED_DOTFILES = {".gitignore", ".dockerignore", ".editorconfig", ".nvmrc", ".python-version"}
SECRET_SUFFIXES = (
    ".pem", ".key", ".crt", ".cer", ".pfx", ".p12", ".jks", ".keystore", ".gpg", ".asc",
    ".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite3", ".mdb",
    ".pyc", ".pyo", ".log", ".dump", ".bak",
)
SECRET_WORDS = ("secret", "credential", "private_key", "privatekey", "id_rsa", "id_ed25519", "id_ecdsa", "htpasswd")
# .NET settings files often hold connection strings and keys (launchSettings.json
# can set environment variables for the app).
SETTINGS_FILES = ("appsettings", "launchsettings", "web.config", "app.config", "connectionstrings")
# Spring Boot and build settings: database passwords, signing keys, repository logins.
JAVA_SETTINGS = ("gradle.properties", "local.properties", "settings.xml", "keystore.properties")
SETTINGS_SUFFIXES = (".pubxml", ".pubxml.user", ".user", ".publishsettings", ".azurepubxml")

LANGS = {
    ".py": "python", ".pyi": "python",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".html": "xml", ".htm": "xml", ".jinja": "django", ".jinja2": "django", ".j2": "django",
    ".njk": "django", ".hbs": "xml", ".handlebars": "xml", ".ejs": "xml", ".vue": "xml", ".svelte": "xml",
    ".css": "css", ".scss": "scss", ".sass": "scss", ".less": "less",
    ".json": "json", ".md": "markdown", ".markdown": "markdown", ".txt": "plaintext", ".rst": "plaintext",
    ".yml": "yaml", ".yaml": "yaml", ".toml": "ini", ".ini": "ini", ".cfg": "ini", ".conf": "ini",
    ".sql": "sql", ".prisma": "plaintext", ".graphql": "plaintext", ".gql": "plaintext",
    ".sh": "bash", ".bash": "bash", ".zsh": "bash", ".ps1": "powershell", ".bat": "dos",
    ".xml": "xml", ".svg": "xml", ".csv": "plaintext",
    ".go": "go", ".rb": "ruby", ".php": "php", ".java": "java", ".kt": "kotlin", ".cs": "csharp",
    ".cshtml": "xml", ".razor": "xml", ".csproj": "xml", ".props": "xml", ".targets": "xml", ".sln": "plaintext",
    ".rs": "rust", ".swift": "swift", ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp",
}
NAMED_LANGS = {
    "Dockerfile": "dockerfile", "Makefile": "makefile", "Procfile": "plaintext",
    "requirements.txt": "plaintext", "Pipfile": "ini", "Gemfile": "ruby",
    ".gitignore": "plaintext", ".dockerignore": "plaintext", ".editorconfig": "ini",
    ".nvmrc": "plaintext", ".python-version": "plaintext",
}
IMAGE_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".ico": "image/x-icon", ".svg": "image/svg+xml",
}
MAX_TEXT_BYTES = 500_000


def lang_for(name):
    if name in NAMED_LANGS:
        return NAMED_LANGS[name]
    return LANGS.get(os.path.splitext(name)[1].lower())


def looks_secret(name):
    low = name.lower()
    if low.startswith(".") and name not in ALLOWED_DOTFILES:
        return True
    if any(w in low for w in SECRET_WORDS) or low.endswith(".env") or ".env." in low:
        return True
    if low.startswith(SETTINGS_FILES) or low.endswith(SETTINGS_SUFFIXES):
        return True
    if re.fullmatch(r"(?:application|bootstrap)(?:[-.][\w-]+)?\.(?:properties|ya?ml)", low) or low in JAVA_SETTINGS:
        return True
    return low.endswith(SECRET_SUFFIXES)


class GitIgnore:
    """A small .gitignore reader: enough of the format for typical repos
    (names, folders, globs, anchored paths). Negations ("!x") are skipped,
    which only ever hides more, never less."""

    def __init__(self, root):
        self.rules = []
        path = os.path.join(root, ".gitignore")
        if not os.path.isfile(path):
            return
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or line.startswith("!"):
                    continue
                dir_only = line.endswith("/")
                line = line.rstrip("/")
                anchored = line.startswith("/") or "/" in line
                self.rules.append((line.lstrip("/"), dir_only, anchored))

    def ignored(self, rel, is_dir):
        name = rel.rsplit("/", 1)[-1]
        for pat, dir_only, anchored in self.rules:
            if dir_only and not is_dir:
                continue
            if anchored:
                if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, pat + "/*"):
                    return True
            elif fnmatch.fnmatch(name, pat):
                return True
        return False


def _excluded(rel, patterns):
    for p in patterns:
        p = p.strip().lstrip("./").rstrip("/")
        if not p:
            continue
        if rel == p or rel.startswith(p + "/") or fnmatch.fnmatch(rel, p):
            return True
    return False


class FileIndex:
    """Every file a viewer may open, as {relative_path: info}."""

    def __init__(self, root, exclude=()):
        self.root = os.path.realpath(root)
        self.exclude = list(exclude)
        self.files = {}
        self.signature = None
        self.refresh()

    def _walk(self):
        gi = GitIgnore(self.root)
        files = {}
        newest = 0.0
        for dirpath, dirnames, filenames in os.walk(self.root):
            rel_dir = os.path.relpath(dirpath, self.root).replace(os.sep, "/")
            rel_dir = "" if rel_dir == "." else rel_dir
            keep = []
            for d in sorted(dirnames):
                rel = f"{rel_dir}/{d}" if rel_dir else d
                if d in SKIP_DIRS or d.startswith(".") or gi.ignored(rel, True) or _excluded(rel, self.exclude):
                    continue
                if os.path.islink(os.path.join(dirpath, d)):
                    continue
                keep.append(d)
            dirnames[:] = keep
            for name in sorted(filenames):
                rel = f"{rel_dir}/{name}" if rel_dir else name
                full = os.path.join(dirpath, name)
                if looks_secret(name) or os.path.islink(full) or gi.ignored(rel, False) or _excluded(rel, self.exclude):
                    continue
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                newest = max(newest, st.st_mtime)
                lang = lang_for(name)
                files[rel] = {"path": rel, "size": st.st_size, "lang": lang,
                              "text": bool(lang) and st.st_size <= MAX_TEXT_BYTES}
        return files, (len(files), newest)

    def refresh(self):
        """Walk again. Returns True when anything changed since last time."""
        files, sig = self._walk()
        changed = sig != self.signature or set(files) != set(self.files)
        self.files, self.signature = files, sig
        return changed

    def tree(self, name=None):
        root = {"name": name or os.path.basename(self.root), "type": "dir", "children": {}}
        for rel, info in self.files.items():
            node = root
            parts = rel.split("/")
            for part in parts[:-1]:
                node = node["children"].setdefault(part, {"name": part, "type": "dir", "children": {}})
            node["children"][parts[-1]] = {"name": parts[-1], "type": "file", **info}

        def finish(n):
            if n["type"] == "file":
                return n
            kids = [finish(c) for c in n["children"].values()]
            kids.sort(key=lambda c: (c["type"] != "dir", c["name"].lower()))
            return {"name": n["name"], "type": "dir", "children": kids}

        return finish(root)

    def _full(self, rel):
        rel = (rel or "").replace("\\", "/").lstrip("/")
        info = self.files[rel]                        # KeyError for anything not indexed
        full = os.path.realpath(os.path.join(self.root, rel))
        if not full.startswith(self.root + os.sep):
            raise KeyError(rel)
        return info, full

    def read_text(self, rel):
        """(info, text) for a text file, (info, None) for anything else.
        Raises KeyError for paths that aren't in the index."""
        info, full = self._full(rel)
        if not info["text"]:
            return info, None
        with open(full, encoding="utf-8-sig", errors="replace") as f:   # -sig: drop a byte-order mark
            return info, f.read()

    def read_image(self, rel):
        """(content_type, bytes) for an image in the index, else KeyError."""
        info, full = self._full(rel)
        ctype = IMAGE_TYPES.get(os.path.splitext(rel)[1].lower())
        if not ctype or info["size"] > 5_000_000:
            raise KeyError(rel)
        with open(full, "rb") as f:
            return ctype, f.read()

    def source(self, rel):
        """Text of an indexed file for the analyzers (None if not text)."""
        try:
            return self.read_text(rel)[1]
        except (KeyError, OSError):
            return None
