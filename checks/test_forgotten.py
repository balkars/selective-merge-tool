"""python3 checks/test_forgotten.py"""
import unittest

from forgotten import Check, run


def check(target, source, picked):
    ids = lambda files: {p: str(hash(t)) for p, t in files.items()}
    c = Check(target, source, ids(target), ids(source))
    if isinstance(picked, dict):  # any other result, such as a cherry-pick
        c.use(picked, ids(picked))
    else:
        c.take(picked)
    return run(c)


def paths(result):
    return [f["path"] for f in result["files"]]


class Forgotten(unittest.TestCase):
    def test_python_name_only_in_source(self):
        target = {"app/pay.py": "def pay(): pass\n", "app/tax.py": "def old(): pass\n"}
        source = {"app/pay.py": "from app.tax import rate\n", "app/tax.py": "def old(): pass\ndef rate(): pass\n"}
        result = check(target, source, ["app/pay.py"])
        self.assertEqual(paths(result), ["app/tax.py"])
        self.assertEqual(result["files"][0]["why"], [{"file": "app/pay.py", "line": 1, "name": "rate", "stays": False}])
        self.assertEqual(paths(check(target, source, ["app/pay.py", "app/tax.py"])), [])

    def test_follows_the_added_files_too(self):
        source = {"a.ts": "import { b } from './b'", "b.ts": "import { c } from './c'\nexport const b = c", "c.ts": "export const c = 1"}
        result = check({"a.ts": ""}, source, ["a.ts"])
        self.assertEqual([(f["path"], f["change"], f["direct"]) for f in result["files"]], [("b.ts", "add", True), ("c.ts", "add", False)])

    def test_file_that_stays_behind_uses_a_removed_name(self):
        target = {"util.py": "def old(): pass\n", "job.py": "from util import old\n"}
        source = {"util.py": "def new(): pass\n", "job.py": "from util import new\n"}
        self.assertEqual(paths(check(target, source, ["util.py"])), ["job.py"])

    def test_a_break_that_the_source_has_too(self):
        target = {"util.py": "def old(): pass\n", "job.py": "from util import old\n"}
        source = {**target, "util.py": "def new(): pass\n"}
        result = check(target, source, ["util.py"])
        self.assertEqual((paths(result), result["broken"]), ([], 1))
        self.assertEqual(result["left"], [{"file": "job.py", "line": 1, "name": "old", "stays": True}])
        source["job.py"] = "from util import old  # changed, still broken\n"
        result = check(target, source, ["util.py"])
        self.assertEqual((paths(result), len(result["left"])), ([], 1))

    def test_package_folder_without_an_init_file(self):
        source = {"a.py": "from tools.tax import rate\nfrom tools import vat\nimport tools\n", "tools/tax.py": "rate = 1\n", "tools/vat.py": ""}
        result = check({"a.py": ""}, source, ["a.py"])
        self.assertEqual([(f["path"], f["change"]) for f in result["files"]], [("tools/tax.py", "add"), ("tools/vat.py", "add")])

    def test_class_member_that_is_removed(self):
        target = {"m.py": "class A:\n    def x(self): pass\nclass B(Model):\n    def x(self): pass\n", "job.py": "from m import A, B\nA.x\nB.x\n"}
        source = {"m.py": "class A:\n    def y(self): pass\nclass B(Model):\n    def y(self): pass\n", "job.py": "from m import A, B\nA.y\nB.y\n"}
        result = check(target, source, ["m.py"])
        self.assertEqual([(f["path"], [w["name"] for w in f["why"]]) for f in result["files"]], [("job.py", ["A.x"])])  # B may inherit x

    def test_comment_marks_inside_strings(self):
        page = "const all = 'src/**/*.ts'\nimport { a } from './lib'\nconst url = `http://x/*` /* real comment */\n// import { b } from './lib'\n"
        self.assertEqual(paths(check({"p.ts": ""}, {"p.ts": page, "lib.ts": "export const a = 1"}, ["p.ts"])), ["lib.ts"])

    def test_cherry_pick_that_leaves_something_behind(self):
        target = {"pay.py": "def pay(): pass\n", "tax.py": "", "job.py": "from tax import gone\n"}
        source = {"pay.py": "from tax import rate\ndef refund(): pass\ndef pay(): return rate\n", "tax.py": "rate = 1\n", "job.py": ""}
        result = check(target, source, {**target, "pay.py": "from tax import rate\ndef pay(): return rate\n"})
        self.assertEqual((paths(result), result["broken"], result["checked"]), (["tax.py"], 1, 1))

    def test_file_that_stays_behind_is_found_through_a_shortcut(self):
        config = '{"compilerOptions": {"paths": {"@utils": ["./src/utils.ts"], "@ui": ["./src/ui/main"]}}}'
        target = {"tsconfig.json": config, "src/utils.ts": "export const old = 1", "src/ui/main.ts": "export const Old = 1",
                  "a.ts": "import { old } from '@utils'", "b.ts": "import { Old } from '@ui'"}
        source = {**target, "src/utils.ts": "export const fresh = 1", "src/ui/main.ts": "export const Fresh = 1", "a.ts": "", "b.ts": ""}
        self.assertEqual(sorted(paths(check(target, source, ["src/utils.ts", "src/ui/main.ts"]))), ["a.ts", "b.ts"])

    def test_module_used_through_its_package(self):
        target = {"pkg/__init__.py": "", "pkg/mod.py": "x = 1\n", "job.py": "import pkg\npkg.mod.x\n"}
        source = {"pkg/__init__.py": "", "job.py": "import pkg\n"}
        self.assertEqual(paths(check(target, source, ["pkg/mod.py"])), ["job.py"])

    def test_what_was_already_broken_is_not_reported(self):
        target = {"util.py": "x = 1\n", "job.py": "from util import gone\n"}
        source = {"util.py": "x = 2\n", "job.py": "x = 3\n"}
        self.assertEqual(paths(check(target, source, ["util.py"])), [])

    def test_shortcuts_index_files_and_images(self):
        config = '{"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["./src/*"]}}} // note'.replace(" // note", "")
        target = {"tsconfig.json": config, "src/ui/index.ts": "export * from './Old'", "src/ui/Old.tsx": "export const Old = 1", "src/page.tsx": ""}
        source = {**target, "src/ui/index.ts": "export * from './Old'\nexport { Tag } from './Tag'", "src/ui/Tag.tsx": "export const Tag = 1",
                  "src/logo.svg": None, "src/page.tsx": "import { Tag } from '@/ui'\nimport logo from './logo.svg'"}
        self.assertEqual(sorted(paths(check(target, source, ["src/page.tsx"]))), ["src/logo.svg", "src/ui/Tag.tsx", "src/ui/index.ts"])

    def test_ways_to_write_an_import(self):
        lib = "".join(f"export const {n} = 1\n" for n in "abcdefgh")
        page = ("import{a}from'./lib'\nexport const x = 1\nimport { b, type c as z } from './lib'\n"
                "import {\n  d, // import { nope } from './lib'\n  e,\n} from \"./lib\";export { f } from './lib'\n"
                "/* import { nope } from './lib' */ const y = '/*'\nexport { g as default } from './lib'\nimport * as all from './lib'\n")
        why = check({"lib.ts": "", "page.ts": ""}, {"lib.ts": lib, "page.ts": page}, ["page.ts"])
        self.assertEqual((why["broken"], why["files"][0]["path"]), (7, "lib.ts"))
        self.assertEqual([w["line"] for w in why["files"][0]["why"]], [1, 3, 3])

    def test_django_migration_order(self):
        m = lambda *d: f"class Migration(migrations.Migration):\n    dependencies = {list(d)!r}\n"
        target = {"shop/migrations/0001_a.py": m()}
        source = {**target, "shop/migrations/0002_b.py": m(("shop", "0001_a")), "shop/migrations/0003_c.py": m(("shop", "0002_b"), ("auth", "0012_x"))}
        self.assertEqual(paths(check(target, source, ["shop/migrations/0003_c.py"])), ["shop/migrations/0002_b.py"])

    def test_settings_and_migrations_left_out(self):
        source = {"a.py": "import os\nurl = os.environ['TAX_URL']\nkey = os.getenv('PAY_KEY')\n", "db/migrations/0002_tax.sql": None}
        result = check({"a.py": "", "deploy.yaml": "env:\n  PAY_KEY: from-vault\n"}, source, ["a.py"])
        self.assertEqual([(s["name"], s["line"], s["set"]) for s in result["settings"]], [("TAX_URL", 2, None), ("PAY_KEY", 3, "deploy.yaml")])
        self.assertEqual(result["migrations"], ["db/migrations/0002_tax.sql"])

    def test_says_what_it_did_not_check(self):
        result = check({}, {"Pay.cs": None, "bad.py": "def (", "lost.ts": None, "ok.py": ""}, ["Pay.cs", "bad.py", "lost.ts", "ok.py"])
        self.assertEqual((result["checked"], result["unclear"], result["skipped"]), (1, ["bad.py", "lost.ts"], {".cs": 1}))

    def test_a_file_that_was_not_read_is_never_called_broken(self):
        target = {"a.py": "", "b.py": None}
        source = {"a.py": "from b import x\n", "b.py": "x = 1\n"}
        self.assertEqual(paths(check(target, source, ["a.py"])), [])


if __name__ == "__main__":
    unittest.main()
