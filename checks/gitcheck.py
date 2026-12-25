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
For --files it also lists every change those files carry, and the changes on --into they undo.
It reads the repository and changes nothing: no checkout, no commit, no network.

A merge commit in --commits counts as everything it merged, like `git cherry-pick -m 1`.

Exit code: 0 nothing breaks, 1 something breaks, 2 it can't tell: a cherry-pick conflicts,
or some files aren't on this computer.
Needs Python 3.9 or newer. --commits also needs Git 2.42 or newer.
"""
import argparse
import json
import os
import posixpath
import sys

import forgotten
from gitrepo import Problem, Repo
from ships import Ships

def choose(repo, names, target_ids, source_ids):
    """The files that are in these files and folders and differ between the branches.
    Names count from the folder you are in, or else from the top of the repository."""
    differ = {p for p in target_ids.keys() | source_ids.keys() if target_ids.get(p) != source_ids.get(p)}
    everything, picked, same = target_ids.keys() | source_ids.keys(), set(), []
    for given in names:
        name = given
        name = posixpath.normpath(name.replace("\\", "/") if os.sep == "\\" else name).strip("/")
        found = set()
        for place in dict.fromkeys((posixpath.normpath(posixpath.join(repo.inside, name)), name)):
            here = {p for p in everything if place == "." or p == place or p.startswith(place + "/")}
            found = found or here
            if here & differ:
                found = here
                break
        if not found:
            raise Problem(f"'{given}' is not on either branch")
        if not found & differ:
            same.append(given)
        picked |= found & differ
    if not picked:
        raise Problem("those files are the same on both branches")
    return picked, same


def check(repo, into, source, result=None, files=(), commits=()):
    into, source = repo.commit(into), repo.commit(source)
    target_ids, source_ids, conflicts = repo.files(into), repo.files(source), []
    result_ids, same = {}, []
    c = forgotten.Check(repo.load(target_ids), repo.load(source_ids), target_ids, source_ids)
    if files:
        picked, same = choose(repo, files, target_ids, source_ids)
        c.take(picked)
    else:
        if commits:
            tree, conflicts = repo.cherry_pick(into, [repo.commit(x) for x in commits])
        else:
            tree = repo.commit(result)
        result_ids = repo.files(tree)
        c.use({**repo.load(result_ids), **{f: None for _, stuck in conflicts for f in stuck if f in result_ids}}, result_ids)
    answer = forgotten.run(c)
    answer["ships"] = Ships(repo, into, source).of(picked) if files else None
    answer["same"] = same
    answer["unread"] = sorted({p for ids in (target_ids, source_ids, result_ids) for p, b in ids.items() if b in repo.missing})
    answer["conflicts"] = [{"commit": x[:8], "files": f} for x, f in conflicts]
    for f in answer["files"][:30]:
        if f["change"] != "del":
            by = repo.brought_by(f["why"][0]["name"], f["path"], into, source)
            f["commit"] = {"id": by[0], "title": by[1]} if by else None
    return answer


def say(a, into, source):
    many = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"
    name = lambda c: f"{c['title'][:80]}{' (#%d)' % c['number'] if c['number'] else ''}, {', '.join(c['who'])}, {c['when']}"
    if a["ships"]:
        s = a["ships"]
        for c in s["undoes"]:
            print(f"! Undoes a change that only {into} has: {name(c)}, in {', '.join(c['files'][:3])}")
        print(f"{many(s['files'], 'file')} would ship {many(len(s['changes']), 'change')}:")
        for c in s["changes"][:30]:
            total = len(c["files"]) + len(c["missing"])
            print(f"  {name(c)}: " + (f"only {len(c['files'])} of its {total} files" if c["missing"] else "complete"))
        if len(s["changes"]) > 30:
            print(f"  and {len(s['changes']) - 30} more")
        if s["twice"]:
            print(f"  Fixed on both branches in different words, and {source}'s version would ship: {', '.join(s['twice'][:3])}")
        if s["incomplete"]:
            print("  ! This clone doesn't have the whole history, so this list may be wrong in places. Use a full clone to be sure.")
        if s["unexplained"]:
            print(f"  The history doesn't explain why these differ: {', '.join(s['unexplained'][:3])}")
        print()
    for x in a["conflicts"]:
        print(f"! Cherry-picking {x['commit']} conflicts in {', '.join(x['files'][:4])}. Those files can't be judged until the conflict is solved.")
    if a["same"]:
        print(f"Already the same on both branches: {', '.join(a['same'][:5])}")
    if a["unread"]:
        print(f"! {many(len(a['unread']), 'file')} can't be read, because this clone doesn't have them all, such as {a['unread'][0]}. Use a full clone to be sure.")
    if not a["broken"] and (a["conflicts"] or a["unread"]):
        print("No broken references in the rest.")
    elif not a["broken"]:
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
    if a["migrations"]:
        print(f"\n{many(len(a['migrations']), 'new database migration')} on {source} not included: " + ", ".join(a["migrations"][:5]))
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
    return 1 if answer["broken"] else 2 if answer["conflicts"] or answer["unread"] else 0


if __name__ == "__main__":
    sys.exit(main())
