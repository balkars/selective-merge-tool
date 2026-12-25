"""python3 checks/test_ships.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import gitrepo
import ships


class Releases(unittest.TestCase):
    """uat and production start out the same. Each test makes changes on uat and releases some files."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.clock = 1700000000
        self.git("init", "-q", "-b", "production")
        self.save("Start", {"pay.cs": "a\n\n\nb\n\n\nc\n", "tax.sql": "1\n", "ui.js": "1\n"})
        self.git("checkout", "-q", "-b", "uat")

    def tearDown(self):
        self.folder.cleanup()

    def git(self, *args, who="Asha", saved_by=None):
        self.clock += 60
        env = {**os.environ, **{f"GIT_{x}_{k}": v for x in ("AUTHOR", "COMMITTER") for k, v in
                                (("NAME", saved_by if saved_by and x == "COMMITTER" else who), ("EMAIL", "t@example.com"), ("DATE", f"{self.clock} +0000"))}}
        me = ["-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
        return subprocess.run(["git", *me, "-C", self.folder.name, *args], check=True, capture_output=True, text=True, env=env).stdout.strip()

    def save(self, title, files, who="Asha", saved_by=None):
        for name, text in files.items():
            path = os.path.join(self.folder.name, name)
            if text is None:
                os.remove(path)
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", newline="\n") as f:
                f.write(text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", title, who=who, saved_by=saved_by)
        return self.git("rev-parse", "HEAD")

    def release(self, *files):
        """What the merge tool does: take whole files from uat."""
        self.git("checkout", "-q", "production")
        self.git("checkout", "uat", "--", *files)
        self.git("commit", "-q", "-m", "Partial release")
        self.git("checkout", "-q", "uat")

    def ask(self, *files):
        repo = gitrepo.Repo(self.folder.name)
        try:
            return ships.Ships(repo, "production", "uat").of(files)
        finally:
            repo.close()

    def titles(self, *files):
        return [(c["title"], len(c["files"]), len(c["missing"])) for c in self.ask(*files)["changes"]]

    def test_other_work_in_the_same_file(self):
        self.save("Merged PR 12: Refund button", {"pay.cs": "A\n\n\nb\n\n\nc\n"})
        self.save("New tax rules (#15)", {"pay.cs": "A\n\n\nb\n\n\nC\n", "tax.sql": "2\n", "new/rates.cs": "x\n"}, who="Ravi")
        a = self.ask("pay.cs")
        self.assertEqual([(c["number"], c["title"], c["who"], c["files"], c["missing"]) for c in a["changes"]], [
            (15, "New tax rules", ["Ravi"], ["pay.cs"], [{"path": "new/rates.cs", "change": "add"}, {"path": "tax.sql", "change": "mod"}]),
            (12, "Refund button", ["Asha"], ["pay.cs"], [])])
        self.assertEqual((a["files"], a["undoes"], a["unexplained"], a["incomplete"]), (1, [], [], False))

    def test_what_an_earlier_release_took_is_not_listed_again(self):
        self.save("One (#1)", {"pay.cs": "A\n\n\nb\n\n\nc\n", "ui.js": "2\n"})
        self.release("pay.cs")
        self.save("Two (#2)", {"pay.cs": "A\n\n\nB\n\n\nc\n"})
        self.assertEqual(self.titles("pay.cs"), [("Two", 1, 0)])
        self.assertEqual(self.titles("ui.js"), [("One", 1, 0)])  # its other file is already there

    def test_fix_made_on_production_would_be_undone(self):
        self.save("One (#1)", {"pay.cs": "A\n\n\nb\n\n\nc\n"})
        self.release("pay.cs")
        self.save("Two (#2)", {"pay.cs": "A\n\n\nB\n\n\nc\n"})
        self.git("checkout", "-q", "production")
        self.save("Merged PR 9: Urgent fix", {"pay.cs": "A\n\n\nb\n\n\nfixed\n"}, who="Mei")
        self.git("checkout", "-q", "uat")
        a = self.ask("pay.cs")
        self.assertEqual([(c["number"], c["title"], c["who"], c["files"]) for c in a["undoes"]], [(9, "Urgent fix", ["Mei"], ["pay.cs"])])
        self.assertEqual([c["title"] for c in a["changes"]], ["Two"])

    def test_the_same_fix_on_both_branches(self):
        self.save("Two (#2)", {"pay.cs": "a\n\n\nB\n\n\nc\n"})
        fix = self.save("Fix (#3)", {"pay.cs": "a\n\n\nB\n\n\nfixed\n"})
        self.git("checkout", "-q", "production")
        self.git("cherry-pick", fix)
        self.git("checkout", "-q", "uat")
        a = self.ask("pay.cs")
        self.assertEqual(([c["title"] for c in a["changes"]], a["undoes"]), (["Two"], []))

    def test_the_same_fix_adapted_by_hand(self):
        fix = self.save("Fix (#3)", {"pay.cs": "a\n\n\nb\n\n\nfixed\n"}, saved_by="GitHub")
        for message in (f"Fix\n\n(cherry picked from commit {fix})", "Fix (backport #3) (#4)"):
            self.git("checkout", "-q", "production")
            self.save(message, {"pay.cs": "a\n\n\nb\n\n\nfixed for " + str(len(message)) + "\n"})
            self.git("checkout", "-q", "uat")
            a = self.ask("pay.cs")
            self.assertEqual((a["undoes"], a["twice"], a["unexplained"]), ([], ["pay.cs"], []))

    def test_a_work_item_number_does_not_hide_a_fix(self):
        self.save("Refund button (#4512)", {"pay.cs": "A\n\n\nb\n\n\nc\n"})
        self.git("checkout", "-q", "production")
        self.save("Urgent fix, backport #4512", {"pay.cs": "a\n\n\nb\n\n\nfixed\n"})
        self.git("checkout", "-q", "uat")
        a = self.ask("pay.cs")
        self.assertEqual((len(a["undoes"]), len(a["changes"]), a["twice"]), (1, 1, []))

    def test_bitbucket_branch_called_feature_dev(self):
        self.merge("feature/dev", "Merged in feature/dev (pull request #8)\n\nNew button", [("Merged PR 1: a", {"pay.cs": "1\n"})])
        self.assertEqual(ships.Change("a", [], "", "", "", "Merged in feature/dev (pull request #8)").shared, False)
        self.assertEqual(ships.Change("a", [], "", "", "", "Merge pull request #8 from team/dev").shared, True)

    def test_clone_without_the_whole_history(self):
        self.save("One (#1)", {"pay.cs": "1\n"})
        self.save("Two (#2)", {"pay.cs": "2\n"})
        self.save("Three (#3)", {"ui.js": "3\n"})
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["git", "clone", "-q", "--bare", "--depth", "2", "--no-single-branch", "file://" + self.folder.name.replace(os.sep, "/"), folder],
                           check=True, capture_output=True)
            repo = gitrepo.Repo(folder)
            a = ships.Ships(repo, "production", "uat").of(["pay.cs"])
            self.assertEqual((a["incomplete"], len(a["changes"])), (True, 1))
            repo.close()

    def test_very_many_files(self):
        self.save("Many (#1)", {f"src/a folder/file number {n}.cs": "x\n" for n in range(1500)})
        a = self.ask(*(f"src/a folder/file number {n}.cs" for n in range(1500)))
        self.assertEqual([(c["title"], len(c["files"])) for c in a["changes"]], [("Many", 1500)])

    def test_production_was_rolled_back(self):
        self.save("One (#1)", {"pay.cs": "1\n"})
        self.release("pay.cs")
        self.save("Two (#2)", {"pay.cs": "2\n"})
        self.release("pay.cs")
        self.git("checkout", "-q", "production")
        self.save("Roll back Two", {"pay.cs": "1\n"}, who="Mei")
        self.git("checkout", "-q", "uat")
        self.save("Three (#3)", {"pay.cs": "3\n"})
        a = self.ask("pay.cs")
        self.assertEqual(([c["title"] for c in a["changes"]], [c["title"] for c in a["undoes"]]), (["Three", "Two"], ["Roll back Two"]))
        self.release("pay.cs")
        self.save("Four (#4)", {"pay.cs": "4\n"})
        self.assertEqual(self.ask("pay.cs")["undoes"], [])  # it has moved on since

    def test_production_once_took_everything(self):
        self.save("One (#1)", {"pay.cs": "1\n"})
        self.git("checkout", "-q", "production")
        self.git("merge", "-q", "--no-ff", "-m", "Merged PR 5: Release", "uat")
        self.git("checkout", "-q", "uat")
        self.save("Two (#2)", {"pay.cs": "2\n"})
        a = self.ask("pay.cs")
        self.assertEqual(([c["title"] for c in a["changes"]], a["undoes"]), (["Two"], []))

    def test_a_change_that_was_taken_back_and_put_back(self):
        one = self.save("One (#1)", {"pay.cs": "A\n\n\nb\n\n\nc\n"})
        self.save("Two (#2)", {"pay.cs": "A\n\n\nB\n\n\nc\n"})
        self.git("revert", "--no-edit", one)
        self.git("revert", "--no-edit", "HEAD")
        self.assertEqual(self.titles("pay.cs"), [("Two", 1, 0), ("One", 1, 0)])

    def test_a_merge_that_was_taken_back(self):
        self.merge("dev", "Merge branch 'dev' into uat", [("Merged PR 1: One", {"pay.cs": "A\n\n\nb\n\n\nc\n"}), ("Merged PR 2: Two", {"ui.js": "2\n"})])
        self.save("Three (#3)", {"pay.cs": "A\n\n\nB\n\n\nc\n"})
        self.git("checkout", "-q", "-b", "undo")
        self.git("revert", "--no-edit", "-m", "1", "HEAD~1")
        self.git("checkout", "-q", "uat")
        self.git("merge", "-q", "--no-ff", "-m", "Merged PR 4: Take it back", "undo")
        self.save("Five (#5)", {"pay.cs": "a\n\n\nB\n\n\nC\n"})
        self.assertEqual(self.titles("pay.cs"), [("Five", 1, 0), ("Three", 1, 0)])

    def test_clone_without_all_files_says_so(self):
        fix = self.save("Fix (#3)", {"pay.cs": "a\n\n\nb\n\n\nfixed\n"})
        self.save("Two (#2)", {"pay.cs": "a\n\n\nB\n\n\nfixed\n"})
        self.git("checkout", "-q", "production")
        self.git("cherry-pick", fix)
        self.save("Other", {"pay.cs": "a\n\n\nb\nx\n\nfixed\n"})
        self.git("config", "uploadpack.allowFilter", "true")
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["git", "clone", "-q", "--bare", "--filter=blob:none", "file://" + self.folder.name.replace(os.sep, "/"), folder], check=True, capture_output=True)
            repo = gitrepo.Repo(folder)
            self.assertTrue(ships.Ships(repo, "production", "uat").of(["pay.cs"])["incomplete"])
            repo.close()

    def test_a_change_that_was_taken_back(self):
        one = self.save("One (#1)", {"pay.cs": "A\n\n\nb\n\n\nc\n", "ui.js": "2\n"})
        self.save("Two (#2)", {"pay.cs": "A\n\n\nB\n\n\nc\n"})
        self.git("revert", "--no-edit", one)
        self.save("Three (#3)", {"pay.cs": "a\n\n\nB\n\n\nC\n"})
        self.assertEqual(self.titles("pay.cs"), [("Three", 1, 0), ("Two", 1, 0)])

    def test_work_items_do_not_split_a_change(self):
        self.merge("feature/x", "Merged PR 60: Refund button", [("Start (#4512)", {"pay.cs": "1\n"}), ("Finish (#4513)", {"ui.js": "2\n"})])
        self.assertEqual(self.titles("pay.cs"), [("Refund button", 1, 1)])

    def test_pull_requests_that_github_squashed(self):
        self.git("checkout", "-q", "-b", "next-week")
        for n, name in ((1, "pay.cs"), (2, "ui.js")):
            self.save(f"Change {n} (#{n})", {name: "x\n"}, saved_by="GitHub")
        self.git("checkout", "-q", "uat")
        self.git("merge", "-q", "--no-ff", "-m", "Merge pull request #9 from team/next-week\n\nRelease", "next-week")
        self.assertEqual(self.titles("pay.cs", "ui.js"), [("Change 2", 1, 0), ("Change 1", 1, 0)])

    def merge(self, branch, message, files_by_commit, who="Ravi"):
        self.git("checkout", "-q", "-b", branch)
        for title, files in files_by_commit:
            self.save(title, files, who=who)
        self.git("checkout", "-q", "uat")
        self.git("merge", "-q", "--no-ff", "-m", message, branch)

    def test_pull_requests_of_every_host(self):
        for n, (message, title) in enumerate([
            ("Merge pull request #{} from team/x\n\nNew button", "New button"),
            ("Merged PR {}: New button", "New button"),
            ("Merged in team/x (pull request #{})\n\nNew button\n\nApproved-by: Mei", "New button"),
            ("Pull request #{}: New button", "New button"),
            ("Merge branch 'x' into 'uat'\n\nNew button\n\nSee merge request team/app!{}", "New button"),
        ], 100):
            self.merge(f"x{n}", message.format(n), [("wip", {f"f{n}": "1\n"}), ("more wip", {f"f{n}": "2\n", f"g{n}": "1\n"})])
            c, = self.ask(f"f{n}")["changes"]
            self.assertEqual((c["number"], c["title"], c["who"], len(c["missing"])), (n, title, ["Ravi"], 1), message)

    def test_a_shared_branch_is_not_one_change(self):
        self.merge("dev", "Merge branch 'dev' into uat", [("Merged PR 1: One", {"pay.cs": "1\n", "ui.js": "2\n"}), ("Merged PR 2: Two", {"pay.cs": "2\n"})])
        self.assertEqual(self.titles("pay.cs"), [("One", 1, 1), ("Two", 1, 0)])
        self.git("checkout", "-q", "dev")
        self.save("Merged PR 3: Three", {"pay.cs": "3\n"})
        self.git("checkout", "-q", "uat")
        self.git("merge", "-q", "--no-ff", "-m", "Merged PR 50: Weekly update", "dev")
        self.assertEqual(self.titles("pay.cs"), [("One", 1, 1), ("Three", 1, 0), ("Two", 1, 0)])

    def test_a_feature_branch_without_a_pull_request_is_one_change(self):
        self.merge("feature/refund", "Merge branch 'feature/refund' into uat", [("wip", {"pay.cs": "1\n"}), ("done", {"ui.js": "2\n"})])
        self.assertEqual(self.titles("pay.cs"), [("feature/refund", 1, 1)])

    def test_branch_merged_back(self):
        self.save("One (#1)", {"pay.cs": "1\n"})
        self.git("checkout", "-q", "production")
        self.git("merge", "-q", "--no-ff", "-m", "Merged PR 5: Release", "uat")
        self.save("Fix (#6)", {"ui.js": "fixed\n"})
        self.git("checkout", "-q", "uat")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'production' into uat", "production")
        self.save("Two (#2)", {"pay.cs": "2\n"})
        a = self.ask("pay.cs", "ui.js")
        self.assertEqual(([c["title"] for c in a["changes"]], a["undoes"]), (["Two"], []))

    def test_production_was_merged_back_but_is_behind(self):
        self.git("checkout", "-q", "production")
        self.save("Fix (#9)", {"pay.cs": "fixed\n\n\nb\n\n\nc\n"})
        self.git("checkout", "-q", "uat")
        self.save("Two (#2)", {"pay.cs": "a\n\n\nB\n\n\nc\n"})
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'production' into uat", "production")
        self.save("Three (#3)", {"pay.cs": "fixed\n\n\nB\n\n\nC\n"})
        self.assertEqual(self.titles("pay.cs"), [("Three", 1, 0), ("Two", 1, 0)])
        self.assertEqual(self.ask("pay.cs")["undoes"], [])

    def test_new_deleted_and_undone_files(self):
        self.save("Remove (#1)", {"ui.js": None, "new.js": "1\n"})
        self.save("Try (#2)", {"tax.sql": "9\n", "pay.cs": "x\n"})
        self.save("Undo half of it (#3)", {"tax.sql": "1\n"})
        self.assertEqual(self.titles("ui.js"), [("Remove", 1, 1)])
        self.assertEqual(self.titles("pay.cs"), [("Try", 1, 0)])
        self.assertEqual(self.titles("tax.sql"), [])

    def test_as_the_server_starts_it(self):
        self.save("Très bien (#1)", {"café [1].cs": "1\n", "pay.cs": "x\n"})
        script = os.path.join(os.path.dirname(os.path.abspath(ships.__file__)), "ask.py")
        ask = {"check": "ships", "repo": self.folder.name, "into": "production", "from": "uat", "files": ["café [1].cs"]}
        r = subprocess.run([sys.executable, "-I", script], input=json.dumps(ask).encode(), capture_output=True)
        a = json.loads(r.stdout)
        self.assertEqual([(c["title"], c["files"], c["missing"][0]["path"]) for c in a["changes"]], [("Très bien", ["café [1].cs"], "pay.cs")])
        r = subprocess.run([sys.executable, "-I", script], input=json.dumps({**ask, "from": "nowhere"}).encode(), capture_output=True)
        self.assertEqual((r.returncode, r.stderr.decode().strip()), (1, "there is no branch or commit called 'nowhere'"))


if __name__ == "__main__":
    unittest.main()
