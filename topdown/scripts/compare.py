"""What a change does to the system: connections, sizes, ways in and tables, before and after. Made for pull requests."""
import io
import os
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path


def size(n, word):
    """How a box runs, in words. With its memory, which the pictures leave out when they show CPUs."""
    import wiremap
    run = n.get("run") or []
    return ", ".join(x for x in (wiremap.fact(n, word), wiremap.memory(run[2]) if len(run) > 2 and run[1] and run[2] else "", "off by default" if n.get("opt") else "") if x)


def facts(C, repo, parts, opt):
    """The system in plain facts: {kind: {name: (value, file:line)}}."""
    import wiremap
    src = sorted(((s.strip("/"), p["id"]) for p in parts for s in p.get("src") or []), key=lambda t: -len(t[0]))
    memo = {}

    def home(f):
        if f not in memo: memo[f] = next((i for s, i in src if f == s or f.startswith(s + "/")), None)
        return memo[f]
    name = {p["id"]: p.get("name") or p["id"] for p in parts}
    fx, env, _ = repo.facts()
    sets, _, _ = C.deployed(repo, [p for p in parts if not p.get("src") or any(home(f) == p["id"] for f in repo.text)], home, fx, env, opt)
    out = {"box": {}, "wire": {}, "call": {}, "way": {}, "table": {}}
    for q in sets:
        if q.name.startswith("From the code"): continue
        for n in q.nodes.values():
            if n["kind"] != "user": out["box"][(q.name, n["n"])] = (size(n, q.word), n.get("copies_from") or n.get("from") or "")
        for (a, b), w in q.wires.items():
            if w["kind"] != "starts" and q.nodes[a]["kind"] != "user": out["wire"][(q.name, f"{q.nodes[a]['n']} → {q.nodes[b]['n']}")] = ("named in a shared config" if w["kind"] == "name" else w["say"], w["from"])
    for f, fs in repo.fns.items():
        a = home(f)
        if not a: continue
        for fn in fs:
            for g, gn in repo.calls(f, fn, home):
                b = home(g)
                if b and b != a: out["call"].setdefault(("code", f"{name[a]} → {name[b]}"), (f"{fn['n']} calls {gn['n']}", f"{f}:{fn['a']}"))
    for verb, where, f, no, h in repo.routes:
        if verb != "TASK" and where: out["way"].setdefault(("way", f"{verb} {where}"), ("", f"{f}:{no}"))
    for t, _, f in repo.tables: out["table"].setdefault(("table", t), ("", f))
    return out


def at(repo, ref):
    """The repo as it was at a commit, in a temporary folder that goes away afterwards."""
    top = subprocess.run(["git", "-C", str(repo), "rev-parse", "--show-prefix"], capture_output=True, text=True, timeout=30).stdout.strip()
    base = subprocess.run(["git", "-C", str(repo), "merge-base", ref, "HEAD"], capture_output=True, text=True, timeout=30)
    ref = base.stdout.strip() if base.returncode == 0 and base.stdout.strip() else ref
    r = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", ref], capture_output=True, timeout=300)
    if r.returncode: raise LookupError(f"git doesn't know {ref!r}: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    d = tempfile.TemporaryDirectory(prefix="topdown-")
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as t:
        for m in t.getmembers():
            if m.isfile() and not m.name.startswith("/") and ".." not in m.name.split("/"):
                p = Path(d.name) / repo.name / m.name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(t.extractfile(m).read())
    return d, Path(d.name) / repo.name, ref


def text(old, new, base, most=25):
    """The differences as short Markdown, or nothing when the system is put together the same way."""
    out, many = [], len({k[0] for k in {**old["box"], **new["box"]}}) > 1
    src = lambda v: f" (`{v}`)" if v else ""
    lab = lambda k: k[1] + (f" [{k[0]}]" if many and k[0] not in ("code", "way", "table") else "")

    def block(title, rows):
        if rows: out.append(f"**{title}**\n" + "\n".join(rows[:most]) + (f"\n- and {len(rows) - most} more" if len(rows) > most else ""))
    for kind, title in (("wire", "Connections"), ("box", "What runs, and how big"), ("call", "Which part calls which"), ("way", "Ways in"), ("table", "Tables")):
        a, b, rows = old[kind], new[kind], []
        for k in sorted(set(b) - set(a), key=str): rows.append(f"- new: {lab(k)}{', ' + b[k][0] if b[k][0] else ''}{src(b[k][1])}")
        for k in sorted(set(a) - set(b), key=str): rows.append(f"- gone: {lab(k)}{', was ' + a[k][0] if a[k][0] and kind == 'box' else ''}{src(a[k][1])}")
        if kind in ("box", "wire"):
            for k in sorted(set(a) & set(b), key=str):
                if a[k][0] != b[k][0]: rows.append(f"- changed: {lab(k)}, {a[k][0] or 'no size'} → {b[k][0] or 'no size'}{src(b[k][1])}")
        block(title, rows)
    return f"### What this changes in the system\nCompared with `{base}`.\n\n" + "\n\n".join(out) if out else ""
