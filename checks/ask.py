"""The two checks, for the server: one JSON object on stdin, one on stdout.

  {"check": "forgotten" or "ships", "repo": folder, "into": commit, "from": commit, "files": [path], "online": false}

"online" lets Git download the few old versions it has to compare, when the repository is a partial copy.
Needs Python 3.9 or newer.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import forgotten  # noqa: E402
from gitrepo import Problem, Repo  # noqa: E402
from ships import Ships  # noqa: E402


def forgotten_files(repo, into, source, picked):
    target_ids, source_ids = repo.files(into), repo.files(source)
    check = forgotten.Check(repo.load(target_ids), repo.load(source_ids), target_ids, source_ids)
    check.take([p for p in picked if p in target_ids or p in source_ids])  # a submodule is not a file
    answer = forgotten.run(check)
    answer["unread"] = len({*target_ids.values(), *source_ids.values()} & repo.missing)
    return answer


def main():
    ask, repo = json.loads(sys.stdin.buffer.read()), None
    try:
        repo = Repo(ask["repo"], online=ask.get("online", False))
        into, source = repo.commit(ask["into"]), repo.commit(ask["from"])
        answer = Ships(repo, into, source).of(ask["files"]) if ask["check"] == "ships" else \
            forgotten_files(repo, into, source, ask["files"])
    except Problem as e:
        sys.exit(str(e))
    finally:
        if repo:
            repo.close()
    sys.stdout.buffer.write(json.dumps(answer).encode())


if __name__ == "__main__":
    main()
