"""Reads Helm charts without Helm.

A small evaluator for the part of Go's template language that charts use. Real Helm stops when a password isn't set or
a dependency hasn't been downloaded. This one only wants to know what would run, so it leaves such things empty and goes on.
It never runs anything and only reads files inside the chart. Every line it writes remembers where it came from: the
template, or the line of values.yaml that holds the number.
"""
import json
import math
import os
import re

from manifests import Map, Seq, dig, load


class Line(int):
    """A line number in another file than the document's own."""
    file = None

    def __new__(cls, n, file=None):
        x = int.__new__(cls, n)
        x.file = file
        return x


class Skip(Exception):
    """Something this reader doesn't know. The one expression stays empty."""


ODD = (Skip, ValueError, KeyError, IndexError, TypeError, AttributeError)
TOK = re.compile(r'\s*(?:(?P<s>"(?:[^"\\]|\\.)*"|`[^`]*`)|(?P<n>-?\d+(?:\.\d+)?)|(?P<v>\$\w*(?:\.\w+)*)|(?P<f>(?:\.\w+)+)|(?P<i>\w+)|(?P<o>:=|[|()=,.]))')


def typed(x):
    if isinstance(x, Map):
        m = Map(x.line)
        m.at = x.at
        for k, v in x.items(): m[k] = typed(v)
        return m
    if isinstance(x, list):
        s = Seq(getattr(x, "line", 0))
        s.at = getattr(x, "at", [])
        s.extend(typed(v) for v in x)
        return s
    if x in ("true", "false"): return x == "true"
    if isinstance(x, str) and re.fullmatch(r"-?\d+", x) and str(int(x)) == x: return int(x)
    if isinstance(x, str) and re.fullmatch(r"-?\d+\.\d+", x) and repr(float(x)) == x: return float(x)
    return None if x in ("null", "~") else x


def text(x):
    if x is None: return ""
    if isinstance(x, bool): return "true" if x else "false"
    return "map[]" if x == {} and isinstance(x, dict) else str(x)


def scalar(x):
    if x is None: return "null"
    if not isinstance(x, str): return text(x)
    return x if re.fullmatch(r"[A-Za-z_/][\w./@%+-]*(?: [\w./@%+-]+)*", x) and x.lower() not in ("true", "false", "null", "yes", "no", "on", "off", "y", "n") else json.dumps(x, ensure_ascii=False)


def to_yaml(x, ind=0):
    pad = "  " * ind
    if isinstance(x, dict):
        if not x: return pad + "{}"
        return "\n".join(f"{pad}{scalar(str(k))}: {to_yaml(v).strip()}" if not isinstance(v, (dict, list)) or not v else f"{pad}{scalar(str(k))}:\n{to_yaml(v, ind + (isinstance(v, dict)))}" for k, v in sorted(x.items(), key=lambda t: str(t[0])))
    if isinstance(x, (list, tuple)):
        if not x: return pad + "[]"
        return "\n".join(pad + "- " + to_yaml(v, ind + 1).lstrip(" ") for v in x)
    return pad + scalar(x)


def num(x):
    try: return int(float(x)) if not isinstance(x, bool) else int(x)
    except (TypeError, ValueError): return 0


def merge(a, b):
    """b fills what a leaves open."""
    out = Map(getattr(a, "line", 0))
    out.at = {**getattr(b, "at", {}), **getattr(a, "at", {})}
    out.update(b or {})
    for k, v in (a or {}).items(): out[k] = merge(v, b[k]) if isinstance(v, dict) and isinstance((b or {}).get(k), dict) else v
    return out


def into(over):
    """merge and mergeOverwrite change the first one they are given, and charts count on it."""
    def put(a, b):
        for k, v in (b or {}).items():
            if isinstance(v, dict) and isinstance(a.get(k), dict): put(a[k], v)
            elif over or not a.get(k) and a.get(k) is not False and a.get(k) != 0:
                a[k] = v
                if isinstance(a, Map) and k in getattr(b, "at", {}): a.at[k] = b.at[k]
        return a

    def all_of(a, *rest):
        a = Map() if a is None else a
        for b in rest: put(a, merge(b, {}) if isinstance(b, dict) else {})
        return a
    return all_of


def flt(x):
    try: return float(x or 0)
    except (TypeError, ValueError): return 0.0


def semver(rule, v):
    v = [int(x) for x in re.findall(r"\d+", v)[:3]] + [0, 0, 0]
    for part in re.split(r"[,\s]+(?=[<>=!~^])", rule.strip()):
        m = re.match(r"([<>=!~^]*)\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?", part)
        if not m: return True
        w = [int(m[2]), int(m[3] or 0), int(m[4] or 0)]
        if not {">=": v[:3] >= w, ">": v[:3] > w, "<": v[:3] < w, "<=": v[:3] <= w, "^": v[0] == w[0] and v[:3] >= w, "~": v[:2] == w[:2] and v[:3] >= w, "!=": v[:3] != w}.get(m[1], v[:3] == w): return False
    return True


def last(f): return lambda *a: f(a[-1], *a[:-1])


def tabs(s, n): return "\n".join(" " * num(n) + x for x in text(s).split("\n"))


def pick(d, *ks): return {k: v for k, v in (d or {}).items() if k in ks}


def put(d, k, v):
    if isinstance(d, dict): d[k] = v
    return d


def index(x, *ks):
    for k in ks: x = x.get(k) if isinstance(x, dict) else x[k] if isinstance(x, (list, tuple)) and isinstance(k, int) and k < len(x) else None
    return x


def go_printf(f, *a):
    a = list(a)

    def one(m):
        if m[0] == "%%": return "%"
        x = a.pop(0) if a else ""
        return json.dumps(text(x)) if m[0][-1] == "q" else text(x)
    return re.sub(r"%[-+0-9.]*[a-zA-Z%]", one, text(f))


FN = {
    "default": lambda d, *x: x[0] if x and x[0] else d, "coalesce": lambda *a: next((x for x in a if x), None), "empty": lambda x=None: not x, "ternary": lambda a, b, c: a if c else b,
    "quote": lambda *a: " ".join(json.dumps(text(x), ensure_ascii=False) for x in a if x is not None), "squote": lambda *a: " ".join("'" + text(x).replace("'", "''") + "'" for x in a),
    "toYaml": to_yaml, "toYamlPretty": to_yaml, "toJson": lambda x: json.dumps(x), "toRawJson": lambda x: json.dumps(x), "toPrettyJson": lambda x: json.dumps(x), "fromYaml": lambda t: next(iter([typed(d) for d in load(text(t))]), {}), "fromJson": lambda t: json.loads(text(t) or "{}"), "fromYamlArray": lambda t: next(iter([typed(d) for d in load(text(t))]), []), "toString": text,
    "indent": lambda n, s: tabs(s, n), "nindent": lambda n, s: "\n" + tabs(s, n), "trim": lambda s: text(s).strip(), "trunc": lambda n, s: text(s)[:num(n)] if num(n) >= 0 else text(s)[num(n):], "upper": lambda s: text(s).upper(), "lower": lambda s: text(s).lower(), "title": lambda s: text(s).title(), "nospace": lambda s: re.sub(r"\s", "", text(s)),
    "trimSuffix": lambda p, s: text(s)[:-len(p)] if p and text(s).endswith(p) else text(s), "trimPrefix": lambda p, s: text(s)[len(p):] if text(s).startswith(p) else text(s), "trimAll": lambda p, s: text(s).strip(p), "replace": lambda a, b, s: text(s).replace(text(a), text(b)), "contains": lambda a, s: text(a) in text(s), "hasPrefix": lambda p, s: text(s).startswith(p), "hasSuffix": lambda p, s: text(s).endswith(p),
    "splitList": lambda sep, s: text(s).split(sep), "split": lambda sep, s: {f"_{i}": x for i, x in enumerate(text(s).split(sep))}, "join": lambda sep, l: sep.join(text(x) for x in l or []), "print": lambda *a: "".join(text(x) for x in a), "println": lambda *a: " ".join(text(x) for x in a) + "\n", "printf": go_printf, "cat": lambda *a: " ".join(text(x) for x in a), "repeat": lambda n, s: text(s) * min(num(n), 100), "kebabcase": lambda s: re.sub(r"[_\s]+|(?<=[a-z])(?=[A-Z])", "-", text(s)).lower(), "snakecase": lambda s: re.sub(r"[-\s]+|(?<=[a-z])(?=[A-Z])", "_", text(s)).lower(),
    "regexMatch": lambda p, s: bool(re.search(p, text(s))), "mustRegexMatch": lambda p, s: bool(re.search(p, text(s))), "regexReplaceAll": lambda p, s, r: re.sub(p, re.sub(r"\$\{?(\d+)\}?", r"\\\1", r), text(s)), "regexReplaceAllLiteral": lambda p, s, r: re.sub(p, lambda m: r, text(s)), "regexFind": lambda p, s: (re.search(p, text(s)) or [""])[0], "regexSplit": lambda p, s, n: re.split(p, text(s)),
    "eq": lambda a, *b: any(a == x for x in b), "ne": lambda a, b: a != b, "not": lambda x: not x, "gt": lambda a, b: a > b, "ge": lambda a, b: a >= b, "lt": lambda a, b: a < b, "le": lambda a, b: a <= b,
    "int": num, "int64": num, "float64": flt, "atoi": num, "add": lambda *a: sum(num(x) for x in a), "add1": lambda x: num(x) + 1, "sub": lambda a, b: num(a) - num(b), "mul": lambda *a: math.prod(num(x) for x in a), "div": lambda a, b: num(a) // num(b), "mod": lambda a, b: num(a) % num(b), "mulf": lambda *a: math.prod(flt(x) for x in a), "divf": lambda a, b: flt(a) / flt(b), "addf": lambda *a: sum(flt(x) for x in a), "ceil": lambda x: math.ceil(flt(x)), "floor": lambda x: math.floor(flt(x)), "round": lambda x, n=0: round(flt(x), num(n)), "max": lambda *a: max(num(x) for x in a), "min": lambda *a: min(num(x) for x in a), "until": lambda n: list(range(min(num(n), 500))), "untilStep": lambda a, b, c: list(range(num(a), num(b), num(c) or 1))[:500],
    "list": lambda *a: list(a), "tuple": lambda *a: list(a), "dict": lambda *a: {text(a[i]): a[i + 1] if i + 1 < len(a) else "" for i in range(0, len(a), 2)}, "len": lambda x: len(x or ()), "index": index, "get": lambda d, k: (d or {}).get(k, ""), "set": put, "unset": lambda d, k: (d.pop(k, None), d)[1], "hasKey": lambda d, k: k in (d or {}), "keys": lambda *d: [k for x in d for k in x or {}], "values": lambda *d: [v for x in d for v in (x or {}).values()], "has": lambda x, l: x in (l or []), "append": lambda l, x: [*(l or []), x], "prepend": lambda l, x: [x, *(l or [])], "concat": lambda *l: [x for y in l for x in y or []], "first": lambda l: (l or [None])[0], "last": lambda l: (l or [None])[-1], "rest": lambda l: (l or [])[1:], "initial": lambda l: (l or [])[:-1], "uniq": lambda l: list(dict.fromkeys(map(text, l or []))), "without": lambda l, *x: [y for y in l or [] if y not in x], "compact": lambda l: [x for x in l or [] if x], "sortAlpha": lambda l: sorted(map(text, l or [])), "reverse": lambda l: list(l or [])[::-1], "slice": lambda l, a=0, b=None: l[a:b],
    "merge": into(False), "mustMerge": into(False), "mergeOverwrite": into(True), "mustMergeOverwrite": into(True), "deepCopy": lambda x: merge(x, {}) if isinstance(x, dict) else x, "mustDeepCopy": lambda x: merge(x, {}) if isinstance(x, dict) else x, "pick": pick, "omit": lambda d, *k: {a: b for a, b in (d or {}).items() if a not in k}, "dig": lambda *a: (lambda r: a[-2] if r is None else r)(index(a[-1] or {}, *a[:-2])),
    "kindIs": lambda k, x: k == kind(x), "typeIs": lambda k, x: k in (kind(x), "float64" if isinstance(x, (int, float)) and not isinstance(x, bool) else "", "[]interface {}" if isinstance(x, list) else "", "map[string]interface {}" if isinstance(x, dict) else ""), "kindOf": lambda x: kind(x), "typeOf": lambda x: kind(x), "semverCompare": lambda r, v: semver(text(r), text(v)), "lookup": lambda *a: {}, "required": lambda msg, x=None: x, "fail": lambda *a: "",
    "b64enc": lambda x: "", "b64dec": lambda x: "", "sha256sum": lambda x: "", "sha1sum": lambda x: "", "randAlphaNum": lambda n: "", "randAlpha": lambda n: "", "htpasswd": lambda *a: "", "genCA": lambda *a: {}, "genSignedCert": lambda *a: {}, "genSelfSignedCert": lambda *a: {}, "genPrivateKey": lambda *a: "", "derivePassword": lambda *a: "", "uuidv4": lambda: "", "now": lambda: "", "date": lambda *a: "", "adler32sum": lambda x: "0", "deepEqual": lambda a, b: a == b, "mustToYaml": to_yaml, "mustToJson": lambda x: json.dumps(x), "mustFromJson": lambda t: json.loads(text(t) or "{}"), "mustHas": lambda x, l: x in (l or []), "mustUniq": lambda l: list(dict.fromkeys(map(text, l or []))), "mustAppend": lambda l, x: [*(l or []), x], "any": lambda *a: any(a), "all": lambda *a: all(a), "seq": lambda *a: " ".join(map(str, range(num(a[0]) if len(a) > 1 else 1, num(a[-1]) + 1))),
}


def kind(x):
    return "invalid" if x is None else "bool" if isinstance(x, bool) else "float64" if isinstance(x, (int, float)) else "string" if isinstance(x, str) else "map" if isinstance(x, dict) else "slice"


class Files:
    """Files that sit in the chart. Nothing outside it, and nothing that holds secrets."""
    def __init__(self, root, bad): self.root, self.bad = os.path.realpath(root), bad

    def get(self, name):
        p = os.path.realpath(os.path.join(self.root, text(name)))
        if not p.startswith(self.root + os.sep) or not os.path.isfile(p) or os.path.getsize(p) > 500000 or self.bad(text(name)): return ""
        with open(p, encoding="utf-8", errors="replace") as f: return f.read()


def split(src):
    """[(text, line)] and [(action, line)], with the spaces trimmed where a dash asks for it."""
    out, i, line, eat = [], 0, 1, False
    for m in re.finditer(r"\{\{(-\s|-(?=/\*))?((?:\s*/\*.*?\*/\s*)|(?:\"(?:[^\"\\\n]|\\.)*\"|`[^`]*`|(?!\}\}).)*?)(\s-)?\}\}", src, re.S):
        t = src[i:m.start()]
        at = line
        if eat:
            s = t.lstrip()
            at += t[:len(t) - len(s)].count("\n")
            t = s
        out.append(("t", t.rstrip() if m[1] else t, at))
        line += src.count("\n", i, m.start())
        a = m[2].strip()
        if not a.startswith("/*"): out.append(("a", a, line))
        line += m[0].count("\n")
        i, eat = m.end(), bool(m[3])
    t = src[i:]
    s = t.lstrip() if eat else t
    out.append(("t", s, line + t[:len(t) - len(s)].count("\n")))
    return out


def tree(toks, i=0):
    """Nest if, range, with and define. Returns (nodes, next, the word that ended it)."""
    out = []
    while i < len(toks):
        k, x, no = toks[i]
        i += 1
        if k == "t":
            if x: out.append(("t", x, no))
            continue
        w = (re.match(r"\w+", x) or [""])[0]
        if w in ("end", "else"): return out, i, x
        if w in ("if", "with", "range", "define", "block"):
            arms, cond = [], x[len(w):].strip()
            while True:
                body, i, stop = tree(toks, i)
                arms.append((cond, body))
                if not stop.startswith("else"): break
                cond = stop[4:].strip()
                cond = re.sub(r"^(if|with)\s+", "", cond) or None
            out.append((w, arms, no))
        else: out.append(("a", x, no))
    return out, i, ""


class Chart:
    def __init__(self, root, folder, bad, budget=4_000_000):
        self.root, self.folder, self.defs, self.left, self.missed, self.deep = root, folder, {}, budget, set(), 0
        self.files = Files(root / folder, bad)

    # ---- expressions

    def words(self, s):
        out, i = [], 0
        while i < len(s) and s[i:].strip():
            m = TOK.match(s, i)
            if not m: raise Skip(s)
            space = i > 0 and s[i].isspace()
            out.append((m.lastgroup, m[m.lastgroup], space))
            i = m.end()
        return out

    def pipe(self, w, env, end=None):
        """a b c | f | g x"""
        val, have = None, False
        while True:
            val, have = self.call(w, env, [val] if have else []), True
            if w and w[0][1] == "|" and w[0][0] == "o": w.pop(0); continue
            return val

    def call(self, w, env, given):
        if not w: raise Skip("empty")
        k, x, _ = w[0]
        if k == "i" and x not in ("true", "false", "nil"):
            w.pop(0)
            if x in ("and", "or"):
                val, stop = None, False
                rest = []
                while w and w[0][1] not in ("|", ")"):
                    if stop: self.skip(w); continue
                    val = self.atom(w, env)
                    stop = not val if x == "and" else bool(val)
                if given and not stop: val = given[0]
                return val
            args = self.args(w, env) + given
            if x == "include": return self.include(args[0], args[1] if len(args) > 1 else None, env)
            if x == "tpl": return self.run(text(args[0]), args[1] if len(args) > 1 else env["."], env, "tpl")
            if x not in FN: raise Skip(x)
            try: return FN[x](*args)
            except Skip: raise
            except Exception as e: raise Skip(f"{x}: {e}")
        val = self.atom(w, env)
        args = self.args(w, env) + given
        if callable(val): return val(*args)
        return val

    def args(self, w, env):
        out = []
        while w and w[0][1] not in ("|", ")", ",") : out.append(self.atom(w, env))
        return out

    def skip(self, w):
        k, x, _ = w.pop(0)
        if x == "(" and k == "o":
            deep = 1
            while w and deep:
                y = w.pop(0)
                deep += (y[1] == "(") - (y[1] == ")") if y[0] == "o" else 0
        while w and w[0][0] == "f" and not w[0][2]: w.pop(0)

    def atom(self, w, env):
        k, x, _ = w.pop(0)
        if k == "s": val = x[1:-1] if x[0] == "`" else re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t", "r": "\r"}.get(m[1], m[1]), x[1:-1])
        elif k == "n": val = float(x) if "." in x else int(x)
        elif k == "v":
            name, *path = x[1:].split(".")
            if name not in env["$"]: raise Skip(x)
            val = self.field(env["$"][name], path)
        elif k == "f": val = self.field(env["."], x[1:].split("."))
        elif x == ".": val = env["."]
        elif k == "i": val = {"true": True, "false": False, "nil": None}[x] if x in ("true", "false", "nil") else self.call([(k, x, False)], env, [])
        elif x == "(":
            val = self.pipe(w, env)
            if w and w[0][1] == ")": w.pop(0)
        else: raise Skip(x)
        while w and w[0][0] == "f" and not w[0][2]: val = self.field(val, w.pop(0)[1][1:].split("."))
        return val

    def field(self, x, path):
        for i, p in enumerate(path):
            if isinstance(x, Files):
                if p == "Get": return x.get
                return lambda *a: {} if p == "Glob" else ""
            if isinstance(x, dict) and "Has" == p and x.get("__api"): return lambda v: bool(re.match(r"(v1|apps|batch|policy|autoscaling|rbac\.|networking\.k8s\.io|apiextensions)", text(v)))
            if isinstance(x, Map) and p in x.at and getattr(x.at[p], "file", None): self.origin = x.at[p]
            x = x.get(p) if isinstance(x, dict) else None
        return x

    def value(self, s, env):
        w = self.words(s)
        val = self.pipe(w, env)
        if w: raise Skip(s)
        return val

    def truth(self, s, env):
        """(value, new variable or None) for if and with."""
        m = re.match(r"(\$\w+)\s*:?=\s*(.*)", s, re.S)
        try: v = self.value(m[2] if m else s, env)
        except ODD as e:
            self.missed.add(str(e)[:60])
            v = None
        return v, m[1][1:] if m else None

    # ---- rendering

    def include(self, name, dot, env):
        if name not in self.defs: raise Skip(f"include {name}")
        if self.deep > 60: raise Skip("too deep")
        self.deep += 1
        try: return "".join(p[0] for p in self.walk(self.defs[name], {".": dot, "$": {"": dot}}))
        finally: self.deep -= 1

    def run(self, src, dot, env=None, name=""):
        if "{{" not in src: return src
        nodes = tree(split(src))[0]
        self.define(nodes)
        return "".join(p[0] for p in self.walk(nodes, {".": dot, "$": {"": dot}}))

    def define(self, nodes):
        for k, x, *_ in nodes:
            if k in ("define", "block"):
                m = re.match(r"\"([^\"]+)\"", x[0][0])
                if m: self.defs.setdefault(m[1], x[0][1])

    def walk(self, nodes, env):
        out = []
        env = {".": env["."], "$": dict(env["$"]) if not env.get("own") else env["$"]}
        for k, x, no in nodes:
            if self.left < 0: return out
            if k == "t":
                self.left -= len(x)
                out.append((x, no, None))
            elif k == "a":
                m = re.match(r"\$(\w+)\s*(:?=)(?!=)\s*(.*)", x, re.S)
                self.origin = None
                try:
                    if m:
                        v = self.value(m[3], env)
                        self.bind(env, m[1], v, m[2] == ":=")
                        continue
                    m = re.match(r"template\s+\"([^\"]+)\"\s*(.*)", x, re.S)
                    v = self.include(m[1], self.value(m[2], env) if m[2] else None, env) if m else self.value(x, env)
                    v = text(v)
                    self.left -= len(v)
                    out.append((v, no, 0 if re.match(r"include|template|tpl", x) else self.origin or 0))
                except ODD as e:
                    self.missed.add(str(e)[:60])
                    if m and not x.startswith("template"): self.bind(env, m[1], None, m[2] == ":=")
            elif k in ("if", "with"):
                for cond, body in x:
                    v, name = (True, None) if cond is None else self.truth(cond, env)
                    if not v: continue
                    e = {".": v if k == "with" and cond is not None else env["."], "$": Scope(env["$"])}
                    if name: e["$"][name] = v
                    out += self.walk(body, {**e, "own": 1})
                    break
            elif k == "range":
                cond, body = x[0]
                m = re.match(r"(?:\$(\w+)\s*(?:,\s*\$(\w+)\s*)?:=\s*)?(.*)", cond, re.S)
                try: v = self.value(m[3], env)
                except ODD as e:
                    self.missed.add(str(e)[:60])
                    v = None
                if isinstance(v, (int,)) and not isinstance(v, bool): v = list(range(min(v, 500)))
                pairs = sorted(v.items(), key=lambda t: str(t[0])) if isinstance(v, dict) else list(enumerate(v)) if isinstance(v, (list, tuple)) else []
                for a, b in pairs[:500]:
                    e = {".": b, "$": Scope(env["$"])}
                    if m[2]: e["$"][m[1]], e["$"][m[2]] = a, b
                    elif m[1]: e["$"][m[1]] = b
                    out += self.walk(body, {**e, "own": 1})
                if not pairs and len(x) > 1: out += self.walk(x[1][1], env)
            elif k == "block": out += self.walk(x[0][1], env)
        return out

    def bind(self, env, name, v, new):
        s = env["$"]
        while not new and isinstance(s, Scope) and name not in s.own and s.up is not None: s = s.up
        s[name] = v


class Scope(dict):
    """Variables set inside a block with = change the outer ones, as in Go."""
    def __init__(self, up):
        super().__init__(up)
        self.up, self.own = up, set()

    def __setitem__(self, k, v):
        self.own.add(k)
        dict.__setitem__(self, k, v)

    def __getitem__(self, k): return dict.__getitem__(self, k) if k in self.own or not isinstance(self.up, dict) or k not in self.up else self.up[k]


def mark(x, f):
    """Tag every line of values.yaml with its file."""
    if isinstance(x, Map):
        x.at = {k: Line(v, f) for k, v in x.at.items()}
        for v in x.values(): mark(v, f)
    elif isinstance(x, list):
        for v in x: mark(v, f)
    return x


def release(h, folder):
    """Installed under the chart's own name, so that names come out short: onyx-api-server, not app-onyx-api-server."""
    meta = next(iter(load(h.read(h.root, f"{folder}/Chart.yaml" if folder != "." else "Chart.yaml"))), {}) or {}
    return re.sub(r"[^a-z0-9-]", "-", str(meta.get("name") or "app").lower())[:50].strip("-") or "app"


def documents(h, folder, values=None, glob=None, defs=None, name=None, deep=0):
    """[(template file, document)] of a chart with its default values, the charts it needs but doesn't hold, and what couldn't be read."""
    get = lambda f: h.read(h.root, f"{folder}/{f}".lstrip("./") if folder == "." else f"{folder}/{f}")
    meta = next(iter(load(get("Chart.yaml"))), {}) or {}
    own = mark(typed(next(iter(load(get("values.yaml"))), Map())), f"{folder}/values.yaml") if not h.SECRET_FILE.search("values.yaml") else Map()
    own = own if isinstance(own, dict) else Map()
    values = merge(values, own) if values else own
    if glob: values["global"] = merge(values.get("global") or {}, glob)
    name = name or release(h, folder)
    c = Chart(h.root, folder, lambda n: bool(h.SECRET_FILE.search(n)))
    if defs is not None: c.defs = defs
    title = str(meta.get("name") or folder.split("/")[-1])
    out, needs, bad = [], [], []
    subs = os.path.join(h.root, folder, "charts")
    held = {d: f"{folder}/charts/{d}" for d in sorted(os.listdir(subs)) if os.path.isfile(os.path.join(subs, d, "Chart.yaml"))} if os.path.isdir(subs) else {}
    asked = [d for d in dig(meta, "dependencies", default=[]) or [] if isinstance(d, dict)]
    if not asked and os.path.isfile(os.path.join(h.root, folder, "requirements.yaml")): asked = [d for d in dig(next(iter(load(get("requirements.yaml"))), {}), "dependencies", default=[]) or [] if isinstance(d, dict)]
    plan = []
    for d in asked:
        n, alias = str(d.get("name")), str(d.get("alias") or d.get("name"))
        on = next((v for p in str(d.get("condition") or "").split(",") if p.strip() for v in [index(values, *p.strip().split("."))] if isinstance(v, bool)), True)
        tags = [index(values, "tags", t) for t in d.get("tags") or []]
        if not on or not d.get("condition") and any(isinstance(t, bool) for t in tags) and not any(tags): held.pop(n, None); continue
        where = held.pop(n, None)
        repo = str(d.get("repository") or "")
        if not where and repo.startswith("file://"):
            p = os.path.normpath(os.path.join(folder, repo[7:])).replace(os.sep, "/")
            where = p if not p.startswith("..") and os.path.isfile(os.path.join(h.root, p, "Chart.yaml")) else None
        if where:
            plan.append((where, alias))
            h.__dict__.setdefault("nested", set()).add(where)
        else: needs.append({"name": n, "alias": alias, "from": f"{folder}/Chart.yaml:{getattr(d, 'line', 1)}", "values": index(values, alias) or {}})
    plan += [(p, d) for d, p in held.items()]
    texts = {}
    for up, _, fs in sorted(os.walk(os.path.join(h.root, folder, "templates"))):
        for f in sorted(fs):
            p = os.path.relpath(os.path.join(up, f), h.root).replace(os.sep, "/")
            if f.endswith((".yaml", ".yml", ".tpl")) and "/templates/tests/" not in p: texts[p] = tree(split(h.read(h.root, p)))[0]
    for p, t in texts.items():
        c.define(t)
        c.defs.setdefault(f"{title}/{p[len(folder) + 1:] if folder != '.' else p}", t)
    if deep < 4:
        for p, alias in plan:
            a, b, x = documents(h, p, index(values, alias) if isinstance(index(values, alias), dict) else Map(), values.get("global") if isinstance(values.get("global"), dict) else None, c.defs, name, deep + 1)
            out += a; needs += b; bad += x
    base = {"Values": values, "Chart": {**{k[0].upper() + k[1:]: v for k, v in meta.items() if k}, "Name": title, "AppVersion": str(meta.get("appVersion") or ""), "Version": str(meta.get("version") or "")}, "Release": {"Name": name or release(h, folder), "Namespace": "default", "Service": "Helm", "IsInstall": True, "IsUpgrade": False, "Revision": 1},
            "Capabilities": {"APIVersions": {"__api": True}, "KubeVersion": {"Version": "v1.34.0", "GitVersion": "v1.34.0", "Major": "1", "Minor": "34"}, "HelmVersion": {"Version": "v3.19.0"}}, "Files": c.files, "Subcharts": {}}
    for p, nodes in texts.items():
        if p.endswith(".tpl"): continue
        c.missed, c.left = set(), 4_000_000
        dot = {**base, "Template": {"Name": p, "BasePath": f"{title}/templates"}}
        try: pieces = c.walk(nodes, {".": dot, "$": {"": dot}})
        except RecursionError: bad.append(p); continue
        docs, wrong = parse(pieces, p)
        out += [(p, d) for d in docs]
        if wrong: bad.append(p)
    return out, needs, bad


def parse(pieces, file):
    """The written lines as documents, with each line number pointing back to where it was written."""
    lines, tags = [""], [[None, None]]
    for t, no, origin in pieces:
        for i, part in enumerate(t.split("\n")):
            if i: lines.append(""); tags.append([None, None])
            lines[-1] += part
            if part.strip():
                if tags[-1][0] is None: tags[-1][0] = no + (i if origin is None else 0)  # what an expression wrote belongs to the expression's line
                if origin: tags[-1][1] = origin
    out, wrong, cur, start = [], 0, [], 0
    chunks = []
    for i, l in enumerate(lines + ["---"]):
        if re.match(r"---(\s|$)", l):
            chunks.append((start, cur))
            cur, start = [], i + 1
        else: cur.append(l)
    for start, ls in chunks:
        t = "\n".join(ls)
        if not re.search(r"(?m)^kind:", t): continue
        try: ds = load(t)
        except Exception: wrong += 1; continue
        for d in ds:
            if isinstance(d, Map) and isinstance(dig(d, "metadata", "name"), str): d["metadata"]["name"] = d["metadata"]["name"].rstrip("-")
            if isinstance(d, Map) and d.get("kind"): out.append(relabel(d, tags, start, file))
            elif d: wrong += 1
    return out, wrong


def relabel(x, tags, start, file):
    def to(n):
        t = tags[start + n - 1] if 0 < n and start + n - 1 < len(tags) else [None, None]
        return t[1] if t[1] is not None else t[0] or n
    if isinstance(x, Map):
        x.line = int(tags[start + x.line - 1][0] or x.line) if start + x.line - 1 < len(tags) else x.line
        x.at = {k: to(v) for k, v in x.at.items()}
        for v in x.values(): relabel(v, tags, start, file)
    elif isinstance(x, list):
        if getattr(x, "at", None): x.at = [to(v) for v in x.at]
        for v in x: relabel(v, tags, start, file)
    return x
