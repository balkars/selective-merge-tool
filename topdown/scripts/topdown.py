#!/usr/bin/env python3
"""Draw any codebase as a 3D city. Standard library only; nothing leaves the machine.

  topdown.py scan  REPO                 look at the code, write .topdown/plan.json (a first draft) and print what was found
  topdown.py trace REPO FILE#FUNCTION   follow the calls from one function, to help write a journey
  topdown.py build REPO                 plan.json + the code -> one self-contained HTML file
  topdown.py diff  REPO --against main  what this branch changes in the system, as a pull request comment
  topdown.py audit PAGE --repo REPO     look for anything in a built page that should not leave the machine
"""
import argparse, ast, base64, fnmatch, hashlib, json, math, os, random, re, subprocess, sys, time, warnings
from collections import Counter, defaultdict
from pathlib import Path
TYPED = (".java", ".kt", ".cs", ".scala")

warnings.filterwarnings("ignore")  # odd escapes in the code being read are not our business

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # leave the skill's own folder as it was
if str(HERE) not in sys.path: sys.path.insert(0, str(HERE))
ASSETS = HERE.parent / "assets"

# ------------------------------------------------------------------ files

SKIP_DIRS = {"node_modules", "vendor", "dist", "build", "out", ".git", ".hg", ".svn", ".venv", "venv", "env", "__pycache__",
             "target", ".next", ".nuxt", ".turbo", "coverage", ".terraform", "Pods", ".gradle", ".idea", ".vscode", ".tox",
             ".mypy_cache", ".pytest_cache", "site-packages", "bower_components", "third_party", ".topdown", ".dart_tool", "obj", "bin/Debug"}
AI_TOOLS = re.compile(r"(^|/)\.[\w-]+/(skills|worktrees|plugins)/")  # skills installed in the project, this one included, are not the project's code
LANG = {".py": "py", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".tsx": "js", ".vue": "js", ".svelte": "js",
        ".go": "go", ".java": "java", ".kt": "kt", ".kts": "kt", ".scala": "scala", ".cs": "java", ".rs": "rs", ".rb": "rb", ".php": "php",
        ".swift": "swift", ".c": "c", ".cc": "c", ".cpp": "c", ".cxx": "c", ".h": "c", ".hpp": "c", ".m": "c", ".ex": "rb", ".exs": "rb",
        ".dart": "java", ".sh": "sh", ".lua": "lua"}
JS = {k for k, v in LANG.items() if v == "js"}
LANG_NAME = {".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
             ".vue": "Vue", ".svelte": "Svelte", ".go": "Go", ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin", ".scala": "Scala", ".cs": "C#", ".rs": "Rust",
             ".rb": "Ruby", ".php": "PHP", ".swift": "Swift", ".c": "C", ".h": "C", ".cc": "C++", ".cpp": "C++", ".cxx": "C++", ".hpp": "C++", ".m": "Objective-C",
             ".ex": "Elixir", ".exs": "Elixir", ".dart": "Dart", ".sh": "Shell", ".lua": "Lua"}
TEST = re.compile(r"(^|/)(tests?|__tests__|__e2e__|[\w-]*e2e[\w-]*|specs?|e2e|testdata|fixtures|__mocks__|mocks|cypress|stories)(/|$)|(_test\.\w+|\.(\w*test|\w*e2e|spec|stories|cy|bench)\.\w+|(^|/)tests?\.(rs|py|js|ts)|Tests?\.(java|kt|cs|swift)|(^|/)test_[^/]*\.py|(^|/)conftest\.py|_spec\.rb)$", re.I)
GENERATED = re.compile(r"(_pb2(_grpc)?\.pyi?|\.pb\.\w+|_grpc\.pb\.\w+|\.gen\.\w+|\.generated\.\w+|\.g\.(cs|dart)|\.min\.js|\.d\.ts|\.designer\.cs|\.bundle\.js)$", re.I)
# never drawn, never printed. Text ones are read once, in memory, only to make sure their values are not in the page
SECRET_FILE = re.compile(r"(^|/)(\.env(\..*)?|[\w.-]*\.env|.*\.(pem|key|p12|pfx|keystore|jks|tfvars|tfstate(\.backup)?|kubeconfig|ovpn)|id_(rsa|dsa|ecdsa|ed25519).*|\.(npmrc|pypirc|netrc|pgpass|htpasswd|dockercfg)|kubeconfig|\.?credentials(\.(json|ya?ml|toml|ini|cfg|conf|csv|txt|xml|properties))?|[\w.-]*secrets?\.(ya?ml|json|toml|properties)|(service[-_]?account|client[-_]secret|gcp[-_]key)[\w.-]*\.json|local\.settings\.json|appsettings\.(local|production|staging)\.json)$", re.I)
SAMPLE = re.compile(r"example|sample|template|\.dist$|\.tpl$", re.I)


def ignore_rules(repo):
    """The .gitignore in the top folder, for when git itself can't be asked (a copied folder, a worktree seen from elsewhere)."""
    out = []
    for ln in read(repo, ".gitignore").split("\n"):
        ln = ln.strip()
        if ln and not ln.startswith("#"): out.append((ln.startswith("!"), ln.lstrip("!")))
    return out


def ignored(path, rules):
    hit, isdir = False, path.endswith("/")
    p = path.rstrip("/")
    for keep, pat in rules:
        only_dir, pat = pat.endswith("/"), pat.rstrip("/")
        if only_dir and not isdir: continue
        anchored, pat = "/" in pat, pat.lstrip("/")
        if fnmatch.fnmatch(p, pat) or (not anchored and fnmatch.fnmatch(p.split("/")[-1], pat)): hit = not keep
    return hit


TOO_BIG = []  # code that wasn't read. The scan says so


def list_files(repo):
    """Every file git would show, or a plain walk when the folder is not a git checkout."""
    names = None
    try:
        r = subprocess.run(["git", "-C", str(repo), "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True, timeout=60)
        if r.returncode == 0 and r.stdout:
            names = [n for n in r.stdout.decode("utf-8", "replace").split("\0") if n]
    except (OSError, subprocess.SubprocessError):
        pass
    if names is None:
        names, rules = [], ignore_rules(repo)
        for d, ds, fs in os.walk(repo):
            rel = os.path.relpath(d, repo).replace(os.sep, "/")
            rel = "" if rel == "." else rel + "/"
            ds[:] = [x for x in ds if x not in SKIP_DIRS and not ignored(rel + x + "/", rules)]
            names += [rel + f for f in fs if not ignored(rel + f, rules)]
    keep = []
    for n in sorted(set(names)):
        if any(p in SKIP_DIRS for p in n.split("/")[:-1]) or SECRET_FILE.search(n) or AI_TOOLS.search(n):
            continue
        p = repo / n
        try:
            if p.is_symlink() or not p.is_file(): continue
            big = p.stat().st_size
            if big > 700_000 and (big > 3_000_000 or os.path.splitext(n)[1].lower() not in LANG or n.endswith((".js", ".mjs", ".cjs"))):
                if os.path.splitext(n)[1].lower() in LANG and not GENERATED.search(n): TOO_BIG.append(n)
                continue
        except OSError:
            continue
        keep.append(n)
    return keep


def read(repo, name):
    try:
        return (repo / name).read_text("utf-8", "replace")
    except OSError:
        return ""


# ------------------------------------------------------------------ functions

NOT_FN = {"if", "for", "while", "switch", "catch", "return", "function", "else", "do", "try", "new", "await", "typeof", "with", "constructor", "super", "sizeof", "using", "lock", "foreach", "when", "match", "defined", "synchronized", "throw", "case", "get", "set"}
SOFT = {"get", "set", "match", "when", "lock", "with", "using", "defined"}  # fine as a name wherever a keyword such as `function` declares it
MOD = r"(?:public|private|protected|internal|static|final|abstract|override|virtual|async|synchronized|sealed|partial|default|readonly|open|suspend|inline|native|new|unsafe|extern)"
PATTERNS = {
    "js": [re.compile(r"^(?P<i>\s*)(?:module\.)?exports(?:\.\w+)?\s*=\s*(?:async\s+)?function\s+(?P<n>[\w$]+)"),
           re.compile(r"^(?P<i>\s*)(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(?P<n>[\w$]+)"),
           re.compile(r"^(?P<i>\s{0,2})(?:export\s+)?(?:const|let|var)\s+(?P<n>[\w$]+)\s*(?::[^=]+)?=\s*(?:[\w.]+\(\s*)*(?:async\s*)?(?:function\b|(?:<[^>]*>\s*)?\((?:[^;]|;(?=[^()]*\}))*?\)\s*(?::[^=]+)?=>|[\w$]+\s*=>|\((?:[^)]*)$)"),
           re.compile(r"^(?P<i>\s{2,8})(?:(?:public|private|protected|static|async|override|readonly|get|set)\s+)*\*?(?P<n>[\w$#]+)\s*(?:<[^>]*>)?\([^;]*(?:\)\s*(?::\s*[^;{]+)?\{\s*$|\(?$|,\s*$)"),
           re.compile(r"^(?P<i>\s*)(?:[\w$]+\.)+(?!exports\b)(?P<n>[\w$]+)\s*=\s*(?:async\s+)?(?:function\b[^;]*\{\s*$|(?:\([^;()]*\)|[\w$]+)\s*=>\s*\{\s*$)")],
    "go": [re.compile(r"^(?P<i>)func\s+(?:\(\s*(?:\w+\s+)?\*?(?P<c>\w+)(?:\[[^\]]*\])?\s*\)\s*)?(?P<n>\w+)\s*[\[(]")],
    "rs": [re.compile(r"^(?P<i>\s*)(?:pub(?:\([^)]*\))?\s+)?(?:default\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?(?:extern\s+\"[^\"]*\"\s+)?fn\s+(?P<n>\w+)")],
    "kt": [re.compile(r"^(?P<i>\s*)(?:@\w+(?:\([^)]*\))?\s+)*(?:" + MOD + r"\s+)*(?:operator\s+|infix\s+|tailrec\s+)*fun\s+(?:<[^>]*>\s*)?(?:[\w<>?]+\.)?(?P<n>\w+)")],
    "scala": [re.compile(r"^(?P<i>\s*)(?:(?:override|private|protected|final|implicit|lazy|inline)(?:\[\w+\])?\s+)*def\s+(?P<n>\w+)")],
    "swift": [re.compile(r"^(?P<i>\s*)(?:@\w+\s+)*(?:(?:public|private|fileprivate|internal|open|static|class|final|override|mutating)\s+)*func\s+(?P<n>\w+)")],
    "php": [re.compile(r"^(?P<i>\s*)(?:(?:public|private|protected|static|final|abstract)\s+)*function\s+&?(?P<n>\w+)")],
    "java": [re.compile(r"^(?P<i>\s*)(?:@\w+(?:\([^)]*\))?\s+)*(?:" + MOD + r"\s+)+(?:<[^>]*>\s*)?[\w<>\[\],.?\s]+?\s+(?P<n>\w+)\s*(?:<[^>]*>)?\((?:[^;]*$|.*\)\s*=>)"),
             re.compile(r"^(?P<i>\s*)(?!new\b|return\b|throw\b|else\b|await\b)(?:[\w<>\[\],.?]+\s+)(?P<n>\w+)\s*\([^;]*\)\s*(?:async\s*\*?\s*|throws\s+[\w.,\s]+)?\{\s*$")],
    "c": [re.compile(r"^(?P<i>)(?!\s|#|typedef|struct\s+\w+\s*\{|return|else|using|namespace)[\w][\w\s\*&:<>,~\[\]]*?[\s\*&](?P<n>[\w:~]+)\s*\([^;]*$")],
    "rb": [re.compile(r"^(?P<i>\s*)defp?\s+(?:self\.)?(?P<n>[\w?!=]+)")],
    "sh": [re.compile(r"^(?P<i>\s*)(?:function\s+)?(?P<n>[\w-]+)\s*\(\)\s*\{?")],
    "lua": [re.compile(r"^(?P<i>\s*)(?:local\s+)?function\s+(?P<n>[\w.:]+)")],
}
CLASS = re.compile(r"^(?P<i>\s*)(?:(?:export|default|abstract|public|private|protected|internal|final|sealed|open|data|partial|static|case|pub)\s+)*(?:class|interface|struct|object|impl(?:<[^>]*>)?(?:\s+[\w:<>]+\s+for)?|trait|module|enum|extension)\s+(?P<n>\w+)")


def block_end(lines, start, most=1500):
    """Last line of the braces that open at or after `start`."""
    depth = paren = hold = 0  # hold: braces of a parameter or a type, before the body has begun
    opened = False
    quote = None
    for i in range(start, min(len(lines), start + most)):
        s, j = lines[i], 0
        while j < len(s):
            c = s[j]
            if quote:
                if c == "\\":
                    j += 1
                elif c == quote:
                    quote = None
            elif c in "\"'`":
                if not (c == "'" and re.match(r"'\w+\b(?!')", s[j:])):  # Rust lifetimes
                    quote = c
            elif s.startswith("//", j):
                break
            elif c in "([":
                paren += 1
            elif c in ")]":
                paren -= 1
            elif c == "{" and not opened and (hold or re.search(r"[(,:<|&=?]\s*$|\b(interface|struct)\s*$" if paren > 0 or re.search(r"[:<|&]\s*$|\b(interface|struct)\s*$", s[:j]) else r"(?!)", s[:j] if s[:j].strip() else (lines[i - 1].rstrip() if i > start else "")) and not re.search(r"=>\s*$", s[:j])):
                hold += 1
            elif c == "}" and hold and not opened:
                hold -= 1
            elif c == "{":
                depth += 1
                if paren <= 0 or opened or s.rstrip().endswith("{"):
                    opened = True
            elif c == "}":
                depth -= 1
                if opened and depth <= 0:
                    return i, True
            elif c == ";" and not opened and paren <= 0 and not hold:
                return i, "=>" in "".join(lines[start:i + 1])
            j += 1
        if quote in ("'", '"'):
            quote = None
        if not opened and paren <= 0 and depth <= 0 and not hold and i > start and "=>" in "".join(lines[start:i + 1]) and not s.rstrip().endswith(("=>", ",", "(", "?", ":")):
            return i, True
        if not opened and i - start > 60:
            return start, False
    return min(len(lines) - 1, start + 1), opened


HANDLER = {"js": re.compile(r"^\s*(?:app|router|server|api|fastify|\w*[rR]outer)\s*\.(get|post|put|patch|delete)\(\s*[\"'`]([^\"'`]+)[\"'`]\s*,(?!\s*\w+(?:\.\w+)*\s*\)\s*;?\s*$)"),
           "go": re.compile(r"^\s*\w+(?:\.\w+)*\.(GET|POST|PUT|PATCH|DELETE|Get|Post|Put|Patch|Delete|HandleFunc)\(\s*\"([^\"]+)\"\s*,\s*func\s*\(")}


def functions(name, text):
    """Named functions, plus request handlers written inline, which get their route as a name."""
    out = named_functions(name, text)
    rx = HANDLER.get(LANG.get(os.path.splitext(name)[1].lower()))
    if rx and len(text) < 600_000:
        lines = text.split("\n")
        for i, ln in enumerate(lines):
            m = rx.match(ln)
            if m and len(ln) < 400:
                end, ok = block_end(lines, i)
                if ok and end > i: out.append({"n": f"{m[1].upper().replace('HANDLEFUNC', 'ANY')} {m[2]}", "a": i + 1, "b": end + 1})
        out.sort(key=lambda x: (x["a"], -x["b"]))
    return out


def named_functions(name, text):
    ext = os.path.splitext(name)[1].lower()
    lang = LANG.get(ext)
    if not lang:
        return []
    if lang == "py":
        return py_functions(text) or py_plain(text)
    lines = text.split("\n")
    pats = PATTERNS.get(lang) or [re.compile(r"^(?P<i>\s*)(?:async\s+)?def\s+(?P<n>\w+)")]
    out, classes, i = [], [], 0
    while i < len(lines):
        ln = lines[i]
        if len(ln) > 600:
            i += 1
            continue
        m = CLASS.match(ln) if lang in ("js", "java", "kt", "scala", "swift", "php", "rs", "rb") else None
        if m:
            end = indent_end(lines, i, len(m["i"])) if lang == "rb" else block_end(lines, i, 40000)[0]
            classes.append((m["n"], i, end, len(m["i"])))
            i += 1
            continue
        hit = None
        for k, p in enumerate(pats):
            m = p.match(ln)
            plain = lang in ("php", "rs", "kt", "scala", "swift", "go", "rb", "lua") or lang in ("js", "java") and (k < (3 if lang == "js" else 1) or re.search(r"^\s*(async\s+)?\w+\([^()=]*\)\s*(:[^{]+)?\{\s*$", ln))
            if m and (m["n"] not in NOT_FN or plain and m["n"] in SOFT) and not (lang == "js" and k == 3 and not any(a < i <= b for _, a, b, _ in classes)):
                hit = m
                break
        if not hit:
            i += 1
            continue
        if lang in ("rb", "lua", "py"):
            end, ok = indent_end(lines, i, len(hit["i"])), True
        else:
            end, ok = block_end(lines, i)
        if not ok:
            i += 1
            continue
        cls = hit.groupdict().get("c") or next((c for c, a, b, _ in reversed(classes) if a < i <= b), None)
        top = i
        while top > 0 and re.match(r"\s*(@\w|\[\w|#\[)", lines[top - 1]):
            top -= 1
        out.append({"n": (cls + "." if cls else "") + hit["n"], "a": top + 1, "b": end + 1})
        i = end + 1 if end > i else i + 1
    return out


def indent_end(lines, i, ind):
    for j in range(i + 1, len(lines)):
        if re.match(r"\s{%d}end\b" % ind, lines[j]):
            return j
    return i


def py_plain(text):
    """For a file that this machine's Python can't parse, such as one written for a newer version: by indentation."""
    lines, out, inside = text.split("\n"), [], []
    for i, ln in enumerate(lines):
        m = re.match(r"(\s*)(async\s+def|def|class)\s+(\w+)", ln)
        if not m: continue
        ind = len(m[1].expandtabs())
        inside = [c for c in inside if c[0] < ind]
        if m[2] == "class": inside.append((ind, m[3])); continue
        if inside and inside[-1][1] is None: continue  # a function in a function
        end = i
        for j in range(i + 1, len(lines)):
            if lines[j].strip() and len(lines[j]) - len(lines[j].lstrip()) <= ind and not lines[j].lstrip().startswith(("#", ")")): break
            if lines[j].strip(): end = j
        top = i
        while top > 0 and re.match(r"\s*@", lines[top - 1]): top -= 1
        out.append({"n": (inside[-1][1] + "." if inside else "") + m[3], "a": top + 1, "b": end + 1})
        inside.append((ind, None))
    return out


def py_functions(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    out = []

    def walk(body, cls):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append({"n": (cls + "." if cls else "") + n.name, "a": min([n.lineno] + [d.lineno for d in n.decorator_list]), "b": n.end_lineno})
                # an app factory: the interesting functions are the ones defined inside it
                inner = [x for x in n.body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))]
                if len(inner) > 2 or any(x.decorator_list for x in inner): walk(inner, None)
            elif isinstance(n, ast.ClassDef):
                walk(n.body, n.name)
            elif isinstance(n, (ast.If, ast.Try)):
                walk(n.body, cls)
    walk(tree.body, None)
    return out


# ------------------------------------------------------------------ tables

def tables(name, text):
    """Database tables declared in this file: [(table, [columns])]."""
    out = []
    ext = os.path.splitext(name)[1].lower()
    if ext == ".sql":
        for m in re.finditer(r"create\s+table\s+(?:if\s+not\s+exists\s+)?[`\"\[]?([\w.]+)[`\"\]]?\s*\((.*?)\)\s*[^,)]*;", text, re.I | re.S):
            cols = [c.group(1) for c in (re.match(r"\s*[`\"\[]?(\w+)[`\"\]]?\s+\w", x) for x in re.split(r",(?![^(]*\))", m[2])) if c]
            out.append((m[1].split(".")[-1], [c for c in cols if c.lower() not in ("primary", "foreign", "constraint", "unique", "key", "index", "check")]))
    elif ext == ".prisma":
        for m in re.finditer(r"^model\s+(\w+)\s*\{(.*?)^\}", text, re.M | re.S):
            out.append((m[1], re.findall(r"^\s+(\w+)\s+(?:String|Int|BigInt|Float|Decimal|Boolean|DateTime|Json|Bytes)", m[2], re.M)))
    elif name.endswith("schema.rb"):
        for m in re.finditer(r"create_table\s+\"(\w+)\".*?do \|t\|(.*?)^\s*end", text, re.M | re.S):
            out.append((m[1], re.findall(r"t\.\w+\s+\"(\w+)\"", m[2])))
    elif ext == ".py" and re.search(r"__tablename__|table\s*=\s*True|models\.Model|db\.Model", text):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return out
        cl = {c.name: c for c in ast.walk(tree) if isinstance(c, ast.ClassDef)}

        def cols(c, seen=()):
            got = []
            for b in c.bases:
                if isinstance(b, ast.Name) and b.id in cl and b.id not in seen:
                    got += cols(cl[b.id], (*seen, c.name))
            for s in c.body:
                src = ast.unparse(s) if isinstance(s, (ast.AnnAssign, ast.Assign)) else ""
                t = s.target if isinstance(s, ast.AnnAssign) else s.targets[0] if isinstance(s, ast.Assign) else None
                if isinstance(t, ast.Name) and not t.id.startswith("_") and t.id not in ("model_config", "objects") and not re.search(r"[rR]elationship\(", src):
                    got.append(t.id)
            return got
        for c in cl.values():
            tn = next((s.value.value for s in c.body if isinstance(s, ast.Assign) and getattr(s.targets[0], "id", "") == "__tablename__" and isinstance(s.value, ast.Constant)), None)
            is_t = tn or any(k.arg == "table" and getattr(k.value, "value", 0) is True for k in c.keywords) or any(ast.unparse(b).endswith(("models.Model", "db.Model")) for b in c.bases)
            if is_t:
                out.append((tn or c.name, list(dict.fromkeys(cols(c)))))
    elif LANG.get(ext) in ("js", "java", "kt") and "@Entity" in text:
        for m in re.finditer(r"@Entity\b.*?class\s+(\w+)[^{]*\{(.*?)^\}", text, re.M | re.S):
            out.append((m[1], re.findall(r"@(?:Column|PrimaryGeneratedColumn|Id)\b[^;]*?(\w+)\s*[!?]?\s*[:;]", m[2])))
    return [(t, c) for t, c in out if t]


# ------------------------------------------------------------------ deployment files

def yaml_docs(text):
    """Enough YAML for Kubernetes and Compose: each document as [(path, value, line)]. List items get a [n] step."""
    docs, cur, stack, count, block = [], [], [], {}, None
    for no, raw in enumerate(text.split("\n"), 1):
        if raw.startswith("---"):
            docs.append(cur)
            cur, stack, count, block = [], [], {}, None
            continue
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        ind = len(raw) - len(raw.lstrip())
        if block is not None:
            if ind > block:
                continue
            block = None
        s = raw.strip()
        while s.startswith("- ") or s == "-":
            while stack and (stack[-1][0] > ind or (stack[-1][0] == ind and stack[-1][1].startswith("["))):
                stack.pop()
            base = tuple(k for _, k in stack)
            count[base] = count.get(base, -1) + 1
            stack.append((ind, f"[{count[base]}]"))
            rest = s[1:].lstrip()
            ind += len(s) - len(rest)
            s = rest
            if not s:
                break
        if not s:
            continue
        m = re.match(r"(\"[^\"]*\"|'[^']*'|[^\s:#][^:#]*?)\s*:(?:\s+(.*)|$)", s)
        if not m:
            cur.append((tuple(k for _, k in stack), s.strip("\"'"), no))
            continue
        while stack and stack[-1][0] >= ind and not (stack[-1][0] == ind and stack[-1][1].startswith("[") and False):
            if stack[-1][1].startswith("[") and stack[-1][0] < ind:
                break
            stack.pop()
        key, val = m[1].strip("\"'"), re.sub(r"\s+#.*$", "", m[2] or "").strip()
        stack.append((ind, key))
        if val in ("|", ">", "|-", ">-", "|+", ">+"):
            block = ind
        elif val and not val.startswith("&"):
            cur.append((tuple(k for _, k in stack), val.strip("\"'"), no))
        else:
            cur.append((tuple(k for _, k in stack), None, no))
    docs.append(cur)
    return [x for x in ([t for t in d if t[0]] for d in docs) if x]


def cpu(v):
    m = re.match(r"([\d.]+)(m?)$", str(v or "").strip("\"' "))
    return round(float(m[1]) / (1000 if m[2] else 1), 3) if m else None


def gb(v):
    m = re.match(r"([\d.]+)\s*([KMGT]?)i?[bB]?$", str(v or "").strip("\"' "))
    return round(float(m[1]) * {"": 1 / 2**30, "K": 1 / 2**20, "M": 1 / 1024, "G": 1, "T": 1024}[m[2]], 3) if m else None


IMAGE = [("postgres|pgvector|timescale|cockroach", "data", "Postgres"), ("mysql|mariadb", "data", "MySQL"), ("mongo", "data", "MongoDB"), ("redis|valkey|dragonfly", "data", "Redis"), ("memcached", "data", "Memcached"),
         ("kafka|redpanda", "data", "Kafka"), ("rabbitmq", "data", "RabbitMQ"), ("nats", "data", "NATS"), ("elasticsearch|opensearch", "data", "Search index"), ("minio", "data", "File store"),
         ("qdrant|weaviate|milvus|chroma", "data", "Vector DB"), ("clickhouse", "data", "ClickHouse"), ("neo4j", "data", "Neo4j"),
         ("traefik|nginx|haproxy|envoy|caddy|kong", "gate", "Load balancer")]


SIDE = re.compile(r"(^|/)(tests?|testing|testdata|demos?|load-?tests?|examples?|extras?|samples?|docs?|dev|development|local|ci|e2e[\w-]*|benchmarks?|hack|playground|\.\w+)(/|$)|[-_.](dev|test|tests|ci|local|override|example)\.|-generated(/|$)", re.I)


def paths(x, at=(), line=0):
    """A parsed document in the same flat form as yaml_docs."""
    if isinstance(x, dict) and x or isinstance(x, list) and x:
        for i, (k, v) in enumerate(x.items() if isinstance(x, dict) else enumerate(x)):
            no = x.at.get(k, line) if isinstance(x, dict) else x.at[i] if i < len(x.at) else line
            here = (*at, k if isinstance(x, dict) else f"[{k}]")
            if isinstance(v, (dict, list)) and v:
                if isinstance(x, dict): yield here, None, no
                yield from paths(v, here, no)
            else: yield here, None if isinstance(v, (dict, list)) else v, no


def infra(repo, files, charts=()):
    """Facts from Compose, Kubernetes, Terraform and Procfiles. Every fact keeps the file and line it came from. charts: [(folder, name, documents)], already read."""
    found, env, conf = [], [], {}
    inside = tuple(c + "/" for c, _, _ in charts)
    ready = defaultdict(list)
    for c, title, docs in charts:
        for f, d in docs:
            flat = list(paths(d))
            short = lambda v: v[len(title) + 1:] if isinstance(v, str) and v.startswith(title + "-") else v
            ready[f].append([(q, short(v) if q == ("metadata", "name") or q[-2:] in (("scaleTargetRef", "name"), ("service", "name")) else v, no) for q, v, no in flat])
    for f in sorted(files, key=lambda f: bool(SIDE.search(f))):
        base = f.rsplit("/", 1)[-1]
        if f.startswith(inside) and f not in ready and base.lower().endswith((".yaml", ".yml")): continue
        low = base.lower()
        if re.search(r"(^|/)(tests?|testing|testdata|e2e|[\w-]*-tests?)/", f) and not low.endswith(".tf"): continue  # what a test starts isn't how the system runs
        if low.endswith((".yml", ".yaml")):
            text = read(repo, f) if f not in ready else "kind:"
            if re.search(r"^services:", text, re.M) and re.match(r"(docker-)?compose", low):
                for d in yaml_docs(text)[:1]:
                    svc = {}
                    for p, v, no in d:
                        if len(p) >= 2 and p[0] == "services":
                            s = svc.setdefault(p[1], {"kind": "compose service", "name": p[1], "from": f"{f}:{no}", "replicas": None})
                            t = p[2:]
                            if t == ("image",): s["image"] = v
                            elif t[:1] == ("build",) and v and t[-1] in ("build", "context", "dockerfile"): s["build"] = " ".join(filter(None, [s.get("build"), v]))
                            elif t[-1:] == ("replicas",) or t == ("scale",): s["replicas"] = int(v) if str(v).isdigit() else None
                            elif t[-1:] == ("cpus",) and "reservations" not in t: s["cpu"] = cpu(v)
                            elif t[-1:] == ("memory",) and "reservations" not in t or t == ("mem_limit",): s["gb"] = gb(str(v).upper().rstrip("B"))
                            elif "devices" in t and v == "gpu": s["gpu"] = s.get("gpu", 0) + 1
                            elif t[:1] == ("depends_on",): s.setdefault("needs", []).append(v if len(t) == 2 and t[1].startswith("[") else t[1] if len(t) > 1 else None)
                            elif t[:1] == ("environment",) and v: env.append((p[1], v, f"{f}:{no}"))
                    for s in svc.values():
                        s["needs"] = sorted({x for x in s.get("needs", []) if x})
                        found.append(s)
            elif "kind:" in text:
                for d in ready.get(f) or yaml_docs(text):
                    get = lambda *t: next((v for p, v, _ in d if p == t), None)
                    kind, name, line = get("kind"), get("metadata", "name"), d[0][2]
                    if not kind or not name: continue
                    if kind in ("Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob", "Rollout"):
                        r = {"kind": kind, "name": name, "from": f"{f}:{line}", "replicas": int(get("spec", "replicas")) if str(get("spec", "replicas") or "").isdigit() else None if "{{" in str(get("spec", "replicas")) else 1}
                        for want in ("limits", "requests"):
                            c = [cpu(v) for p, v, _ in d if p[-3:] == ("resources", want, "cpu") and "containers" in p]
                            m = [gb(v) for p, v, _ in d if p[-3:] == ("resources", want, "memory") and "containers" in p]
                            if any(c) and "cpu" not in r: r["cpu"], r["basis"] = round(sum(x or 0 for x in c), 3), want
                            if any(m) and "gb" not in r: r["gb"] = round(sum(x or 0 for x in m), 3)
                        g = [int(v) for p, v, _ in d if p and "gpu" in p[-1].lower() and "limits" in p and str(v).isdigit()]
                        if g: r["gpu"] = sum(g)
                        img = [v for p, v, _ in d if p[-1] == "image" and "containers" in p]
                        if img: r["image"] = img[0]
                        found.append(r)
                        env += [(name, v, f"{f}:{no}") for p, v, no in d if v and "env" in p and p[-1] == "value"]
                        last = None
                        for p, v, no in d:  # KEY -> address, so code that reads KEY can be tied to the service behind it
                            if "env" in p and p[-1] == "name": last = v
                            elif "env" in p and p[-1] == "value" and last and v: conf.setdefault(last, (v, f"{f}:{no}"))
                    elif kind == "ConfigMap":
                        for p, v, no in d:
                            if v and len(p) == 2 and p[0] == "data" and re.fullmatch(r"[A-Z][A-Z0-9_]+", p[1]): conf.setdefault(p[1], (v, f"{f}:{no}"))
                    elif kind in ("HorizontalPodAutoscaler", "ScaledObject"):
                        found.append({"kind": "autoscaler", "name": get("spec", "scaleTargetRef", "name") or name, "from": f"{f}:{line}", "min": get("spec", "minReplicas") or get("spec", "minReplicaCount"), "max": get("spec", "maxReplicas") or get("spec", "maxReplicaCount")})
                    elif kind == "Ingress" or kind == "Gateway" or (kind == "Service" and any(p == ("spec", "type") and v == "LoadBalancer" for p, v, _ in d)):
                        t = sorted({v for p, v, _ in d if v and (p[-2:] == ("service", "name") or p[-1] == "serviceName")} | {v for p, v, _ in d if v and p[:2] == ("spec", "selector")})
                        found.append({"kind": "load balancer", "name": name, "from": f"{f}:{line}", "targets": t})
        elif low.endswith(".tf"):
            text = read(repo, f)
            for m in re.finditer(r'^resource\s+"([\w-]+)"\s+"([\w-]+)"\s*\{(.*?)^\}', text, re.M | re.S):
                t, n, body = m[1], m[2], m[3]
                if not re.search(r"lb$|load_balancer|alb|ecs_(service|task)|instance|cluster|cloud_run|lambda_function|function_app|app_service|container|node_pool|db|sql|redis|elasticache|memorystore|sqs|queue|topic|bucket|dynamodb|cosmos|storage_account|autoscaling|scalable|forwarding_rule|apigateway|api_management", t): continue
                a = dict(re.findall(r'^\s*(cpu|memory|desired_count|instance_type|instance_class|node_type|min_size|max_size|min_capacity|max_capacity|min_replicas|max_replicas|desired_capacity|min_instance_count|max_instance_count|num_cache_nodes|machine_type|memory_size|vm_size|node_count|engine|family)\s*=\s*"?([^"\n]+?)"?\s*$', body, re.M))
                found.append({"kind": "terraform " + t, "name": n, "from": f"{f}:{text.count(chr(10), 0, m.start()) + 1}", **a})
        elif base == "Procfile":
            for no, ln in enumerate(read(repo, f).split("\n"), 1):
                m = re.match(r"([\w-]+):\s*(.+)", ln)
                if m: found.append({"kind": "process", "name": m[1], "from": f"{f}:{no}", "value": m[2][:120]})
    found = [x for x in found if "{{" not in str(x["name"])]
    plain = {(x["kind"], re.sub(r"[^a-z0-9]", "", x["name"].lower())) for x in found if "/templates/" not in x["from"] and "values.yaml" not in x["from"]}
    found = [x for x in found if not (("/templates/" in x["from"] or "values.yaml" in x["from"]) and (x["kind"], re.sub(r"[^a-z0-9]", "", x["name"].lower())) in plain)]
    best = {}
    fill = lambda x: (not SIDE.search(x["from"].rsplit(":", 1)[0]), sum(v not in (None, [], "") for v in x.values()))
    for x in found:  # overlays repeat the same thing: keep the main one over tests and extras, then the fullest
        k = (x["kind"], x["name"])
        if k not in best or fill(x) > fill(best[k]): best[k] = x
    found = [x for x in found if best[(x["kind"], x["name"])] is x]
    names = {x["name"] for x in found if x["kind"] in ("compose service", "Deployment", "StatefulSet", "DaemonSet", "Rollout")}
    hosts = lambda v: [h for h in (h.split(".")[0] for h in re.findall(r"(?:@|//|^)([a-z][\w.-]*?)(?::\d+|/|$)", str(v))) if h in names]
    links = sorted({(a, h, src) for a, v, src in env for h in hosts(v) if h != a})
    return found, links, {k: (h, src) for k, (v, src) in conf.items() for h in hosts(v)[:1]}


def config_links(repo, conf, home, find):
    """Code that reads ORDERS_ADDR, where the deployment sets ORDERS_ADDR=orders:8080, calls orders."""
    out = {}
    conf = {k: v for k, v in conf.items() if "_" in k and len(k) > 6}
    if not conf: return out
    rx = re.compile(r"\b(" + "|".join(map(re.escape, conf)) + r")\b")
    for f, t in repo.text.items():
        a = home(f)
        if not a or not rx.search(t): continue
        for i, ln in enumerate(t.split("\n"), 1):
            for k in rx.findall(ln):
                b = find(conf[k][0])
                if b and b != a: out.setdefault((a, b), f"{f}:{i}")
    return out


HOSTWORD = re.compile(r"(?:^|[_a-z.-])(host|addr|address|url|uri|endpoint|server|broker|dsn|upstream|service)s?(?:name)?$", re.I)
PICTURES = re.compile(r"(^|/)(icons?|logos?|svgs?|images?|illustrations?|locales?|i18n|translations?|messages|stories|mocks?|__mocks__|fixtures)/|\.stories\.", re.I)
OWN_IMPORT = re.compile(r"""(from|import|require\()\s*["'](\.|@/|~/|#|src/|app/)""")  # a file of our own, whatever it is called
CONFIG = re.compile(r"(^|/)(Dockerfile[\w.-]*|[\w.-]*\.(conf|template|tmpl|properties|toml|ini|ya?ml)|Caddyfile)$")


def code_addresses(repo, srcs, names):
    """Services that the code itself names as a host: process.env.REDIS_HOST || 'redis', or proxy_pass http://cart:8080.
    srcs: {part: [folders]}. Returns {(part, name): (file:line, what it speaks, the setting)}. Most systems keep addresses here, not in the deployment files."""
    import wiring
    names = {n.lower(): n for n in names if len(n) > 1}
    if not names: return {}
    alt = "|".join(sorted(map(re.escape, names), key=len, reverse=True))
    some = re.compile(rf"(?<![\w-])({alt})(?![\w-])|\$\{{?[A-Z][A-Z0-9_]*(?:HOST|ADDR|URL|ENDPOINT|SERVER)", re.I)
    inside = re.compile(rf"(?:://(?:[^@/\s\"'`]*@)?|\bhost=)({alt})(?=[:/;?\"'\s`,)]|$)(?::(\d{{2,5}}))?", re.I)
    exact, port_too = re.compile(rf"({alt})$", re.I), re.compile(rf"({alt}):(\d{{2,5}})(?:/|$)", re.I)
    out = {}
    order = sorted(((d.strip("/"), k) for k, ds in srcs.items() for d in ds), key=lambda t: -len(t[0]))
    home = lambda f: next((k for d, k in order if f == d or f.startswith(d + "/")), None)
    files = [(f, t) for f, t in repo.text.items() if not re.search(r"(^|/)(alembic\w*|migrations?|versions)/", f)] + [(f, None) for f in repo.files if CONFIG.search(f) and f not in repo.text and not TEST.search(f) and not SECRET_FILE.search(f) and not re.search(r"(^|/)(docker-)?compose[^/]*\.ya?ml$|(^|/)(k8s|kubernetes|helm|charts?|manifests?|deploy\w*|\.github)/", f, re.I)]
    for f, t in files:
        a = home(f)
        if not a: continue
        t = read(repo.root, f) if t is None else t
        if len(t) > 400_000 or not some.search(t): continue
        conf = bool(CONFIG.search(f))
        for i, ln in enumerate(t.split("\n"), 1):
            if len(ln) > 500 or not some.search(ln) or re.match(r"\s*(//|#(?!\[)|\*|/\*|<!--)", ln): continue
            words = re.findall(r"[A-Za-z_][\w.-]*", ln)
            keys = [w for w in words if HOSTWORD.search(w) and w.lower() not in names]
            tails = [w.split(".")[-1] for w in keys]
            key = next((w for w in tails if re.fullmatch(r"[A-Z][A-Z0-9]*_[A-Z0-9_]+", w)), tails[0] if tails and not conf else "")
            got = [(m[1], m[2], ln[max(0, m.start() - 12):m.start() + 3]) for m in inside.finditer(ln)]
            for q in re.finditer(r"([\"'`])((?:(?!\1).){2,120})\1", ln):
                m = exact.fullmatch(q[2])
                if m and any(re.fullmatch(r"[A-Z0-9_]+", t) or re.search(r"(host|hostname|addr|address|url|uri|endpoint|dsn)$", t, re.I) for t in tails if ln.find(t) < q.start()): got.append((m[1], None, ""))
                m = port_too.match(q[2])
                if m: got.append((m[1], m[2], ""))
            if conf:
                got += [(m[2], m[3], "") for m in re.finditer(rf"\b([A-Z][A-Z0-9_]*(?:HOST|ADDR|URL|ENDPOINT|SERVER))\s*[= ]\s*[\"']?({alt})(?=[:\s\"'\\]|$)(?::(\d+))?", ln, re.I)]
                got += [(names[x.lower()], m[2], ln[max(0, m.start() - 8):m.start() + 1]) for m in re.finditer(r"\$\{?([A-Z][A-Z0-9_]*)\}?(?::(\d{2,5}))?", ln) for x in [wiring.named(m[1], list(names.values()))] if x]
            for n, port, before in got:
                sch = re.search(r"([a-z][a-z+]{2,12})://?$", before) or re.search(r"([a-z][a-z+]{2,12})://", before)
                proto = wiring.scheme(sch[1] + "://") if sch else ""
                k = (a, names[n.lower()])
                new = (f"{f}:{i}", wiring.talk(proto, port), key)
                if k not in out or (new[1] and not out[k][1]): out[k] = new if k not in out or not out[k][2] or new[2] else (new[0], new[1], out[k][2])
    return out


def outside_hosts(repo):
    """Web addresses of other companies in the code, so they aren't forgotten on the map."""
    skip = re.compile(r"localhost|127\.|0\.0\.0\.0|example\.|w3\.org|schema|github|gitlab|npmjs|pypi|mozilla|stackoverflow|wikipedia|apache\.org|readthedocs|docs?\.|jsdelivr|unpkg|cdnjs|googleapis\.com/css|fonts\.|sentry\.io|\.local\b|json-schema|opensource|creativecommons|tools\.|medium\.|reactjs|golang", re.I)
    out = {}
    for f, t in repo.text.items():
        for i, ln in enumerate(t.split("\n"), 1):
            if len(ln) > 500 or re.match(r"\s*(//|#|\*|/\*)", ln): continue
            for m in re.finditer(r"[\"'`]https?://((?:[\w-]+\.)+[a-z]{2,})", ln):
                if not skip.search(m[1]): out.setdefault(".".join(m[1].lower().split(".")[-3:]), f"{f}:{i}")
    return out


# ------------------------------------------------------------------ what the code depends on

DEPS = [("psycopg|asyncpg|\"pg\"|pgx|lib/pq|postgresql|Npgsql", "data", "Postgres"), ("mysql|mariadb", "data", "MySQL"), ("sqlite", "data", "SQLite"), ("pymongo|motor|mongoose|mongodb", "data", "MongoDB"),
        (r"\bredis\b|ioredis|go-redis|StackExchangeRedis", "data", "Redis"), ("kafka", "data", "Kafka"), ("pika|amqplib|rabbitmq|amqp091", "data", "RabbitMQ"), ("elasticsearch|opensearch", "data", "Search index"),
        ("qdrant|pinecone|weaviate|chromadb|pgvector|faiss|milvus", "data", "Vector DB"), ("dynamodb", "data", "DynamoDB"), (r"client-s3|minio|google-cloud-storage|azure-storage-blob", "data", "File store"),
        (r"bullmq|\bcelery\b|sidekiq|\brq\b|client-sqs|dramatiq", "data", "Job queue"),
        ("openai", "outside", "OpenAI API"), ("anthropic", "outside", "Anthropic API"), ("litellm", "outside", "Model APIs"), ("google-generativeai|google-genai|vertexai", "outside", "Google AI"), ("cohere", "outside", "Cohere API"),
        ("stripe", "outside", "Stripe"), ("twilio", "outside", "Twilio"), (r"sendgrid|resend|nodemailer|postmark|mailgun|\bemails\b", "outside", "Email"), ("sentry", "outside", "Sentry"), (r"auth0(?!.{0,14}jwt)|\bclerk\b", "outside", "Sign-in provider"),
        ("firebase", "outside", "Firebase"), ("supabase", "outside", "Supabase"), ("slack_sdk|slack-sdk|@slack/", "outside", "Slack"), ("langfuse|langsmith", "outside", "LLM tracing"), ("twitch|discord", "outside", "Discord")]
MANIFEST = re.compile(r"(^|/)(package\.json|requirements[\w.-]*\.(txt|in)|pyproject\.toml|Pipfile|setup\.(py|cfg)|go\.mod|pom\.xml|build\.gradle(\.kts)?|Cargo\.toml|Gemfile|composer\.json|mix\.exs|pubspec\.yaml|Package\.swift|[\w.-]+\.csproj)$")
UNIT = re.compile(r"(^|/)(Dockerfile[\w.-]*|package\.json|pyproject\.toml|requirements\.txt|setup\.py|go\.mod|pom\.xml|build\.gradle(\.kts)?|Cargo\.toml|Gemfile|composer\.json|mix\.exs|pubspec\.yaml|[\w.-]+\.csproj)$")

ROUTES = [("py", re.compile(r"@[\w.]+\.(get|post|put|patch|delete|route|websocket)\(\s*[rf]?[\"']([^\"']*)[\"']")), ("py", re.compile(r"\b(path|re_path|url)\(\s*r?[\"']([^\"']*)[\"']\s*,\s*([\w.]+)")),
          ("py", re.compile(r"@[\w.]*\.?(command|group)\((?:[\"']([^\"']*)[\"'])?")), ("py", re.compile(r"\.(add_parser)\(\s*[\"']([^\"']*)")), ("py", re.compile(r"@(?:shared_task|[\w.]+\.(task))\b()")),
          ("js", re.compile(r"\b(?:app|server|api|fastify|\w*[rR]outer?s?)\.(get|post|put|patch|delete|all)\(\s*[\"'`]([^\"'`]+)[\"'`]")), ("js", re.compile(r"@(Get|Post|Put|Patch|Delete)\(\s*[\"'`]?([^\"'`)]*)")),
          ("js", re.compile(r"(createFileRoute|createLazyFileRoute)\(\s*[\"'`]([^\"'`]+)")), ("js", re.compile(r"<(Route)\b[^>]*\bpath=[\"'{`]+([^\"'}`]+)")),
          ("go", re.compile(r"\.(HandleFunc|Handle|GET|POST|PUT|PATCH|DELETE|Get|Post|Put|Patch|Delete)\(\s*(?:\w+\s*\+\s*)?\"([^\"]+)\"\s*,\s*([\w.]+)?")), ("go", re.compile(r"\b(Use):\s+\"(\w[^\"]*)\"")),
          ("java", re.compile(r"@(Get|Post|Put|Patch|Delete|Request)Mapping(?:\([^\")]*\"([^\"]*)\")?")), ("java", re.compile(r"\[Http(Get|Post|Put|Patch|Delete)(?:\(\"([^\"]*)\")?")), ("java", re.compile(r"\.Map(Get|Post|Put|Patch|Delete)\(\s*\"([^\"]*)\"")),
          ("kt", re.compile(r"@(Get|Post|Put|Patch|Delete|Request)Mapping(?:\([^\")]*\"([^\"]*)\")?")), ("kt", re.compile(r"^\s*(get|post|put|patch|delete)\(\"([^\"]*)\"\)")),
          ("rb", re.compile(r"^\s*(get|post|put|patch|delete|resources?)\s+[\"':]([\w/:.-]+)")), ("php", re.compile(r"Route::(get|post|put|patch|delete|resource)\(\s*[\"']([^\"']+)")), ("php", re.compile(r"(?=(?:.*methods\s*[=:]\s*[\[{]\s*[\"'](\w+))?)[\s/*]*(?:@|#\[)Route\(\s*(?:path\s*[=:]\s*|name:[^,]*,\s*path:\s*)?[\"']([^\"']+)")), ("rs", re.compile(r"#\[(get|post|put|patch|delete)\(\"([^\"]*)\"")), ("rs", re.compile(r"\.(route)\(\s*\"([^\"]+)\""))]


def routes(name, text):
    lang, out = LANG.get(os.path.splitext(name)[1].lower()), []
    m = re.search(r"(?:^|/)(?:src/)?app/(.*?)/?(route|page)\.(?:ts|js|tsx|jsx)$", name)
    if m:
        where = "/" + "/".join(p for p in m[1].split("/") if p and not p.startswith("("))
        out += [(x, where, name, 1) for x in (re.findall(r"export\s+(?:async\s+)?(?:function|const)\s+(GET|POST|PUT|PATCH|DELETE)\b", text) if m[2] == "route" else ["PAGE"])]
    ls = text.split("\n")
    for no, ln in enumerate(ls, 1):
        if len(ln) > 400: continue
        if ln.rstrip().endswith("(") and no < len(ls): ln = ln.rstrip() + ls[no].strip()  # the path is on the next line
        for lg, p in ROUTES:
            if lg != lang: continue
            if lang == "js" and p is ROUTES[5][1] and re.search(r"axios|\bapi\.", ln) and "=>" not in ln and "req" not in text: continue
            m = p.search(ln)
            if m:
                g = m.groups()
                verb = {"createFileRoute": "PAGE", "createLazyFileRoute": "PAGE", "Route": "PAGE", "path": "URL", "re_path": "URL", "url": "URL", "HandleFunc": "ANY", "Handle": "ANY", "Request": "ANY", "add_parser": "COMMAND", "command": "COMMAND", "group": "COMMAND", "Use": "COMMAND", None: "TASK", "task": "TASK", "route": "ANY"}.get(g[0], (g[0] or "").upper())
                mm = re.search(r"Methods\((?:http\.Method|\")(\w+)", ln)
                if lang == "php" and not g[0]: verb = "ANY"
                out.append((mm[1].upper() if mm else verb, g[1] or "", name, no))
                break
    return out


# ------------------------------------------------------------------ the whole repo

class Repo:
    def __init__(self, root, tests=False):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            sys.exit(f"Not a folder: {root}")
        self.files = list_files(self.root)
        self.tokens, self.imports, self.rpc = {}, {}, {norm(n) for f in self.files if f.endswith('.proto') for n in re.findall(r'\brpc\s+(\w+)', read(self.root, f))}
        self.fns, self.skipped, self.text, self.langs, self.tables, self.routes = {}, Counter(), {}, Counter(), [], []
        for f in self.files:
            ext = os.path.splitext(f)[1].lower()
            if ext not in LANG and ext not in (".sql", ".prisma"):
                continue
            if GENERATED.search(f): self.skipped["generated"] += 1; continue
            if TEST.search(f) and not tests: self.skipped["test"] += 1; continue
            t = read(self.root, f)
            if re.search(r"DO NOT EDIT|@generated|Code generated by|auto-?generated", t[:600]): self.skipped["generated"] += 1; continue
            for n, c in tables(f, t): self.tables.append((n, c, f))
            if ext not in LANG: continue
            self.text[f] = t
            self.imports[f] = "\n".join(re.findall(r"(?m)^.*\b(?:import|require|from|using|use|include|mod)\b.*$", t)).lower()
            self.langs[LANG_NAME.get(ext, ext)] += t.count("\n") + 1
            fs = functions(f, t)
            if fs: self.fns[f] = fs
            for v, w, _, no in routes(f, t):
                m = re.search(r"\"\s*,\s*(?:\w+\.)*(\w+)", t.split("\n")[no - 1]) if f.endswith(".go") else None
                h = next((x["n"] for x in sorted(fs, key=lambda x: x["b"] - x["a"]) if x["a"] <= no <= x["b"]), "") if not m else "" if m[1] == "func" else m[1]
                self.routes.append((v, w, f, no, h))
        self._index = None
        for i, (v, w, f, no, h) in enumerate(self.routes):  # a Go route names a handler that may live in the next file
            if f.endswith(".go") and h:
                d = os.path.dirname(f)
                g = next(((x, fn["n"]) for x, fs in self.fns.items() if os.path.dirname(x) == d for fn in fs if fn["n"].split(".")[-1] == h), None)
                self.routes[i] = (v, w, g[0], no, g[1]) if g else (v, w, f, no, "")

    def code(self, f, fn, limit=70, chars=2600):
        ls = self.text[f].split("\n")[fn["a"] - 1:fn["b"]]
        while ls and not ls[-1].strip(): ls.pop()
        pad = min((len(x) - len(x.lstrip()) for x in ls if x.strip()), default=0)
        ls = [x[pad:].rstrip() for x in ls]
        cut = len(ls)
        while cut > 1 and (cut > limit or sum(len(x) + 1 for x in ls[:cut]) > chars): cut -= 1
        return "\n".join(ls[:cut]) + (f"\n… {len(ls) - cut} more lines" if cut < len(ls) else "")

    # --- how it is deployed, read once
    def deploy(self):
        if getattr(self, "_h", None) is None:
            import types
            import wiring
            from starts import Starts
            h = self._h = types.SimpleNamespace(root=self.root, files=self.files, read=read, cpu=cpu, gb=gb, IMAGE=IMAGE, SIDE=SIDE, SECRET_FILE=SECRET_FILE)
            up = [os.path.dirname(f) for f in self.files if f.endswith("/Chart.yaml")]
            up = [c for c in up if not any(c != o and c.startswith(o + "/") for o in up) and not SIDE.search(c + "/")]
            self._facts = infra(self.root, self.files, [(c, wiring.gotmpl.release(h, c), wiring.helm(h, c)[0]) for c in up])
            h.starts = Starts(h)
        return self._h

    def facts(self):
        self.deploy()
        return self._facts

    def running(self, include=()):
        """What every deployed box starts: {name: (its files, the folder it is built from)}."""
        import wiring
        h = self.deploy()
        kept = self.__dict__.setdefault("_running", {})
        if include not in kept:
            out = kept[include] = {}
            sets = wiring.setups(h, None, include)
            for q in sets:
                for n in q.nodes.values():
                    for img, build, _ in n.get("_run", []):
                        if build: h.starts.learn(img, *build)
            for q in sets:
                box_starts(h.starts, q)
                for k, n in q.nodes.items():
                    if n["kind"] in ("service", "gate") and (n.get("enter") or n.get("folder") is not None): out.setdefault(n["n"], (n.get("enter") or [], n.get("folder"), n.get("on", "")))
            for x, v in out.items(): h.starts.byname.setdefault(re.sub(r"[^a-z0-9]", "", x.lower()), v)
        return kept[include]

    def size(self, d):
        """Functions in a folder."""
        if getattr(self, "_size", None) is None:
            self._size = Counter()
            for f, v in self.fns.items():
                self._size[f] += len(v)
                while "/" in f:
                    f = f[:f.rindex("/")]
                    self._size[f] += len(v)
        return self._size[d] if d else sum(map(len, self.fns.values()))

    # --- calls, matched by name. Good enough to follow a journey; a person or model should check it.
    def index(self):
        if self._index is None:
            self._index = defaultdict(list)
            for f, fs in self.fns.items():
                for fn in fs: self._index[norm(fn["n"].split(".")[-1])].append((f, fn))
        return self._index

    def imported(self, f):
        """Files of this repo that a Python or JavaScript file imports. Real paths, not matching names."""
        kept = self.__dict__.setdefault("_imported", {})
        if f in kept: return kept[f]
        out = kept[f] = set()
        t, here = self.text.get(f, ""), os.path.dirname(f)
        if f.endswith(".py"):
            if "_modules" not in self.__dict__:
                self._modules = defaultdict(list)
                for x in self.text:
                    if x.endswith(".py"): self._modules[os.path.basename(os.path.dirname(x) if x.endswith("/__init__.py") else x[:-3])].append(x)

            def find(name, base=None):
                p = name.replace(".", "/")
                if base is not None:
                    p = os.path.normpath(os.path.join(base, p)).replace(os.sep, "/") if p else base
                    return next((x for x in (p + ".py", p + "/__init__.py") if x in self.text), None)
                hit = [x for x in self._modules.get(p.split("/")[-1], []) if ("/" + x).endswith(("/" + p + ".py", "/" + p + "/__init__.py"))]
                return max(hit, key=lambda x: (len(os.path.commonprefix([x, f])), -len(x)), default=None)
            for m in re.finditer(r"(?m)^[ \t]*(?:from[ \t]+(\.*)([\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n#]+)|import[ \t]+([\w., \t]+))", t):
                if m[4]: got = [find(x.strip().split(" as ")[0].strip()) for x in m[4].split(",") if x.strip()]
                else:
                    base = here if m[1] else None
                    for _ in m[1][1:] if m[1] else "": base = os.path.dirname(base)
                    got = [find(m[2], base)] if m[2] or m[1] else []
                    for w in re.findall(r"(?:^|[(,\s])(\w+)(?:\s+as\s+\w+)?\s*(?=[,)\n]|$)", re.sub(r"#[^\n]*", "", m[3])): got.append(find((m[2] + "." if m[2] else "") + w, base))
                out |= {x for x in got if x}
        elif os.path.splitext(f)[1].lower() in JS:
            if "_byend" not in self.__dict__:  # aliases such as @/lib/db: the file whose path ends that way, nearest to the one asking
                self._byend = defaultdict(list)
                for x in self.text:
                    if os.path.splitext(x)[1].lower() in JS:
                        q = re.sub(r"(/index)?\.\w+$", "", x)
                        self._byend[q.split("/")[-1]].append((q, x))
            for x in re.findall(r"""(?:from|import|require\()\s*["']([^"'\s]+)["']""", t):
                p = os.path.normpath(os.path.join(here, x)).replace(os.sep, "/") if x.startswith(".") else None
                if p is not None: g = next((q for q in (p, *(re.sub(r"\.[mc]?jsx?$", "", p) + e for e in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".svelte", "/index.ts", "/index.tsx", "/index.js"))) if q in self.text), None)
                else:
                    tail = re.sub(r"^(@|~|#|\$lib|src|app)(?=/)/?|^[~#](?=\w)|\.[mc]?[jt]sx?$|/index$", "", x)
                    if tail == x and re.match(r"[@~#][\w-]+/", x) and "/".join(x.split("/")[:2]) not in self.types().packs: tail = x[1:]  # @server/models
                    alias = tail != x or "/" in x and not x.startswith("@") and x.split("/")[0] not in self.types().packs
                    hit = [(q, y) for q, y in self._byend.get(tail.split("/")[-1], []) if q == tail or q.endswith("/" + tail)] if alias and "/" in tail or tail != x else []
                    g = max(hit, key=lambda h: (len(os.path.commonprefix([h[1], f])), -len(h[1])), default=(0, None))[1]
                if g: out.add(g)
        out.discard(f)
        return out

    def passed_on(self, f):
        """What a file can reach by name: its imports, and what the packages among them hand on from their own files."""
        kept = self.__dict__.setdefault("_passed", {})
        if f not in kept:
            seen, todo = set(), list(self.imported(f))
            while todo:
                x = todo.pop()
                if x in seen: continue
                seen.add(x)
                if x.endswith("/__init__.py") or re.search(r"(^|/)index\.[mc]?[jt]sx?$", x): todo += self.imported(x)
            kept[f] = seen
        return kept[f]

    def loads(self, files):
        """Everything that gets loaded when these files start."""
        k = tuple(sorted(files))
        kept = self.__dict__.setdefault("_loads", {})
        if k not in kept:
            seen, todo = set(files), list(files)
            while todo:
                for g in self.imported(todo.pop()):
                    if g not in seen: seen.add(g); todo.append(g)
            kept[k] = seen
        return kept[k]

    def types(self):
        if getattr(self, "_types", None) is None:
            from resolve import Resolver
            self._types = Resolver(self.text, self.files, lambda f: read(self.root, f))
        return self._types

    def reaches(self, f, g, n):
        """Is it plausible that code in f calls into g? Same folder, an import that names it, or a declared RPC."""
        if n in self.rpc: return os.path.dirname(f) == os.path.dirname(g) or bool(re.search(r"[Cc]lient\w*\(|Stub\(|\.client\b", self.text[f]) and re.search(r"grpc|proto|pb2?\b|_pb|connect|twirp|stub", self.imports.get(f, "")) and re.search(r"grpc|proto|pb2?\b|_pb|connect|twirp|servicer", self.imports.get(g, "")))
        if LANG.get(os.path.splitext(f)[1].lower()) != LANG.get(os.path.splitext(g)[1].lower()): return False
        d = os.path.dirname(g)
        if os.path.dirname(f) == d: return True
        mine = self.imported(f)
        if g in mine: return True
        if f.endswith(".py") and mine: return g in self.passed_on(f)  # Python says exactly what it imports
        x = os.path.splitext(f)[1].lower()
        if x == ".go": return d in self.types().go(f)
        if x == ".rs" and not self.types().crate(f, g, set(re.split(r"\W+", self.imports.get(f, "")))): return False
        if x in JS and (mine or re.search(r"(?m)^\s*(import\b|export\b)|\brequire\(", self.text[f])):  # a JavaScript module says what it uses, too
            return g in self.passed_on(f) or any(g.startswith(p + "/") for p in self.types().packages(f) if p)
        t = self.tokens.get(f)
        if t is None: t = self.tokens[f] = set(re.split(r"[^a-z0-9_-]+", self.imports.get(f, "")))
        words = [os.path.splitext(os.path.basename(g))[0].lower(), d.split("/")[-1].lower()]
        return any(len(w) > 1 and w not in ("src", "app", "lib", "index", "mod", "main") and (w in t or w.replace("-", "_") in t) for w in words)

    def calls(self, f, fn, home=None):
        body = "\n".join(self.text[f].split("\n")[fn["a"] - 1:fn["b"]])
        body = re.sub(r"(?m)^\s*(#|//|\*).*$", "", body)
        out, seen = [], set()
        strict = f.endswith(TYPED)
        for m in re.finditer(r"<([A-Z]\w+)|([\w$]+)\s*(?:<[\w\s,.]*>)?\(|\b(?:Depends|use|add_task|delay)\(\s*(\w+)", body):
            n = norm(m[1] or m[3] or m[2])
            if n in seen or len(n) < 3: continue
            c = self.index().get(n) or []
            if strict:  # Java, Kotlin, C#, Scala: the type of the thing it is called on decides
                if not m[2] or not c: continue
                before = body[max(0, m.start() - 80):m.start()]
                made = re.search(r"\bnew\s+$", before)
                q = re.search(r"([\w)\]>]+)\s*[?!]*\.\s*$", before)
                on = "" if not q else re.search(r"\w*$", q[1])[0] or "?"
                sure, maybe = [], []
                for x in c:
                    if x[1] is fn: continue
                    cls = x[1]["n"].split(".")[0] if "." in x[1]["n"] else None
                    if LANG.get(os.path.splitext(x[0])[1]) not in (LANG.get(os.path.splitext(f)[1]), "java", "kt", "scala") or x[0].endswith(".cs") != f.endswith(".cs"): continue
                    if made: v = cls == m[2] and x[0] in self.types().see(f, cls)
                    elif cls is None: v = x[0] == f or not on and bool(re.search(rf"(?m)^import\s+[\w.]+\.{re.escape(m[2])}\b", self.text[f]))
                    else: v = self.types().typed(f, x[0], cls, on)
                    if v: sure.append(x)
                    elif v is None: maybe.append(x)
                if len(sure) > 1:  # overloads: the one that takes this many arguments
                    given, by = arity(body, m.end()), {}
                    for x in sure:
                        t = "\n".join(self.text[x[0]].split("\n")[x[1]["a"] - 1:x[1]["b"]])
                        q = re.search(rf"\b{re.escape(x[1]['n'].split('.')[-1])}\s*(?:<[^>]*>)?\(", t)
                        far = abs(arity(t, q.end()) - given) if q else 99
                        k = (x[0], x[1]["n"])
                        if k not in by or far < by[k][0]: by[k] = (far, x)
                    sure = [x for _, x in by.values()]
                own = [x for x in sure if x[0] == f]
                pick = own[:1] or sure[:3] or (maybe if len(maybe) == 1 and n not in COMMON else [])
                if pick: seen.add(n); out += pick
                continue
            if len(c) > 80: c = [x for x in c if x[0] == f]
            if m[2] and m.start(2) == body.find(m[2]) and n == norm(fn["n"].split(".")[-1]): continue  # its own name, where it is defined
            c = [x for x in c if x[1] is not fn and self.reaches(f, x[0], n)]
            if m[2] and f.endswith((".py", ".go", ".rs", *JS)):
                before = body[max(0, m.start(2) - 60):m.start(2)].rstrip()
                if not before.endswith((".", ":", "@")) and not m[1]: c = [x for x in c if "." not in x[1]["n"] or norm(x[1]["n"].split(".")[0]) == n]  # nobody calls another class's method by its bare name
                elif f.endswith(".rs") and before.endswith("."): c = [x for x in c if "." in x[1]["n"]]
                elif re.search(r"\bsuper(\([^)]*\))?\s*\.$", before): c = [x for x in c if "." in x[1]["n"] and re.search(rf"\bclass\s+\w+[^\n]*\b{re.escape(x[1]['n'].split('.')[0])}\b", self.text[f])]
            if not c: continue
            same = [x for x in c if x[0] == f]
            near = [x for x in c if home and home(x[0]) == home(f)]
            pick = same or near or c
            if n in self.rpc and not same:  # a declared RPC: prefer the server side, not a test client or a stub
                said, here = m[1] or m[3] or m[2], os.path.dirname(f)
                pick = sorted(c, key=lambda x: (x[1]["n"].split(".")[-1] != said, bool(re.search(r"client|stub|mock", x[0], re.I)), os.path.dirname(x[0]) == here, x[1]["a"] - x[1]["b"]))[:1]
            if len(pick) > (3 if same else 1) or (n in COMMON and not same and not (near and len(near) == 1)): continue
            seen.add(n); out.append(pick[0])
        return out

    def trace(self, ref, depth=5, home=None):
        f, fn = self.find(ref, home)
        out, seen = [], set()

        def go(f, fn, d):
            k = (f, fn["a"])
            if k in seen or len(out) > 80: return
            seen.add(k); out.append((d, f, fn))
            if d < depth:
                for c in self.calls(f, fn, home): go(*c, d + 1)
        go(f, fn, 0)
        return out

    def find(self, ref, home=None):
        """'path/file.py#name', where the path may be shortened from the left and the name may leave out its class."""
        ref = re.sub(r"^[\w-]+:(?=[\w./-]+#)", "", ref)
        f, _, n = ref.partition("#")
        fs = [f] if f in self.fns else [x for x in self.fns if x.endswith("/" + f)]
        hits = [(x, fn) for x in fs for fn in self.fns[x] if fn["n"] == n] or [(x, fn) for x in fs for fn in self.fns[x] if fn["n"].split(".")[-1] == n]
        if not hits:
            near = sorted({fn["n"] for x in fs for fn in self.fns[x]})[:12]
            raise LookupError(f"{ref}: " + (f"no such function. In that file: {', '.join(near)}" if fs else "no such file with functions"))
        if len({h[0] for h in hits}) > 1 and home: hits = [h for h in hits if home(h[0])] or hits  # a copy outside every part is not the one meant
        if len({h[0] for h in hits}) > 1:
            raise LookupError(f"{ref}: matches several files ({', '.join(h[0] for h in hits[:4])}). Give more of the path")
        return hits[0]


def arity(t, i):
    """How many arguments stand between this bracket and the one that closes it."""
    deep, n, some = 0, 0, False
    for c in t[i:i + 4000]:
        if c in "([{": deep += 1
        elif c in ")]}":
            if not deep: break
            deep -= 1
        elif c == "," and not deep: n += 1
        if not c.isspace(): some = True
    return n + some


COMMON = {norm for norm in ("get set add run main init start stop close open read write load save update delete create remove send handle call execute process parse format build render next item items list map filter find push pop clear copy test check name value values keys data index string error log print debug info warn json text file path post put patch fetch query apply then join split replace append insert select count size reset show hide wrap merge sort now len str int new make use exec invoke emit listen connect config setup flatmap foreach reduce includes indexof slice splice concat reverse findindex some every entries catch finally trim match tostring settimeout setinterval preventdefault stoppropagation addeventlistener queryselector getitem setitem").split()}


def norm(n):
    return re.sub(r"[_$#]", "", n).lower()


# ------------------------------------------------------------------ scrubbing

R = re.compile
TOKENS = [  # shapes that are always a credential
    ("private key", R(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S)),
    ("cloud key", R(r"\b(?:AKIA|ASIA|AROA|AIDA)[A-Z0-9]{16}\b|\bAIza[\w-]{30,}|\bya29\.[\w-]{20,}|\bAccountKey=[\w+/=]{40,}|\bSharedAccessKey=[\w+/=]{20,}|[?&]sig=[\w%+/=-]{20,}")),
    ("API key", R(r"\b(?:sk|pk|rk)[-_](?=[\w-]{0,24}\d)[A-Za-z0-9_-]{16,}|\b(?:tvly-|nvapi-|gsk_|pplx-|xai-|r8_|hf_|dop_v1_|sbp_|sb_secret_|sb_publishable_|whsec_|re_|SG\.|key-|ph[cx]_|lsv2_|dckr_pat_|npm_|pypi-|gl(?:pat|rt|dt)-|shp(?:at|ss|ca)_|sq0[a-z]{3}-|EAAC|apify_api_|figd_|PMAK-|NRAK-|dapi|AT[AC]TT|lin_api_|secret_)(?=[\w.-]{0,24}\d)[A-Za-z0-9_.-]{20,}|\b(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{20,}|\bxox[abposr]-[\w-]{10,}|\b\d{8,10}:AA[\w-]{30,}")),
    ("signed token", R(r"\beyJ[\w-]{10,}\.[\w-]{10,}(?:\.[\w-]*)?")),
    ("webhook", R(r"https://(?:hooks\.slack\.com/services|discord(?:app)?\.com/api/webhooks|[\w.-]*webhook\.office\.com)/[^\s\"'`)]+")),
]
SECRETISH = r"(?:pass(?:word|wd|phrase)?|pwd|secret|token|api[-_]?key|access[-_]?key|private[-_]?key|client[-_]?secret|auth[-_]?key|encryption[-_]?key|signing[-_]?key|credentials?|salt|bearer|cookie[-_]?secret|connection[-_]?string|dsn)"
ASSIGNED = R(r"(?i)([\w.-]*" + SECRETISH + r"[\w-]*[\"'\]]?\s*(?::=|=>|[:=])\s*(?:[\w.]+\(\s*)?)([\"'`])(?!\s*[\"'`])([^\"'`\s{}$<>]{6,})\2")
IN_URL = R(r"(\b[a-z][a-z0-9+.-]*://[^:/\s\"'@]+:)([^@/\s\"'${}<>]{3,})@")
PERSONAL = [
    ("email", R(r"\b[\w.+-]+@(?!(?:example|test|localhost|domain|email|yourdomain|company)\.)[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.I), "[email]"),
    ("IP address", R(r"(?<![\w.:-])(?!(?:127|0|255|224|1\.2\.3|192\.0\.2|198\.51\.100|203\.0\.113)\.)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])(?!/\d)"), "[ip]"),
    ("internal address", R(r"(?<=[\"'`/@])(?:[\w-]+\.)+(?:internal|corp|intra|lan|intranet)(?=[:/\"'`\s]|$)|\b[a-z0-9]{16,24}\.supabase\.co\b|\b[\w-]+\.(?:[\w-]+\.)*(?:rds|cache|es|elb|redshift)\.(?:[\w-]+\.)?amazonaws\.com\b|\b[\w-]+\.(?:database|vault|blob|servicebus|redis\.cache|openai)\.(?:azure|windows)\.(?:com|net)\b", re.I), "[internal address]"),
    ("cloud account", R(r"(?<=arn:aws:)([\w-]*:[\w-]*:)\d{12}(?=:)"), r"\1[account]"),
    ("home folder", R(r"(?:[A-Za-z]:\\{1,2}Users\\{1,2}|(?<![\w.)\]}])/Users/|(?<![\w.)\]}])/home/)(?!(?:app|node|user|ubuntu|runner|vscode)\b)[\w.-]+"), "[home]"),
]
FAKE = R(r"(?i)^(?:x{3,}|\*{3,}|changeme|change[-_]me|your[-_].*|my[-_]?(?:secret|password|token)|example.*|placeholder|password|secret|token|test\w*|dummy|none|null|undefined|true|false|required|optional|string|bearer)$")


def secret_assignment(m):
    """Is NAME = "value" really a secret? Names of settings, paths and plain words are not."""
    name, v = m[1].lower(), m[3]
    if FAKE.match(v) or v.startswith(("[removed", "/", "./", "http://localhost", "process.env")) or re.fullmatch(r"[A-Z][A-Z0-9_]+", v): return False
    if re.search(r"pass|pwd|secret|private|credential|connection|dsn|salt", name): return not re.fullmatch(r"[a-z]+(?:[_.-][a-z]+){2,}", v)
    return len(v) >= 12 and bool(re.search(r"\d", v)) and entropy(v) > 2.8


def entropy(s):
    c = Counter(s)
    return -sum(n / len(s) * math.log2(n / len(s)) for n in c.values()) if s else 0


def random_looking(v):
    """A long string in quotes that nobody would type by hand."""
    return len(v) >= 28 and re.search(r"\d", v) and re.search(r"[A-Za-z]", v) and not re.search(r"[\s/\\]{1}.*[\s/\\]", v) and entropy(v) > (3.4 if re.fullmatch(r"[0-9a-fA-F]+", v) else 4.3)


def plural(k, n):
    if n == 1: return k
    a, _, b = re.match(r"(.*?)( (?:from|in) .*)?$", k).groups()[0], "", (re.match(r"(.*?)( (?:from|in) .*)?$", k)[2] or "")
    return {"password or key": "passwords or keys"}.get(a, a + ("es" if a.endswith("s") else "s")) + b


class Scrubber:
    """Blanks secrets and personal data in anything that goes into the page, and remembers what it did."""

    def __init__(self, known=None):
        self.known, self.done = known or {}, Counter()
        self.order = sorted(self.known, key=len, reverse=True)

    def _sub(self, name, pat, new, s):
        s, n = pat.subn(new, s)
        if n: self.done[name] += n
        return s

    def text(self, s, personal=True):
        if not s: return s
        for v in self.order:
            if v in s: self.done["value from a secrets file"] += s.count(v); s = s.replace(v, "[removed]")
        for name, pat in TOKENS: s = self._sub(name, pat, "[removed]", s)

        def assigned(m):
            if not secret_assignment(m): return m[0]
            self.done["password or key in code"] += 1
            return m[1] + m[2] + "[removed]" + m[2]
        s = ASSIGNED.sub(assigned, s)
        s = self._sub("password in an address", IN_URL, r"\1[removed]@", s)

        def rnd(m):
            if not random_looking(m[2]) or m[2].startswith(("http", "sha256", "sha512")): return m[0]
            self.done["random-looking string"] += 1
            return m[1] + "[removed]" + m[1]
        s = re.sub(r"([\"'`])([\w+/=.~-]{28,})\1", rnd, s)
        if personal:
            for name, pat, new in PERSONAL: s = self._sub(name, pat, new, s)
        return s

    def walk(self, x):
        if isinstance(x, str): return self.text(x)
        if isinstance(x, list): return [self.walk(v) for v in x]
        if isinstance(x, dict): return {k: self.walk(v) for k, v in x.items()}
        return x


def known_secrets(root):
    """Values out of .env and similar files, so the page can be checked against the real thing. {value: 'file: NAME'}"""
    out = {}
    for d, ds, fs in os.walk(root):
        ds[:] = [x for x in ds if x not in SKIP_DIRS]
        for f in fs:
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if not SECRET_FILE.search(rel) or SAMPLE.search(f): continue
            try:
                if os.path.getsize(p) > 2_000_000: continue
                t = open(p, encoding="utf-8", errors="replace").read()
            except OSError: continue
            for m in re.finditer(r"""(?m)^[\s,{-]*(?:export\s+)?["']?([\w.:/-]+)["']?\s*[:=]\s*(.+?)\s*,?\s*$""", t):
                k, v = m[1], re.sub(r"\s+#.*$", "", m[2]).strip().strip("\"'")
                if len(v) < 8 or FAKE.match(v) or v.startswith(("${", "{{", "$")): continue
                creds = IN_URL.search(v)
                if creds: out[creds[2]] = f"{rel}: {k}"
                if re.search(SECRETISH + r"|(^|[_-])key$", k, re.I) and not v.isdigit() or random_looking(v): out[v] = f"{rel}: {k}"
    # a password that is an ordinary word ("postgres") can't be searched for without blanking half the page
    return {v: k for v, k in out.items() if len(v) >= 6 and not (re.fullmatch(r"[a-z]+|[A-Z][a-z]+", v) and len(v) < 14)}


def find_leaks(blob, known):
    """What is still in a finished page. Returns (must fix, worth a look), without ever returning the value itself."""
    bad, look = Counter(), Counter()
    for v, where in known.items():
        for form in {v, json.dumps(v)[1:-1], v.replace("/", "\\/"), base64.b64encode(v.encode()).decode().rstrip("=")}:
            if form in blob: bad[f"the real value of {where}"] += blob.count(form); break
    for name, pat in TOKENS:
        n = len([1 for m in pat.finditer(blob) if "[removed]" not in m[0]])
        if n: bad[name] += n
    for q in (blob, blob.replace('\\"', '"')):
        n = len([1 for m in ASSIGNED.finditer(q) if secret_assignment(m)])
        if n: bad["password or key in code"] = max(n, bad["password or key in code"])
    n = len([1 for m in IN_URL.finditer(blob) if m[2] != "[removed]"])
    if n: bad["password in an address"] += n
    lines = re.sub(r"(?<!\\)\\[nt]", " ", blob)  # an escaped line break before @router.get is not an email
    for name, pat, _ in PERSONAL:
        n = len(pat.findall(lines))
        if n: look[name] += n
    return bad, look


# ------------------------------------------------------------------ first draft of the plan

def source_root(names):
    """Drop folders that hold nothing but one other folder (src/main/java/com/acme)."""
    names = [n.split("/") for n in names]
    if not names: return ""
    root = []
    while all(len(n) > len(root) + 1 for n in names) and len({n[len(root)] for n in names}) == 1:
        root.append(names[0][len(root)])
    return "/".join(root)


def box_starts(st, q):
    """Give every box the files it starts in."""
    todo = [(k, n, x) for k, n in q.nodes.items() for x in n.pop("_run", [])]
    for k, n, (img, build, cmd) in todo:
        if build: st.learn(img, *build)
    for k, n, (img, build, cmd) in todo:
        files, folder = st.box(n["n"], img, build, cmd)
        if not files and folder is None and n["kind"] == "service": files, folder, _ = st.byname.get(re.sub(r"[^a-z0-9]", "", n["n"].lower())) or ([], None, "")  # the same box in another setup says it
        if files: n["enter"] = list(dict.fromkeys([*n.get("enter", []), *files]))[:16]
        if folder is not None: n.setdefault("folder", folder)


def units(repo):
    """Folders that are built or deployed on their own."""
    c, own_image = Counter(), set()
    for f in repo.files:
        if UNIT.search(f) and not TEST.search(f):
            c[os.path.dirname(f)] += 1
            if "Dockerfile" in f: own_image.add(os.path.dirname(f))
    has = lambda d: [f for f in repo.fns if d == "" or f.startswith(d + "/")]
    dirs = [d for d in c if has(d) and not re.search(r"(^|/)(\.[\w-]+|examples?|samples?|docs?|benchmarks?|tools?|scripts?|demos?|demo_apps|testing|experimental|third_party|external|playground|templates?)(/|$)", d)]
    keep = []
    for d in sorted(dirs, key=lambda d: -d.count("/") - (d != "")):
        own = [f for f in has(d) if not any(f.startswith(k + "/") for k in keep)]
        if sum(len(repo.fns[f]) for f in own) >= (1 if d in own_image else 2) or (not keep and own): keep.append(d)
    up = lambda d: os.path.dirname(d) if d.split("/")[-1] in ("src", "app", "server", "source", "html", "www", "public", "code") and "/" in d and os.path.dirname(d) not in keep else d
    return sorted({up(k) for k in keep if k})


def slug(s, used):
    b = re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "part"
    k, i = b, 2
    while k in used: k, i = f"{b}{i}", i + 1
    used.add(k)
    return k


def nice(s):
    s = re.sub(r"[_-]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)).strip()
    s = re.sub(r"(?<=[a-z]{3})(service|server|worker|gateway|generator|catalog service)$", r" \1", s)
    if len(s) == 2: s = s.upper()
    s = re.sub(r"\b(api|ui|db|cli|sdk|ai|llm|http|sql|mcp|id|url)\b", lambda m: m[0].upper(), s)
    return (s[:1].upper() + s[1:]) or "Main"


def area(repo, unit, f):
    """The folder of one app that a start file belongs to. None when it belongs to the app as a whole."""
    size = lambda d: repo.size(d) or 1
    root = unit
    while True:
        rest = f[len(root) + 1:] if root else f
        if "/" not in rest:
            stem = re.sub(r"(^main_|_?(main|server_main|app|run|entry(point)?|start)$)", "", os.path.splitext(rest)[0])
            return next((d for d in (f"{root}/{stem}", f"{root}/{stem}_server") if stem and any(x.startswith(d + "/") for x in repo.fns)), None)
        kid = (root + "/" if root else "") + rest.split("/")[0]
        if size(kid) > .4 * size(unit) or kid.split("/")[-1] in ("src", "app", "cmd", "internal", "pkg", "apps", "services"): root = kid
        else: return kid


def by_what_runs(repo, us):
    """A repo with several apps where some are deployed: one building for each thing that runs, and only a few for the rest.
    Returns [(name, folders, district, runs)] or None when the deployment files don't say enough."""
    boxes = {k: v for k, v in repo.running().items() if v[2] not in ("Job", "CronJob") and not re.search(r"(^|[-_])(copy|migrat\w*|backup|init|seed|setup|preflight|test\w*|mock\w*|load\w*gen\w*)([-_]|$)", k)}
    unit = lambda x: max((u for u in us if x == u or x.startswith(u + "/")), key=len, default=None)
    images = {os.path.dirname(f) for f in repo.files if re.search(r"(^|/)Dockerfile[^/]*$", f)}
    live = {}
    for name, (files, folder, _) in boxes.items():
        for x in ([folder] if folder is not None and folder in us else []) or [unit(f) for f in files[:1]] or [unit(folder or "")]:
            if x: live.setdefault(x, []).append((name, files))
    for u in [u for u in live if any(u.startswith(o + "/") for o in live) and u not in images]:  # a package inside a deployed app
        o = max((o for o in live if u.startswith(o + "/")), key=len)
        live[o] += live.pop(u)
    loose = [(k, files) for k, (files, folder, _) in boxes.items() if files and not unit(files[0]) and folder in (None, "")]
    if len({f[0] for _, f in loose}) > 2: live[""] = loose  # one module at the top with several programs in it
    if not live or len(us) < 4 and "" not in live or len(live) > 18: return None
    size = lambda ds: sum(repo.size(d) for d in ds)

    def screens(u):  # a web app is one building: its folders are buttons and forms, not parts of the system
        fs = [f for f in repo.fns if f.startswith(u + "/")]
        return sum(f.endswith((".tsx", ".jsx", ".vue", ".svelte")) for f in fs) > .3 * len(fs)
    big = max((u for u in live if not screens(u)), key=repo.size, default=None)
    flat = lambda t: re.sub(r"[^a-z0-9]|(server|service)$", "", t.lower())
    out = []
    for u, who in sorted(live.items(), key=lambda t: -size([t[0]])):
        places, whole = defaultdict(list), []
        for name, files in who:
            d = area(repo, u, files[0]) if files else None
            (places[d] if d else whole).append((name, files))
        for d, w in list(places.items()):  # cloud/api, cloud/auth, cloud/indexer: programs side by side in one folder
            kids = defaultdict(list)
            for name, files in w: kids[d + "/" + files[0][len(d) + 1:].split("/")[0] if files[0].count("/") > d.count("/") + 1 else d].append((name, files))
            if len(kids) > 2 and d not in kids:
                del places[d]
                places.update(kids)
        solo = {d: w for d, w in places.items() if size([d]) >= 3 and len({flat(n) for n, _ in w}) <= 12} if len(who) > 1 else {}
        g = nice(u.split("/")[-1])
        for d, w in solo.items():
            names = {flat(n): n for n, _ in w}
            start = [f for _, fs in w for f in fs[:1] if not f.startswith(d + "/")]
            out.append((nice(next(iter(names.values()))) if len(names) == 1 else nice(d.split("/")[-1]), [d, *dict.fromkeys(start)], g, True))
        names = {flat(n): n for n, _ in whole}
        main = nice(next(iter(names.values()))) if len(names) == 1 and solo else g
        if u: out.append((main, [u], g if solo else "Services", True))
        else:  # the rest of the top module: its biggest folders
            kids = Counter()
            for f, v in repo.fns.items():
                if any(f == d or f.startswith(d + "/") for x in out for d in x[1]) or unit(f): continue
                q = f.split("/")
                while len(q) > 2 and (q[0].split("/")[-1] in ("src", "internal", "pkg", "lib", "app", "cmd") or repo.size(q[0]) > .4 * repo.size("")) and q[0].count("/") < 2: q = [q[0] + "/" + q[1], *q[2:]]
                if len(q) > 1: kids[q[0]] += len(v)
            for i, (n_, ds, _, r_) in enumerate(out):
                if ds[0] in solo: out[i] = (n_, ds, "Programs", r_)
            for d, _ in [t for t in kids.most_common(30) if not re.search(r"(^|/)(alembic\w*|migrations?|scripts?|lint|utils?|helpers?|generated|testutils?|types|assets|config|errors)$", t[0])][:max(5, 15 - len(out))]: out.append((nice(d.split("/")[-1]), [d], "Shared code", True))
            continue
        taken = [d for x in out for d in x[1]]
        ff = [f for f in repo.fns if f.startswith(u + "/") and not any(f == d or f.startswith(d + "/") for d in taken if d != u)]
        if sum(len(repo.fns[f]) for f in ff) > 1500 and len(live) < 6 and u == big:  # the biggest app: show its main areas
            kids, root = Counter(), u
            for f in ff:
                rest = f[len(u) + 1:].split("/")
                while len(rest) > 2 and size([u + "/" + rest[0]]) > .4 * size([u]) and "/" not in rest[0].replace(u, "", 1)[60:]:
                    if rest[0].count("/") > 3: break
                    rest = [rest[0] + "/" + rest[1], *rest[2:]]
                if len(rest) > 1: kids[u + "/" + rest[0]] += len(repo.fns[f])
            room = max(3, 12 - len(solo) - len(live))
            for d in [d for d, n in kids.most_common(20) if n >= 40 and not re.search(r"(^|/)(alembic\w*|migrations?|scripts?|lint|utils?|helpers?|common|shared\w*|generated|types|assets|configs?|lib|prompts)$", d)][:room]: out.append((nice(d.split("/")[-1]), [d], g, True))
    rest = [u for u in us if u not in live and not any(u.startswith(o + "/") or o.startswith(u + "/") for o in live)]
    rest = [u for u in rest if not any(u != o and u.startswith(o + "/") for o in rest)]
    rest.sort(key=lambda u: -size([u]))
    keep = max(2, min(5, 20 - len(out)))
    for u in rest[:keep]: out.append((nice(u.split("/")[-1]), [u], "Other code", False))
    if len(rest) > keep: out.append(("Smaller parts", rest[keep:], "Other code", False))
    return out


def about(repo):
    """One sentence on what this is, in the project's own words."""
    said = []
    name = re.sub(r"[-_]?(server|main|master|app|monorepo)$", "", repo.root.name, flags=re.I)
    t = next((read(repo.root, f) for f in ("README.md", "readme.md", "Readme.md", "README.rst", "README", "README.txt", "docs/README.md") if f in repo.files), "")
    t = re.sub(r"<!--.*?-->|```.*?```|<[^>]+>|!\[[^\]]*\]\([^)]*\)", " ", t, flags=re.S)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    for para in re.split(r"\n\s*\n|\n(?=[#>*-])", t[:9000]):
        p = " ".join(re.sub(r"[*_`]|^[#>\s]+", "", para).split())
        if para.lstrip().startswith(("#", "|", "[!")) or len(p) < 25 or p.count("http") > 1 or p.endswith(":") or re.search(r"•|trademark|licen[sc]e|copyright|&\w+;.*&\w+;|used in production", p, re.I) or re.match(r"(if|see|to|for|note|when|you can|please|we |this repo)\b", p, re.I): continue
        said.append(re.split(r"(?<=[.!?])\s+(?=[A-Z])", p)[0])
    best = next((x for x in said[:14] if re.search(rf"^\W*(the )?{re.escape(name)}\b.{{0,30}}\bis (an?|the)\b", x, re.I)), None) or next((x for x in said[:14] if re.search(rf"\b{re.escape(name)}\b.{{0,40}}\b(is|are|provides|contains|helps|lets|gives|manages|turns)\b", x, re.I)), None) or next((x for x in said[:4] if len(x) < 260 and not re.search(r"^(note|warning|important|see|this repo(sitory)? contains the source|if you)\b|looking for|star us", x, re.I)), "")
    if not best:
        for f, pat in (("package.json", r'"description"\s*:\s*"([^"]{12,})"'), ("pyproject.toml", r'(?m)^description\s*=\s*"([^"]{12,})"'), ("Cargo.toml", r'(?m)^description\s*=\s*"([^"]{12,})"')):
            m = re.search(pat, read(repo.root, f)) if f in repo.files else None
            if m: best = m[1]; break
    return best if len(best) <= 170 else best[:165].rsplit(" ", 1)[0] + "…"


def draft(repo):
    used, parts, notes = set(), [], []
    us = units(repo)
    live = by_what_runs(repo, us)
    while len(us) > 20 and not live:  # a monorepo of small packages: draw their shared folder instead
        up = Counter(os.path.dirname(d) for d in us if os.path.dirname(d))
        if not up or up.most_common(1)[0][1] < 2: break
        d = max(up, key=lambda k: (up[k], k.count("/")))
        us = sorted({x for x in us if not x.startswith(d + "/")} | {d})
    facts, envlinks, conf = repo.facts()
    if sum(not SIDE.search(x["from"].rsplit(":", 1)[0]) for x in facts) > 2: facts = [x for x in facts if not SIDE.search(x["from"].rsplit(":", 1)[0])]
    mine = lambda d: [f for f in repo.fns if f.startswith(d + "/")]
    rest = [f for f in repo.fns if not any(f.startswith(d + "/") for d in us)]
    split = len(us) < 4
    bases = [d.split("/")[-1] for d in us]
    pre = os.path.commonprefix(bases) if len(bases) > 2 else ""
    pre = pre[:max(pre.rfind("-"), pre.rfind("_")) + 1]
    side = re.compile(r"^(examples?|samples?|docs?|benchmarks?|scripts?|tools?|demos?|hack|\.\w+)/")
    if any(not side.match(f) for f in rest) or us: rest = [f for f in rest if not side.match(f)]
    if live:
        split = False
        twice = Counter(name for name, *_ in live)
        live = [(nice(" ".join(ds[0].split("/")[-2:])) if twice[name] > 1 and "/" in ds[0] else name, ds, g, r_) for name, ds, g, r_ in live]
        for name, ds, g, _ in live: parts.append({"id": slug(name, used), "name": name, "kind": "service", "group": g, "role": "", "src": ds})
    elif not split:
        for d in us: parts.append({"id": slug(d.split("/")[-1][len(pre):], used), "name": nice(d.split("/")[-1][len(pre):]), "kind": "service", "group": "Services", "role": "", "src": [d]})
        if sum(len(repo.fns[f]) for f in rest) >= 3 and rest:
            for t, n in Counter(f.split("/")[0] for f in rest if "/" in f).most_common(3): parts.append({"id": slug(t, used), "name": nice(t), "kind": "service", "group": "Other code", "role": "", "src": [t]})
    else:
        # one or a few apps: the buildings are the main folders inside them
        groups = [(d, mine(d)) for d in us] + ([("", rest)] if rest else [])
        for d, fs in groups:
            g = nice(d.split("/")[-1]) if d else "Code"
            work = [(source_root(fs) or d, fs)]
            for _ in range(12):  # open up the biggest folder until there are enough buildings
                if len(work) >= max(4, 16 // len(groups)): break
                work.sort(key=lambda w: -sum(len(repo.fns[f]) for f in w[1]))
                for i, (r, ff) in enumerate(work):
                    kids, r = defaultdict(list), source_root(ff) or r
                    for f in ff: kids[f[len(r) + 1 if r else 0:].split("/")[0] if "/" in f[len(r) + 1 if r else 0:] else ""].append(f)
                    if len(kids) > 1 and (sum(len(repo.fns[f]) for f in ff) > 25 or len(work) == 1):
                        work[i:i + 1] = [((r + "/" if r else "") + k if k else r, v) for k, v in kids.items()]
                        break
                else: break
            if len(work) == 1 and len(work[0][1]) > 1 and len(groups) == 1:  # a flat library: a building per file
                work = [(f, [f]) for f in sorted(work[0][1], key=lambda f: -len(repo.fns[f]))[:24]]
            taken = {r for r, _ in work}
            for r, ff in sorted(work):
                nm = os.path.splitext(r.split("/")[-1])[0] if r else "main"
                loose = any(x != r and x.startswith(r + "/") for x in taken if r) or r == ""
                parts.append({"id": slug(nm, used), "name": nice(nm), "kind": "service", "group": g, "role": "", "src": sorted(ff) if loose else [r]})
    code = [p for p in parts if p["kind"] == "service"]
    if not live and len(code) > 20:  # more than anyone can take in: the biggest stay, the rest share one building
        size = lambda p: sum(repo.size(x) for x in p["src"])
        small = sorted(code, key=lambda p: -size(p))[17:]
        parts = [p for p in parts if p not in small] + [{"id": slug("smaller_parts", used), "name": "Smaller parts", "kind": "service", "group": "Other code", "role": "", "src": sorted({x for p in small for x in p["src"]})}]
    twice = Counter(p["name"] for p in parts)
    for p in parts:
        if twice[p["name"]] > 1 and p["src"] and "/" in p["src"][0]: p["name"] = nice(" ".join(p["src"][0].split("/")[-2:]))
    for p in parts:  # a folder that only sets up a database is the database
        if re.search(r"(^|\W)(DB|database|postgres|mysql|redis|mongo)$", p["name"], re.I) and sum(len(repo.fns[f]) for f in repo.fns if any(f.startswith(x + "/") for x in p["src"])) < 8:
            p.update(kind="data", group="Data", tables=[x for x in p["src"]])
    total = sum(map(len, repo.fns.values())) or 1
    if not split and not live and len(parts) < 12:
        size = lambda p: sum(len(v) for f, v in repo.fns.items() if any(f.startswith(x + "/") for x in p["src"]) and not any(f.startswith(x + "/") for q in parts if q is not p for x in q["src"] if x.startswith(p["src"][0] + "/")))
        big = max(parts, key=size)
        if size(big) > max(200, total * .45):  # one app dwarfs the rest: show its main areas
            root = big["src"][0]
            ff = [f for f in repo.fns if f.startswith(root + "/") and not any(f.startswith(x + "/") for q in parts if q is not big for x in q["src"])]
            root = source_root(ff) or root
            kids = Counter()
            for f in ff: kids[f[len(root) + 1:].split("/")[0] if "/" in f[len(root) + 1:] else ""] += len(repo.fns[f])
            top = [k for k, n in kids.most_common(12) if k and n > size(big) * .02]
            if len(top) > 2:
                big["group"] = big["name"]
                big["name"] += " core"
                for k in top: parts.append({"id": slug(k, used), "name": nice(k), "kind": "service", "group": big["group"], "role": "", "src": [root + "/" + k]})
    # machines
    by = {re.sub(r"[^a-z0-9]", "", p["name"].lower()): p for p in parts}
    for p in parts:
        for s in p["src"]: by.setdefault(re.sub(r"[^a-z0-9]", "", s.split("/")[-1].lower()), p)
    alias = {}
    for x in facts:
        if x["kind"] not in ("compose service", "Deployment", "StatefulSet", "DaemonSet", "Rollout"): continue
        key = re.sub(r"[^a-z0-9]", "", x["name"].lower())
        p = by.get(key) or next((q for k, q in sorted(by.items(), key=lambda t: -len(t[0])) if len(k) > 3 and k in key or len(key) > 3 and k.endswith(key)), None)
        img = next(((k, n) for pat, k, n in IMAGE if re.search(pat, (x.get("image") or "") + " " + x["name"], re.I)), None)
        if img and (not p or not x.get("build")):
            q = next((q for q in parts if q["name"] == img[1]), None)
            if not q:
                q = {"id": slug(img[1], used), "name": img[1], "kind": img[0], "group": "Data" if img[0] == "data" else "Way in", "role": "", "src": []}
                parts.append(q)
            p = q
        if live and x["name"] in repo.running():  # the code it starts says more than its name
            f = next(iter(repo.running()[x["name"]][0]), None) or (repo.running()[x["name"]][1] or "") + "/"
            p = max((q for q in parts if any(f == s or f.startswith(s + "/") for s in q["src"])), key=lambda q: max(len(s) for s in q["src"] if f == s or f.startswith(s + "/")), default=p)
        if not p: continue
        alias[x["name"]] = p["id"]
        if (x.get("cpu") or x.get("replicas") and x["kind"] != "compose service") and "run" not in p:
            p["run"] = {"copies": x.get("replicas") or 1, "cpu": x.get("cpu") or 0, "gb": x.get("gb") or 0, "gpu": x.get("gpu", 0), "from": x["from"]}
    num = lambda v: int(v) if str(v or "").isdigit() else None
    for x in facts:  # an autoscaler sets a range, not a number
        p = next((q for q in parts if q["id"] == alias.get(x["name"])), None) if x["kind"] == "autoscaler" and not x.get("off") and not SIDE.search(x["from"].rsplit(":", 1)[0]) else None
        if p and p.get("run") and num(x.get("max")): p["run"].update(copies=num(x.get("min")) or 1, max=num(x["max"]), scale=x["from"])
    # what it depends on
    links = set()
    owner = lambda f: next((p for p in sorted(parts, key=lambda p: -max((len(s) for s in p["src"]), default=0)) if any(f == s or f.startswith(s + "/") for s in p["src"])), None)
    seen_home, uses_dep = {}, {}

    def home(f):
        if f not in seen_home: seen_home[f] = (owner(f) or {}).get("id")
        return seen_home[f]

    def importers(pat):
        if pat not in uses_dep:
            q = re.compile(pat.replace('"pg"', "'pg'|\"pg\"").replace("-", "[-_]"), re.I)
            uses_dep[pat] = [x for x, t in repo.imports.items() if q.search(t) and not PICTURES.search(x) and any(q.search(ln) and not OWN_IMPORT.search(ln) for ln in t.split("\n"))]
        return uses_dep[pat]
    for f in repo.files:
        if not MANIFEST.search(f): continue
        t = re.sub(r"(?i)[\"']?(name|description)[\"']?\s*[:=].*", "", read(repo.root, f))
        for pat, kind, nm in DEPS:
            if not re.search(pat, t, re.I): continue
            q = next((q for q in parts if q["name"] == nm), None)
            if not q:
                q = {"id": slug(nm, used), "name": nm, "kind": kind, "group": "Data" if kind == "data" else "", "role": "", "src": []}
                parts.append(q)
            d = os.path.dirname(f)
            who = {home(x) for x in importers(pat) if (d == "" or x.startswith(d + "/")) and home(x)}
            links |= {(w, q["id"]) for w in who}
    # who calls whom
    n = 0
    for f, fs in repo.fns.items():
        a = home(f)
        if not a: continue
        for fn in fs:
            n += 1
            if n > 20000: break
            for g, _ in repo.calls(f, fn, home):
                b = home(g)
                if b and b != a: links.add((a, b))
    links |= {(alias[a], alias[b]) for a, b, _ in envlinks if a in alias and b in alias and alias[a] != alias[b]}
    links |= set(config_links(repo, conf, home, alias.get))
    for x in facts:
        for y in x.get("needs", []):
            if x["name"] in alias and y in alias and alias[x["name"]] != alias[y] and next((p["kind"] for p in parts if p["id"] == alias[y]), "") == "data": links.add((alias[x["name"]], alias[y]))
        if x["kind"] == "load balancer":
            tg = [alias[t] for t in x["targets"] if t in alias]
            if tg and not any(p["kind"] == "gate" for p in parts):
                parts.append({"id": slug("lb", used), "name": "Load balancer", "sub": "public", "kind": "gate", "group": "Way in", "role": "Shares requests out between the running copies.", "src": [], "dir": x["from"]})
            if tg: links |= {(next(p["id"] for p in parts if p["kind"] == "gate"), t) for t in tg}
    web = [r for r in repo.routes if r[0] not in ("COMMAND", "TASK") and not re.search(r"/?(health\w*|healthz|metrics|ping|livez?|liveness\w*|ready\w*|readiness\w*|\w*probe|actuator\S*|version|status|debug\S*)/?$", r[1] or "x", re.I)]
    if repo.routes:
        u = {"id": slug("user", used), "name": "Browser" if web else "Terminal", "kind": "user", "group": "Way in", "role": "Where the person is.", "src": []}
        parts.insert(0, u)
        gate = next((p["id"] for p in parts if p["kind"] == "gate"), None)
        if gate:
            links |= {(u["id"], gate)}
            if not any(a == gate for a, _ in links): links |= {(gate, home(r[2])) for r in web if home(r[2])}
        else: links |= {(u["id"], home(r[2])) for r in (web or repo.routes) if home(r[2]) and (r[0] != "TASK")}
    pg = next((p for p in parts if p["kind"] == "data" and p["name"] in ("Postgres", "MySQL", "SQLite", "MongoDB")), None)
    if repo.tables:
        if not pg:
            pg = {"id": slug("database", used), "name": "Database", "kind": "data", "group": "Data", "role": "", "src": []}
            parts.append(pg)
        pg["tables"] = True
    ai = [p for p in parts if p["kind"] == "outside" and re.search(r"^(OpenAI|Cohere|Anthropic|Model|Google AI|Gemini|Mistral|Azure OpenAI|Hugging Face|Bedrock|Groq|Replicate)\b", p["name"])]
    if len(ai) > 2:  # one box for the many makers of models
        one = next((p for p in ai if p["name"] == "Model APIs"), ai[0])
        one["name"], one["role"] = "Model APIs", "Outside AI models: " + ", ".join(sorted(re.sub(r" (API|AI)s?$", "", p["name"]) for p in ai if p["name"] != "Model APIs")) + "."
        gone = {p["id"] for p in ai if p is not one}
        links = {(one["id"] if a in gone else a, one["id"] if b in gone else b) for a, b in links}
        parts = [p for p in parts if p["id"] not in gone]
    if len(parts) > 24:  # monitoring and stores that aren't deployed can wait until someone asks
        real = {alias[x["name"]] for x in facts if x["name"] in alias}
        gone = {p["id"] for p in parts if p["name"] in ("Sentry", "LLM tracing", "Datadog", "PostHog", "Segment", "Email", "Telemetry") and p["kind"] == "outside" or p["kind"] == "data" and p["name"] in ("SQLite", "Job queue") and p["id"] not in real and sum(q["kind"] == "data" for q in parts) > 2}
        links, parts = {(a, b) for a, b in links if a not in gone and b not in gone}, [p for p in parts if p["id"] not in gone]
    used_now = {x for l in links for x in l}
    idle = [p["name"] for p in parts if p["kind"] in ("data", "outside") and p["id"] not in used_now and "run" not in p and not p.get("tables")]
    parts = [p for p in parts if not (p["name"] in idle and p["kind"] in ("data", "outside"))]
    if idle: repo.idle = idle
    return {"title": nice(repo.root.name), "about": about(repo), "parts": parts, "links": sorted(f"{a}>{b}" for a, b in links if a and b and a != b), "journeys": [], "notes": notes}, facts, envlinks


# ------------------------------------------------------------------ layout

def layout(parts, links, weight):
    """Put parts on a grid so calls are short and mostly run left to right, and groups stay together."""
    ids = [p["id"] for p in parts]
    fixed = {p["id"]: tuple(p["at"]) for p in parts if p.get("at")}
    if len(fixed) == len(ids): return fixed
    n = len(ids)
    cols = max(3, round(math.sqrt(n * 1.75)))
    rows = max(2, math.ceil(n * 1.22 / cols))
    grp = {p["id"]: p.get("group") or "" for p in parts if p["kind"] != "outside"}
    kind = {p["id"]: p["kind"] for p in parts}
    L = [(a, b, 1 + min(4, weight.get(f"{a}>{b}", 0)) * .5) for a, b in links]
    members = defaultdict(list)
    for k, g in grp.items():
        if g: members[g].append(k)
    cells = [(x, y) for x in range(cols) for y in range(rows)]
    fan = Counter(x for a, b, _ in L for x in (a, b))

    def cost(at):
        c = 0.0
        for a, b, w in L:
            (ax, ay), (bx, by) = at[a], at[b]
            d = abs(ax - bx) + abs(ay - by)
            c += w * (d - 1) + (w * 1.1 if bx < ax else w * .35 if bx == ax else 0)
        for g, m in members.items():
            if len(m) < 2: continue
            xs, ys = [at[k][0] for k in m], [at[k][1] for k in m]
            w, h = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            c += 1.3 * max(0, w * h - len(m)) + .5 * (w + h)
            c += sum(3.0 for k in m if not any(j != k and abs(at[j][0] - at[k][0]) + abs(at[j][1] - at[k][1]) == 1 for j in m))
        for k in ids:
            x, y = at[k]
            if kind[k] == "user": c += 6 * x + abs(y - (rows - 1) / 2)
            elif kind[k] == "outside": c += .6 * min(cols - 1 - x, y, rows - 1 - y)
            c += .04 * (x + abs(y - (rows - 1) / 2)) * (1 + fan[k] * .1)
        return c
    best, bc = None, 9e9
    for seed in range(3):
        rnd = random.Random(seed + 7)
        free = [c for c in cells if c not in fixed.values()]
        order = [k for k in ids if k not in fixed]
        at = dict(fixed)
        rnd.shuffle(free)
        for k in order: at[k] = free.pop()
        cur, steps = cost(at), min(16000, 2500 + 450 * n)
        for i in range(steps):
            t = 3.2 * (1 - i / steps) ** 2 + .01
            a = rnd.choice(order)
            if free and rnd.random() < .4:
                j = rnd.randrange(len(free)); old = at[a]; at[a], free[j] = free[j], old
                undo = ("free", a, j)
            else:
                b = rnd.choice(order); at[a], at[b] = at[b], at[a]
                undo = ("swap", a, b)
            new = cost(at)
            if new <= cur or rnd.random() < math.exp((cur - new) / t): cur = new
            elif undo[0] == "free": at[a], free[undo[2]] = free[undo[2]], at[a]
            else: at[a], at[undo[2]] = at[undo[2]], at[a]
        if cur < bc: best, bc = dict(at), cur
    mx, my = min(x for x, _ in best.values()), min(y for _, y in best.values())
    return {k: (x - mx, y - my) for k, (x, y) in best.items()}


# ------------------------------------------------------------------ build

MAX_FLOORS, MAX_ROOMS = 8, 12


def shows(repo, v, *sides):
    """Does this line of the repo really say what it is cited for? 'file:line' has to name one of the two sides near that line.
    When it uses other words, 'file:line some text' says which words to look for."""
    m = re.fullmatch(r"(\S+?)(?::(\d+))?(?:\s+(.+))?", str(v).strip())
    if not m or SECRET_FILE.search(m[1]) or not (repo.root / m[1]).is_file(): return False
    ls = read(repo.root, m[1]).split("\n")
    if m[2] and int(m[2]) > len(ls): return False
    near = "\n".join(ls[max(0, int(m[2]) - 6):int(m[2]) + 5] if m[2] else ls[:400])
    if m[3]: return re.sub(r"\s+", "", m[3]).lower() in re.sub(r"\s+", "", near).lower()
    flat = lambda t: re.sub(r"[^a-z0-9]", "", str(t).lower())
    near = flat(near)
    for q in sides:
        if not q: continue
        what = f"{q.get('name', '')} {q.get('id', '')}"
        ws = [what, q.get("name", ""), q.get("id", "")] + re.findall(r"[A-Za-z][\w-]{3,}", what) + [x.split("/")[-1].split(".")[0] for x in q.get("src") or []]
        if any(len(flat(w)) > 2 and flat(w) not in GENERIC and flat(w) in near for w in ws): return True
        if any(re.search(p, what, re.I) and re.search(p.replace('"', ""), "\n".join(ls[max(0, int(m[2] or 1) - 6):int(m[2] or 1) + 5]), re.I) for p, _, nm in DEPS): return True
    return False


def evidence(repo, parts, links, home, given):
    """For each connection, the first place in the repo that shows it. {"a>b": [kind, "file:line"]}. Missing means nobody has shown it."""
    out, by = {}, {p["id"]: p for p in parts}
    want = {f"{a}>{b}" for a, b in links}
    for k, v in (given or {}).items():
        if k in want and shows(repo, v, by.get(k.split(">")[1]), by.get(k.split(">")[0])): out[k] = ["checked", str(v).split(" ")[0]]
    mine = defaultdict(list)
    for f in repo.text: mine[home(f)].append(f)
    # addresses in deployment files
    flat = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
    label = lambda q: {flat(x) for x in [q["id"], q.get("name", "")] + [y.split("/")[-1] for y in q.get("src") or []] if len(flat(x)) > 2}
    names = {q["id"]: label(q) for q in parts}
    find = lambda svc: next((i for i, l in names.items() if flat(svc) in l), None) or next((i for i, l in names.items() if any(len(x) > 3 and (x in flat(svc) or flat(svc) in x) for x in l)), None)
    facts, env, conf = repo.facts()
    for (a, b), src in config_links(repo, conf, home, find).items():
        k = f"{a}>{b}"
        if k in want and out.get(k, [""])[0] != "checked" and k not in out: out[k] = ["config", src]
    for a, b, src in env:
        k = f"{find(a)}>{find(b)}"
        if k in want and k not in out: out[k] = ["config", src]
    for x in facts:
        if x["kind"] == "load balancer":
            for t in x["targets"]:
                for q in parts:
                    k = f"{q['id']}>{find(t)}"
                    if q["kind"] == "gate" and k in want and k not in out: out[k] = ["config", x["from"]]
        for t in x.get("needs", []):
            k = f"{find(x['name'])}>{find(t)}"
            if k in want and k not in out and by[k.split(">")[1]]["kind"] == "data": out[k] = ["config", x["from"]]  # waiting for a database is using it; waiting for another service may only be start order
    n = 0
    for f, fs in repo.fns.items():
        a = home(f)
        if not a: continue
        for fn in fs:
            n += 1
            if n > 40000: break
            for g, gn in repo.calls(f, fn, home):
                if (g, gn["a"]) != (f, fn["a"]): repo.__dict__.setdefault("callers", defaultdict(list))[(g, gn["a"])].append((f, fn))
                k = f"{a}>{home(g)}"
                if k in want and k not in out:
                    nm = gn["n"].split(".")[-1]
                    ls = repo.text[f].split("\n")
                    inside = range(fn["a"] - 1, min(fn["b"], len(ls)))
                    called = re.compile(rf"(?<![\w$]){re.escape(nm)}\s*[(<!]")
                    at = next((i + 1 for i in inside if called.search(ls[i]) and i + 1 != fn["a"]), None) or next((i + 1 for i in inside if nm.lower() in ls[i].lower() and i + 1 != fn["a"]), fn["a"])
                    out[k] = ["call", f"{f}:{at}"]
    # code on one side that imports the other side's files, or uses its types, is proof as well
    need = defaultdict(set)
    for k in want - set(out):
        a, b = k.split(">", 1)
        if by.get(a, {}).get("src") and by.get(b, {}).get("src"): need[a].add(b)
    if need:
        T = repo.types()
        for a, bs in need.items():
            for f in mine[a]:
                left = {b for b in bs if f"{a}>{b}" not in out}
                if not left: break
                hits = {}
                if f.endswith(TYPED):
                    for w in T.tokens(f):
                        if w in T.where and len(w) > 3:
                            for g in T.see(f, w):
                                if home(g) in left: hits.setdefault(home(g), rf"\b{w}\b")
                elif f.endswith(".go"):
                    for d in T.go(f):
                        g = next((x for x in repo.fns if os.path.dirname(x) == d), None)
                        if g and home(g) in left: hits.setdefault(home(g), re.escape("/" + d.split("/")[-1]) + r"\"")
                else:
                    for g in repo.imported(f):
                        if home(g) in left: hits.setdefault(home(g), r"(import|from|require|include)\b.*" + re.escape(re.sub(r"(/__init__|/index)?\.\w+$", "", g).split("/")[-1]))
                for b, pat in hits.items():
                    n = next((i for i, ln in enumerate(repo.text[f].split("\n"), 1) if re.search(pat, ln) and not re.match(r"\s*(//|#|\*)", ln)), 0)
                    if n: out[f"{a}>{b}"] = ["import", f"{f}:{n}"]
    # otherwise: does the code on one side name the other side at all?

    def says(who, about):
        q = by[about]
        what = f"{q.get('name', '')} {about} {q.get('role', '')}"
        pats = [q["match"]] if q.get("match") else [re.sub(r"-", "[-_]", p) for p, _, nm in DEPS if re.search(p, what, re.I) or nm.lower() in what.lower()]
        if not q.get("match"): pats += [re.escape(w) for w in re.findall(r"[A-Za-z][\w-]{3,}", f"{q.get('name', '')} {about} " + " ".join(x.split("/")[-1].split(".")[0] for x in q.get("src") or [])) if w.lower() not in GENERIC]
        if not pats: return None
        rx = re.compile("|".join(f"(?:{p})" for p in pats), re.I)
        lib = re.compile("|".join(f"(?:{p})" for p in pats[:1 if q.get("match") else sum(1 for p, _, nm in DEPS if re.search(p, what, re.I) or nm.lower() in what.lower())]) or r"(?!)", re.I)
        best, out_there = None, q["kind"] == "outside"  # an icon with a company's name is no proof of a call
        for f in sorted(mine.get(who, []), key=lambda f: bool(re.search(r"(^|/)(alembic\w*|migrations?|examples?|scripts?|versions)/", f))):  # history and samples are the last place to look
            if not rx.search(repo.text[f]) or out_there and PICTURES.search(f): continue
            for i, ln in enumerate(repo.text[f].split("\n"), 1):
                if rx.search(ln) and not re.match(r"\s*(#|//|\*|/\*)", ln) and not (out_there and OWN_IMPORT.search(ln)):
                    if out_there and re.search(r"[\"'`]\s*https?://[\w.-]*(?:" + "|".join(re.escape(w) for w in re.findall(r"[A-Za-z]{4,}", q.get("name", "")) if w.lower() not in GENERIC or w == q.get("name")) + r")", ln, re.I) and re.findall(r"[A-Za-z]{4,}", q.get("name", "")) and not PICTURES.search(f): return ["import", f"{f}:{i}"]
                    if f.endswith(".go") and re.match(r'\s*(?:[\w.]+\s+)?"[\w.-]+(/[\w.-]+)+"\s*$', ln) and (lib.search(ln) or q["kind"] == "data" and re.search(r"lib/pq|jackc/pgx", ln) and "postgres" in what.lower()): return ["import", f"{f}:{i}"]
                    sdk = lib.search(ln) and not OWN_IMPORT.search(ln) and not PICTURES.search(f) and (re.search(r"^\s*(import|use|using|#include)\b|require\(|\bfrom\s+[\"']|^\s*from\s+\w", ln) and not re.search(r"""["'][^"']*(icons?|svg|logos?|flags)\b[^"']*["']""", ln) and not re.search(r"""["'](\.|@/|~/|@(app|shared|core|home|modules?|components?|env)/)""", ln) or re.search(r"\b(new\s+\w*|\w*([cC]lient|[cC]onnect|[dD]ial|[oO]pen|[pP]roducer|[cC]onsumer|[wW]riter|[rR]eader|[eE]ngine))\s*\(", ln))
                    if sdk: return ["import", f"{f}:{i}"]
                    best = best or ["mention", f"{f}:{i}"]
        return best
    for a, b in links:
        k = f"{a}>{b}"
        if k in out or a not in by or b not in by: continue
        ka, kb = by[a]["kind"], by[b]["kind"]
        if ka == "user" or ka == "gate":
            hit = next((f"{f}:{no}" for _, _, f, no, _ in repo.routes if home(f) == b), None) or next((f"{f}:1" for f in sorted(mine.get(b, [])) if f.endswith((".tsx", ".jsx", ".vue", ".svelte", ".html"))), None) or next((f"{f}:{fn['a']}" for f in sorted(mine.get(b, [])) for fn in repo.fns.get(f, []) if fn["n"] == "main"), None)
            if hit: out[k] = ["entry", hit]
            elif re.fullmatch(r"[^\s:]+:\d+", by[b].get("dir") or "") and (repo.root / by[b]["dir"].rsplit(":", 1)[0]).is_file(): out[k] = ["config", by[b]["dir"]]
            continue
        hit = says(a, b) or (says(b, a) if ka in ("data", "outside") else None) or next((["mention", x["from"]] for x in facts for t in x.get("needs", []) if find(x["name"]) == a and find(t) == b), None)  # one waits for the other
        if hit: out[k] = hit  # "mention" is a matching name and nothing more: drawn like a guess
    return out


def deployed(repo, parts, home, facts, envlinks, opt=None):
    """The wiring: every way this repo deploys itself, and which building each box belongs to. See wiring.py."""
    import wiring
    opt = opt or {}
    h, use = repo.deploy(), tuple(opt.get("use") or ())
    runs_what = repo.running(use)
    flat = lambda t: re.sub(r"[^a-z0-9]", "", str(t).lower())
    label = {}
    for q in parts:
        for x in [q["id"], q.get("name", "")] + [y.split("/")[-1] for y in q.get("src") or []]: label.setdefault(flat(x), q["id"])

    def part(name):
        """The part with this name, give or take a word such as "service". Anything looser sends people to the wrong building."""
        k = flat(name)
        if k in label: return label[k]
        core = lambda t: re.sub(r"(service|server|svc|app|api|container|deployment)$", "", t)
        got = {i for l, i in label.items() if len(core(l)) > 2 and core(l) not in GENERIC and core(l) == core(k)}
        if len(got) == 1: return got.pop()
        for j, c in enumerate(str(name)):  # shop-cart in a repo called shop
            if c in "-_/" and flat(name[:j]) in flat(repo.root.name) and len(name) - j > 3: return part(name[j + 1:])
        return None
    folders = {}
    for q in parts:
        for x in q.get("src") or []: folders.setdefault(x.rstrip("/"), q["id"])

    exact = {flat(x): q["id"] for q in parts for x in (q.get("name", ""), q["id"]) if q["kind"] != "user"}

    def owner(name, files=None, folder=None, prod="", data=False):
        """The building of a box: the code it starts, then the folder it is built from, and only then its name."""
        if flat(name) in exact: return exact[flat(name)]
        if data: return next((q["id"] for q in parts if q["kind"] == "data" and (flat(prod) and flat(prod) in (flat(q["id"]), flat(q.get("name", ""))) or flat(name) in (flat(q["id"]), flat(q.get("name", ""))) or re.sub(r"\d+$", "", flat(name)) == flat(q.get("name", "")))), None)
        if files is None: files, folder, _ = runs_what.get(name) or runs_what.get(short.get(name)) or ([], None, "")
        i = next((home(f) for f in files or [] if home(f)), None)
        while not i and folder:
            i = folders.get(folder)
            if not i:
                inside = Counter(home(f) for f in repo.text if f.startswith(folder + "/")) if folder else Counter()
                i = max((k for k in inside if k), key=lambda k: inside[k], default=None)
            break
        return i or part(name) or (part(prod) if prod else None)
    short = {}
    for x in runs_what:
        for i, c in enumerate(x):
            if c in "-_/": short.setdefault(x[i + 1:], x)
    texts = {}

    def whole(name, i):
        """The app a box is built from: its whole folder, not only the building."""
        files, folder, _ = runs_what.get(name) or runs_what.get(short.get(name)) or ([], None, "")
        if folder is None and files:
            d = os.path.dirname(files[0])
            while d and not any(os.path.dirname(x) == d for x in h.starts.docker): d = os.path.dirname(d)
            folder = d
        return folder or None

    def reads(name, key):
        """Does the code behind this workload read the setting? "own" when its own building does, "app" when the rest of its app does. None when we can't tell whose code it runs."""
        i = owner(name) or next((owner(name[j + 1:]) for j, c in enumerate(name) if c == "-" and name[j + 1:] in runs_what), None)  # Kubernetes names are longer than the ones people see
        q = next((q for q in parts if q["id"] == i and q.get("src")), None)
        if not q: return None
        if i not in texts:
            conf = [f for f in repo.files if f.endswith((".properties", ".yml", ".yaml", ".toml", ".conf", ".ini")) and any(f.startswith(x.rstrip("/") + "/") for x in q["src"]) and not re.search(r"k8s|kubernetes|manifests|helm|chart", f) and not SECRET_FILE.search(f)]
            texts[i] = set(re.findall(r"[A-Z][A-Z0-9_]{2,}|[a-z][a-z0-9]*(?:_[a-z0-9]+)+", "\n".join([t for f, t in repo.text.items() if home(f) == i] + [read(repo.root, f)[:200000] for f in conf[:20]])))
            if any("springframework" in repo.text[f] for f in repo.text if home(f) == i): texts[i].add("SPRING")
        low = key.lower()
        own = key in texts[i] or low in texts[i] or low.count("_") > 1 and low.split("_", 1)[1] in texts[i] or key.startswith("SPRING_") and "SPRING" in texts[i]
        name = name if name in runs_what else next((name[j + 1:] for j, c in enumerate(name) if c == "-" and name[j + 1:] in runs_what), name)
        files = [f for f in (runs_what.get(name) or runs_what.get(short.get(name)) or ([],))[0] if f.endswith(".py")]
        w = tuple(files) or whole(name, i)
        if own and not files: return "own"
        if not w: return False
        if w not in texts: texts[w] = set(re.findall(r"[A-Z][A-Z0-9_]{2,}", "\n".join(repo.text.get(f, "") for f in (repo.loads(files) if files else [f for f in repo.text if f.startswith(w + "/")]))))
        return ("own" if own else "app") if key in texts[w] else False
    out = wiring.setups(h, reads, use)
    for q in out: box_starts(h.starts, q)
    errs = []
    for x in opt.get("add") or []:  # what no reader here understands (CDK, Pulumi, a wiki page): written into the plan by hand
        t = next((q for q in out if q.name == x.get("name")), None) or wiring.Setup(x.get("name") or "Deployment", x.get("where") or "", x.get("word") or "copy")
        if t not in out: out.insert(0, t)
        by = {flat(n["n"]): k for k, n in t.nodes.items()}
        for b in x.get("boxes") or []:
            run = b.get("run") or {}
            v = [int(run.get("copies") or 1), run.get("cpu") or 0, run.get("gb") or 0, int(run.get("gpu") or 0), int(run.get("max") or 0)] if run else None
            k = by.get(flat(b.get("name"))) or f"plan/{b.get('name')}"
            by[flat(b.get("name"))] = k
            n = t.node(k, b.get("name") or "?", b.get("kind") or t.nodes.get(k, {}).get("kind") or "service", run=v, size=b.get("size"), on=b.get("on"), **{"from": run.get("from") or b.get("from"), "scale": run.get("scale")})
            if v and not n.get("from"): errs.append(f"wiring: {b.get('name')} has a size but no 'from'. Say which file and line it comes from.")
        for l, v in (x.get("wires") or {}).items():
            a, _, b = l.partition(">")
            v = v if isinstance(v, dict) else {"from": v}
            if flat(a) not in by or flat(b) not in by: errs.append(f"wiring: {l!r} names a box that isn't there. Boxes: {', '.join(sorted(n['n'] for n in t.nodes.values()))}.")
            elif not v.get("from") or not shows(repo, v["from"], {"name": a}, {"name": b}): errs.append(f"wiring: {l!r} cites {v.get('from') or 'nothing'}, and that line names neither side. Give the file and line that shows it. If the line uses other words, add them after it: \"file:line words\".")
            else: t.wire(by[flat(a)], by[flat(b)], v.get("kind") or "address", str(v["from"]).split(" ")[0], v.get("say") or "", v.get("via") or "", v.get("more") or [])
    # who calls whom is usually in the code, not in the deployment files. Add it where a box's code is known and only it runs that code
    own = {q["id"]: q.get("src") or [] for q in parts if q["kind"] in ("service", "gate") and q.get("src")}
    title = lambda k, n: n["n"] if "/" in k else k
    every = {title(k, n) for q in out for k, n in q.nodes.items() if n["kind"] in ("service", "data")}
    said = code_addresses(repo, own, every | {q["id"] for q in parts if q["kind"] == "data"})
    takes = {}  # someone who only reads from a queue is called by it, not the other way round

    def reader(a, name):
        if not re.search(r"rabbit|kafka|nats|sqs|queue|pub/?sub|activemq|(^|[-_])mq$|broker|redpanda", name, re.I): return False
        if a not in takes:
            t = "\n".join(x for f, x in repo.text.items() if home(f) == a)
            takes[a] = bool(re.search(r"basic_consume|\.[cC]onsume\w*\(|@(Rabbit|Kafka)Listener|KafkaConsumer|\.subscribe\(|ReaderConfig|receive_message|ReceiveMessage", t)) and not re.search(r"basic_publish|\.[pP]ublish\w*\(|\.produce\(|KafkaProducer|sendToQueue|ProducerRecord|WriterConfig|send_message|SendMessage", t)
        return takes[a]
    for q in out:
        runs = defaultdict(list)
        for k, n in q.nodes.items():
            i = owner(n["n"], n.get("enter") or [], n.get("folder"), n.get("prod", ""), n["kind"] == "data") or (part(title(k, n)) if n["kind"] == "service" else None) if n["kind"] in ("service", "data") else None
            if i: runs[i].append(k)
        to = {flat(title(k, n)): k for k, n in q.nodes.items() if n["kind"] in ("service", "data", "gate")}
        for (a, name), (src, what, key) in said.items():
            b = to.get(flat(name))
            if not b or len(runs.get(a, [])) != 1: continue
            if reader(a, name):
                q.wires.pop((runs[a][0], b), None)
                q.wire(b, runs[a][0], "queue", src, "hands over messages", "", [key] if key else [])
            else: q.wire(runs[a][0], b, "address", src, what, "", [key or "written in the code"])
    streets = {}
    for (a, name), (src, what, key) in said.items():
        b = part(name)
        if b and b != a: streets.setdefault((b, a) if reader(a, name) else (a, b), src)
    if any(q.real() for q in out): out = [q for q in out if q.real()]  # a handful of loose files isn't a way to deploy the system
    out.sort(key=lambda q: -q.score())
    skip = set(opt.get("skip") or [])
    out = [q for q in out if q.name not in skip]
    if opt.get("first"): out.sort(key=lambda q: q.name != opt["first"])
    for q in out:
        for k, n in q.nodes.items():
            i = owner(n["n"], n.get("enter") or [], n.get("folder"), n.get("prod", ""), n["kind"] == "data") if n["kind"] in ("service", "data") or n.get("folder") else None
            n["n"] = (opt.get("names") or {}).get(n["n"], n["n"])
            i = (opt.get("same") or {}).get(n["n"]) or exact.get(flat(n["n"])) or i or (part(n["n"]) if n["kind"] == "service" else None)
            if i: n["part"] = i
        gates = [p["id"] for p in parts if p["kind"] == "gate"]
        for n in q.nodes.values():  # with one way in on the map, every gate box is that one
            if n["kind"] == "gate" and not n.get("part"):
                i = exact.get(flat(n["n"])) or (gates[0] if len(gates) == 1 else None)
                if i: n["part"] = i
    return out, errs, streets


def between(setups):
    """Wires seen as streets: building to building, looking straight through a load balancer in the middle."""
    for q in setups:
        if q.partial: continue
        for (a, b), w in q.wires.items():
            x, y = q.nodes[a], q.nodes[b]
            if w["kind"] in ("starts", "name"): continue
            ends = [(y, w)] if y["kind"] != "gate" else [(q.nodes[d], v) for (c, d), v in q.wires.items() if c == b]
            for z, v in ends:
                if x.get("part") and z.get("part") and x["part"] != z["part"]: yield x["part"], z["part"], w["from"]


def wiring_json(setups):
    import wiremap
    out = []
    for q in setups:
        nodes = {k: {a: v for a, v in n.items() if a not in ("id", "prod", "unit", "unset", "req", "lim", "folder", "_run")} | {"t": wiremap.fact(n, q.word), "word": n.get("unit") or q.word} | ({"ask": n["req"]} if n.get("req") and n.get("lim") else {}) for k, n in q.nodes.items()}
        out.append({"name": q.name, "where": q.where, "word": q.word, "nodes": nodes, "wires": [[a, b, w["kind"], w["say"], w["via"], w["more"][:12], w["from"]] for (a, b), w in q.wires.items()], "notes": q.notes, "view": wiremap.arrange(q.nodes, q.wires, q.word)})
    return out


GENERIC = set("service server client store cache queue model models core shared main code data database search file files user users worker workers index proxy gateway page pages screen screens view views tools utils common outside optional checks links source sources".split())


def changed_lines(root, base):
    """What differs from `base`, including work that is not committed yet. {file: [(first, last)]}"""
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    mb = git("merge-base", base, "HEAD")
    if mb.returncode: sys.exit(f"git can't compare with {base!r}: {(mb.stderr or 'not a branch or commit here').strip()}")
    d = git("diff", "-U0", "--no-color", "--no-ext-diff", "--relative", mb.stdout.strip())
    out, cur = {}, None
    for ln in d.stdout.split("\n"):
        if ln.startswith("+++ "):
            cur = None if ln[4:] == "/dev/null" else ln[6:].strip().strip('"')
            if cur: out[cur] = []
        m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", ln)
        if m and cur is not None:
            a, n = int(m[1]), int(m[2] or 1)
            out[cur].append((a, a + max(n, 1) - 1))
    for f in git("ls-files", "-o", "--exclude-standard").stdout.split("\n"):
        if f: out[f] = [(1, 10**9)]
    return out


def build(repo, plan, no_code=False, budget=3_500_000, share=False, changed=None, secrets=None):
    no_code = no_code or share
    errs, warn = [], []
    parts = plan.get("parts") or []
    ids = [p.get("id") for p in parts]
    if not parts: errs.append("The plan has no parts.")
    for k, c in Counter(ids).items():
        if c > 1 or not k or not re.fullmatch(r"[\w-]+", str(k)): errs.append(f"Part id {k!r} must be unique and made of letters, digits, _ or -.")
    known = set(ids)
    kinds = {"service", "data", "gate", "outside", "user"}
    for p in parts:
        if p.get("kind") not in kinds: errs.append(f"{p.get('id')}: kind must be one of {', '.join(sorted(kinds))}.")
        for s in p.get("src") or []:
            if not (repo.root / s).exists(): errs.append(f"{p['id']}: src {s!r} is not in the repo.")
    if errs: return None, errs, warn

    srcs = sorted(((s.strip("/"), p) for p in parts for s in p.get("src") or []), key=lambda t: -len(t[0]))
    owner = lambda f: next((p for s, p in srcs if f == s or s in ("", ".") or f.startswith(s + "/")), None)
    home = lambda f: (owner(f) or {}).get("id")

    # journeys
    must, ways, js, lit_tables = defaultdict(set), [], [], defaultdict(set)
    for i, j in enumerate(plan.get("journeys") or []):
        steps, order, seen = [], [], set()
        nm = j.get("name") or f"Journey {i + 1}"
        for s in j.get("steps") or []:
            path = s.get("path") or ""
            path = " | ".join(path) if isinstance(path, list) else path
            on = [x for x in re.split(r"[\s|]+", path) if x]
            for x in on:
                if x not in known: errs.append(f"{nm}: {x!r} in a path is not a part id.")
            if len(on) < 1: errs.append(f"{nm}: the step {s.get('does')!r} has no path.")
            steps.append({"does": s.get("does") or "", "request": s.get("request") or "", "path": path})
            refs = list(s.get("runs") or [])
            if not refs and s.get("start"):
                try:
                    refs = [f"{f}#{fn['n']}" for _, f, fn in repo.trace(s["start"], 4, home) if home(f) in on][:40]
                except LookupError as e: errs.append(f"{nm}: {e}")
            for r in refs:
                m = re.fullmatch(r"([\w-]+):([^#/]+)", r)
                if m and m[1] in known:
                    if m[2] not in seen: seen.add(m[2]); order.append(("table", m[1], m[2])); lit_tables[m[1]].add(m[2])
                    continue
                try: f, fn = repo.find(r, home)
                except LookupError as e: errs.append(f"{nm}: {e}"); continue
                k = home(f)
                if not k: errs.append(f"{nm}: {r} is not inside any part's src."); continue
                if k not in on: warn.append(f"{nm}: {r} runs in {k!r}, but no path in this journey step goes there.")
                if (f, fn["a"]) not in seen:
                    seen.add((f, fn["a"])); order.append(("fn", k, (f, fn["a"]))); must[k].add((f, fn["a"]))
        if not steps: errs.append(f"{nm}: no steps.")
        elif not order: warn.append(f"{nm}: no functions listed, so nothing lights up inside the buildings.")
        js.append({"name": nm, "steps": steps}); ways.append(order)
    links = []
    for l in plan.get("links") or []:
        a, _, b = l.partition(">")
        if a in known and b in known and a != b: links.append((a, b))
        else: errs.append(f"Link {l!r} should be two part ids, like 'web>api'.")
    if errs: return None, errs, warn

    wire = Counter()
    for j in js:
        w = set()
        for s in j["steps"]:
            for c in s["path"].split("|"):
                q = c.split()
                w |= {f"{a}>{b}" for a, b in zip(q, q[1:]) if a != b}
        wire.update(w)
    alll = sorted({tuple(w.split(">")) for w in wire} | set(links))
    if len(alll) > 3 * len(parts) + 20:
        warn.append(f"{len(alll)} connections is a lot of streets. Keep the ones that explain the system and drop the rest from links.")

    seen = evidence(repo, parts, alll, home, plan.get("proof"))
    moved = changed or {}
    hot_fn = lambda f, x: any(a <= x["b"] and b >= x["a"] for a, b in moved.get(f, ()))
    if moved:
        for f in repo.fns:
            if f in moved and home(f): must[home(f)] |= {(f, x["a"]) for x in repo.fns[f] if hot_fn(f, x)}
    nmoved = 0

    # what is inside each building
    floors, pos, code_size = {}, {}, []
    files_of = defaultdict(list)
    for f in repo.fns:
        k = home(f)
        if k: files_of[k].append(f)
    indeg = Counter()
    doors = {f for v in repo.running(tuple((plan.get("wiring") or {}).get("use") or ())).values() for f in v[0]}  # files a deployed box starts in are always drawn
    for p in parts:
        k, fl = p["id"], []
        if p["kind"] in ("service", "user") and files_of[k]:
            fs = files_of[k]
            root = source_root(fs) if len(fs) > 1 else os.path.dirname(fs[0])
            if len(p.get("src") or []) == 1 and fs == p["src"]: root = os.path.dirname(fs[0])
            mods = defaultdict(list)
            custom = p.get("floors") or {}
            for f in fs:
                rel = f[len(root) + 1:] if root else f
                name = next((m for m, pats in custom.items() if any(f == x.strip("/") or f.startswith(x.strip("/") + "/") for x in pats)), None)
                mods[name or (rel.split("/")[0] if "/" in rel else "")].append(f)
            hot = {f for f, _ in must[k]} | (doors & set(fs))
            size = lambda f: len(repo.fns[f])
            rank = lambda m: (-sum(f in hot for f in mods[m]), -sum(size(f) for f in mods[m]))
            keep = sorted(mods, key=rank)
            if len(keep) > MAX_FLOORS:
                for m in keep[MAX_FLOORS - 1:]: mods["everything else"] = mods.get("everything else", []) + mods.pop(m)
            first = {f: i for i, w in enumerate(ways) for q, x in enumerate(w) if x[0] == "fn" for f in [x[2][0]]}
            when = {}
            for w in ways:
                for q, x in enumerate(w):
                    if x[0] == "fn" and x[1] == k: when.setdefault(x[2][0], q)
            lvl = lambda m: (m == "everything else", min((when.get(f, 999) for f in mods[m]), default=999), m)
            for m in sorted(mods, key=lvl):
                ff = sorted(mods[m], key=lambda f: (f not in hot, -size(f), f))
                show, more = ff[:MAX_ROOMS], ff[MAX_ROOMS:]
                miss = [f for f in more if f in hot]
                if miss: show, more = show + miss, [f for f in more if f not in hot]
                cap = 20 if len(show) <= 1 else 16 if len(show) <= 3 else 9
                rooms = []
                for f in sorted(show):
                    fns = repo.fns[f]
                    want = [x for x in fns if (f, x["a"]) in must[k]]
                    pick = want + sorted((x for x in fns if x not in want), key=lambda x: (x["n"].split(".")[-1].startswith("_"), x["a"] - x["b"]))[:max(0, cap - len(want))]
                    pick.sort(key=lambda x: x["a"])
                    items = []
                    for x in pick:
                        pos[(f, x["a"])] = (k, len(fl), len(rooms), len(items))
                        it = {"n": x["n"], "l": x["a"], "f": []}
                        if hot_fn(f, x): it["x"] = 1; nmoved += 1
                        if not no_code:
                            it["c"] = repo.code(f, x)
                            code_size.append((x in want, len(it["c"]), it))
                        items.append(it)
                    r = {"n": f.rsplit("/", 1)[-1], "p": f, "items": items}
                    hid = [x["n"] for x in fns if x not in pick]
                    if hid: r["more"] = hid
                    rooms.append(r)
                base = root.split("/")[-1] if root else p["name"]
                d = {"n": re.sub(r"[_-]+", " ", m) if m else (re.sub(r"[_-]+", " ", base) if len(mods) == 1 else "top level"), "dir": "" if m == "everything else" else "/".join(x for x in (root, m) if x), "rooms": rooms}
                if more: d["more"] = more
                fl.append(d)
        elif p["kind"] == "data":
            inside = {g: {t: list(c) for t, c in ts.items()} for g, ts in (p.get("inside") or {}).items()}
            if not inside and p.get("tables"):
                src = [t for t in repo.tables if p["tables"] is True or any(t[2] == s or t[2].startswith(s.rstrip("/") + "/") for s in p["tables"])]
                uniq = {}
                for t, c, f in src: uniq[t] = c if len(c) >= len(uniq.get(t, [])) else uniq[t]
                names = sorted(uniq)
                pre = Counter(re.split(r"_|(?<=[a-z])(?=[A-Z])", t)[0].lower() for t in names)
                g = defaultdict(dict)
                for t in names:
                    h = re.split(r"_|(?<=[a-z])(?=[A-Z])", t)[0].lower()
                    g[h if pre[h] > 1 and len(names) > 8 else "tables"][t] = uniq[t]
                if len(g) == 1 and len(names) > MAX_ROOMS: g = {f"tables {names[i][0].upper()} to {names[min(i + 8, len(names) - 1)][0].upper()}": {t: uniq[t] for t in names[i:i + 9]} for i in range(0, len(names), 9)}
                inside = dict(sorted(g.items(), key=lambda x: -len(x[1])))
            for g, ts in list(inside.items())[:MAX_FLOORS]:
                rooms = []
                for t in list(ts)[:MAX_ROOMS]:
                    pos[(k, t)] = (k, len(fl), len(rooms), list(range(min(9, len(ts[t])))))
                    r = {"n": t, "p": "", "items": [{"n": c, "f": []} for c in ts[t][:9]]}
                    if len(ts[t]) > 9: r["more"] = ts[t][9:]
                    rooms.append(r)
                d = {"n": g, "dir": "", "rooms": rooms}
                if len(ts) > MAX_ROOMS: d["more"] = list(ts)[MAX_ROOMS:]
                fl.append(d)
        elif p["kind"] == "gate":
            tg = sorted({b for a, b in alll if a == k})
            if tg:
                name = {q["id"]: q for q in parts}
                fl.append({"n": "targets", "dir": "", "rooms": [{"n": name[t]["name"], "p": "", "items": [{"n": f"copy {i + 1}", "f": []} for i in range(min(9, (name[t].get("run") or {}).get("copies") or 1))]} for t in tg[:MAX_ROOMS]]})
                for q, t in enumerate(tg[:MAX_ROOMS]): pos[(k, "→" + t)] = (k, 0, q, list(range(len(fl[0]["rooms"][q]["items"]))))
        if fl: floors[k] = fl

    # keep the page light: drop the longest code that no journey uses
    total = sum(n for _, n, _ in code_size)
    if total > budget:
        for w, n, it in sorted((c for c in code_size if not c[0]), key=lambda c: -c[1]):
            if total <= budget: break
            short = "\n".join(it["c"].split("\n")[:3]) + "\n… shortened to keep this page light"
            total -= n - len(short); it["c"] = short
    out = []
    for i, w in enumerate(ways):
        d = defaultdict(list)
        for x in w:
            at = pos.get(x[2]) if x[0] == "fn" else pos.get((x[1], x[2]))
            if not at: warn.append(f"{js[i]['name']}: table {x[2]!r} is not in {x[1]!r}."); continue
            if x[0] == "fn": d[at[0]].append(list(at[1:]))
            else: d[at[0]] += [[at[1], at[2], c] for c in at[3]]
        on = {q for s in js[i]["steps"] for q in re.split(r"[\s|]+", s["path"]) if q}
        for s in js[i]["steps"]:
            for c in s["path"].split("|"):
                q = c.split()
                for a, b in zip(q, q[1:]):
                    at = pos.get((a, "→" + b))
                    if at:
                        for t in at[3]:
                            if [at[1], at[2], t] not in d[a]: d[a].append([at[1], at[2], t])
        out.append(dict(d))

    # machines
    cp = []
    for p in parts:
        r = p.get("run")
        q = {"id": p["id"], "name": p.get("name") or p["id"], "sub": p.get("sub") or "", "kind": p["kind"], "group": p.get("group") or "", "role": p.get("role") or "", "dir": p.get("dir") or (", ".join((p.get("src") or [])[:3])),
             "run": [int(r.get("copies") or 1), r.get("cpu") or 0, r.get("gb") or 0, int(r.get("gpu") or 0), int(r.get("max") or 0)] if r else None, "from": (r or {}).get("from") or "", "scale": (r or {}).get("scale") or "", "managed": bool(p.get("managed"))}
        if moved: q["x"] = sum(1 for f in moved if home(f) == p["id"])
        if r and r.get("max") and int(r["max"]) < int(r.get("copies") or 1): warn.append(f"{p['id']}: max copies is below copies.")
        if r and not r.get("from"): warn.append(f"{p['id']}: run has no 'from'. Say which file the numbers come from, so people can trust them.")
        cp.append(q)
    bare = [q["id"] for q in cp if not q["role"]]
    if bare: warn.append(f"No role yet for {', '.join(bare)}. One plain sentence on what each does helps a lot.")
    held = {home(f) for f in repo.text}
    empty = {p["id"]: [f for f in repo.files if any(f == x or f.startswith(x.rstrip("/") + "/") for x in p["src"])] for p in parts if p.get("src") and p["id"] not in held}
    tests = [i for i, fs in empty.items() if any(TEST.search(f) for f in fs)]
    if tests: warn.append(f"Only test code in {', '.join(tests)}, and tests are left out. Drop {'it' if len(tests) == 1 else 'them'} from the plan, or build with --tests.")
    linked = {x for l in alll for x in l}
    for p in parts:
        if p["id"] not in linked and p["id"] not in tests: warn.append(f"{p['id']}: nothing calls it and it calls nothing. Add a link, or drop the part.")
    at = layout(parts, alll, wire)
    for q in cp: q["at"] = list(at[q["id"]])
    facts, envl, _ = repo.facts()
    setups, werr, streets = deployed(repo, parts, home, facts, envl, plan.get("wiring"))
    if werr: return None, werr, warn
    import wiremap, wiring
    for (f, line), (k, i, j, c) in pos.items():  # who calls it
        who = repo.__dict__.get("callers", {}).get((f, line)) or []
        if isinstance(c, int) and who and not share:
            it = floors[k][i]["rooms"][j]["items"][c]
            who = sorted({(g, x["a"]): (g, x) for g, x in who}.values(), key=lambda t: (home(t[0]) == k, (t[0], t[1]["a"]) not in pos, t[0]))
            it["by"] = [[x["n"], f"{g}:{x['a']}", list(pos[(g, x["a"])]) if (g, x["a"]) in pos else None] for g, x in who[:8]] + ([[f"and {len(who) - 8} more", "", None]] if len(who) > 8 else [])
    rooms_at = {x["p"]: [k, i, j] for k, fl in floors.items() for i, d in enumerate(fl) for j, x in enumerate(d["rooms"]) if x.get("p")}
    for q in setups:  # where a box starts, as a place in the city
        for n in q.nodes.values():
            if n.get("enter"): n["enter"] = [[f, rooms_at.get(f) or ([home(f)] if home(f) else None)] for f in n["enter"]]
    for c in cp:  # several boxes of different sizes run from one building
        if c["run"]: continue
        for q in setups:
            ms = [n["run"][:4] for n in q.nodes.values() if n.get("part") == c["id"] and n.get("run") and n["run"][1] and n.get("on") not in ("Job", "CronJob")]
            if len(ms) > 1 and not q.partial: c["mix"], c["mixed"] = ms[:60], q.name; break
    links_too = [(a, b, src) for (a, b), src in streets.items()] + list(between(setups))
    for a, b, src in links_too:  # an address is proof of a street too, and better proof than a matching name
        if (a, b) in alll and seen.get(f"{a}>{b}", [""])[0] not in ("checked", "config", "call"): seen[f"{a}>{b}"] = ["config", src]
    lost = {(a, b): src for a, b, src in links_too if (a, b) not in alll and (b, a) not in alll}
    if lost: warn.append("Found in the code or the deployment files, but not in the plan: " + ", ".join(f"{a}>{b} ({src})" for (a, b), src in list(lost.items())[:15]) + ". Add the real ones to links.")
    kinds_of = {p["id"]: p for p in parts}
    for q in setups:
        runs = defaultdict(list)
        for k, n in q.nodes.items():
            if n.get("part") and n["kind"] == "service": runs[n["part"]].append(k)
        for a, b in alll:
            if kinds_of[b]["kind"] == "outside" and len(runs.get(a, [])) == 1:
                q.node(f"city/{b}", kinds_of[b].get("name") or b, "outside", on="Outside service", part=b)
                v = seen.get(f"{a}>{b}")
                q.wire(runs[a][0], f"city/{b}", "address" if v and v[0] != "mention" else "name", v[1] if v else "", "", "", ["written in the code"] if v else [])
    bad = [f"{k} ({v})" for k, v in (plan.get("proof") or {}).items() if k in {f"{a}>{b}" for a, b in alll} and seen.get(k, [""])[0] != "checked"]
    if bad: warn.append("These citations don't show the connection, so they were not used: " + "; ".join(bad[:12]) + ". Point at a line that names one of the two, or write the words to look for after the line number: \"file:line words\".")
    named = [f"{k} ({seen[k][1]})" for k in (f"{a}>{b}" for a, b in alll) if seen.get(k, [""])[0] == "mention"]
    if named: warn.append(f"Only a matching name for {len(named)} connection{'s' if len(named) > 1 else ''}, drawn dashed: {', '.join(named[:20])}{' …' if len(named) > 20 else ''}. Open each line: remove the connection, or prove it with \"proof\" in the plan.")
    unseen = [k for k in (f"{a}>{b}" for a, b in alll) if k not in seen]
    if unseen: warn.append(f"No sign in the code of {len(unseen)} connection{'s' if len(unseen) > 1 else ''}: {', '.join(unseen)}. They are drawn dashed. Check each: remove it, or add it to \"proof\" in the plan as \"a>b\": \"file:line\".")
    out_of_date = [r for r in plan.get("proof") or {} if r not in seen]
    if out_of_date: warn.append(f"proof for {', '.join(out_of_date)} points at a file that isn't there, or at a connection that isn't drawn.")
    left = [f for f in repo.fns if not home(f)]
    if left: warn.append(f"{len(left)} code files are in no part, e.g. {', '.join(left[:4])}.")
    commit = ""
    try:
        r = subprocess.run(["git", "-C", str(repo.root), "log", "-1", "--format=commit %h, %ad", "--date=format:%d %b %Y"], capture_output=True, text=True, timeout=10)
        commit = r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError): pass
    whole = wiring.Setup("From the code", "", "copy")  # the buildings and streets themselves, for a repo that doesn't say how it is deployed
    for p in parts: whole.node(p["id"], p.get("name") or p["id"], p["kind"], run=next(q["run"] for q in cp if q["id"] == p["id"]), part=p["id"], on={"data": "Store", "outside": "Outside service"}.get(p["kind"], ""), **{"from": (p.get("run") or {}).get("from") or ""})
    for a, b in alll: whole.wire(a, b, "call" if f"{a}>{b}" in seen else "name", (seen.get(f"{a}>{b}") or ["", ""])[1])
    if not setups: setups = [whole]
    main = wiremap.arrange(whole.nodes, whole.wires, "copy")
    for q in setups:
        for n in q.nodes.values():
            mine = next((p for p in parts if p["id"] == n.get("part") and p.get("run") and sum(x.get("part") == p["id"] for x in q.nodes.values()) == 1), None)
            if mine and q is setups[0] and not any(w.startswith(f"{mine['id']}: the plan says") for w in warn) and n.get("run") and n["run"][1] and mine["run"].get("cpu") and (float(mine["run"]["cpu"]), int(mine["run"].get("copies") or 1)) != (float(n["run"][1]), n["run"][0]): warn.append(f"{mine['id']}: the plan says {mine['run'].get('copies') or 1} x {mine['run']['cpu']} CPU, but {q.name} says {n['run'][0]} x {n['run'][1]:g} ({n.get('from')}). Update the plan's run, or name the files you mean in wiring.use.")
    city = {"title": plan.get("title") or repo.root.name, "about": plan.get("about") or "", "commit": commit, "parts": cp, "links": [f"{a}>{b}" for a, b in alll], "journeys": js, "floors": floors, "ways": out, "notes": plan.get("notes") or [], "proof": seen, "wiring": wiring_json(setups)}
    if not share:  # what isn't drawn can still be found by name
        drawn = {(x["p"], it.get("l")) for fl in floors.values() for d in fl for x in d["rooms"] for it in x["items"]} | {(x["p"], None) for fl in floors.values() for d in fl for x in d["rooms"]}
        left, rest = 1_100_000, []
        for f in sorted(repo.fns, key=lambda f: (home(f) is None, f.count("/"), f)):
            names = [f"{x['n']}:{x['a']}" for x in repo.fns[f] if (f, x["a"]) not in drawn]
            if (f, None) in drawn and not names: continue
            left -= len(f) + 12
            if left < 0: break
            keep = " ".join(names) if left > 250_000 + sum(map(len, names)) else ""
            left -= len(keep)
            rest.append([home(f) or "", f, keep])
        city["rest"] = rest
    if main["shown"] < len(alll) and len(alll) > wiremap.MANY: city["main"] = sorted(f"{a}>{b}" for a, b, _, _ in main["lines"] if a in known and b in known)
    if plan.get("open") == "wiring": city["open"] = "wiring"
    if moved: city["changes"] = {"base": plan.get("_base", ""), "files": len(moved), "fns": nmoved, "wires": [w for w in plan.get("_wires") or [] if w in city["links"]]}
    if share: strip_for_sharing(city)
    sc = Scrubber(secrets)
    for k in ("title", "about", "notes"): city[k] = sc.walk(city[k])
    for q in city["parts"]:
        for k in ("name", "sub", "group", "role", "dir", "from", "scale"): q[k] = sc.text(q[k])
    for j in city["journeys"]:
        j["name"] = sc.text(j["name"])
        for t in j["steps"]: t["does"], t["request"] = sc.text(t["does"]), sc.text(t["request"])
    for fl in city["floors"].values():
        for f in fl:
            for r in f["rooms"]:
                for it in r["items"]:
                    if it.get("c"): it["c"] = sc.text(it["c"])
    for q in city["wiring"]:
        for k in ("name", "where", "notes"): q[k] = sc.walk(q[k])
        for n in q["nodes"].values():
            for k in ("n", "t", "from", "copies_from", "scale", "also", "size", "when"):
                if n.get(k): n[k] = sc.text(n[k])
        for w in q["wires"]: w[3:] = sc.walk(w[3:])
        for b in q["view"]["boxes"]: b["n"], b["t"] = sc.text(b["n"]), sc.text(b["t"])
    city["_scrubbed"] = dict(sc.done)
    return city, errs, warn


def strip_for_sharing(city):
    """For people outside the team: what the system is, not where things are or how to reach them."""
    city["commit"], city["notes"] = "", []
    city["proof"] = {k: [v[0], ""] for k, v in city["proof"].items()}
    for q in city["parts"]: q["dir"] = q["from"] = q["scale"] = ""
    for j in city["journeys"]:
        for t in j["steps"]: t["request"] = ""
    for q in city["wiring"]:
        q["where"], q["notes"] = "", []
        for n in q["nodes"].values():
            for k in ("from", "copies_from", "scale", "also", "enter"): n.pop(k, None)
        for w in q["wires"]: w[3:] = ["", "", [], ""]
        for b in q["view"]["boxes"]:
            if b["k"] == "gate": b["t"] = ""
    for fl in city["floors"].values():
        for f in fl:
            f["dir"] = ""
            f.pop("more", None)
            for r in f["rooms"]:
                r["p"] = ""
                r.pop("more", None)
                for it in r["items"]: it.pop("l", None); it.pop("c", None)


def page(city):
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
    t = (ASSETS / "template.html").read_text("utf-8")
    lib = (ASSETS / "three.min.js").read_text("utf-8").replace("</script", "<\\/script")
    data = json.dumps({k: v for k, v in city.items() if k != "_scrubbed"}, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    t = t.replace("__TITLE__", esc(city["title"])).replace("__FONTS__", "", 1)
    a, b = t.split("__THREE__", 1)
    b1, b2 = b.split("/*__CITY__*/null", 1)
    out = a + "<script>" + lib + "</script>" + b1 + data + b2
    # Lock the page: it may run only the scripts written here, and may not talk to any address at all.
    sums = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(m.encode("utf-8")).digest()).decode() + "'" for m in re.findall(r"<script>(.*?)</script>", out, re.S))
    lock = f"<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; script-src {sums}; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'\">"
    return out.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n' + lock, 1), data


# ------------------------------------------------------------------ commands

def plan_file(root):
    return root / ".topdown" / "plan.json"


def out_dir(repo):
    d = repo.root / ".topdown"
    d.mkdir(exist_ok=True)
    g = d / ".gitignore"
    if not g.exists(): g.write_text("*\n", "utf-8")
    return d


def cmd_scan(a):
    repo = Repo(a.repo, a.tests)
    if not repo.fns: sys.exit("No functions found in a language this scanner knows.")
    known = known_secrets(repo.root)
    sc = Scrubber(known)
    say = lambda t: print(sc.text(t))
    plan, facts, envl = draft(repo)
    if TOO_BIG: print(f"(Not read, over 3 MB each: {', '.join(sorted(set(TOO_BIG))[:8])}{' …' if len(set(TOO_BIG)) > 8 else ''})")
    try:
        lab = sorted(((s, p["id"]) for p in plan["parts"] for s in p["src"]), key=lambda t: -len(t[0]))
        sets, _, streets = deployed(repo, plan["parts"], lambda f: next((i for s, i in lab if f == s or f.startswith(s + "/")), None), facts, envl)
        for p in plan["parts"]:  # sizes the looser reading above couldn't work out
            ns = next((x for q in sets for x in [[n for n in q.nodes.values() if n.get("part") == p["id"] and n.get("run") and n["run"][1] and n.get("on") not in ("Job", "CronJob")]] if x), [])
            if len(ns) > 1:  # several boxes run from this building; the build adds them up
                if p.get("run"): del p["run"]
                continue
            n = ns[0] if ns else None
            if n:
                p["run"] = {"copies": n["run"][0], "cpu": n["run"][1], "gb": n["run"][2], "gpu": n["run"][3], "from": n.get("from", "")} | ({"max": n["run"][4], "scale": n.get("scale", "")} if n["run"][4] > n["run"][0] else {})
        links = {l for l in plan["links"] if tuple(l.split(">")[::-1]) not in streets or tuple(l.split(">")) in streets}
        links = {*links, *(f"{x}>{y}" for x, y in streets), *(f"{x}>{y}" for x, y, _ in between(sets))}
        kind = {p["id"]: p["kind"] for p in plan["parts"]}
        front = {q.nodes[z].get("part") for q in sets for (x, y), _ in q.wires.items() if q.nodes[x]["kind"] == "user" for z in ([y] if q.nodes[y]["kind"] != "gate" else [d for c, d in q.wires if c == y])} - {None}
        front -= {b for a, b in (l.split(">") for l in links) if a in front and b in front and f"{b}>{a}" not in links}  # called by another way in: not one itself
        for q in plan["parts"]:  # .NET: a project without a Program.cs is a library, whatever routes it holds
            if q["kind"] == "service" and q.get("src") and all(any(re.fullmatch(re.escape(x.rstrip("/")) + r"/[^/]+\.csproj", f) for f in repo.files) and not (repo.root / x / "Program.cs").is_file() for x in q["src"]): links -= {f"{u}>{q['id']}" for u in [i for i, k in kind.items() if k == "user"]}
        if front:  # people come in where the deployment lets them in, not at every service that has a route
            gate = {i for i, k in kind.items() if k == "gate"}
            links = {l for l in links if kind.get(l.split(">")[0]) not in ("user", "gate") or l.split(">")[1] in front | gate}
            for u in [i for i, k in kind.items() if k == "user"]: links |= {f"{u}>{x}" for x in (gate or front)}
        plan["links"] = sorted(links)
    except Exception as e: sets = []; print(f"(Wiring could not be read: {type(e).__name__}: {e})")
    d = out_dir(repo)
    target = d / ("plan.json" if a.force or not (d / "plan.json").exists() else "plan.draft.json")
    target.write_text(json.dumps(plan, indent=1, ensure_ascii=False), "utf-8")
    nf = sum(map(len, repo.fns.values()))
    say(f"# {repo.root.name}\n{len(repo.fns)} code files, {nf} functions. Left out: {repo.skipped['test']} test files, {repo.skipped['generated']} generated files.")
    say("Languages (lines): " + ", ".join(f"{k} {v}" for k, v in repo.langs.most_common(8)))
    top = Counter()
    for f, fs in repo.fns.items():
        p = f.split("/")[:-1]
        for i in range(1, min(4, len(p)) + 1): top["/".join(p[:i])] += len(fs)
    say("\n## Folders with the most functions\n" + "\n".join(f"{n:5}  {d}" for d, n in sorted(top.most_common(28))))
    say(f"\n## Draft plan: {target.relative_to(repo.root)}")
    for p in plan["parts"]:
        r = p.get("run")
        s = p["src"]
        say(f"- {p['id']} [{p['kind']}] {p['name']}" + (f"  src: {', '.join(s[:2])}{f' +{len(s) - 2}' if len(s) > 2 else ''}" if s else "") + (f"  run: {r['copies']} x {r['cpu']} CPU {r['gb']} GB ({r['from']})" if r else ""))
    say("links: " + ", ".join(plan["links"][:80]) + (f" … {len(plan['links']) - 80} more" if len(plan["links"]) > 80 else ""))
    if getattr(repo, "idle", None): say("In the dependency files, but no code seen using it, so not drawn: " + ", ".join(repo.idle))
    say(f"\n## Ways in ({len(repo.routes)})")
    for v, w, f, no, h in repo.routes[:a.max]: say(f"{v:8} {w or '-':34} {f}#{h}" if h else f"{v:8} {w or '-':34} {f}:{no}")
    if len(repo.routes) > a.max: say(f"… {len(repo.routes) - a.max} more (use --max)")
    say(f"\n## Deployment files ({len(facts)} facts)")
    if not facts: say("None found. Leave `run` out, so the page says 'Not found in the code'.")
    for x in facts[:a.max]: say("- " + x["kind"] + " " + x["name"] + "  " + "  ".join(f"{k}={v}" for k, v in x.items() if k not in ("kind", "name", "from") and v not in (None, [], "")) + f"  ({x['from']})")
    if len(facts) > a.max: say(f"… {len(facts) - a.max} more (use --max)")
    say(f"\n## Wiring ({len(sets)} way{'' if len(sets) == 1 else 's'} to deploy it)")
    if not sets: say("No Compose, Kubernetes, Helm, Terraform or CloudFormation found that could be read. If it is deployed some other way, add it to `wiring.add` in the plan.")
    import wiremap
    for q in sets:
        say(f"### {q.name}  ({q.where})")
        for n in q.nodes.values(): say(f"- {n['n']} [{n['kind']}] {wiremap.fact(n, q.word)}  ({n.get('from', '')})")
        for (x, y), w in list(q.wires.items())[:a.max]: say(f"  {q.nodes[x]['n']} > {q.nodes[y]['n']}  {w['say'] or ', '.join(w['more'][:2])}  ({w['from']})")
        for n in q.notes: say(f"  note: {n}")
    far = outside_hosts(repo)
    if far: say("Other companies' addresses in the code (add the ones that matter as `outside` parts): " + ", ".join(f"{k} ({v})" for k, v in list(far.items())[:14]))
    if envl: say("Address settings that point at another service: " + ", ".join(sorted({f'{x}>{y}' for x, y, _ in envl})))
    if repo.tables: say(f"\n## Tables ({len(repo.tables)})\n" + ", ".join(sorted({t for t, _, _ in repo.tables})[:60]))


def cmd_trace(a):
    repo = Repo(a.repo, a.tests)
    d = plan_file(repo.root)
    home = None
    if d.exists():
        src = sorted(((s.strip("/"), p["id"]) for p in json.loads(d.read_text("utf-8")).get("parts", []) for s in p.get("src") or []), key=lambda t: -len(t[0]))
        home = lambda f: next((i for s, i in src if f == s or f.startswith(s + "/")), None)
    try: got = repo.trace(a.ref, a.depth, home)
    except LookupError as e: sys.exit(str(e))
    print("Calls matched by name, in the order they appear in the code. Check it against the code before using it.")
    for dep, f, fn in got: print("  " * dep + f"{f}#{fn['n']}" + (f"   [{home(f)}]" if home and home(f) else ""))


def cmd_build(a):
    t0 = time.time()
    repo = Repo(a.repo, a.tests)
    p = Path(a.plan) if a.plan else plan_file(repo.root)
    if not p.exists(): sys.exit(f"No plan at {p}. Run: topdown.py scan {a.repo}")
    raw = p.read_text("utf-8")
    try: plan = json.loads(raw)
    except json.JSONDecodeError as e: sys.exit(f"{p} is not valid JSON: {e}")
    known = known_secrets(repo.root)
    changed = None
    if a.changed:
        changed = changed_lines(repo.root, a.changed)
        plan["_base"] = a.changed
        if not changed: print(f"Nothing differs from {a.changed}.")
    city, errs, warn = build(repo, plan, a.no_code, share=a.share, changed=changed, secrets=known)
    if errs:
        print("Fix these in the plan:\n" + "\n".join("- " + e for e in errs)); sys.exit(1)
    html, data = page(city)
    bad, look = find_leaks(data, known)
    if bad:  # should never happen after scrubbing. If it does, there is no page to leak from
        print("Stopped: the page was not written, because it still held:\n" + "\n".join(f"- {k} ({n}x)" for k, n in bad.items())); sys.exit(2)
    out = Path(a.out) if a.out else out_dir(repo) / ("topdown-share.html" if a.share else "topdown.html")
    out.write_text(html, "utf-8")
    nf = sum(len(r["items"]) for k, fl in city["floors"].items() for f in fl for r in f["rooms"])
    print(f"Wrote {out} ({out.stat().st_size / 1e6:.1f} MB, {time.time() - t0:.0f} s): {len(city['parts'])} parts, {len(city['journeys'])} journeys, {nf} things inside.")
    has = any(it.get("c") for fl in city["floors"].values() for f in fl for r in f["rooms"] for it in r["items"])
    print(f"Holds: {'source code' if has else 'names only, no source code'}. " + (f"Checked against {len(known)} real secret values from this repo: none in the page." if known else "No secrets file with real values here, so it was checked only for the usual shapes of keys and passwords: none in the page."))
    if city["_scrubbed"]: print("Blanked: " + ", ".join(f"{n} {plural(k, n)}" for k, n in city["_scrubbed"].items()) + ".")
    if look: print("Worth a look before sharing: " + ", ".join(f"{n} x {k}" for k, n in look.items()) + ".")
    pb, _ = find_leaks(raw, known)
    if pb: print(f"The plan file itself holds: {', '.join(pb)}. Take it out of {p.name}.")
    real, hint = [], re.compile(r"BEGIN [A-Z ]*PRIVATE|AKIA|ASIA|AIza|AccountKey|hooks\.slack|sk-|sk_live|gh[pousr]_|github_pat|xox[abp]|glpat|tvly|sbp_|sb_secret|apify_api|:AA[\w-]{30}")
    for f, t in repo.text.items():
        real += [(f"the real value of {w}", f) for v, w in known.items() if v in t]
        if hint.search(t): real += [(n, f) for n, q in TOKENS if n != "signed token" and q.search(t)]
    if real: print("Secrets written in the code itself (the page is clean, but the repo is not):\n" + "\n".join(f"- {k} in {f}" for k, f in real[:12]))
    for q in city["wiring"]:
        v = q["view"]
        print(f"Wiring, {q['name']}: {len(q['nodes'])} boxes, {len(q['wires'])} connections" + (f", {v['shown']} of {v['total']} drawn in the overview" if v["shown"] < v["total"] else "") + ".")
    pr = city["proof"]
    how = Counter("proven" if v[0] != "mention" else "only named" for k, v in pr.items() if k in set(city["links"]))
    print(f"Connections: {how['proven']} of {len(city['links'])} proven in the code or deployment files, {how['only named']} only named there, {len(city['links']) - sum(how.values())} not found.")
    if warn: print("Worth a look:\n" + "\n".join("- " + w for w in warn[:30]))


def cmd_audit(a):
    p = Path(a.page)
    if not p.is_file(): sys.exit(f"No file at {p}")
    html = p.read_text("utf-8", "replace")
    m = re.search(r"const CITY=(\{.*?\});?\s*\n", html, re.S)
    data = m[1] if m else html
    known = known_secrets(Path(a.repo).resolve()) if a.repo else {}
    bad, look = find_leaks(data, known)
    print(f"{p} ({p.stat().st_size / 1e6:.1f} MB)")
    print((f"\nChecked against {len(known)} real secret values from {a.repo}." if known else f"\nNo secrets file with real values in {a.repo}, so only the usual shapes of keys and passwords could be looked for.") if a.repo else "\nNo --repo given, so real secret values could not be compared.")
    print("Must fix:\n" + "\n".join(f"- {k} ({n}x)" for k, n in bad.items()) if bad else "Secrets: none found.")
    print("Personal or internal: " + (", ".join(f"{n} x {k}" for k, n in look.items()) if look else "none found") + ".")
    if m:
        c = json.loads(data)
        rooms = [r for fl in c["floors"].values() for f in fl for r in f["rooms"]]
        code = sum(1 for r in rooms for i in r["items"] if i.get("c"))
        reqs = [t["request"] for j in c["journeys"] for t in j["steps"] if t.get("request")]
        adm = sorted({q for q in reqs if re.search(r"admin|internal|debug", q, re.I)})
        ports = sorted(set(re.findall(r"\bport[s]?:? ?(\d{4,5})|:(\d{4,5})\b", " ".join(c.get("notes", []) + [q.get("role", "") for q in c["parts"]]))))
        print("\nWhat it tells a reader:")
        print(f"- source code of {code} functions" if code else "- no source code, names only")
        print(f"- {sum(1 for r in rooms if r.get('p'))} file paths, {len(reqs)} requests" + (f", including {', '.join(adm)}" if adm else ""))
        if ports: print(f"- port numbers: {', '.join(sorted({x or y for x, y in ports}))}")
        if c.get("notes"): print(f"- {len(c['notes'])} notes written for the team")
    outside = sorted(set(re.findall(r"(?:src|href)=[\"'](https?://[^\"']+)", re.sub(r"<script>.*?</script>", "", html, flags=re.S))))
    print("\nThe page itself:")
    print("- loads from the internet: " + ", ".join(outside) if outside else "- loads nothing from the internet")
    print("- is locked, so it can't send anything anywhere" if "connect-src 'none'" in html else "- is not locked. Rebuild it with this version to stop it from ever making a network call")
    sys.exit(1 if bad else 0)


def cmd_diff(a):
    """What this branch changes in the system, as a comment for a pull request."""
    import compare
    me = sys.modules[__name__]
    repo = Repo(a.repo, a.tests)
    f = Path(a.plan) if a.plan else plan_file(repo.root)
    plan = json.loads(f.read_text("utf-8")) if f.is_file() else draft(repo)[0]
    sc = Scrubber(known_secrets(repo.root))
    try: hold, was, ref = compare.at(repo.root, a.against)
    except (LookupError, OSError, subprocess.SubprocessError) as e: sys.exit(f"Could not read {a.against}: {e}")
    with hold:
        new = compare.facts(me, repo, plan["parts"], plan.get("wiring"))
        old = compare.facts(me, Repo(was, a.tests), plan["parts"], plan.get("wiring"))
    t = compare.text(old, new, "\0")
    t = sc.text(t).replace("\0", a.against if not re.fullmatch(r"[0-9a-f]{12,}", a.against) else a.against[:10]) if t else "Nothing changed in how the system fits together."
    if a.out: Path(a.out).write_text(t + "\n", "utf-8")
    print(t)
    if a.fail and t.startswith("###"): sys.exit(1)


def main():
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"): s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    for n, f in (("scan", cmd_scan), ("trace", cmd_trace), ("build", cmd_build)):
        q = s.add_parser(n); q.set_defaults(go=f); q.add_argument("repo")
        q.add_argument("--tests", action="store_true", help="include test files")
        if n == "scan": q.add_argument("--max", type=int, default=70); q.add_argument("--force", action="store_true", help="overwrite plan.json")
        if n == "trace": q.add_argument("ref"); q.add_argument("--depth", type=int, default=5)
        if n == "build": q.add_argument("--plan"); q.add_argument("--out"); q.add_argument("--no-code", action="store_true", help="names only, no source code in the page"); q.add_argument("--share", action="store_true", help="for people outside the team: no code, paths, lines, requests or notes"); q.add_argument("--changed", metavar="BASE", help="also show what changed since a branch or commit, such as main")
    q = s.add_parser("diff"); q.set_defaults(go=cmd_diff); q.add_argument("repo"); q.add_argument("--against", default="main", help="branch, tag or commit to compare with"); q.add_argument("--plan"); q.add_argument("--out"); q.add_argument("--tests", action="store_true"); q.add_argument("--fail", action="store_true", help="exit with 1 when something changed")
    q = s.add_parser("audit"); q.set_defaults(go=cmd_audit); q.add_argument("page"); q.add_argument("--repo", help="compare with the real values in this repo's .env and similar files")
    a = p.parse_args(); a.go(a)


if __name__ == "__main__":
    main()
