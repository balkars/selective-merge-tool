"""Small readers for the two languages deployments are written in: YAML and Terraform's HCL.

Standard library only. Both keep line numbers, because every fact on the page has to say where it came from.
"""
import re

# ------------------------------------------------------------------ YAML


class Map(dict):
    """A mapping that remembers the line of each key."""
    def __init__(self, line=0):
        super().__init__()
        self.line, self.at = line, {}


class Seq(list):
    def __init__(self, line=0):
        super().__init__()
        self.line, self.at = line, []


KEY = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s"'#\[\]{},&*!|>%@`-][^#]*?|-[^\s#][^#]*?|<<)\s*:(?=\s|$)""")


def unquote(s):
    s = s.strip()
    if len(s) > 1 and s[0] == s[-1] == '"':
        return re.sub(r"\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|\n\s*|.)", lambda m: {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "0": "\0", "r": "\r", "e": "\x1b", " ": " "}.get(m[1], chr(int(m[1][1:], 16)) if m[1][0] in "ux" and len(m[1]) > 1 else ""), s[1:-1])
    if len(s) > 1 and s[0] == s[-1] == "'": return s[1:-1].replace("''", "'")
    return s


def bare(s):
    """Cut a trailing comment that isn't inside quotes."""
    q = None
    for i, c in enumerate(s):
        if q:
            if c == "\\" and q == '"': continue
            if c == q and not (q == '"' and s[i - 1] == "\\"): q = None
        elif c in "\"'" and (i == 0 or s[i - 1] in " [{,:"): q = c
        elif c == "#" and (i == 0 or s[i - 1] in " \t"): return s[:i].rstrip()
    return s.rstrip()


def closed(s):
    """Is a [flow] or "quoted" value finished?"""
    q, d = None, 0
    i = 0
    while i < len(s):
        c = s[i]
        if q:
            if c == "\\" and q == '"': i += 1
            elif c == q: q = None
        elif c in "\"'": q = c
        elif c in "[{": d += 1
        elif c in "]}": d -= 1
        i += 1
    return q is None and d <= 0


class Yaml:
    def __init__(self, text):
        self.raw = text.split("\n")
        self.anchors = {}
        self.i = 0

    def docs(self):
        out = []
        while self.i < len(self.raw):
            self.skip()
            if self.i >= len(self.raw): break
            if self.raw[self.i].startswith(("---", "...")):
                rest = self.raw[self.i][3:].strip()
                self.i += 1
                if rest and not rest.startswith("#"): self.raw[self.i - 1] = rest; self.i -= 1
                else: continue
            at = self.i
            v = self.node(0)
            if v is not None: out.append(v)
            if self.i == at: self.i += 1  # never stand still on something unexpected
        return out

    def skip(self):
        while self.i < len(self.raw):
            s = self.raw[self.i].strip()
            if s and not s.startswith("#") and not (s.startswith("%") and self.i < 3): return
            self.i += 1

    def peek(self):
        self.skip()
        if self.i >= len(self.raw) or self.raw[self.i].startswith(("---", "...")): return None, ""
        ln = self.raw[self.i].expandtabs(8)
        return len(ln) - len(ln.lstrip()), ln.strip()

    def node(self, least):
        ind, s = self.peek()
        if ind is None or ind < least: return None
        if s == "-" or s.startswith("- "): return self.seq(ind)
        if KEY.match(s): return self.map(ind)
        self.i += 1
        return self.scalar(s, ind, self.i)

    def seq(self, ind):
        out = Seq(self.i + 1)
        while True:
            n, s = self.peek()
            if n != ind or not (s == "-" or s.startswith("- ")): return out
            no = self.i + 1
            rest = s[1:].lstrip()
            if not rest or rest.startswith("#"):
                self.i += 1
                v = self.node(ind + 1)
            else:
                m = re.match(r"&([\w.-]+)\s*$", bare(rest))
                inner = ind + len(s) - len(rest)
                if m:
                    self.i += 1
                    v = self.anchors[m[1]] = self.node(ind + 1)
                elif rest == "-" or rest.startswith("- ") or (KEY.match(rest) and rest[0] not in "[{"):
                    self.raw[self.i] = " " * inner + rest
                    v = self.node(inner)
                else:
                    self.i += 1
                    v = self.scalar(rest, ind, no)
            out.append(v)
            out.at.append(no)

    def map(self, ind):
        out = Map(self.i + 1)
        while True:
            n, s = self.peek()
            if n != ind: return out
            m = KEY.match(s)
            if not m: return out
            k, no = unquote(m[1]), self.i + 1
            rest = s[m.end():].strip()
            self.i += 1
            v = self.value(rest, ind, no)
            if k == "<<":
                for src in (v if isinstance(v, Seq) else [v]):
                    if isinstance(src, dict):
                        for a, b in src.items():
                            if a not in out: out[a] = b; out.at[a] = getattr(src, "at", {}).get(a, no)
            else:
                out[k] = v
                out.at[k] = no

    def value(self, rest, ind, no):
        name = None
        m = re.match(r"&([\w.-]+)\s*", rest)
        if m: name, rest = m[1], rest[m.end():]
        tag = re.match(r"(![\w:.-]*)\s*", rest)
        if tag and not rest.startswith("!!"):
            rest = rest[tag.end():]
        elif tag: rest, tag = rest[tag.end():], None
        if m is None and tag:
            m2 = re.match(r"&([\w.-]+)\s*", rest)
            if m2: name, rest = m2[1], rest[m2.end():]
        if not rest or rest.startswith("#"):
            n, s = self.peek()
            v = None
            if n is not None and (n > ind or n == ind and (s == "-" or s.startswith("- "))): v = self.node(ind if n == ind else ind + 1)
        else: v = self.scalar(rest, ind, no)
        if tag and tag[1] != "!":
            t = Map(no)
            t[{"!Ref": "Ref", "!Sub": "Fn::Sub", "!GetAtt": "Fn::GetAtt"}.get(tag[1], "Fn::" + tag[1][1:])] = v
            v = t
        if name: self.anchors[name] = v
        return v

    def scalar(self, s, ind, no):
        if s[0] in "|>" and re.match(r"[|>][+-]?\d?[+-]?\s*(#.*)?$", s):
            lines, base = [], None
            while self.i < len(self.raw):
                ln = self.raw[self.i]
                if ln.strip():
                    n = len(ln) - len(ln.lstrip())
                    if n <= ind: break
                    base = n if base is None else base
                    lines.append(ln[min(base, n):])
                else: lines.append("")
                self.i += 1
            while lines and not lines[-1]: lines.pop()
            return ("\n" if s[0] == "|" else " ").join(lines) + ("" if "-" in s or not lines else "\n")
        if s[0] == "*":
            return self.anchors.get(bare(s)[1:].strip())
        if s[0] == "&" or s[0] == "!": return self.value(s, ind, no)
        if s[0] in "[{\"'":
            t = bare(s) if closed(bare(s)) else s
            while not closed(t) and self.i < len(self.raw):
                t += (" " if s[0] in "[{" else " ") + (bare(self.raw[self.i]) if s[0] in "[{" else self.raw[self.i]).strip()
                self.i += 1
            t = t.strip()
            return Flow(t, self.anchors, no).value() if t[:1] in "[{" else unquote(t)
        s = bare(s)
        while self.i < len(self.raw):  # a plain value that runs on to the next line
            ln = self.raw[self.i]
            t = ln.strip()
            if not t or len(ln) - len(ln.lstrip()) <= ind or t.startswith("#"): break
            s += " " + bare(t)
            self.i += 1
        return None if s in ("", "~", "null", "Null", "NULL") else s


class Flow:
    """[a, b] and {a: b} written on one line."""
    def __init__(self, s, anchors, no): self.s, self.i, self.a, self.no = s, 0, anchors, no

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in " \t\n": self.i += 1

    def value(self):
        self.ws()
        c = self.s[self.i:self.i + 1]
        if c == "[":
            out = Seq(self.no)
            self.i += 1
            while True:
                self.ws()
                if self.i >= len(self.s) or self.s[self.i] == "]": self.i += 1; return out
                if self.s[self.i] == ",": self.i += 1; continue
                at = self.i
                out.append(self.value()); out.at.append(self.no)
                self.ws()
                if self.s[self.i:self.i + 1] == ":" and not isinstance(out[-1], (dict, list)):
                    self.i += 1
                    m = Map(self.no); m[out.pop()] = self.value(); out.append(m)
                if self.i == at: self.i += 1
        if c == "{":
            out = Map(self.no)
            self.i += 1
            while True:
                self.ws()
                if self.i >= len(self.s) or self.s[self.i] == "}": self.i += 1; return out
                if self.s[self.i] == ",": self.i += 1; continue
                at = self.i
                k = self.value()
                self.ws()
                v = None
                if self.s[self.i:self.i + 1] == ":": self.i += 1; v = self.value()
                if isinstance(k, str): out[k] = v; out.at[k] = self.no
                if self.i == at: self.i += 1
        m = re.compile(r"!([\w:.-]+)\s*").match(self.s, self.i) if c == "!" else None
        if m and not m[1].startswith("!"):
            self.i = m.end()
            t = Map(self.no)
            t[{"Ref": "Ref", "Sub": "Fn::Sub", "GetAtt": "Fn::GetAtt"}.get(m[1], "Fn::" + m[1])] = self.value()
            return t
        if c and c in "\"'":
            j = self.i + 1
            while j < len(self.s) and self.s[j] != c: j += 2 if self.s[j] == "\\" and c == '"' else 1
            t, self.i = self.s[self.i:j + 1], j + 1
            return unquote(t)
        m = re.compile(r"[^,\[\]{}]*?(?=\s*(?:,|[\[\]{}]|:\s|:$|$))").match(self.s, self.i)
        t = m[0].strip()
        self.i = max(m.end(), self.i)
        if t.startswith("*"): return self.a.get(t[1:])
        return None if t in ("", "~", "null") else t


def load(text):
    """All documents in a YAML file, as Map, Seq and str. Never raises: a file it can't follow gives what it could read."""
    try: return Yaml(text).docs()
    except (RecursionError, IndexError, ValueError): return []


def dig(x, *path, default=None):
    for p in path:
        if isinstance(x, dict): x = x.get(p)
        elif isinstance(x, list) and isinstance(p, int) and len(x) > p: x = x[p]
        else: return default
    return default if x is None else x


def strings(x, key=""):
    """Every text value inside, with the key it sits under."""
    if isinstance(x, dict):
        for k, v in x.items(): yield from strings(v, k)
    elif isinstance(x, list):
        for v in x: yield from strings(v, key)
    elif isinstance(x, str): yield key, x


# ------------------------------------------------------------------ HCL (Terraform)

class Body:
    def __init__(self): self.attrs, self.blocks = {}, []

    def get(self, *types): return [(l, b, no) for t, l, b, no in self.blocks if t in types]


class Hcl:
    ID = re.compile(r"[A-Za-z_][\w-]*")

    def __init__(self, text): self.t, self.i = text, 0

    def line(self, at): return self.t.count("\n", 0, at) + 1

    def ws(self, nl=True):
        t = self.t
        while self.i < len(t):
            c = t[self.i]
            if c in " \t\r" or (nl and c == "\n"): self.i += 1
            elif c == "#" or t.startswith("//", self.i): self.i = (t.find("\n", self.i) + len(t) + 1) % (len(t) + 1)
            elif t.startswith("/*", self.i): self.i = t.find("*/", self.i) + 2 if t.find("*/", self.i) > 0 else len(t)
            else: return

    def string(self, i):
        """Index just past a quoted string that starts at i, minding ${ "nested" }."""
        t, i = self.t, i + 1
        while i < len(t):
            if t[i] == "\\": i += 2
            elif t[i] == '"': return i + 1
            elif t.startswith(("${", "%{"), i) and t[i - 1:i] != t[i]: i = self.brace(i + 1)
            else: i += 1
        return i

    def brace(self, i):
        t, d = self.t, 0
        while i < len(t):
            c = t[i]
            if c == '"': i = self.string(i); continue
            if c == "{": d += 1
            elif c == "}":
                d -= 1
                if not d: return i + 1
            i += 1
        return i

    def expr(self):
        t, a, d = self.t, self.i, 0
        out = []
        while self.i < len(t):
            c = t[self.i]
            if c == '"':
                j = self.string(self.i); out.append(t[self.i:j]); self.i = j; continue
            m = re.compile(r"<<-?\s*(\w+)[ \t]*\n").match(t, self.i)
            if m:
                e = re.compile(r"^[ \t]*" + m[1] + r"[ \t]*$", re.M).search(t, m.end())
                body = t[m.end():e.start() if e else len(t)]
                out.append('"' + body.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"')
                self.i = e.end() if e else len(t)
                continue
            if c == "#" or t.startswith("//", self.i): self.i = t.find("\n", self.i) if t.find("\n", self.i) >= 0 else len(t); continue
            if t.startswith("/*", self.i): self.i = t.find("*/", self.i) + 2 if t.find("*/", self.i) > 0 else len(t); continue
            if c in "([{": d += 1
            elif c in ")]}":
                if not d: break
                d -= 1
            elif c == "\n" and not d: break
            out.append(c)
            self.i += 1
        return "".join(out).strip()

    def body(self, top=True):
        b = Body()
        while True:
            self.ws()
            if self.i >= len(self.t) or self.t[self.i] == "}": self.i += 1; return b
            m = self.ID.match(self.t, self.i)
            if not m: self.i += 1; continue
            at, name = self.i, m[0]
            self.i = m.end()
            self.ws(False)
            if self.t[self.i:self.i + 1] == "=" and self.t[self.i + 1:self.i + 2] != "=":
                self.i += 1
                self.ws(False)
                b.attrs[name] = (self.expr(), self.line(at))
                continue
            labels = []
            while self.i < len(self.t) and self.t[self.i] != "{":
                if self.t[self.i] == '"': j = self.string(self.i); labels.append(self.t[self.i + 1:j - 1]); self.i = j
                else:
                    m = self.ID.match(self.t, self.i)
                    if not m: break
                    labels.append(m[0]); self.i = m.end()
                self.ws(False)
            if self.t[self.i:self.i + 1] != "{": self.i += 1; continue
            self.i += 1
            b.blocks.append((name, labels, self.body(False), self.line(at)))


TOK = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|([A-Za-z_][\w-]*)|(==|!=|<=|>=|&&|\|\||=>|\.\.\.|[-+*/%<>!?:,.()\[\]{}=]))")
LEVEL = {"||": 1, "&&": 2, "==": 3, "!=": 3, "<": 4, ">": 4, "<=": 4, ">=": 4, "+": 5, "-": 5, "*": 6, "/": 6, "%": 6}


class Expr:
    """Terraform expressions as small tuples: ('var', ['var','x']), ('if', c, a, b), ('str', parts)..."""
    def __init__(self, s): self.s, self.i, self.n = s, 0, 0

    def tok(self, take=False):
        m = re.compile(r"\s*").match(self.s, self.i)
        i = m.end()
        if i >= len(self.s): return None
        if self.s[i] == '"':
            j = Hcl(self.s).string(i)
            r = ("s", self.s[i + 1:j - 1])
        else:
            m = TOK.match(self.s, i)
            if not m: raise ValueError(self.s[i:i + 20])
            j = m.end()
            r = ("n", m[1]) if m[1] else ("i", m[2]) if m[2] else ("o", m[3])
        if take: self.i = j
        return r

    def eat(self, o):
        if self.tok() == ("o", o): self.tok(True); return True
        return False

    def need(self, o):
        if not self.eat(o): raise ValueError(f"expected {o}")

    def full(self):
        c = self.binary(1)
        if self.eat("?"):
            a = self.full()
            self.need(":")
            return ("if", c, a, self.full())
        return c

    def binary(self, lv):
        a = self.unary()
        while True:
            t = self.tok()
            if not t or t[0] != "o" or LEVEL.get(t[1], 0) < lv: return a
            self.tok(True)
            a = ("bin", t[1], a, self.binary(LEVEL[t[1]] + 1))

    def unary(self):
        for o in ("!", "-"):
            if self.eat(o): return ("un", o, self.unary())
        return self.post(self.atom())

    def post(self, a):
        while True:
            t = self.tok()
            if t == ("o", "."):
                self.tok(True)
                k = self.tok(True)
                a = ("get", a, None if k == ("o", "*") else k[1])
            elif t == ("o", "["):
                self.tok(True)
                if self.eat("*"): self.need("]"); a = ("get", a, None)
                else:
                    k = self.full(); self.need("]"); a = ("idx", a, k)
            else: return a

    def template(self, s):
        parts, i, buf = [], 0, ""
        h = Hcl(s)
        while i < len(s):
            if s.startswith("$${", i): buf += "${"; i += 3
            elif s.startswith("${", i):
                j = h.brace(i + 1)
                if buf: parts.append(buf); buf = ""
                parts.append(parse(s[i + 2:j - 1].strip("~")))
                i = j
            elif s[i] == "\\" and i + 1 < len(s): buf += {"n": "\n", "t": "\t"}.get(s[i + 1], s[i + 1]); i += 2
            else: buf += s[i]; i += 1
        if buf or not parts: parts.append(buf)
        return ("str", parts)

    def loop(self, end):
        names = [self.tok(True)[1]]
        while self.eat(","): names.append(self.tok(True)[1])
        self.tok(True)  # in
        coll = self.full()
        self.need(":")
        body = [self.full()]
        if self.eat("=>"): body.append(self.full()); self.eat("...")
        if self.tok() == ("i", "if"): self.tok(True); body.append(self.full())
        self.need(end)
        return ("for", names, coll, body)

    def atom(self):
        t = self.tok(True)
        if not t: raise ValueError("ended early")
        k, v = t
        if k == "n": return ("lit", float(v) if "." in v else int(v))
        if k == "s": return self.template(v)
        if k == "i":
            if v in ("true", "false", "null"): return ("lit", {"true": True, "false": False, "null": None}[v])
            if self.eat("("):
                args = []
                while not self.eat(")"):
                    args.append(self.full())
                    self.eat("..."); self.eat(",")
                return ("call", v, args)
            return ("name", v)
        if v == "(":
            a = self.full(); self.need(")"); return a
        if v == "[":
            if self.tok() == ("i", "for"): self.tok(True); return self.loop("]")
            out = []
            while not self.eat("]"): out.append(self.full()); self.eat(",")
            return ("list", out)
        if v == "{":
            if self.tok() == ("i", "for"): self.tok(True); return self.loop("}")
            out = []
            while not self.eat("}"):
                k = self.tok()
                key = self.full() if k == ("o", "(") else self.post(self.atom())
                key = ("str", [key[1]]) if key[0] == "name" else key
                if not self.eat("="): self.need(":")
                out.append((key, self.full()))
                self.eat(",")
            return ("obj", out)
        raise ValueError(v)


def parse(s):
    try: return Expr(s).full()
    except (ValueError, TypeError, RecursionError, IndexError):  # keep at least what it points at
        return ("list", [("get", ("get", ("name", m[1]), m[2]), m[3]) if m[3] else ("get", ("name", m[1]), m[2]) for m in re.finditer(r"\b([a-z][\w]*)\.([\w-]+)(?:\.([\w-]+))?", s)])
