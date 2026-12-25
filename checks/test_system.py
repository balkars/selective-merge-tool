"""python3 checks/test_system.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "system.py")
COMPOSE = """services:
  web:
    build: ./web
    environment: [CART_URL=http://cart:8080]
  cart:
    build: ./cart{more}
  user:
    build: ./user
    deploy: {{resources: {{limits: {{cpus: "{cpu}"}}}}}}
"""
SERVER = "const express = require('express')\nconst app = express()\napp.get('/{path}', (req, res) => {{\n  res.json(load())\n}})\nfunction load() {{\n  return {body}\n}}\napp.listen(8080)\n"


class System(unittest.TestCase):
    def setUp(self):
        self.hold = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory()
        self.addCleanup(self.hold.cleanup)
        self.dir = os.path.join(self.hold.name, "shop")
        os.mkdir(self.dir)
        self.git("init", "-q", "-b", "production")
        self.save({"docker-compose.yml": COMPOSE.format(more="", cpu="0.5"), **{f"{s}/Dockerfile": "FROM node\nCMD [\"node\", \"server.js\"]\n" for s in ("web", "cart", "user")},
                   **{f"{s}/server.js": SERVER.format(path=s, body="1") for s in ("web", "cart", "user")}, "db/001.sql": "CREATE TABLE carts (id int);\n"})
        self.git("checkout", "-q", "-b", "uat")

    def git(self, *args):
        return subprocess.run(["git", "-C", self.dir, "-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout.strip()

    def save(self, files):
        for name, text in files.items():
            path = os.path.join(self.dir, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")

    def ask(self, *files, **more):
        ask = {"repo": self.dir, "into": "production", "from": "uat", "files": files, "name": "shop", **more}
        r = subprocess.run([sys.executable, "-I", SCRIPT], input=json.dumps(ask).encode(), capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        return json.loads(r.stdout)

    def rows(self, rows):
        return sorted((r["what"], r["kind"], r["name"], r["value"]) for r in rows)

    def test_only_what_is_released(self):
        self.save({"docker-compose.yml": COMPOSE.format(more="\n    environment: [USER_URL=http://user:8080]", cpu="2"), "cart/server.js": SERVER.format(path="cart/:id/total", body="2")})
        a = self.ask("cart/server.js")
        self.assertEqual(self.rows(a["changes"]), [("gone", "route", "GET /cart", ""), ("new", "route", "GET /cart/:id/total", "")])
        behind = self.rows(a["behind"])
        self.assertTrue(any(r[:3] == ("new", "connection", "cart → user") for r in behind), behind)
        self.assertTrue(any(r[:3] == ("changed", "size", "user") for r in behind), behind)
        self.assertTrue(next(r for r in a["behind"] if r["name"] == "cart → user")["near"], "it touches the service that is released")
        everything = self.ask("cart/server.js", "docker-compose.yml")
        self.assertEqual((len(everything["changes"]), everything["behind"]), (len(a["changes"]) + len(behind), []))

    def test_a_table_that_the_released_code_needs(self):
        self.save({"cart/server.js": SERVER.format(path="cart", body="db.query('select * from cart_totals')"), "db/002.sql": "CREATE TABLE cart_totals (id int);\n", "db/003.sql": "CREATE TABLE audit_trail (id int);\n"})
        a = self.ask("cart/server.js")
        self.assertEqual(a["changes"], [])
        self.assertEqual({r["name"]: r["used"] for r in a["behind"]}, {"cart_totals": True, "audit_trail": False})
        self.assertEqual(self.ask("cart/server.js", "db/002.sql", "db/003.sql")["behind"], [])

    def test_nothing_changes(self):
        self.save({"cart/server.js": SERVER.format(path="cart", body="2"), "logo.png": "x"})
        a = self.ask("cart/server.js", "logo.png")
        self.assertEqual((a["changes"], a["behind"], a["unread"]), ([], [], 0))

    def test_memory_and_files_that_are_not_compared(self):
        self.save({"docker-compose.yml": COMPOSE.format(more="", cpu="0.5\", memory: \"512M"), "docker-compose.extra.yml": "services:\n  cart:\n    deploy: {resources: {limits: {memory: 1G}}}\n"})
        a = self.ask("docker-compose.yml", "docker-compose.extra.yml")
        self.assertEqual([(r["name"], r["was"], r["value"]) for r in a["changes"]], [("user", "1 container × 0.5 CPU", "1 container × 0.5 CPU, 512 MB")])
        self.assertEqual(a["skipped"], ["docker-compose.extra.yml"])

    def test_a_deleted_service(self):
        self.git("rm", "-q", "-r", "user")
        self.save({"docker-compose.yml": COMPOSE.format(more="", cpu="0.5").split("  user:")[0]})
        self.assertIn(("gone", "route", "GET /user", ""), self.rows(self.ask("user/server.js", "user/Dockerfile", "docker-compose.yml")["changes"]))

    def test_the_map(self):
        self.save({"cart/server.js": SERVER.format(path="cart", body="2")})
        self.assertIn('"base":"production","files":1,"fns":1', self.map("cart/server.js", base="production"))
        self.assertEqual(self.git("status", "--porcelain"), "", "nothing is written into the repository")

    def map(self, *files, **more):
        page = os.path.join(self.hold.name, "map.html")
        self.ask(*files, page=page, **more)
        with open(page, encoding="utf-8") as f:
            return f.read()

    def test_the_map_never_shows_a_real_secret(self):
        inside, outside = "q8Zr2LmX9vTn4KpW7sYd", "Hq3nT8vWx5Lz1RbKc6Mf"
        self.save({".env": f"API_TOKEN={inside}\n", "cart/server.js": SERVER.format(path="cart", body=f"['{inside}', '{outside}']")})
        text = self.map("cart/server.js")
        self.assertFalse(inside in text, "a value from a file on uat that is not in the release")
        self.assertTrue(outside in text)
        own = os.path.join(self.hold.name, "own")
        os.mkdir(own)
        with open(os.path.join(own, ".env"), "w") as f:
            f.write(f"OTHER_TOKEN={outside}\n")
        self.assertFalse(outside in self.map("cart/server.js", folders=[own]), "a value from the person's own folder, not in Git")

    def test_with_your_own_topdown_plan(self):
        self.save({"cart/server.js": SERVER.format(path="cart/new", body="2")})
        plan = os.path.join(self.hold.name, "plan.json")
        with open(plan, "w") as f:
            json.dump({"title": "My shop", "parts": [{"id": "basket", "name": "Basket", "kind": "service", "src": ["cart"]}], "links": []}, f)
        page = os.path.join(self.hold.name, "map.html")
        self.assertEqual(self.ask("cart/server.js", page=page, plan=plan), {"parts": 1})
        with open(plan, "w") as f:
            json.dump({"parts": [{"id": "x", "name": "X", "kind": "service", "src": ["moved/away"]}]}, f)
        self.assertGreater(self.ask("cart/server.js", page=page, plan=plan)["parts"], 1, "an outdated plan is not used")
        self.assertEqual(self.ask("cart/server.js", plan=plan)["changes"], self.ask("cart/server.js")["changes"])

        self.git("checkout", "-q", "production")  # a service whose folder only ever held a secrets file for this check
        self.save({"old/.env": "API_TOKEN=q8Zr2LmX9vTn4KpW7sYd\n"})
        self.git("checkout", "-q", "uat")
        with open(plan, "w") as f:
            json.dump({"parts": [{"id": "old", "name": "Old", "kind": "service", "src": ["old"]}]}, f)
        self.assertGreater(self.ask("cart/server.js", "old/.env", page=page, plan=plan)["parts"], 1)

    def test_a_file_that_becomes_too_big_leaves_nothing_behind(self):
        self.save({"cart/server.js": SERVER.format(path="cart", body="1") + "// " + "x" * 3_100_000})
        self.assertEqual(self.rows(self.ask("cart/server.js")["changes"]), [("gone", "route", "GET /cart", "")])

    def test_a_manifest_next_to_one_that_is_compared(self):
        deploy = lambda name, copies: f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {name}
spec:
  replicas: {copies}
  template:
    spec:
      containers:
        - name: {name}
          image: shop/{name}
          resources:
            limits:
              cpu: 500m
"""
        self.git("checkout", "-q", "production")
        self.git("rm", "-q", "docker-compose.yml")
        self.save({"k8s/cart.yaml": deploy("cart", 1), "k8s/web.yaml": deploy("web", 1)})
        self.git("checkout", "-q", "-B", "uat")
        self.save({"k8s/cart.yaml": deploy("cart", 2), "k8s/limits.yaml": "apiVersion: v1\nkind: LimitRange\nmetadata:\n  name: small\n"})
        a = self.ask("k8s/cart.yaml", "k8s/limits.yaml")
        self.assertEqual([(r["name"], r["was"], r["value"]) for r in a["changes"]], [("cart", "1 pod × 0.5 CPU", "2 pods × 0.5 CPU")])
        self.assertEqual(a["skipped"], ["k8s/limits.yaml"])

    def test_a_second_deployment_that_is_not_drawn_is_named(self):
        self.save({"k8s/cart.yaml": "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: cart\nspec:\n  replicas: 4\n  template:\n    spec:\n      containers:\n        - name: cart\n          image: shop/cart\n"})
        self.assertEqual(self.ask("k8s/cart.yaml")["skipped"], ["k8s/cart.yaml"])


if __name__ == "__main__":
    unittest.main()
