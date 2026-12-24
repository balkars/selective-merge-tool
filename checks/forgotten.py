"""Did I forget a file?

Looks at the target branch as it will be after a selective merge, and finds references
that would break: a selected file that uses something only the source branch has, or a
file that stays behind and uses something the selection takes away. Then works out which
extra files would repair them.

It reads code, it never runs it. Only Python and JavaScript/TypeScript are understood,
and only names that can be followed through imports. It says nothing about logic.

Started by server.js. Input on stdin: one line of JSON, then the zips it lists.
  {"target": {path: blobId}, "source": {path: blobId}, "picked": [path],
   "wanted": [blobId], "zips": [size, ...]}
Output on stdout: one JSON object. Needs Python 3.9 or newer, and nothing else.
"""
import ast
import builtins
import hashlib
import io
import json
import os
import re
import sys
import warnings
import zipfile

JS = (".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs", ".cts", ".cjs", ".vue", ".svelte")
PY = (".py", ".pyi")
OTHER_CODE = {".cs", ".vb", ".fs", ".cshtml", ".razor", ".xaml", ".java", ".kt", ".go", ".rb", ".php", ".rs", ".scala",
              ".swift", ".c", ".cc", ".cpp", ".h", ".hpp", ".sql", ".ps1", ".sh"}
JS_ENDINGS = ("", ".ts", ".tsx", ".d.ts", ".js", ".jsx", ".vue", ".svelte", ".svelte.ts", ".mjs", ".json",
              "/index.ts", "/index.tsx", "/index.js", "/index.jsx")
MIGRATION = re.compile(r"(^|/)(migrations?|migrate|alembic)/([^/]+/)?[^/]+\.(py|ts|js|sql|cs|rb|go)$|(^|/)V\d+[^/]*__[^/]*\.sql$", re.I)
NOT_MIGRATION = re.compile(r"(__init__\.py|\.designer\.cs|snapshot\.cs)$", re.I)
TOO_BIG = 2_000_000
ENV_READ = re.compile(
    r"""(?:os\.environ(?:\.get)?\s*[\[(]|os\.getenv\(|process\.env\.|process\.env\[|import\.meta\.env\.|getenv\(|env(?:\.\w+)?\()"""
    r"""\s*["']?([A-Z][A-Z0-9_]{2,})""")
BUILT_IN = {"NODE_ENV", "DEV", "PROD", "MODE", "SSR"}  # set by the tools, not by people


# ---------------------------------------------------------------- reading one file

class Module:
    """What one file offers to others, and what it needs from them."""

    def __init__(self):
        self.names = set()      # names other files can import
        self.public = None      # __all__, when the file has one
        self.stars = []         # imports it passes on whole: (kind, module), or None when that can't be known
        self.passes = {}        # name -> (kind, module) for names it only passes on
        self.classes = {}       # class -> (members, base classes)
        self.imports = []       # (line, kind, module, name or None)
        self.attributes = []    # (line, module, imported name or None, attribute): thing.attribute
        self.loose = {}         # name -> line, for names that must come from an `import *`
        self.after = []         # (line, app, migration): Django migrations that have to run before this one
        self._words = None
        self.failed = False


    def words(self):
        """Every word that can name another file. A file is only affected by files whose name is among them."""
        if self._words is None:
            out = {name for _, _, name in self.after} | {attribute for *_, attribute in self.attributes}
            for _, kind, module, name in self.imports:
                parts = (module[0] or "").split(".") if kind == "py" else [module, *module.split("/")]
                out.update(parts, [name], (re.sub(r"\.\w+$", "", x) for x in parts))
            self._words = out
        return self._words


def parse_python(text):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # about the code that is read, not about this check
        m, tree = Module(), ast.parse(text)
    nodes = list(ast.walk(tree))

    def assigned(node):
        return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}

    def body(nodes):
        for n in nodes:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                m.names.add(n.name)
            elif isinstance(n, ast.ClassDef):
                m.names.add(n.name)
                has = set()
                for x in ast.walk(n):
                    if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        has.add(x.name)
                    elif isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                        has.add(x.id)
                    elif isinstance(x, ast.Attribute) and isinstance(x.ctx, ast.Store):
                        has.add(x.attr)
                m.classes[n.name] = (has, [ast.unparse(b) for b in n.bases])
            elif isinstance(n, ast.Import):
                m.names.update((a.asname or a.name).split(".")[0] for a in n.names)
            elif isinstance(n, ast.ImportFrom):
                for a in n.names:
                    if a.name == "*":
                        m.stars.append(("py", (n.module, n.level)))
                    else:
                        m.names.add(a.asname or a.name)
                        if not a.asname or a.asname == a.name:
                            m.passes[a.name] = ("py", (n.module, n.level))
            elif isinstance(n, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for part in ("body", "orelse", "finalbody"):
                    body(getattr(n, part, []) or [])
                for h in getattr(n, "handlers", []):
                    body(h.body)
            if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.For, ast.With)) or type(n).__name__ == "TypeAlias":
                m.names |= assigned(n)

    body(tree.body)
    if "__getattr__" in m.names or "globals()" in text:
        m.stars.append(None)

    for n in tree.body:  # __all__, unless it is put together from other lists
        targets = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, ast.AugAssign) else []
        if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
            inside = list(ast.walk(n.value))
            if any(isinstance(x, (ast.Name, ast.Attribute, ast.Call)) and getattr(x, "id", "") not in ("list", "tuple") for x in inside):
                m.public = None
            else:
                m.public = (m.public or set()) | {x.value for x in inside if isinstance(x, ast.Constant) and isinstance(x.value, str)}

    known = {}
    for n in nodes:
        if isinstance(n, ast.ImportFrom):
            for a in n.names:
                m.imports.append((n.lineno, "py", (n.module, n.level), None if a.name == "*" else a.name))
                known[a.asname or a.name] = ((n.module or "", n.level), a.name)
        elif isinstance(n, ast.Import):
            for a in n.names:
                m.imports.append((n.lineno, "py", (a.name, 0), None))
                known[a.asname or a.name] = ((a.name, 0), None)
    for n in nodes:
        if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and isinstance(n.value, (ast.Name, ast.Attribute)):
            k = ast.unparse(n.value)
            if k in known:
                m.attributes.append((n.lineno, *known[k], n.attr))

    if "class Migration" in text:
        for n in nodes:
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "dependencies" for t in n.targets):
                for x in ast.walk(n.value):
                    if isinstance(x, ast.Tuple) and len(x.elts) == 2 and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in x.elts):
                        m.after.append((x.lineno, x.elts[0].value, x.elts[1].value))

    if "import *" in text:
        own = set(dir(builtins)) | m.names
        for n in nodes:
            if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
                own.add(n.id)
            elif isinstance(n, ast.arg):
                own.add(n.arg)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                own.add(n.name)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                own.add(n.name)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                own |= {(a.asname or a.name).split(".")[0] for a in n.names}
        for n in nodes:
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in own:
                m.loose.setdefault(n.id, n.lineno)
    return m


JS_STRING = r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`"
JS_LINE_COMMENT = r"(?<![:\\\"'`])//[^\n]*"
JS_COMMENTS = re.compile(JS_STRING + "|" + JS_LINE_COMMENT + r"|/\*.*?\*/", re.S)
JS_LINE_COMMENTS = re.compile(JS_STRING + "|" + JS_LINE_COMMENT, re.S)


def without_comments(text):
    """Comments become spaces, so that line numbers stay right. Strings that look like comments stay."""
    blank = lambda m: re.sub(r"[^\n]", " ", m[0]) if m[0][0] == "/" else m[0]
    end = text.rfind("*/") + 2 if "*/" in text else 0  # after this, no /* is ever closed
    return JS_COMMENTS.sub(blank, text[:end]) + JS_LINE_COMMENTS.sub(blank, text[end:])


# These read any file in time that grows with its size, however odd the file is.
JS_DECLARED = re.compile(
    r"(?m)^[ \t]*export\s+(?:declare\s+)?(?:default\s+)?(?:async\s+)?(?:abstract\s+)?"
    r"(?:const\s+enum|function\s*\*?|class|const|let|var|type|interface|enum|namespace)\s+([\w$]+)")
JS_FROM = re.compile(r"(?<![^\"';])([^\"';]*)(?<![\w$])from\s*[\"']([^\"']+)[\"']")  # one try after each quote or ;
JS_CLAUSE = re.compile(r"(?:.*[\n;>])?[ \t]*(import|export)(?:\s+type(?=\s)|(?=[\s{*]))(.*)$", re.S)
JS_CALL = re.compile(r"(?<![\w.$])(?:import|require)\s*\(\s*[\"']([^\"']+)[\"']|(?:^|\n)[ \t]*import\s*[\"']([^\"']+)[\"']")


def js_imports(code):
    """[(position, module, import/export or None, what is between that word and `from`)]"""
    out = [(x.end(), x[1] or x[2], None, "") for x in JS_CALL.finditer(code)]
    for x in JS_FROM.finditer(code):
        clause = JS_CLAUSE.match(x[1])  # the last one before `from`
        if clause:
            out.append((x.end(), x[2], clause[1], clause[2]))
    return sorted(out)


def parse_js(text, always_default):
    m = Module()
    code = without_comments(text)
    m.names.update(x[1] for x in JS_DECLARED.finditer(code))
    for x in re.finditer(r"export\s+(?:const|let|var)\s*[{\[]([^{}\[\]]*)[}\]]\s*=", code):
        m.names.update(re.findall(r"[\w$]+(?=\s*(?:,|$|=))", x[1]))
    for x in re.finditer(r"export\s*(?:type\s*)?\{([^{}]*)\}(?:\s*from\s*[\"']([^\"']+))?", code):
        for part in x[1].split(","):
            if part.strip():
                pair = [p.replace("type ", "").strip() for p in re.split(r"\s+as\s+", part.strip())]
                m.names.add(pair[-1])
                if x[2]:
                    m.passes[pair[-1]] = ("js", x[2])
    for x in re.finditer(r"export\s*\*\s*(as\s+([\w$]+)\s*)?from\s*[\"']([^\"']+)", code):
        if x[2]:
            m.names.add(x[2])
        else:
            m.stars.append(("js", x[3]))
    if always_default or re.search(r"export\s+default\b|module\.exports|exports\.", code):
        m.names.add("default")
    if re.search(r"module\.exports|(?<!\w)exports\.", code):
        m.stars.append(None)
    line, last = 1, 0
    for end, module, word, what in js_imports(code):
        line, last = line + code.count("\n", last, end), end
        names = []
        braces = re.search(r"\{([^{}]*)\}", what)
        if braces:
            names = [re.split(r"\s+as\s+", p.strip())[0].replace("type ", "").strip() for p in braces[1].split(",") if p.strip()]
        rest = re.sub(r"\{[^{}]*\}", "", what).strip(" ,\n")
        if word == "import" and rest and not rest.startswith("*"):
            names.append("default")
        for name in names or [None]:
            m.imports.append((line, "js", module.split("?")[0], name))
    return m


_parsed = {}


def parse(path, text):
    """The same text is parsed once, however many versions of the branch it is in."""
    kind = "py" if path.endswith(PY) else "js" if path.endswith(JS) else "json" if path.endswith(".json") else None
    if not kind or text is None:
        unknown = Module()
        unknown.failed = kind in ("py", "js")
        return unknown
    single = path.endswith((".vue", ".svelte"))
    key = (kind, single, text)
    if key not in _parsed:
        if kind == "json":
            _parsed[key] = Module()
            _parsed[key].names.add("default")
            _parsed[key].stars.append(None)
        else:
            try:
                _parsed[key] = parse_python(text) if kind == "py" else parse_js(text, single)
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                _parsed[key] = Module()
                _parsed[key].failed = True
    return _parsed[key]


# ---------------------------------------------------------------- one version of the branch

class Tree:
    """Every path on a branch. Text is None for files that are not read, such as images."""

    def __init__(self, files):
        self.files = files
        self.folders = {os.path.dirname(p) for p in files}
        self.aliases = self._aliases()
        self.migrations = {tuple(p[:-3].split("/")[-3::2]): p for p in files if "/migrations/" in p and p.endswith(".py")}

    def called(self, path):
        """What an import of this file would have to mention."""
        folder, name = os.path.split(path)
        stem = re.sub(r"(\.d)?\.\w+$", "", name)
        out = {stem, re.sub(r"\.\w+$", "", name)}
        if stem in ("__init__", "index"):
            out.add(os.path.basename(folder))
        places = (folder, path, path[:-len(name)] + stem)
        return out | {short for _, short, real, star in self.aliases if real in places and not star}

    def _aliases(self):
        """Import shortcuts from tsconfig.json, and the names of packages in this repo."""
        out = []
        for path, text in self.files.items():
            name = os.path.basename(path)
            if text and re.fullmatch(r"(ts|js)config[^/]*\.json", name):
                plain = re.sub(r"(?m)^\s*//[^\n]*$|^\s*/\*[^\n]*\*/\s*$|(?<=[,\[{])\s*//[^\n]*$", "", text)
                try:
                    options = json.loads(re.sub(r",(\s*[}\]])", r"\1", plain)).get("compilerOptions") or {}
                    folder = os.path.dirname(path)
                    base = os.path.normpath(os.path.join(folder, options.get("baseUrl") or "."))
                    for short, places in (options.get("paths") or {}).items():
                        for place in places:
                            real = _tidy(os.path.join(base, place.rstrip("*")))
                            out.append((folder, short.rstrip("*"), real, short.endswith("*")))
                except (ValueError, AttributeError, TypeError):
                    continue
            elif text and name == "package.json":
                try:
                    package = json.loads(text).get("name")
                except (ValueError, AttributeError):
                    continue
                if isinstance(package, str) and package:
                    out += [("", package + "/", os.path.dirname(path), True), ("", package, os.path.dirname(path), False)]
        return sorted(out, key=lambda a: (-len(a[0]), -len(a[1])))

    def module(self, path):
        return parse(path, self.files.get(path))

    def find(self, path, kind, module):
        """The file an import means, a folder ending in / for a Python package without __init__, or None."""
        return self._find_js(path, module) if kind == "js" else self._find_py(path, *module)

    def _find_py(self, path, module, level):
        folder, tries = os.path.dirname(path), []
        if level:
            for _ in range(level - 1):
                folder = os.path.dirname(folder)
            tries = [folder]
        else:
            while True:
                tries.append(folder)
                if not folder:
                    break
                folder = os.path.dirname(folder)
        rel = (module or "").replace(".", "/")
        for folder in tries:
            base = "/".join(x for x in (folder, rel) if x)
            for c in (base + ".py", base + "/__init__.py", base + ".pyi"):
                if c in self.files and c != path:
                    return c
            if rel and base in self.folders:
                return base + "/"
        return None

    def _find_js(self, path, module):
        if module.startswith("."):
            bases = [os.path.normpath(os.path.join(os.path.dirname(path), module))]
        else:
            bases = [_tidy(real + "/" + module[len(short):]) if star else real
                     for folder, short, real, star in self.aliases
                     if (not folder or path.startswith(folder + "/")) and (module.startswith(short) if star else module == short)]
            if not bases and re.match(r"(src|app|server|shared)/", module):  # baseUrl-style imports
                folder = os.path.dirname(path)
                while True:
                    bases.append((folder + "/" + module).strip("/"))
                    if not folder:
                        break
                    folder = os.path.dirname(folder)
        for base in bases:
            base = base.replace("\\", "/")
            for c in [base + e for e in JS_ENDINGS] + [re.sub(r"\.m?jsx?$", e, base) for e in (".ts", ".tsx")]:
                if c in self.files and c != path:
                    return c
        return None

    def has(self, path, name, seen=()):
        """Can `name` be imported from this file? True, False, or None when it can't be known."""
        if path.endswith("/"):
            return self._find_py(path + "x.py", name, 1) is not None
        m = self.module(path)
        if m.failed:
            return None
        if name in m.names or path.endswith("__init__.py") and self._find_py(path, name, 1):
            return True
        for star in m.stars:
            other = self.find(path, *star) if star else None
            if other is None:
                return None  # passes on something from outside this repo
            if other not in seen:
                public = self.module(other).public
                if public is not None and name not in public:
                    continue
                found = self.has(other, name, (*seen, path))
                if found is not False:
                    return found
        return False

    def chain(self, path, name, seen=()):
        """The files a name passes through, from the one that is imported to the one that defines it."""
        if path.endswith("/"):
            return [self._find_py(path + "x.py", name, 1) or path]
        m, seen = self.module(path), (*seen, path)
        if name in m.names:
            other = self.find(path, *m.passes[name]) if name in m.passes else None
            if other and other not in seen and not other.endswith("/") and self.has(other, name):
                return [path] + self.chain(other, name, seen)
            return [path]
        for star in m.stars:
            other = self.find(path, *star) if star else None
            if other and other not in seen and self.has(other, name):
                return [path] + self.chain(other, name, seen)
        sub = self._find_py(path, name, 1) if path.endswith("__init__.py") else None
        return [path] + ([sub] if sub else [])


def _tidy(path):
    path = os.path.normpath(path).replace("\\", "/")
    return "" if path == "." else path


# ---------------------------------------------------------------- the check

class Check:
    """target: the branch that receives the release. source: where the changes come from.
    result: the target after the release. By default that is the target with whole files taken
    from the source; `use` sets any other result, such as a cherry-pick."""

    def __init__(self, target, source, target_ids, source_ids):
        self.target, self.source = Tree(target), Tree(source)
        self.target_ids, self.source_ids = target_ids, source_ids
        self.files, self.ids, self.tree = target, target_ids, self.target

    def use(self, files, ids):
        self.files, self.ids, self.tree = files, ids, Tree(files)

    def take(self, paths):
        """Put these files into the result as they are in the source."""
        files, ids = dict(self.files), dict(self.ids)
        for p in paths:
            if p in self.source.files:
                files[p], ids[p] = self.source.files[p], self.source_ids[p]
            else:
                files.pop(p, None)
                ids.pop(p, None)
        self.use(files, ids)

    def changed(self):
        return {p for p in self.ids.keys() | self.target_ids.keys() if self.ids.get(p) != self.target_ids.get(p)}

    def broken(self):
        """References that worked, or are new, and will not work in the result:
        [{file, line, name, add, stays}]. `add` is the files that would repair it; it is
        empty when the source has the same problem."""
        changed, out, seen = self.changed(), [], set()
        names = set().union(*(t.called(p) for p in changed for t in (self.target, self.tree)))
        passing = [(p, t.module(p)) for t in (self.target, self.tree) for p in t.files
                   if p.endswith((*PY, *JS)) and (t.module(p).stars or t.module(p).passes)]
        before = -1
        while len(names) != before:  # files that pass on what a changed file offers
            before = len(names)
            for p, m in passing:
                if m.words() & names:
                    names |= self.tree.called(p)
        for file in sorted(self.files):
            if not file.endswith((*PY, *JS)):
                continue
            stays = file not in changed
            if stays and not self.tree.module(file).words() & names:
                continue
            for line, name, add in self._problems(file, stays):
                add = [p for p in dict.fromkeys(add) if self.source_ids.get(p) != self.ids.get(p)]
                key = (file, name, add[-1] if add else None)
                if key not in seen:
                    seen.add(key)
                    out.append({"file": file, "line": line, "name": name, "add": add, "stays": stays})
        return out

    def _problems(self, file, stays):
        """(line, name, files in the source that repair it) for everything this file will not find."""
        tree, new, old = self.tree, self.source, self.target
        m, was, theirs = tree.module(file), old.module(file), new.module(file)
        had = set() if stays else {(k, x, n) for _, k, x, n in was.imports}
        had_attributes = set() if stays else {a[1:] for a in was.attributes}

        def worked(tree, kind, module, name):
            place = tree.find(file, kind, module)
            return bool(place) and (name is None or tree.has(place, name) is True)

        def own(uses, reference):
            """The source repairs this file itself, when it deleted it or no longer makes the reference."""
            return [file] if reference not in uses else []

        for line, *ref in m.imports:
            kind, module, name = ref = tuple(ref)
            here = tree.find(file, kind, module)
            if here and (name is None or tree.module(here).failed or tree.has(here, name) is True):
                continue
            if (stays or ref in had) and not worked(old, *ref):
                continue  # not caused by this release
            there = new.find(file, kind, module)
            if there and (not here and not there.endswith("/") or name and new.has(there, name) is True):
                add = new.chain(there, name) if here or there.endswith("/") else [there]
                yield line, name, add + (own({(k, x, n) for _, k, x, n in theirs.imports}, ref) if stays else [])
            elif (stays or ref in had) and (not here or tree.has(here, name) is False):
                yield line, name or _last(module), own({(k, x, n) for _, k, x, n in theirs.imports}, ref)

        for line, *ref in m.attributes:
            (module, level), sub, attribute = ref = tuple(ref)
            spec = (module, level) if sub is None else ((module + "." if module else "") + sub, level)
            here, there = tree.find(file, "py", spec), new.find(file, "py", spec)
            before = stays or ref in had_attributes
            if here and not here.endswith("/"):  # an attribute of a module
                if tree.has(here, attribute) is True or before and not worked(old, "py", spec, attribute):
                    continue
                if there and not there.endswith("/") and new.has(there, attribute) is True:
                    yield line, attribute, new.chain(there, attribute)
                elif before and tree.has(here, attribute) is False:
                    yield line, attribute, own({a[1:] for a in theirs.attributes}, ref)
            elif sub and not here and not there:  # an attribute of a class
                places = [t.find(file, "py", (module, level)) for t in (tree, new, old)]
                mine, next_, last = [t.module(p).classes.get(sub) if p and not p.endswith("/") else None
                                     for t, p in zip((tree, new, old), places)]
                if not mine or attribute in mine[0]:
                    continue
                parents = [tree.module(places[0]).classes.get(b) for b in mine[1]]
                if any(p and attribute in p[0] for p in parents):
                    continue
                if next_ and attribute in next_[0] and not before:
                    yield line, f"{sub}.{attribute}", [places[1]]
                elif before and last and attribute in last[0] and all(p and not p[1] for p in parents):
                    fix = [places[1]] if next_ and attribute in next_[0] else own({a[1:] for a in theirs.attributes}, ref)
                    yield line, f"{sub}.{attribute}", fix

        for line, app, name in m.after:
            key = (app, name)
            if key not in tree.migrations and (not stays or key in old.migrations):
                if key in new.migrations:
                    yield line, f"{app}.{name}", [new.migrations[key]]
                elif key in old.migrations:
                    yield line, f"{app}.{name}", own({a[1:] for a in theirs.after}, key)

        for name, line in m.loose.items():
            before = stays or name in was.loose
            if tree.has(file, name) is True or before and old.has(file, name) is not True:
                continue
            sources = [new.find(file, *s) for t in (tree, new) for s in t.module(file).stars if s]
            there = next((s for s in sources if s and s in new.files and new.has(s, name) is True), None)
            if there:
                yield line, name, new.chain(there, name)
            elif before and tree.has(file, name) is False:
                yield line, name, own(theirs.loose, name)

    def repair(self):
        """Take files from the source until that repairs nothing more.
        Returns what was broken, {file to add: the references that asked for it}, and what stays broken."""
        asked = {}
        first = found = self.broken()
        while True:
            more = {}
            for b in found:
                for p in b["add"]:
                    more.setdefault(p, []).append(b)
            if not more:
                return first, asked, found
            asked.update(more)
            self.take(more)
            found = self.broken()

    def settings(self):
        """Environment variables that the released code reads and nothing in the target does."""
        reads = {v for t in self.target.files.values() if t for v in ENV_READ.findall(t)} | BUILT_IN
        out = {}
        for p in sorted(self.changed()):
            if p.endswith((*PY, *JS)) and not is_test(p):
                for i, line in enumerate((self.files.get(p) or "").split("\n"), 1):
                    for v in ENV_READ.findall(line):
                        if v not in reads and v not in out:
                            places = [q for q, t in self.files.items()
                                      if t and not q.endswith((*PY, *JS)) and ".env." not in q and re.search(rf"\b{v}\b", t)]
                            out[v] = {"name": v, "file": p, "line": i, "set": min(places, default=None)}
        return list(out.values())


def _last(module):
    return (module[0] or "").split(".")[-1] if isinstance(module, tuple) else module


def is_test(path):
    return re.search(r"(^|/)(tests?|__tests__|e2e|testing)/|[._-](test|spec)\.|(^|/)(test_|conftest)", path) is not None


def run(check):
    """Everything there is to say about check's result, ready for JSON."""
    changed, after, settings = check.changed(), check.tree, check.settings()
    skipped = {}
    for p in changed:
        ending = os.path.splitext(p)[1].lower()
        if ending in OTHER_CODE:
            skipped[ending] = skipped.get(ending, 0) + 1
    code = sorted(p for p in changed if p in after.files and p.endswith((*PY, *JS)))
    unclear = [p for p in code if after.module(p).failed]

    first, asked, left = check.repair()
    order = lambda b: (b["stays"], is_test(b["file"]), b["file"], b["line"])
    show = lambda b: {k: b[k] for k in ("file", "line", "name", "stays")}
    files = [{
        "path": p,
        "change": "del" if p not in check.source_ids else "add" if p not in check.target_ids else "mod",
        "why": [show(b) for b in sorted(why, key=order)[:3]],
        "references": len(why),
        "direct": any(b in first for b in why),
    } for p, why in asked.items()]
    files.sort(key=lambda f: (not f["direct"], -f["references"], f["path"]))
    return {
        "broken": len(first),
        "files": files,
        "left": [show(b) for b in sorted(left, key=order)],
        "settings": settings,
        "migrations": sorted(p for p in check.source_ids if p not in check.target_ids and p not in check.ids
                             and MIGRATION.search(p) and not NOT_MIGRATION.search(p) and not is_test(p)),
        "checked": len(code) - len(unclear),
        "unclear": unclear,
        "skipped": skipped,
    }


def main():
    head = json.loads(sys.stdin.buffer.readline())
    texts, got = {}, set()
    for size in head["zips"]:
        with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read(size))) as z:
            for item in z.infolist():
                if not item.is_dir():
                    data = z.read(item)  # known by its git id, not by the name it has in the zip
                    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
                    got.add(blob)
                    if len(data) <= TOO_BIG:
                        texts[blob] = data.decode("utf-8-sig", "replace")
    target = {p: texts.get(i) for p, i in head["target"].items()}
    source = {p: texts.get(i) for p, i in head["source"].items()}
    check = Check(target, source, head["target"], head["source"])
    check.take(head["picked"])
    result = run(check)
    result["unread"] = [i for i in head["wanted"] if i not in got]
    sys.stdout.buffer.write(json.dumps(result).encode())


if __name__ == "__main__":
    main()
