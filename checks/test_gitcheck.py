"""python3 checks/test_gitcheck.py"""
import os
import subprocess
import sys
import tempfile
import unittest

import gitcheck


class OnARealRepository(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.git("init", "-q", "-b", "main")
        self.save("start", {"pay.py": "def pay():\n    return 1\n", "tax.py": "OLD = 1\n", "Pay.cs": "a"})
        self.git("branch", "release")
        self.tax = self.save("Add the tax rate", {"tax.py": "OLD = 1\nRATE = 2\n"})
        self.use = self.save("Charge tax", {"pay.py": "from tax import RATE\n\n\ndef pay():\n    return RATE\n"})
        self.same = self.save("Change the same line", {"pay.py": "from tax import RATE\n\n\ndef pay():\n    return RATE + 1\n", "Pay.cs": "b"})
        self.repo = gitcheck.Repo(self.folder.name)

    def tearDown(self):
        self.repo.close()
        self.folder.cleanup()

    def git(self, *args):
        me = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
        return subprocess.run(["git", *me, "-C", self.folder.name, *args], check=True, capture_output=True, text=True).stdout.strip()

    def save(self, title, files):
        for name, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(self.folder.name, name)), exist_ok=True)
            with open(os.path.join(self.folder.name, name), "w", newline="\n") as f:
                f.write(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", title)
        return self.git("rev-parse", "HEAD")

    def check(self, **how):
        return gitcheck.check(self.repo, "release", "main", **how)

    def run_command(self, *args, repo=None):
        r = subprocess.run([sys.executable, gitcheck.__file__, "--repo", repo or self.folder.name, "--into", "release", *args], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def test_files(self):
        a = self.check(files=["pay.py"])
        self.assertEqual([(f["path"], f["commit"]["title"]) for f in a["files"]], [("tax.py", "Add the tax rate")])
        self.assertEqual(self.check(files=["pay.py", "tax.py"])["broken"], 0)

    def test_commits(self):
        self.assertEqual([f["path"] for f in self.check(commits=[self.use])["files"]], ["tax.py"])
        both = self.check(commits=[self.tax, self.use])
        self.assertEqual((both["broken"], both["conflicts"], both["checked"]), (0, [], 2))

    def test_conflict(self):
        a = self.check(commits=[self.same])
        self.assertEqual([c["files"] for c in a["conflicts"]], [["pay.py"]])

        self.assertEqual(self.run_command("--from", "main", "--commits", self.same)[0], 2)

    def test_merge_commit_is_all_it_merged(self):
        self.git("checkout", "-q", "-b", "feature")
        self.save("One", {"one.py": "from two import x\n"})
        self.save("Two", {"two.py": "x = 1\n"})
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "--no-edit", "feature")
        a = self.check(commits=[self.git("rev-parse", "HEAD")])
        self.assertEqual((a["checked"], a["broken"]), (2, 0))

    def test_partial_clone_never_says_that_nothing_breaks(self):
        with tempfile.TemporaryDirectory() as folder:
            self.git("config", "uploadpack.allowFilter", "true")
            subprocess.run(["git", "clone", "-q", "--bare", "-o", "work", "--filter=blob:none", "file://" + self.folder.name.replace(os.sep, "/"), folder],
                           check=True, capture_output=True)
            here = len(os.listdir(os.path.join(folder, "objects", "pack")))
            code, said = self.run_command("--from", "main", "--files", "pay.py", repo=folder)
            self.assertEqual(code, 2)
            self.assertIn("can't be read", said)
            self.assertNotIn("Nothing breaks", said)
            self.assertEqual(len(os.listdir(os.path.join(folder, "objects", "pack"))), here)  # it downloaded nothing

    def test_missing_files_on_any_side(self):
        self.git("checkout", "-q", "-b", "hotfix", "release")
        self.save("By hand", {"only_here.py": "x = 1\n"})
        for ref, path in (("release:pay.py", "pay.py"), ("main:pay.py", "pay.py"), ("hotfix:only_here.py", "only_here.py")):
            self.repo.missing, self.repo.texts = {self.git("rev-parse", ref)}, {}
            self.assertEqual(self.check(result="hotfix")["unread"], [path], ref)
            self.repo.missing = set()

    def test_names_that_match_nothing(self):
        with self.assertRaisesRegex(gitcheck.Problem, "'pya.py' is not on either branch"):
            self.check(files=["pay.py", "pya.py"])
        self.save("Same", {"same.txt": "1"})
        self.git("checkout", "-q", "release")
        self.save("Same", {"same.txt": "1"})
        self.assertEqual(self.check(files=["pay.py", "same.txt"])["same"], ["same.txt"])

    def test_migrations_are_mentioned(self):
        self.save("Table", {"db/migrations/0002_tax.sql": "x"})
        self.assertIn("1 new database migration on main not included: db/migrations/0002_tax.sql", self.run_command("--from", "main", "--files", "pay.py")[1])

    def test_the_commit_that_brought_a_name(self):
        self.save("Longer name", {"fee.py": "RATES = 1\n"})
        self.save("The name itself", {"fee.py": "RATES = 1\nRATE = 2\n"})
        self.save("Use it", {"use.py": "from fee import RATE\n"})
        self.assertEqual(self.check(files=["use.py"])["files"][0]["commit"]["title"], "The name itself")

    def test_merge_programs_are_not_started(self):
        proof = os.path.join(self.folder.name, "ran").replace(os.sep, "/")
        self.git("checkout", "-q", "release")
        self.save("Rules", {".gitattributes": "*.py merge=mine\nlog.md merge=union\n", "log.md": "a\n"})
        self.save("Theirs", {"pay.py": "def pay():\n    return 1\n\n\nend = 1\n", "log.md": "a\nb\n"})
        self.git("config", "merge.mine.driver", f"echo x > '{proof}'")
        self.git("checkout", "-q", "main")
        self.git("checkout", "-q", "-b", "other", "release~1")
        change = self.save("Mine", {"pay.py": "start = 1\n\n\ndef pay():\n    return 1\n", "log.md": "a\nc\n"})
        a = self.check(commits=[change])
        self.assertFalse(os.path.exists(proof))
        self.assertEqual((a["conflicts"], a["checked"]), ([], 1))

    def test_another_repository_in_the_environment(self):
        with tempfile.TemporaryDirectory() as other:
            subprocess.run(["git", "init", "-q", other], check=True)
            r = subprocess.run([sys.executable, gitcheck.__file__, "--repo", self.folder.name, "--into", "release", "--from", "main", "--files", "tax.py"],
                               capture_output=True, text=True, env={**os.environ, "GIT_DIR": os.path.join(other, ".git"), "GIT_WORK_TREE": other})
            self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_from_a_subfolder(self):
        self.save("Move", {"app/[id]/view.py": "from app.data import rows\n", "app/data.py": "rows = 1\n"})
        repo = gitcheck.Repo(os.path.join(self.folder.name, "app"))
        for name in ("app/[id]", "[id]/view.py"):
            a = gitcheck.check(repo, "release", "main", files=[name])
            self.assertEqual([(f["path"], f["commit"]["title"]) for f in a["files"]], [("app/data.py", "Move")])
        repo.close()

        self.git("checkout", "-q", "release")
        self.save("Same name", {"view.py": "x\n"})
        self.git("checkout", "-q", "main")
        self.save("Same name", {"view.py": "x\n", "app/view.py": "from app.data import rows\n"})  # the one at the top is no different
        repo = gitcheck.Repo(os.path.join(self.folder.name, "app"))
        self.assertEqual([f["path"] for f in gitcheck.check(repo, "release", "main", files=["view.py"])["files"]], ["app/data.py"])
        repo.close()

    def test_repository_with_longer_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            git = lambda *a: subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *a],
                                            check=True, capture_output=True, text=True).stdout.strip()
            git("init", "-q", "-b", "main", "--object-format=sha256")
            for name, text in (("a.py", ""), ("b.py", "x = 1\n"), ("a.py", "from b import x\n")):
                with open(os.path.join(folder, name), "w") as f:
                    f.write(text)
                git("add", "-A")
                git("commit", "-q", "-m", name)
            git("branch", "release", "main~2")
            repo = gitcheck.Repo(folder)
            self.assertEqual([f["path"] for f in gitcheck.check(repo, "release", "main", commits=["main"])["files"]], ["b.py"])
            self.assertEqual([f["path"] for f in gitcheck.check(repo, "release", "main", files=["a.py"])["files"]], ["b.py"])
            repo.close()

    def test_personal_git_settings(self):
        self.git("config", "log.showSignature", "true")
        self.git("config", "color.ui", "always")
        self.assertEqual(self.check(files=["pay.py"])["files"][0]["commit"]["title"], "Add the tax rate")

    def test_branch(self):
        self.git("checkout", "-q", "-b", "hotfix", "release")
        self.save("By hand", {"pay.py": "from tax import RATE\n"})
        self.assertEqual([f["path"] for f in self.check(result="hotfix")["files"]], ["tax.py"])

    def test_leaves_the_repository_alone(self):
        before = self.git("count-objects"), self.git("status", "--porcelain"), self.git("for-each-ref")
        self.check(commits=[self.tax, self.use, self.same])
        self.assertEqual(before, (self.git("count-objects"), self.git("status", "--porcelain"), self.git("for-each-ref")))

    def test_command(self):
        run = self.run_command
        code, said = run("--from", "main", "--files", "pay.py")
        self.assertEqual(code, 1)
        self.assertIn("RATE is used in pay.py:1", said)
        self.assertIn("1 file would ship 2 changes:", said)
        self.assertIn("Change the same line, t, 20", said)
        self.assertEqual(run("--from", "main", "--commits", self.tax)[0], 0)
        self.assertEqual(run("--from", "nowhere", "--files", "x"), (2, "Couldn't check: there is no branch or commit called 'nowhere'\n"))


if __name__ == "__main__":
    unittest.main()
