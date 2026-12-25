"""What else would ship?

A file taken from another branch brings every change in it, not only yours. For the picked
files this lists the changes they carry, which of those are only partly included, and which
changes made directly on the target they would undo.

It only uses Git history, so it works for any language and any host. A change is a merged
pull request, or a commit when there was none.

Started by server.js with one JSON object on stdin:
  {"repo": folder, "into": branch, "from": branch, "files": [path], "online": true}
and used by gitcheck.py. Needs Python 3.9 or newer.
"""
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gitrepo import Problem, Repo  # noqa: E402

# How each host writes a merged pull request: (pattern on the first line, does the title come from the next line)
PULL_REQUESTS = [
    (re.compile(r"^Merge pull request #(?P<n>\d+) from (?P<t>\S+)"), True),                # GitHub
    (re.compile(r"^Merged PR (?P<n>\d+): (?P<t>.*)"), False),                              # Azure DevOps
    (re.compile(r"^Merged in (?P<t>\S+) \(pull request #(?P<n>\d+)\)"), True),             # Bitbucket
    (re.compile(r"^Pull request #(?P<n>\d+): (?P<t>.*)"), False),                          # Bitbucket Data Center
    (re.compile(r"^(?P<t>.*\S)\s+\([#!](?P<n>\d+)\)$"), False),                            # squashed, GitHub and GitLab
]
GITLAB = re.compile(r"^See merge request \S*!(\d+)", re.M)
BRANCH = re.compile(r"^Merge (?:remote-tracking )?branch '(?:origin/)?([^']+)'( of )?")
COPY_OF = re.compile(r"cherry[- ]picked from commit ([0-9a-f]{7,40})|backport(?: of)?(?: PR)? [#!](\d+)", re.I)
REVERTS = re.compile(r"reverts commit ([0-9a-f]{7,40})|^Reverts \S*[#!](\d+)", re.I | re.M)
SHARED_BRANCH = re.compile(r"^(main|master|trunk|dev|develop|development|integration|next|qa|test|testing|uat|stag(e|ing)|pre-?prod\w*|prod\w*|release\b.*)$", re.I)


class Change:
    def __init__(self, id, parents, when, who, saved_by, message):
        self.id, self.parents, self.when, self.who = id, parents, when, [who]
        self.copy_of = {x or int(n) for x, n in COPY_OF.findall(message)}  # commit ids and pull request numbers
        self.reverts = {x or int(n) for x, n in REVERTS.findall(message)}
        first, _, rest = message.partition("\n")
        self.title, self.number, self.shared, self.is_pull_request = first.strip(), None, False, False
        below = next((x.strip() for x in rest.split("\n") if x.strip()), "")
        for pattern, title_below in PULL_REQUESTS:
            m = pattern.match(self.title)
            if m:
                self.number, self.title = int(m["n"]), title_below and below or m["t"]
                branch = m["t"].split("/", 1)[-1] if pattern is PULL_REQUESTS[0][0] else m["t"]  # GitHub puts the owner first
                self.shared = title_below and bool(SHARED_BRANCH.match(branch))
                # "(#12)" at the end can also be a work item or an issue. GitHub signs its own merges, GitLab writes "(!12)".
                self.is_pull_request = pattern is not PULL_REQUESTS[-1][0] or saved_by == "GitHub" or first.rstrip().endswith(f"(!{self.number})")
                return
        gitlab, branch = GITLAB.search(rest), BRANCH.match(self.title)
        if gitlab:
            self.number, self.title = int(gitlab[1]), below if branch and not GITLAB.match(below) else self.title
            self.is_pull_request, self.shared = True, bool(branch and SHARED_BRANCH.match(branch[1]))
        elif branch:
            # A pull, or a merge of a branch that many people share: not one change, but all that came with it.
            self.title, self.shared = branch[1], bool(branch[2] or SHARED_BRANCH.match(branch[1]))


class History:
    """What happened on one branch and not on the other."""

    def __init__(self, repo, tip, other):
        self.repo, self.commits, self.events = repo, {}, {}
        log = repo.text("log", "-z", "--no-notes", "--format=%H%x1f%P%x1f%cI%x1f%an%x1f%cn%x1f%B", f"{other}..{tip}")
        for entry in log.split("\0"):
            if entry.strip():
                id, parents, when, who, saved_by, message = entry.strip("\n").split("\x1f", 5)
                self.commits[id] = Change(id, parents.split(), when, who, saved_by, message)
        # Oldest first: "by" one change, "open" and "close" a merge of many, or "back" when the other branch was merged in.
        self._seen, self._steps = set(), []
        self.inside = {}  # a merge of many: {its commit id: the changes it brought}
        self._walk(tip)
        self.changes = [c for step, c in self._steps if step == "by"]

    def _line(self, tip):
        """The commits made on this branch itself, newest first."""
        while tip in self.commits and tip not in self._seen:
            yield self.commits[tip]
            tip = (self.commits[tip].parents or [None])[0]

    def _walk(self, tip):
        for c in reversed(list(self._line(tip))):
            self._seen.add(c.id)
            came_with = list(self._line(c.parents[1])) if len(c.parents) > 1 else []
            if came_with and (c.shared or any(x.is_pull_request for x in came_with)):  # many changes: name each one
                self._steps.append(("open", c))
                start = len(self._steps)
                for p in c.parents[1:]:
                    self._walk(p)
                self.inside[c.id] = [x for step, x in self._steps[start:] if step == "by"]
                self._steps.append(("close", c))
                continue
            if len(c.parents) > 1 and not any(p in self.commits for p in c.parents[1:]):  # nothing that the other branch lacks
                self._steps.append(("back", c))
                continue
            if came_with:  # one change, made in several commits
                self._gather(c)
                if len(came_with) == 1:
                    c.reverts |= came_with[0].reverts
                    if not c.number:
                        c.title = came_with[0].title
            self._steps.append(("by", c))

    def _gather(self, change):
        """Who made the commits that this merge brought, and what they were copied from."""
        who, todo = {}, change.parents[1:]
        while todo:
            c = self.commits.get(todo.pop())
            if c and c.id not in self._seen:
                self._seen.add(c.id)
                todo += c.parents
                change.copy_of |= c.copy_of
                if len(c.parents) < 2:
                    who[c.who[0]] = who.get(c.who[0], 0) + 1
        change.who = sorted(who, key=lambda w: -who[w]) or change.who

    def files(self, changes, paths=()):
        """{commit id: {path: (blob before, blob after)}}. A merge is compared with the branch it went into."""
        ask = "".join(" ".join([c.id, *c.parents[:1]]) + "\n" for c in changes)
        limit = ["--", *paths] if paths and sum(len(p) + 3 for p in paths) < 15000 else []  # Windows allows about 32,000
        out, here = {}, None
        parts = iter(self.repo.git("diff-tree", "--stdin", "-r", "--raw", "-z", "--no-renames", "--no-abbrev", "--root", *limit, input=ask.encode()).split(b"\0"))
        for part in parts:
            part = part.strip(b"\n")
            if part[:1] != b":":
                if part:
                    here = out.setdefault(part.decode().split()[0], {})
                continue
            _, new_mode, old, new, _ = part[1:].decode().split()
            path = next(parts).decode("utf-8", "surrogateescape")
            if old != new and new_mode != "160000":  # not a change of rights, not a submodule
                here[path] = tuple(b if b.strip("0") else None for b in (old, new))
        return out

    def load(self, paths):
        """Work out the events of these files, oldest first:
        ("is", blob id or None)       the file at that moment
        ("in", blob id or None)       the same, but inside a merged branch, which may have started from an older copy
        ("by", Change, before, after) what changed it"""
        paths = [p for p in paths if p not in self.events]
        if not paths:
            return
        files = self.files([c for step, c in self._steps if step != "open"], paths)
        for p in paths:
            self.events[p] = []
        opened, counts = [], set(paths)  # inside a merge, only the files that the merge itself changed count
        for step, c in self._steps:
            if step == "close":
                counts, known = opened.pop()
            touched = [(p, *b) for p, b in files.get(c.id, {}).items() if p in counts]
            if step == "open":
                opened.append((counts, {p: len(self.events[p]) + 1 for p, *_ in touched}))
                counts = {p for p, *_ in touched}
            state = "in" if len(opened) > (step == "open") else "is"
            for p, old, new in touched:
                e = self.events[p]
                if step != "close":
                    e.append((state, old))
                # Whatever a merge of many changes did that none of them explains is its own work.
                if step == "by" or step == "close" and not any(x[0] == "by" for x in e[known[p]:]):
                    e.append(("by", c, old, new))
                if step != "open":
                    e.append((state, new))


class Ships:
    def __init__(self, repo, into, source):
        self.repo = repo
        into, source = repo.commit(into), repo.commit(source)
        self.target_ids, self.source_ids = repo.files(into), repo.files(source)
        self.coming, self.own = History(repo, source, into), History(repo, into, source)
        self._numbers = {c.number for c in self.coming.commits.values() if c.is_pull_request}
        self._looked, self._patches = {}, {}
        self.incomplete = repo.text("rev-parse", "--is-shallow-repository").strip() == "true"

    def look(self, path):
        """(changes that this file brings, changes on the target that it undoes, is one fix on both in different words)"""
        if path not in self._looked:
            self.coming.load([path])
            self.own.load([path])
            now, then = self.source_ids.get(path), self.target_ids.get(path)
            coming, own = self.coming.events[path][::-1], self.own.events[path][::-1]
            main = {x[1] for x in coming if x[0] == "is"} | {now}
            known = main | {x[1] for x in coming if x[0] == "in"}
            undoes, shared = [], then  # shared: the last version that both branches had
            if not own and then not in main:
                shared = "none"  # the target never touched it, so everything since the branches split is new
            elif then not in known:
                shared = "none"
                for x in own:
                    if x[0] == "by":
                        undoes.append(x)
                    elif x[1] in known:
                        shared = x[1]
                        break
            elif own:  # production went back to an older version: this would bring back what was taken out
                place = {}
                for i, x in enumerate(coming):
                    if x[0] == "is":
                        place.setdefault(x[1], i)
                last = next((x for x in own if x[0] == "by"), None)  # none when it only ever merged the source
                if last and last[3] == then and place.get(last[2], len(coming)) < place.get(then, 0):
                    undoes.append(last)
            brings, both = [], False
            if now != shared:
                for x in coming:
                    if x[0] == "by":
                        brings.append(x)
                    elif x[1] == shared and (x[0] == "is" or shared not in main):
                        break
            if undoes:  # leave out what was made on both branches
                same = {self._patch(x) for x in undoes} & {self._patch(x) for x in brings} - {None}
                copied = set().union(*(x[1].copy_of for x in undoes))
                both = any(self._came_from_source(x[1]) and self._patch(x) not in same for x in undoes)
                undoes = [x for x in undoes if self._patch(x) not in same and not self._came_from_source(x[1])]
                brings = [x for x in brings if self._patch(x) not in same and not (x[1].is_pull_request and x[1].number in copied)
                          and not any(isinstance(i, str) and x[1].id.startswith(i) for i in copied)]
            gone = []  # a change and its undoing say nothing together. Newest first, so that undoing an undoing works.
            for x in brings:
                undone = [y for y in brings if x not in gone and y not in gone and self._takes_back(x[1], y[1])]
                gone += [x, *undone] if undone else []
            brings = [x for x in brings if x not in gone]
            self._looked[path] = [x[1] for x in brings], [x[1] for x in undoes], both
        return self._looked[path]

    def _takes_back(self, revert, change):
        for i in revert.reverts:
            if change.is_pull_request and change.number == i if isinstance(i, int) else change.id.startswith(i):
                return True
            for merge, changes in self.coming.inside.items():  # it took back a whole merge
                if change in changes and (self.coming.commits[merge].number == i if isinstance(i, int) else merge.startswith(i)):
                    return True
        return False

    def _came_from_source(self, change):
        return any(i in self._numbers if isinstance(i, int) else any(c.startswith(i) for c in self.coming.commits)
                   for i in change.copy_of)

    def _patch(self, event):
        """The lines that a change adds and removes in a file, as one short text."""
        key = event[2:]
        if None in key or key not in self._patches and len(self._patches) > 5000:
            return None
        if key not in self._patches:
            try:
                diff = self.repo.git("diff", "-U0", "--no-ext-diff", "--no-textconv", *key).split(b"\n")
                lines = [x.rstrip() for x in diff if x[:1] in (b"+", b"-") and x[:4] not in (b"+++ ", b"--- ")]
                self._patches[key] = hashlib.sha1(b"\n".join(lines)).hexdigest() if lines else None
            except Problem:  # a partial clone doesn't have these versions, so a shared fix can look like two
                self._patches[key], self.incomplete = None, True
        return self._patches[key]

    def differs(self, path):
        return self.source_ids.get(path) != self.target_ids.get(path)

    def of(self, picked):
        picked = sorted(p for p in set(picked) if self.differs(p))
        self.coming.load(picked)
        self.own.load(picked)
        carried, undone, unexplained, twice = {}, {}, [], []
        for p in picked:
            brings, undoes, both = self.look(p)
            for c in brings:
                carried.setdefault(c, []).append(p)
            for c in undoes:
                undone.setdefault(c, []).append(p)
            if both:
                twice.append(p)
            elif not brings and not undoes:
                unexplained.append(p)
        whole = self.coming.files(carried)
        others = {p for files in whole.values() for p in files if self.differs(p)}.difference(picked)
        self.coming.load(others)
        self.own.load(others)
        changes = []
        newest = lambda found: sorted(found.items(), key=lambda x: x[0].when, reverse=True)
        for c, inside in newest(carried):
            rest = sorted(p for p in whole.get(c.id, ()) if p in others and c in self.look(p)[0])
            changes.append({**about(c), "files": inside, "missing": [{
                "path": p, "change": "del" if p not in self.source_ids else "add" if p not in self.target_ids else "mod",
            } for p in rest]})
        changes.sort(key=lambda c: (not c["missing"], -len(c["files"])))
        undo = [{**about(c), "files": inside} for c, inside in newest(undone)]
        return {"files": len(picked), "changes": changes, "undoes": undo, "twice": twice, "unexplained": unexplained,
                "incomplete": self.incomplete}


def about(c):
    return {"id": c.id[:10], "number": c.number, "title": c.title, "who": c.who[:3], "when": c.when[:10]}


def main():
    ask, repo = json.loads(sys.stdin.buffer.read()), None
    try:
        repo = Repo(ask["repo"], online=ask.get("online", False))
        answer = Ships(repo, ask["into"], ask["from"]).of(ask["files"])
    except Problem as e:
        sys.exit(str(e))
    finally:
        if repo:
            repo.close()
    sys.stdout.buffer.write(json.dumps(answer).encode())


if __name__ == "__main__":
    main()
