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
            with open(os.path.join(self.folder.name, name), "w", newline="\n") as f:
                f.write(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", title)
        return self.git("rev-parse", "HEAD")

    def check(self, **how):
        return gitcheck.check(self.repo, "release", "main", **how)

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

    def test_branch(self):
        self.git("checkout", "-q", "-b", "hotfix", "release")
        self.save("By hand", {"pay.py": "from tax import RATE\n"})
        self.assertEqual([f["path"] for f in self.check(result="hotfix")["files"]], ["tax.py"])

    def test_leaves_the_repository_alone(self):
        before = self.git("count-objects"), self.git("status", "--porcelain"), self.git("for-each-ref")
        self.check(commits=[self.tax, self.use, self.same])
        self.assertEqual(before, (self.git("count-objects"), self.git("status", "--porcelain"), self.git("for-each-ref")))

    def test_command(self):
        def run(*args):
            r = subprocess.run([sys.executable, gitcheck.__file__, "--repo", self.folder.name, "--into", "release", *args], capture_output=True, text=True)
            return r.returncode, r.stdout + r.stderr
        code, said = run("--from", "main", "--files", "pay.py")
        self.assertEqual(code, 1)
        self.assertIn("RATE is used in pay.py:1", said)
        self.assertEqual(run("--from", "main", "--commits", self.tax)[0], 0)
        self.assertEqual(run("--from", "nowhere", "--files", "x"), (2, "Couldn't check: there is no branch or commit called 'nowhere'\n"))


if __name__ == "__main__":
    unittest.main()
