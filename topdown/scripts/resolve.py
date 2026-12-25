"""Who can call whom, from what the code declares: imports, packages, and the type of the thing a method is called on.

A name that matches is not a call. `getPath()` exists in half the classes of a big system. So for typed languages a call
only counts when the receiver's type is known to be that class, or an interface that class implements.
"""
import json
import os
import re
from collections import defaultdict

TYPED = (".java", ".kt", ".cs", ".scala")
DECL = re.compile(r"(?m)^[ \t]*(?:(?:@\w+(?:\([^)\n]*\))?|\[[^\]\n]*\])\s*)*(?:(?:public|private|protected|internal|static|final|abstract|sealed|partial|open|data|case|readonly|inner|unsafe|new)\s+)*(?:class|interface|record|struct|object|trait|enum(?:\s+class)?)\s+(\w+)(?:\s*<[^{\n]*?>)?([^{;]*)")
GENERIC_ARGS = re.compile(r"<[^<>]*>")


def bare(t):
    """List<Foo<Bar>> -> List"""
    return re.split(r"[<\[?!]", t.strip())[0].split(".")[-1]


class Resolver:
    def __init__(self, text, files, read):
        self.text, self.files, self.read = text, files, read
        self.where = defaultdict(set)  # type name -> files that declare it
        self.above = {}                # (file, type) -> names of the types it extends or implements
        self.pack, self.vars, self.words, self.seen, self.up = {}, {}, {}, {}, {}
        for f, t in text.items():
            if not f.endswith(TYPED): continue
            m = re.search(r"(?m)^\s*(?:package|namespace)\s+([\w.]+)", t)
            self.pack[f] = m[1] if m else ""
            for m in DECL.finditer(t):
                self.where[m[1]].add(f)
                tail = m[2]
                if f.endswith((".kt", ".cs")): tail = re.sub(r"^\s*\((?:[^()]|\([^()]*\))*\)", "", tail)  # a primary constructor
                while GENERIC_ARGS.search(tail): tail = GENERIC_ARGS.sub("", tail)
                tail = re.split(r"\bwhere\b|\bpermits\b", tail)[0]
                self.above.setdefault((f, m[1]), set()).update(x for x in re.findall(r"[A-Z]\w*", re.sub(r"\b(extends|implements|with|by)\b|\([^)]*\)", " ", tail)) if x != m[1])
        self.crates, self.projects, self.unit, self.full = {}, {}, {}, {}
        self.mods = []   # (module path, folder) of every go.mod
        self.packs = {}  # workspace package name -> folder
        for f in files:
            b = os.path.basename(f)
            if b == "go.mod":
                m = re.search(r"(?m)^module\s+(\S+)", read(f))
                if m: self.mods.append((m[1], os.path.dirname(f)))
            elif b == "package.json" and "node_modules" not in f:
                try: n = json.loads(read(f) or "{}").get("name")
                except (ValueError, AttributeError): n = None
                if isinstance(n, str): self.packs[n] = os.path.dirname(f)
            elif b == "Cargo.toml":
                m = re.search(r"\[package\][^\[]*?name\s*=\s*\"([^\"]+)", read(f))
                if m: self.crates[os.path.dirname(f)] = m[1].replace("-", "_")
            elif b.endswith(".csproj"):
                d = os.path.dirname(f)
                self.projects.setdefault(d, set()).update(os.path.dirname(os.path.normpath(os.path.join(d, x.replace("\\", "/")))).replace(os.sep, "/") for x in re.findall(r"<ProjectReference[^>]*Include=\"([^\"]+)", read(f)))
        self.mods.sort(key=lambda t: -len(t[0]))
        self.gone = {}

    # ---- types

    def see(self, f, t):
        """Which files a type name means in this file: its own, an import, the same package. Empty when the type isn't ours."""
        k = (f, t)
        if k in self.seen: return self.seen[k]
        all_ = self.where.get(t, set())
        text, pack = self.text[f], self.pack.get(f, "")
        if not all_ or f in all_: out = {f} if f in all_ else set()
        elif f.endswith(".cs"):
            ours = {g for g in all_ if g.endswith(".cs")}
            used = set(re.findall(r"(?m)^\s*(?:global\s+)?using\s+(?:static\s+)?([\w.]+)\s*;", text))
            near = {g for g in ours if self.pack[g] in used or pack == self.pack[g] or pack.startswith(self.pack[g] + ".")}
            out = near or (ours if len(ours) == 1 else set())
        else:
            m = re.search(rf"(?m)^\s*import\s+(?:static\s+)?([\w.]+)\.{t}\b(?!\s*\.\s*\w)", text)
            at = lambda g, p: self.pack[g] == p or f"{self.pack[g]}.{os.path.splitext(os.path.basename(g))[0]}" == p
            out = {g for g in all_ if at(g, m[1])} if m else {g for g in all_ if self.pack[g] == pack and not g.endswith(".cs")}
            if not m and not out:
                wild = re.findall(r"(?m)^\s*import\s+([\w.]+)\.(?:\*|_)", text)
                out = {g for g in all_ if any(at(g, w) for w in wild)}
        self.seen[k] = out
        return out

    def ups(self, g, t):
        """A type and everything it is also usable as, each with the file it is declared in."""
        k = (g, t)
        if k not in self.up:
            seen, todo = set(), [k]
            while todo:
                x = todo.pop()
                if x in seen: continue
                seen.add(x)
                for n in self.above.get(x, ()): todo += [(h, n) for h in self.see(x[0], n)]
            self.up[k] = seen
        return self.up[k]

    def variables(self, f):
        """name -> declared type, for fields, parameters and locals of a file."""
        if f not in self.vars:
            v, t = {}, re.sub(r"(?m)//.*$|^\s*\*.*$", "", self.text[f])
            if f.endswith((".kt", ".scala")):
                for m in re.finditer(r"\b(\w+)\s*:\s*([A-Z][\w.]*)", t): v.setdefault(m[1], bare(m[2]))
                for m in re.finditer(r"\bva[lr]\s+(\w+)\s*=\s*([A-Z]\w*)\s*[(<]", t): v.setdefault(m[1], m[2])
            else:
                for m in re.finditer(r"\b([A-Z][\w.]*(?:\s*<[^;(){}=]*?>)?(?:\[\]|\?)?)\s+(\w+)\s*(?=[;=,)]|\{\s*get|:\s)", t): v.setdefault(m[2], bare(m[1]))
                for m in re.finditer(r"\bvar\s+(\w+)\s*=\s*(?:await\s+)?new\s+([A-Z]\w*)", t): v[m[1]] = m[2]
            self.vars[f] = v
        return self.vars[f]

    def tokens(self, f):
        if f not in self.words: self.words[f] = set(re.findall(r"[A-Za-z_]\w+", self.text[f]))
        return self.words[f]

    def typed(self, f, g, cls, receiver):
        """Can a call in f, on this receiver, land in class cls of file g? True, False, or None for 'can't tell'."""
        if f != g and f.endswith(".cs") and not self.together(f, g): return False
        if not receiver or receiver in ("this", "super", "base", "self"):
            if f == g: return True
            return any(k[0] == f and (g, cls) in self.ups(*k) for k in self.own(f))
        if receiver[:1].isupper(): t = receiver
        else: t = self.variables(f).get(receiver)
        if t in (None, "var", "dynamic", "object", "Object"):  # the class itself has to be named here, at least
            return None if {cls, "I" + cls} & self.tokens(f) and g in self.see(f, cls) | self.see(f, "I" + cls) | ({g} if (g, cls) in self.above and {x for x in self.above[(g, cls)] if x == "I" + cls} else set()) else False
        meant = {(h, t) for h in self.see(f, t)}
        if not meant: return False  # not our type, so not our method
        return bool(meant & self.ups(g, cls)) or any((g, cls) in self.ups(*k) for k in meant)

    def own(self, f):
        """The types a file declares."""
        if "_own" not in self.__dict__:
            self._own = defaultdict(list)
            for k in self.above: self._own[k[0]].append(k)
        return self._own[f]

    # ---- what is built together

    def inside(self, table, f):
        """The project or crate folder that a file belongs to."""
        k = (id(table), f)
        if k not in self.unit:
            d = os.path.dirname(f)
            while d and d not in table: d = os.path.dirname(d)
            self.unit[k] = d if d in table else None
        return self.unit[k]

    def together(self, f, g):
        """Do these two C# files ever run in one program? Only when some project pulls both in."""
        a, b = self.inside(self.projects, f), self.inside(self.projects, g)
        if a is None or b is None or a == b: return True
        if not self.full:
            for p in self.projects:
                seen, todo = set(), [p]
                while todo:
                    x = todo.pop()
                    if x not in seen: seen.add(x); todo += self.projects.get(x, ())
                self.full[p] = seen
        return any(a in s and b in s for s in self.full.values())

    def crate(self, f, g, imports):
        a, b = self.inside(self.crates, f), self.inside(self.crates, g)
        return a == b or b is None or self.crates.get(b, "\0") in imports or re.search(rf"\b{re.escape(self.crates.get(b, chr(0)))}::", self.text[f]) is not None

    # ---- imports

    def go(self, f):
        """Folders of this repo that a Go file imports."""
        if f not in self.gone:
            out = set()
            for p in re.findall(r"(?m)^\s*(?:import\s+)?(?:[\w.]+\s+)?\"([^\"\s]+)\"", self.text[f]):
                for mod, d in self.mods:
                    if p == mod or p.startswith(mod + "/"):
                        out.add(os.path.normpath(os.path.join(d, p[len(mod) + 1:])).replace(os.sep, "/") if p != mod else d)
                        break
            self.gone[f] = out
        return self.gone[f]

    def packages(self, f):
        """Folders of workspace packages that a JavaScript file imports by name."""
        out = set()
        for x in re.findall(r"""(?:from|import|require\()\s*["']([^"'./][^"']*)["']""", self.text[f]):
            p = x.split("/")
            for n in ("/".join(p[:2]) if x.startswith("@") else p[0],):
                if n in self.packs: out.add(self.packs[n])
        return out
