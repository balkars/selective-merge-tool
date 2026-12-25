"""Which code a deployed box runs.

The deployment files say it: a start command, or the image and the Dockerfile it was built from. That is the bridge
between a box in the wiring and a room in the city. Nothing here is guessed from names alone; when it isn't clear, it stays empty.
"""
import json
import os
import re
from collections import Counter

from manifests import dig

CODE = re.compile(r"\.(py|js|mjs|cjs|ts|tsx|rb|php|go|rs|java|kt|cs|ex|exs|sh)$")
SIDE = re.compile(r"(^|/)(tests?|examples?|node_modules|vendor|docs?|fixtures|testdata)/")
MODULE = re.compile(r"(?:\bpython[\d.]*(?:\s+-[uOBIs]+)*\s+-m\s+(?!uvicorn|gunicorn|hypercorn|celery|flask|streamlit|pytest|pip|http\.server|alembic|debugpy|opentelemetry)|\b(?:uvicorn|gunicorn|hypercorn|daphne|granian)\s+(?:-(?:-[\w-]+(?:=\S+)?|\w)\s+(?:[\w.:/$={}-]+\s+)??)*?|\bcelery\s+(?:-A|--app)[ =]|\bflask\s+--app\s+|\b(?:arq|dramatiq)\s+)([A-Za-z_][\w.]*)(?::[\w.()]+)?")
FILE = re.compile(r"(?:\b(?:python[\d.]*(?:\s+-[uOBIs]+)*|node|nodejs|bun(?:\s+run)?|tsx|ts-node|nodemon|ruby|php|fastapi run|streamlit run|bash|sh)\s+(?:--?[\w-]+(?:=\S+)?\s+)*|(?:^|[\s;&]))((?:[\w.@-]+/|\.?/)*[\w.-]+\.(?:py|js|mjs|cjs|ts|rb|php|sh))\b")


def words(x):
    """A command as one line of text, from a list or a string."""
    return " ".join(str(y) for y in x if y is not None) if isinstance(x, (list, tuple)) else str(x or "")


def image(x):
    """registry/team/name:tag -> name"""
    x = re.sub(r"\$\{\w+:?-([^{}]*(?:\{[^{}]*\})?[^{}]*)\}", r"\1", str(x or ""))
    return re.split(r"[:@]", x.split("/")[-1])[0].lower() if x else ""


class Starts:
    def __init__(self, h):
        self.h = h
        self.files = [f for f in h.files if not SIDE.search(f)]
        self.known = set(self.files)
        self.docker = {f for f in self.files if re.search(r"(^|/)(Dockerfile|Containerfile)[^/]*$|\.Dockerfile$", f)}
        self.byname = {}
        self.built = {}  # image name -> (folder, Dockerfile), learned from Compose files and folder names

    def learn(self, img, folder, dockerfile="", target=""):
        if img and folder is not None and (not folder or (self.h.root / folder).is_dir()): self.built.setdefault(image(img), (folder, dockerfile, target))

    def under(self, folder, tail):
        """The file with this ending, as close to the folder as possible. Two equally good ones are no answer."""
        pre = folder.rstrip("/") + "/" if folder and folder != "." else ""
        if pre + tail in self.known: return pre + tail
        hit = sorted((f for f in self.files if f.startswith(pre) and f.endswith("/" + tail)), key=lambda f: f.count("/"))
        return hit[0] if len(hit) == 1 or len(hit) > 1 and hit[0].count("/") < hit[1].count("/") else None

    def module(self, folder, name):
        p = name.strip(".").replace(".", "/")
        for tail in (p + ".py", p + "/__main__.py", p + "/__init__.py", p + "/app.py", p + "/celery.py"):
            f = self.under(folder, tail)
            if f: return f

    def read(self, f):
        return self.h.read(self.h.root, f) if f and not self.h.SECRET_FILE.search(f) else ""

    def command(self, folder, text, deep=0):
        """Every code file this command starts, in order."""
        out = []
        text = re.sub(r"\$\{\w+:?-([^{}]*)\}", r"\1", text).replace('"', " ").replace("'", " ").replace(",", " ")
        for m in MODULE.finditer(text): out.append((m.start(), self.module(folder, m[1])))
        for m in FILE.finditer(text):
            tail = re.sub(r"^(\.?/)?((usr/src/)?app/|srv/|opt/[\w-]+/|code/|workspace/)?", "", m[1])
            f = self.under(folder, tail) or self.under(folder, tail.split("/")[-1]) if tail else None
            if f and f.endswith(".sh"):
                more = self.command(folder, self.read(f)[:20000], deep + 1) if deep < 3 else []
                out += [(m.start(), x) for x in more] or []
            else: out.append((m.start(), f))
        if deep < 3:
            m = re.search(r"supervisord", text)
            if m:
                f = next((f for f in self.files if f.startswith(folder.rstrip("/") + "/" if folder and folder != "." else "") and re.search(r"supervisord?[\w.-]*\.conf$", f)), None)
                for i, line in enumerate(re.findall(r"(?m)^command\s*=\s*(.+)", self.read(f)) if f else []): out += [(m.start() + i / 100, x) for x in self.command(folder, line, deep + 1)]
            m = re.search(r"\b(?:npm|yarn|pnpm|bun)\s+(?:run\s+)?(start[\w:-]*|serve|prod[\w:-]*)\b", text)
            p = f"{folder}/package.json".lstrip("./") if folder in ("", ".") else f"{folder}/package.json"
            if m and p in self.h.files:
                try: s = (json.loads(self.read(p)).get("scripts") or {}).get(m[1]) or ""
                except ValueError: s = ""
                if s: out += [(m.start(), x) for x in self.command(folder, s, deep + 1)]
        seen, res = set(), []
        for _, f in sorted((x for x in out if x[1]), key=lambda x: x[0]):
            if f not in seen: seen.add(f); res.append(f)
        return res

    def programs(self):
        """binary name -> file with its main function, as the build files say it: go build -o /x ./cmd/y, or [[bin]] in Cargo.toml."""
        if "_programs" not in self.__dict__:
            out = self._programs = {}
            for f in self.h.files:
                b, d = os.path.basename(f), os.path.dirname(f)
                if f in self.docker or b in ("Makefile", "Taskfile.yml", "Taskfile.yaml", "Justfile") or re.match(r"\.goreleaser[\w.-]*\.ya?ml$", b):
                    t = re.sub(r"\\\s*\n\s*", " ", self.read(f))
                    for m in re.finditer(r"go build\b([^\n&|;]*)", t):
                        o = re.search(r"-o[ =]*(\S+)", m[1])
                        p = re.findall(r"(?:^|\s)(\.{0,2}/?[\w.-]+(?:/[\w.-]+)*/?)\s*$", re.sub(r"\s-o[ =]*\S+", " ", m[1]).strip())
                        if not p: continue
                        p = re.sub(r"^\./|/$", "", p[0])
                        g = next((x for x in (f"{d}/{p}" if d else p, p) for x in ([x] if x.endswith(".go") else [x + "/main.go"]) if x in self.known), None) or self.under("", p if p.endswith(".go") else p + "/main.go")
                        if g: out.setdefault(os.path.basename((o[1] if o else p).rstrip("/")).strip("\"'"), g)
                    for m in re.finditer(r"main:\s*(\S+)[\s\S]{0,200}?binary:\s*(\S+)", t if "goreleaser" in b else ""):
                        g = self.under("", re.sub(r"^\./", "", m[1]).rstrip("/") + ("" if m[1].endswith(".go") else "/main.go"))
                        if g: out.setdefault(m[2], g)
                elif b == "Cargo.toml":
                    t = self.read(f)
                    for m in re.finditer(r"\[\[bin\]\]([^\[]*)", t):
                        n, p = re.search(r"name\s*=\s*\"([^\"]+)", m[1]), re.search(r"path\s*=\s*\"([^\"]+)", m[1])
                        g = f"{d}/{p[1]}".lstrip("/") if n and p else f"{d}/src/bin/{n[1]}.rs".lstrip("/") if n else ""
                        if g in self.known: out.setdefault(n[1], g)
                    n = re.search(r"\[package\][^\[]*?name\s*=\s*\"([^\"]+)", t)
                    if n and f"{d}/src/main.rs".lstrip("/") in self.known: out.setdefault(n[1], f"{d}/src/main.rs".lstrip("/"))
            for f in self.files:  # cmd/worker/main.go is the program "worker"
                m = re.search(r"(?:^|/)(?:cmd|cmds|bin)/([\w.-]+)/main\.go$", f)
                if m: out.setdefault(m[1], f)
        return self._programs

    def mains(self):
        """Every Go file with a main function, by the names people give its box: the file's own, or its folder's."""
        if "_mains" not in self.__dict__:
            out = self._mains = {}
            flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
            for f in self.files:
                if f.endswith(".go") and not f.endswith("_test.go"):
                    t = self.read(f)
                    if re.search(r"(?m)^package main\b", t[:4000]) and re.search(r"(?m)^func main\(\)", t):
                        for n in (os.path.basename(f)[:-3], os.path.basename(os.path.dirname(f))):
                            if n != "main" and len(n) > 1: out[flat(n)] = None if out.get(flat(n), f) != f else f  # two of them are no answer
        return self._mains

    def program(self, text):
        """The first word of a command, when it is a program that this repo builds."""
        for part in re.split(r"&&|;|\|\||\bexec\b", re.sub(r"[\"',\[\]]", " ", text)):
            w = part.split()
            while w and ("=" in w[0] or w[0] in ("sh", "/bin/sh", "bash", "/bin/bash", "-c", "-ec", "sudo", "tini", "/tini", "/sbin/tini", "dumb-init", "--", "/usr/bin/dumb-init")): w.pop(0)
            if not w or w[0].startswith("-"): continue
            m = re.search(r"--bin[ =]+([\w-]+)", part)
            if m and m[1] in self.programs(): return self.programs()[m[1]]
            f = self.programs().get(os.path.basename(w[0]))
            if f: return f

    def stages(self, t, target=""):
        """CMD and ENTRYPOINT of the stage that is built: the named one, or the last. A stage takes over what it doesn't say itself."""
        out, last_ = {}, ""
        for m in re.finditer(r"(?ims)^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?[^\n]*\n(.*?)(?=^\s*FROM\s|\Z)", t):
            name = (m[2] or f"#{len(out)}").lower()
            cmd = dict(out.get(m[1].lower(), {}))
            cmd.update({k.upper(): re.sub(r"^\[|\]\s*$", "", v.strip()) for k, v in re.findall(r"(?im)^\s*(CMD|ENTRYPOINT)\s+(.+)", m[3])})
            out[name], last_ = cmd, name
        return out.get(target.lower()) or out.get(last_, {}) if not target or target.lower() in out else {}

    def dockerfile(self, folder, name="", target=""):
        """What the image starts when nobody says otherwise."""
        pre = folder.rstrip("/") + "/" if folder and folder != "." else ""
        f = next((x for x in (pre + (name or "Dockerfile"), name, pre + "Dockerfile") if x and x in self.docker), None)
        t = re.sub(r"\\\s*\n\s*", " ", self.read(f)) if f else ""
        cmd = self.stages(t, target)
        text = " ".join(cmd.get(k, "") for k in ("ENTRYPOINT", "CMD"))
        got = self.command(folder, text)
        p = self.program(text)
        return got or ([p] if p else self.main(folder, text))

    def main(self, folder, text=""):
        """Compiled programs: the file with the main function."""
        pre = folder.rstrip("/") + "/" if folder and folder != "." else ""
        mine = [f for f in self.files if f.startswith(pre)]
        if len(mine) > 4000: return []
        name = re.sub(r"\W+$", "", (re.findall(r"/?([\w-]+)(?=\s|\"|$)", text) or [""])[0])
        jvm = [f for f in mine if re.search(r"(Application|Main|Program|App)\.(java|kt)$", f)]
        hit = [f for f in mine if f.endswith((f"cmd/{name}/main.go", f"/{name}/main.go"))] if name else []
        hit = hit or [f for f in mine if f == pre + "main.go"] or [f for f in jvm if re.search(r"@SpringBootApplication|static void main|fun main", self.read(f))] or [f for f in mine if f.endswith("/Program.cs") or f == pre + "Program.cs"] or [f for f in mine if f == pre + "src/main.rs"]
        return hit[:1] if len(hit) == 1 else sorted(hit, key=lambda f: f.count("/"))[:1] if hit and sorted(x.count("/") for x in hit)[:2] != [hit[0].count("/")] * 2 else []

    def box(self, name, img="", build=None, command=None):
        """(files it starts in, folder its image is built from)"""
        folder, dock, target = (*(build or self.built.get(image(img), (None, ""))), "", "")[:3]
        if folder is None and image(img):  # no build instructions: the folder that holds a Dockerfile and carries the image's name
            flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
            want = {flat(image(img)), flat(name)}
            hit = [d for d in {os.path.dirname(f) for f in self.docker} if d and any(flat(p) in want for p in d.split("/")[-2:])]
            folder = min(hit, key=len) if hit and all(d.startswith(min(hit, key=len)) for d in hit) else None
        got = self.command(folder or "", command) if command else []
        if not got and command:
            p = self.program(command)
            if p: got = [p]
        if not got and folder is not None: got = self.dockerfile(folder, dock, target)
        if not got and folder == "":  # built from the top of a monorepo: the package that this stage of the Dockerfile works in
            f = next((x for x in (dock or "Dockerfile", "Dockerfile") if x in self.docker), None)
            t = self.read(f) if f else ""
            m = re.search(rf"(?ims)^\s*FROM\s[^\n]*\sAS\s+{re.escape(target)}\b(.*?)(?=^\s*FROM\s|\Z)", t) if target else None
            t = m[1] if m else t
            packs = sorted({os.path.dirname(x) for x in self.h.files if re.search(r"(^|/)(package\.json|pyproject\.toml|go\.mod|Cargo\.toml|pom\.xml|[\w.-]+\.csproj)$", x) and "/" in x}, key=len, reverse=True)
            seen = [d for d in packs if re.search(rf"(?<![\w-]){re.escape(d)}(?![\w-])", t)]
            seen = [d for d in seen if not any(d != o and d.startswith(o + "/") for o in seen)]
            last = re.split(r"(?im)^\s*FROM\s", t)[-1]
            here = [] if m else [x.strip("./") for ln in re.findall(r"(?im)^\s*COPY\s+([^\n]+)", last) if "--from" not in ln for x in ln.split()[:-1] if not x.startswith("--")]
            own = Counter({d: sum(1 for x in self.h.files if x.startswith(d + "/") and re.search(r"\.(py|js|ts|go|rb|php|java|kt|cs|rs)$", x)) for d in here if d and d not in seen})
            if not m and len(seen) == 1 and not re.search(rf"(?m)^\s*(COPY|ADD)\s(?!.*--from)[^\n]*{re.escape(seen[0])}(?![\w-])", last) and own and own.most_common(1)[0][1] > 3: folder = own.most_common(1)[0][0]  # that package was only built in an earlier stage; what runs is copied here
            elif len(seen) == 1 or m and seen: folder = max(seen, key=lambda d: t.count(d))
        if not got:  # cmd/<the box's own name>/main.go
            flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
            p = self.programs().get(name) if name else None
            if not p and not command.strip() if command else not p: p = self.mains().get(flat(name)) or self.mains().get(re.sub(r"image$", "", flat(image(img))))
            if p: got = [p]
        return got[:16], folder
