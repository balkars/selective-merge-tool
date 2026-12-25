"""Reads a Git repository without changing it. It stays off the network, unless it is told to be online."""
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


# Personal settings that would change what Git prints.
PLAIN = ["-c", "log.showSignature=false", "-c", "color.ui=false", "-c", "log.follow=false", "-c", "core.quotePath=false"]
# These would point Git at another repository than the one it is asked about. Hooks set some of them.
ELSEWHERE = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX",
             "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE", "GIT_REPLACE_REF_BASE"}
HERE = {k: v for k, v in os.environ.items() if k not in ELSEWHERE}
OFFLINE = {**HERE, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"}
NOBODY = {f"GIT_{who}_{what}": "check" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}


class Problem(Exception):
    pass


class Repo:
    def __init__(self, path=".", online=False):
        self.path, self.env, self._options, self._reader = path, OFFLINE, PLAIN, None
        self.texts = {}       # blob id -> text, or None when it is too big or not here
        self.missing = set()  # blobs that a partial clone doesn't have
        self._scratch = None
        if online:  # our own copy, which may download the few files it needs
            self.env = HERE
            return
        # A partial clone downloads what it lacks. Before Git 2.45 the only way to stop that is per remote.
        remotes = self.text("config", "--get-regexp", r"^remote\..*\.promisor$", ok=(0, 1)).splitlines()
        self._options = PLAIN + [x for r in remotes for x in ("-c", r.rsplit(" ", 1)[0] + "=false")]
        self.inside = self.text("rev-parse", "--show-prefix").strip()  # the subfolder it was started in
        self.path = self.text("rev-parse", "--show-toplevel", ok=(0, 128)).rstrip("\n") or path
        # Trying a cherry-pick makes new Git objects. They go into an empty repository of our own. It also has none of
        # the settings of this one or of the person, so Git can't start a merge program that they name.
        self._scratch = tempfile.TemporaryDirectory(prefix="gitcheck-", ignore_cleanup_errors=True) \
            if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory(prefix="gitcheck-")
        objects = os.path.join(self.path, self.text("rev-parse", "--git-path", "objects").rstrip("\n"))
        ids = self.text("rev-parse", "--show-object-format").strip()  # sha256 in some newer repositories
        self.git("init", "--quiet", "--bare", "--template=", self._scratch.name,
                 env={**OFFLINE, "GIT_DEFAULT_HASH": "sha256" if ids == "sha256" else "sha1"})
        also = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": os.path.abspath(objects)}
        self._trial = {**OFFLINE, **NOBODY, **also, "GIT_DIR": self._scratch.name, "GIT_CONFIG_NOSYSTEM": "1",
                       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1"}
        self.env = {**OFFLINE, **also, "GIT_OBJECT_DIRECTORY": os.path.join(self._scratch.name, "objects")}

    def close(self):
        self._stop_reading()
        if self._scratch:
            self._scratch.cleanup()

    def _stop_reading(self):
        if self._reader:
            for end in (self._reader.stdin, self._reader.stdout):
                try:
                    end.close()
                except OSError:
                    pass  # Git had already stopped
            self._reader.wait()
            self._reader = None

    def _command(self, *args):
        return ["git", "--literal-pathspecs", *self._options, "-C", self.path, *args]

    def git(self, *args, ok=(0,), env=None, input=None):
        try:
            r = subprocess.run(self._command(*args), capture_output=True, env=env or self.env, input=input)
        except FileNotFoundError:
            raise Problem("Git is not installed, or not on the PATH")
        if r.returncode not in ok:
            raise Problem(r.stderr.decode("utf-8", "replace").strip().split("\n")[-1] or f"git {args[0]} failed")
        return r.stdout

    def text(self, *args, ok=(0,)):
        return self.git(*args, ok=ok).decode("utf-8", "surrogateescape")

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
                self._reader = subprocess.Popen(self._command("cat-file", "--batch"), stdin=subprocess.PIPE,
                                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=self.env)
            pipe = self._reader
            pipe.stdin.write(blob.encode() + b"\n")
            pipe.stdin.flush()
            head = pipe.stdout.readline().split()
            if not head or head[-1] == b"missing":
                self.texts[blob] = None
                self.missing.add(blob)
                if not head:
                    self._stop_reading()
            else:
                data = pipe.stdout.read(int(head[2]))
                pipe.stdout.read(1)
                self.texts[blob] = data.decode("utf-8-sig", "replace") if len(data) <= forgotten.TOO_BIG else None
        return self.texts[blob]

    def raw(self, ids):
        """(blob id, its bytes) one after the other, with None for what this clone doesn't have."""
        ids = list(ids)
        if not ids:
            return
        with tempfile.TemporaryFile() as ask:  # a pipe could fill up while Git is waiting for us to read
            ask.write("".join(i + "\n" for i in ids).encode())
            ask.seek(0)
            with subprocess.Popen(self._command("cat-file", "--batch"), stdin=ask, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=self.env) as git:
                for i in ids:
                    head = git.stdout.readline().split()
                    if not head:
                        return
                    if head[-1] == b"missing":
                        yield i, None
                        continue
                    data = git.stdout.read(int(head[2]))
                    git.stdout.read(1)
                    yield i, data

    def load(self, ids):
        """{path: text}, with None for what the check doesn't read."""
        return {p: self.read(b) if (CODE.search(p) or CONFIG.search(p)) and not NEVER.search(p) else None for p, b in ids.items()}

    def cherry_pick(self, onto, commits):
        """What cherry-picking would give, without touching the working folder: (commit, [(commit, conflicting files)])
        A merge commit counts as everything it merged, like `git cherry-pick -m 1`."""
        base, conflicts = onto, []
        trial = {**self._trial, "GIT_ATTR_SOURCE": onto}  # keeps rules such as merge=union for a changelog
        no_rules = ("-c", "core.attributesFile=" + os.devnull)
        for c in commits:
            parents = self.git("rev-list", "--parents", "-n", "1", c).decode().split()[1:]
            if not parents:
                raise Problem(f"{c[:8]} is the first commit of the repository, so it can't be cherry-picked")
            out = self.git(*no_rules, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", f"--merge-base={parents[0]}", base, c, ok=(0, 1), env=trial)
            tree, *files = [x.decode("utf-8", "surrogateescape") for x in out.split(b"\0") if x]
            if files:
                conflicts.append((c, files))
            base = self.git("commit-tree", tree, "-p", base, "-m", "check", env=trial).decode().strip()  # the next one starts here
        return base, conflicts

    def brought_by(self, name, path, into, source):
        """The first commit on the source branch that put this name into this file, if the history is here."""
        word = re.escape(name.split(".")[-1]) if name else None
        # Git finds the commits that could be it. Whether the name really came in is checked on the files.
        search = ["--pickaxe-regex", "-S", word] if word else ["--diff-filter=A"]
        try:
            found = self.text("log", "--reverse", "--no-merges", "-z", "--format=%H%x09%s", *search, f"{into}..{source}", "--", path).split("\0")
            for line in [x for x in found if x][:30]:
                commit, title = line.split("\t", 1)
                if word and (not self._mentions(word, commit, path) or self._mentions(word, commit + "^", path)):
                    continue
                first = not self.text("rev-parse", "--verify", "--quiet", commit + "^", ok=(0, 1))
                if first and self.text("rev-parse", "--is-shallow-repository").strip() == "true":
                    return None  # the history was cut off here, so it may have been there before
                return [commit[:8], title]
        except Problem:
            pass
        return None

    def _mentions(self, word, commit, path):
        text = self.text("show", f"{commit}:{path}", ok=(0, 128))
        return re.search(rf"(?<![\w$]){word}(?![\w$])", text) is not None
