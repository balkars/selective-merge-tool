"""What a release changes in the system, with Topdown (../topdown): connections, sizes, routes and tables.

For the server: one JSON object on stdin, one on stdout.
  {"repo": folder, "into": commit, "from": commit, "files": [path], "name": title, "plan": file or null, "folders": [folder]}
  {..., "page": file, "base": name, "lit": [connection]}   draws the map of the release into that file instead

The release is put together in a temporary folder ("hold", or one of its own): the target branch with the picked files
on top. Nothing is run.
Needs Python 3.9 or newer.
"""
import argparse
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "topdown", "scripts")]
from gitrepo import Problem, Repo  # noqa: E402
import compare  # noqa: E402
import topdown  # noqa: E402

NOT_TEXT = re.compile(r"\.(png|jpe?g|gif|webp|avif|ico|icns|bmp|tiff?|psd|svg|woff2?|ttf|otf|eot|mp[34]|m4a|mov|webm|wav|ogg|pdf|docx?|xlsx?"
                      r"|pptx?|zip|gz|tgz|bz2|xz|7z|rar|jar|war|dll|exe|so|dylib|pdb|bin|wasm|onnx|pt|pkl|parquet|db|sqlite3?|snap|map|lock)$"
                      r"|(^|/)(package-lock\.json|pnpm-lock\.yaml|go\.sum|\.gitignore)$", re.I)
SKIP = topdown.SKIP_DIRS
DEPLOYS = re.compile(r"(^|/)((docker-)?compose[^/]*|cloudformation[^/]*)\.(ya?ml|json)$|\.tf(vars)?$"
                     r"|(^|/)(k8s|kubernetes|kustomize|helm|charts?|deploy(ments?)?|manifests?|infra|terraform)/([^/]+/)*[^/]+\.(ya?ml|json)$", re.I)
KINDS = {"wire": "connection", "box": "size", "call": "call", "way": "route", "table": "table"}


class Folder:
    """The files of a commit, written to disk as far as Topdown reads them."""

    def __init__(self, repo, root):
        self.repo, self.root, self.now, self.missing = repo, root, {}, set()

    def wanted(self, commit):
        out = {}
        for entry in self.repo.git("ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
            if entry:
                about, path = entry.split(b"\t", 1)
                mode, kind, blob = about.decode().split()
                path = path.decode("utf-8", "replace")
                parts = path.split("/")
                if kind == "blob" and mode != "120000" and not NOT_TEXT.search(path) and not SKIP & set(parts[:-1]) and ".." not in parts and "\\" not in path:
                    out[path] = blob
        return out

    def become(self, files):
        """Change the folder from what it holds now into these files."""
        for path, blob in self.now.items():
            if files.get(path) != blob:  # also when it changed, because the new version may be one that isn't written
                with contextlib.suppress(OSError):
                    (self.root / path).unlink()
        todo = {}
        for path, blob in files.items():
            if self.now.get(path) != blob:
                todo.setdefault(blob, []).append(path)
        self.missing |= todo.keys()
        for blob, data in self.repo.raw(todo):
            if data is not None:
                self.missing.discard(blob)
            if data is None or len(data) > 3_000_000 or b"\0" in data[:8000]:
                continue
            for path in todo[blob]:
                with contextlib.suppress(OSError):  # a name that this computer can't store
                    p = self.root / path
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(data)
        self.now = files


def plain(name):
    """ai_request, AiRequest and aiRequest are one name."""
    return re.sub(r"[\W_]+", "", name).lower()


def differences(old, new):
    """[{kind, what, name, where, value, was, at}], with the same line for two ways to deploy it said once."""
    rows = {}
    for kind in KINDS:
        a, b = old[kind], new[kind]
        for key in sorted(a.keys() | b.keys(), key=str):
            before, after = a.get(key), b.get(key)
            what = "new" if before is None else "gone" if after is None else "changed"
            if what == "changed" and (before[0] == after[0] or kind not in ("box", "wire")):
                continue
            value, was = (after or ("", ""))[0], (before or ("", ""))[0]
            same = (kind, what, plain(key[1]) if kind == "table" else key[1], value, was)
            if same in rows and kind == "table" and after and after[1].endswith(".sql"):  # the migration says more than the model
                rows[same].update(name=key[1], at=after[1])
            row = rows.setdefault(same, {"kind": KINDS[kind], "what": what, "name": key[1], "in": [], "value": value, "was": was, "at": (after or before)[1]})
            if key[0] not in ("code", "way", "table"):
                row["in"].append(key[0])
    return list(rows.values())


def not_compared(files, *facts):
    """Changed deployment files that Topdown took nothing from, such as a compose.extra.yaml that only a command adds."""
    used = {at.rsplit(":", 1)[0] for f in facts for kind in ("box", "wire") for _, at in f[kind].values()}
    whole = re.compile(r"(^|/)(values|Chart|kustomization)\.ya?ml$")  # these count for everything below their folder
    seen = lambda f: f in used or whole.search(f) and any(u.startswith(f[:f.rfind("/") + 1]) for u in used)
    return sorted(f for f in files if DEPLOYS.search(f) and not seen(f))


def words(names):
    return {w for n in names for w in re.split(r" → ", n)}


def main():
    ask, repo = json.loads(sys.stdin.buffer.read()), None
    hold = ask.get("hold") or tempfile.mkdtemp(prefix="release-")
    os.environ["GIT_CEILING_DIRECTORIES"] = os.path.dirname(os.path.realpath(hold))  # this folder is not part of any repository
    noise = io.StringIO()
    try:
        repo = Repo(ask["repo"])
        into, source = repo.commit(ask["into"]), repo.commit(ask["from"])
        root = Path(hold) / (re.sub(r"[^\w.-]+", "-", ask.get("name") or "").strip(".-") or "project")
        root.mkdir()
        folder = Folder(repo, root)
        before, whole = folder.wanted(into), folder.wanted(source)
        release = dict(before)
        for path in ask["files"]:
            release.pop(path, None)
            if path in whole:
                release[path] = whole[path]
        with contextlib.redirect_stdout(noise):
            answer = draw(ask, repo, folder, before, release, whole, into, source) if ask.get("page") else tell(ask, folder, before, release, whole)
    except Problem as e:
        sys.exit(str(e))
    finally:
        if repo:
            repo.close()
        shutil.rmtree(hold, ignore_errors=True)
    sys.stdout.buffer.write(json.dumps(answer).encode())


def secrets(ask, folder, *versions):
    """Real values from .env files and the like, so that none of them is ever shown: from both branches, and from the
    person's own folder, where those files usually are without being in Git. They are only kept in memory."""
    known = {}
    for place in ask.get("folders") or []:
        known.update(topdown.known_secrets(place))
    for files in versions:
        folder.become({f: b for f, b in files.items() if topdown.SECRET_FILE.search(f)})
        known.update(topdown.known_secrets(folder.root))
    return known


def own_plan(ask, files):
    """The plan that someone made for this project with Topdown, if there is one and it still fits the code."""
    try:
        plan = json.loads(Path(ask["plan"]).read_text("utf-8")) if ask.get("plan") else {}
        there = {f[:i] for f in files for i in [*(m.start() for m in re.finditer("/", f)), len(f)]} | {"", "."}
        fits = plan["parts"] and all(p["id"] and s.strip("/") in there for p in plan["parts"] for s in p.get("src") or [""])
        return plan if fits else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def tell(ask, folder, before, release, whole):
    start = time.time()
    clean = topdown.Scrubber(secrets(ask, folder, before, whole))
    folder.become(release)
    code = topdown.Repo(folder.root)
    plan = own_plan(ask, release) or topdown.draft(code)[0]
    facts = lambda code: compare.facts(topdown, code, plan["parts"], plan.get("wiring"))
    after = facts(code)
    folder.become(before)
    first = facts(topdown.Repo(folder.root))
    changes = differences(first, after)

    behind = None  # what the rest of the source branch would change on top of this. Left out when it would take long
    if whole == release:
        behind = []
    elif time.time() - start < 40:
        folder.become(whole)
        behind = differences(after, facts(topdown.Repo(folder.root)))
        src = sorted(((s.strip("/"), p.get("name") or p["id"]) for p in plan["parts"] for s in p.get("src") or []), key=lambda t: -len(t[0]))
        near = words(r["name"] for r in changes) | {next((n for s, n in src if f == s or f.startswith(s + "/")), None) for f in ask["files"]}
        near = {n.lower() for n in near if n}
        used = {plain(w) for f in ask["files"] for w in re.findall(r"\w{4,}", code.text.get(f, ""))}  # by the released code
        for r in behind:
            r["used"] = r["kind"] == "table" and r["what"] == "new" and plain(r["name"].split(".")[-1]) in used
            r["near"] = r["used"] or any(w.lower() in near for w in words([r["name"]]))
        behind.sort(key=lambda r: not r["near"])
    for r in changes + (behind or []):
        for k in ("name", "value", "was", "at"):
            r[k] = clean.text(r[k])
    return {"changes": changes, "behind": behind, "read": len(code.fns), "deployed": bool(after["box"]), "unread": len(folder.missing),
            "skipped": not_compared((f for f in ask["files"] if before.get(f) != whole.get(f)), first, after)}


def draw(ask, repo, folder, before, release, whole, into, source):
    known = secrets(ask, folder, before, whole)
    folder.become(release)
    code = topdown.Repo(folder.root)
    changed = changed_lines(repo, into, source, [f for f in ask["files"] if f in release])
    for plan in (own_plan(ask, release), None):
        if plan is None:
            topdown.cmd_scan(argparse.Namespace(repo=str(folder.root), tests=False, force=True, max=0))
            plan = json.loads((folder.root / ".topdown" / "plan.json").read_text("utf-8"))
        plan["_base"] = ask.get("base") or "the target"
        ids = {re.sub(r"[\W_]+", "", x.lower()): p["id"] for p in plan["parts"] for x in (p["id"], p.get("name") or p["id"])}
        ends = [[ids.get(re.sub(r"[\W_]+", "", x.lower())) for x in name.split(" → ")] for name in ask.get("lit") or []]
        plan["_wires"] = [f"{e[0]}>{e[1]}" for e in ends if len(e) == 2 and all(e)]
        city, wrong, _ = topdown.build(code, plan, changed=changed, secrets=known)
        if not wrong:
            break
    if wrong:
        sys.exit("the map could not be drawn: " + wrong[0])
    html, data = topdown.page(city)
    leaks, _ = topdown.find_leaks(data, known)
    if leaks:
        sys.exit("the map was not drawn, because it would show a secret: " + ", ".join(leaks))
    Path(ask["page"]).write_text(html, "utf-8")
    return {"parts": len(city["parts"])}


def changed_lines(repo, into, source, files):
    """{file: [(first line, last line)]} of what the picked files bring."""
    out, here = {}, None
    limit = files if sum(len(f) + 3 for f in files) < 15000 else []  # Windows allows about 32,000
    diff = repo.text("diff", "-U0", "--no-renames", "--no-ext-diff", "--no-textconv", into, source, "--", *limit)
    for line in diff.split("\n"):
        if line.startswith("+++ "):
            here = line[6:].rstrip("\t") if line.startswith("+++ b/") else None
            here = here if here in set(files) else None
            if here:
                out[here] = []
        hunk = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
        if hunk and here:
            first, count = int(hunk[1]), int(hunk[2] or 1)
            out[here].append((first, first + max(count, 1) - 1))
    return out


if __name__ == "__main__":
    main()
