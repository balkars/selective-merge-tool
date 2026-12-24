#!/usr/bin/env python3
"""Will this partial release work? For any Git repository, wherever it is hosted.

  Files     python gitcheck.py --into production --from uat --files src/pay src/tax.py
  Commits   python gitcheck.py --into release/1.2 --from main --commits 4f2c1aa 9be0d13
  A branch  python gitcheck.py --into release/1.2 --from main --result hotfix-refund

--into    the branch that receives the release
--from    the branch where the changes come from
Then say what is released: --files (files or folders, taken whole from --from), --commits
(as if you cherry-picked them, in this order), or --result (a branch that already has them).

It lists what would break, the files that repair it, and the commits that brought them in.
It reads the repository and changes nothing: no checkout, no commit, no network.

Exit code: 0 nothing breaks, 1 something breaks, 2 it couldn't check.
Needs Python 3.9 or newer. --commits also needs Git 2.40 or newer.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

import forgotten

CODE = re.compile(r"\.(pyi?|[cm]?[jt]s|[jt]sx|vue|svelte)$", re.I)
CONFIG = re.compile(r"(^|/)((ts|js)config[^/]*\.json|package\.json|[^/]*Dockerfile[^/]*|\.env\.(example|sample|template|dist))$"
                    r"|\.(ya?ml|toml|ini|cfg|tf)$", re.I)
NEVER = re.compile(r"(^|/)(node_modules|bower_components|dist|vendor|locales?|\.yarn)/|\.min\.[cm]?js$|-lock\.ya?ml$", re.I)


# A partial clone would try to download every file it lacks. The option is for Git before 2.45.
GIT = ["git", "-c", "remote.origin.promisor=false"]
NO_NETWORK = {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
NOBODY = {f"GIT_{who}_{what}": "check" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}


class Problem(Exception):
    pass


class Repo:
    def __init__(self, path="."):
        self.path, self.texts, self._reader, self.env = path, {}, None, NO_NETWORK
        # Trying a cherry-pick makes new Git objects. Keep them out of the repository.
        self._scratch = tempfile.TemporaryDirectory(prefix="gitcheck-", ignore_cleanup_errors=True) \
            if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory(prefix="gitcheck-")
        objects = os.path.join(path, self.git("rev-parse", "--git-path", "objects").decode().strip())
        self.env = {**NO_NETWORK, **NOBODY, "GIT_OBJECT_DIRECTORY": self._scratch.name,
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.path.abspath(objects)}

    def close(self):
        if self._reader:
            self._reader.stdin.close()
            self._reader.wait()
            self._reader = None
        self._scratch.cleanup()

    def git(self, *args, ok=(0,)):
        try:
            r = subprocess.run([*GIT, "-C", self.path, *args], capture_output=True, env=self.env)
        except FileNotFoundError:
            raise Problem("Git is not installed, or not on the PATH")
        if r.returncode not in ok:
            raise Problem(r.stderr.decode("utf-8", "replace").strip().split("\n")[-1] or f"git {args[0]} failed")
        return r.stdout

    def commit(self, name):
        try:
            return self.git("rev-parse", "--verify", "--quiet", name + "^{commit}").decode().strip()
        except Problem:
            raise Problem(f"there is no branch or commit called '{name}'")

    def files(self, tree):
        """{path: blob id} for a commit or a tree."""
        out = {}
        for entry in self.git("ls-tree", "-r", "-z", "--full-tree", tree).split(b"\0"):
            if entry:
                about, path = entry.split(b"\t", 1)
                _, kind, blob = about.split()
                if kind == b"blob":
                    out[path.decode("utf-8", "surrogateescape")] = blob.decode()
        return out

    def read(self, blob):
        if blob not in self.texts:
            if not self._reader:
                self._reader = subprocess.Popen([*GIT, "-C", self.path, "cat-file", "--batch"], stdin=subprocess.PIPE,
                                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=self.env)
            pipe = self._reader
            pipe.stdin.write(blob.encode() + b"\n")
            pipe.stdin.flush()
            head = pipe.stdout.readline().split()
            if not head or head[-1] == b"missing":  # a partial clone doesn't have every file
                self.texts[blob] = None
                if not head:
                    pipe.stdin = None
                    pipe.wait()
                    self._reader = None
            else:
                data = pipe.stdout.read(int(head[2]))
                pipe.stdout.read(1)
                self.texts[blob] = data.decode("utf-8-sig", "replace") if len(data) <= forgotten.TOO_BIG else None
        return self.texts[blob]

    def load(self, ids):
        """{path: text}, with None for what the check doesn't read."""
        return {p: self.read(b) if (CODE.search(p) or CONFIG.search(p)) and not NEVER.search(p) else None for p, b in ids.items()}

    def cherry_pick(self, onto, commits):
        """The files after cherry-picking, without touching the working folder: (commit, [(commit, conflicting files)])"""
        base, conflicts = onto, []
        for c in commits:
            parents = self.git("rev-list", "--parents", "-n", "1", c).decode().split()[1:]
            if not parents:
                raise Problem(f"{c[:8]} is the first commit of the repository, so it can't be cherry-picked")
            out = self.git("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", f"--merge-base={parents[0]}", base, c, ok=(0, 1))
            tree, *files = [x.decode("utf-8", "surrogateescape") for x in out.split(b"\0") if x]
            if files:
                conflicts.append((c, files))
            base = self.git("commit-tree", tree, "-p", base, "-m", "check").decode().strip()  # the next one starts here
        return base, conflicts

    def brought_by(self, name, path, into, source):
        """The first commit on the source branch that put this name into this file, if the history is here."""
        word = name.split(".")[-1] if name else None
        search = ["-S", word] if word else ["--diff-filter=A"]
        try:
            found = self.git("log", "--reverse", "--format=%h%x09%s", *search, f"{into}..{source}", "--", path).decode("utf-8", "replace").split("\n")
        except Problem:
            return None
        return found[0].split("\t", 1) if found[0] else None


def check(repo, into, source, result=None, files=(), commits=()):
    into, source = repo.commit(into), repo.commit(source)
    target_ids, source_ids, conflicts = repo.files(into), repo.files(source), []
    c = forgotten.Check(repo.load(target_ids), repo.load(source_ids), target_ids, source_ids)
    if files:
        everything = target_ids.keys() | source_ids.keys()
        picked = {p for p in everything for f in files if p == f.strip("/") or p.startswith(f.strip("/") + "/")}
        picked = {p for p in picked if target_ids.get(p) != source_ids.get(p)}
        if not picked:
            raise Problem("those files are the same on both branches, or don't exist")
        c.take(picked)
    else:
        if commits:
            tree, conflicts = repo.cherry_pick(into, [repo.commit(x) for x in commits])
        else:
            tree = repo.commit(result)
        ids = repo.files(tree)
        c.use(repo.load(ids), ids)
    answer = forgotten.run(c)
    answer["conflicts"] = [{"commit": x[:8], "files": f} for x, f in conflicts]
    for f in answer["files"][:30]:
        if f["change"] != "del":
            by = repo.brought_by(f["why"][0]["name"], f["path"], into, source)
            f["commit"] = {"id": by[0], "title": by[1]} if by else None
    return answer


def say(a, into, source):
    many = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"
    for x in a["conflicts"]:
        print(f"! Cherry-picking {x['commit']} conflicts in {', '.join(x['files'][:4])}. Those files can't be judged until the conflict is solved.")
    if not a["broken"]:
        print(f"Nothing breaks: checked {many(a['checked'], 'changed file')} against {into}." if a["checked"] else
              "Nothing to check: this reads Python, JavaScript and TypeScript.")
    else:
        print(f"{many(a['broken'], 'reference')} would break on {into}.")
    if a["files"]:
        print(f"\nTo repair {'it' if a['broken'] == 1 else 'them'}, also take from {source}:")
        for f in a["files"]:
            w = f["why"][0]
            more = f", and {f['references'] - 1} more" if f["references"] > 1 else ""
            print(f"  {f['path']}{' (deleted there)' if f['change'] == 'del' else ''}")
            print(f"      {w['name'] or 'it'} is used in {w['file']}:{w['line']}{more}")
            if f.get("commit"):
                print(f"      brought by {f['commit']['id']} {f['commit']['title'][:80]}")
    if a["left"]:
        print(f"\nNot repaired by anything on {source}:")
        for b in a["left"][:20]:
            print(f"  {b['file']}:{b['line']} uses {b['name']}")
    if a["settings"]:
        print("\nNew settings the code reads:")
        for v in a["settings"]:
            print(f"  {v['name']} in {v['file']}:{v['line']}" + (f", set in {v['set']}" if v["set"] else ", not in any config file"))
    if a["skipped"]:
        print("\nNot checked: " + ", ".join(f"{many(n, ending + ' file')}" for ending, n in sorted(a["skipped"].items())))
    if a["unclear"]:
        print("\nCouldn't understand: " + ", ".join(a["unclear"][:5]))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--into", required=True)
    p.add_argument("--from", required=True, dest="source")
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--files", nargs="+", default=[])
    what.add_argument("--commits", nargs="+", default=[])
    what.add_argument("--result")
    p.add_argument("--repo", default=".")
    p.add_argument("--json", action="store_true", help="for other programs")
    o = p.parse_args()
    repo = None
    try:
        repo = Repo(o.repo)
        answer = check(repo, o.into, o.source, o.result, o.files, o.commits)
    except Problem as e:
        print(f"Couldn't check: {e}", file=sys.stderr)
        return 2
    finally:
        if repo:
            repo.close()
    sys.stdout.reconfigure(errors="replace")
    print(json.dumps(answer, indent=2)) if o.json else say(answer, o.into, o.source)
    return 1 if answer["broken"] else 0


if __name__ == "__main__":
    sys.exit(main())
