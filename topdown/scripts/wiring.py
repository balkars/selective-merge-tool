"""What runs, how big it is, and what is wired to what.

Read from Compose, Kubernetes, Helm, Terraform and CloudFormation files. Nothing is guessed: every number and every wire
carries the file and line it came from, and what can't be read is left out.
"""
import os
import re
import shutil
import subprocess
from collections import Counter, defaultdict

import gotmpl
import manifests as M
from manifests import dig, load, strings
from starts import Starts, words

RANK = {"route": 0, "address": 1, "queue": 1, "name": 2, "starts": 3}
HOSTY = re.compile(r"HOST|ADDR|URL|URI|ENDPOINT|SERVER|BROKER|BOOTSTRAP|DSN|CONNECT|UPSTREAM|TARGET|NODES", re.I)
NOT_HOST = re.compile(r"SERVICE_NAME|_NAME$|USER|TOPIC|DATABASE$|_ID$|LEVEL|(^|_)MODE(_|$)|PREFIX|IMAGE", re.I)
STORE = re.compile(r"(redis|valkey|postgres(ql)?|mysql|mariadb|mongo(db)?|kafka|rabbitmq|memcached|clickhouse|elasticsearch|opensearch|minio)([-_]|$)", re.I)
DBNAME = re.compile(r"(^|[-_])(db|database|postgres(ql)?|mysql|mariadb|mongo(db)?|redis|valkey|kafka|rabbitmq|memcached|clickhouse|elasticsearch|opensearch|minio)([-_]?\d+)?$", re.I)


STOCK = set("db database rds aurora cluster table bucket cache elasticache redis postgres postgresql mysql mariadb mongo mongodb sqs queue s3 dynamodb dynamo this main server instance store".split())


class Setup:
    """One way this system is deployed."""
    def __init__(self, name, where, word):
        self.name, self.where, self.word, self.nodes, self.wires, self.notes, self.partial = name, where, word, {}, {}, [], False

    def node(self, id, name, kind="service", **k):
        n = self.nodes.setdefault(id, {"id": id, "n": name, "kind": kind})
        n.update({a: b for a, b in k.items() if b not in (None, "", [])})
        return n

    def wire(self, a, b, kind, src, say="", via="", more=()):
        if a == b or a not in self.nodes or b not in self.nodes: return
        if kind == "address" and self.nodes[a]["kind"] == "data" and not say: return  # a database naming its first schema isn't a call
        w = self.wires.get((a, b))
        if not w or RANK[kind] < RANK[w["kind"]]:
            keep = w["more"] if w and RANK[w["kind"]] < 3 else []
            w = self.wires[(a, b)] = {"kind": kind, "say": say, "via": via, "more": keep, "from": src}
        elif kind == w["kind"] and say and say != w["say"] and say not in w["say"].split(", ") and len(w["say"]) < 24: w["say"] = f"{w['say']}, {say}" if w["say"] else say
        for x in more:
            if x and x not in w["more"]: w["more"].append(x)

    def tidy(self):
        """Shorten names that all start the same, and drop stores nobody uses."""
        apps = {n["n"].lower() for n in self.nodes.values() if n["kind"] == "service"}
        for n in self.nodes.values():
            if n["kind"] == "gate" and n["n"].lower() in apps: n["n"] = "Ingress" if n.get("on") == "Ingress" else "Load balancer"
            if n["kind"] != "data" or not n.get("prod"): continue
            if n["n"] == n["prod"]: continue
            words = [w for w in re.split(r"[-_ ]+", n["n"]) if w and w.lower() not in STOCK and w.lower() not in n["prod"].lower().split()]
            n["n"] = n["prod"] if not words else "-".join(words) + " " + n["prod"] if "-".join(words).lower() in apps or len(words) < len(re.split(r"[-_ ]+", n["n"])) else n["n"]
        used = {x for w in self.wires for x in w}
        spare = [k for k, n in self.nodes.items() if k not in used and (n["kind"] in ("outside", "user") or n["kind"] == "data" and not (n.get("run") or [0, 0])[1] and re.search(r"bucket|S3|secret|storage account|parameter|log", str(n.get("on")) + str(n.get("prod")), re.I))]
        gone = [self.nodes[k]["n"] for k in spare if self.nodes[k]["kind"] == "data"]
        for k in spare: del self.nodes[k]
        if gone: self.notes.append(f"Not drawn, because nothing in the files is connected to them: {', '.join(sorted(gone)[:10])}{f' and {len(gone) - 10} more' if len(gone) > 10 else ''}.")
        names = [n["n"] for n in self.nodes.values() if n["kind"] not in ("user", "gate") and not n.get("fixed")]
        best = Counter(n[:i + 1] for n in set(names) for i, c in enumerate(n) if c in "-_/" and i > 1)
        pre = max((p for p, c in best.items() if c >= max(3, .6 * len(set(names)))), key=len, default="")
        for n in self.nodes.values():
            own = pre
            while own and not n["n"].startswith(own): own = re.sub(r"[^-_/]*[-_/]$", "", own)  # at least the part they share
            if len(own) > 3 and len(n["n"]) > len(own): n["n"] = n["n"][len(own):]
            n.pop("fixed", None)
        return self

    def real(self):
        """Does it show a system, and not just some loose files?"""
        return any(w["kind"] != "starts" and self.nodes[a]["kind"] != "user" for (a, _), w in self.wires.items()) or sum(n["kind"] == "service" for n in self.nodes.values()) > 1 and any(w["kind"] == "starts" for w in self.wires.values())

    def score(self):
        return (.3 if self.partial else 1) * (sum(1 for n in self.nodes.values() if n.get("run") and n["run"][1]) * 2 + sum(1.5 if w["say"] else 1 for w in self.wires.values() if w["kind"] != "starts") + len(self.nodes) * .5)


def hosts(value, key, names):
    """Names of our own services inside an address, with the port: 'http://cart:7070/x' -> cart, 7070. The rest of the value is ignored."""
    out, v = [], str(value)
    for m in re.finditer(r"[A-Za-z0-9_][\w.-]*", v):
        labels = [x for x in m[0].rstrip(".-").split(".") if not x.startswith("_")]
        if not labels: continue
        h = next((x for x in labels[:2] if x in names), None)
        if not h or (labels[0] != h and "svc" not in labels): continue
        before, after = v[:m.start()], v[m.end():]
        p = re.match(r":(\d{2,5})\b", after)
        whole = v.strip() == m[0]
        if p or before.endswith(("//", "@")) or "svc" in labels or whole and HOSTY.search(key) and not NOT_HOST.search(key): out.append((h, p[1] if p else ""))
    return out


def named(key, names):
    """CART_ADDR or REDIS_HOST with no readable value still says which service it is about."""
    m = re.fullmatch(r"([A-Z0-9_]+?)(?:_SERVICE)?_(?:ADDR|ADDRESS|HOST|HOSTNAME|URL|URI|ENDPOINT|SERVER|SERVERS|DSN)", key or "")
    want = re.sub(r"[^a-z0-9]", "", m[1].lower()) if m else ""
    return next((n for n in names if want and re.sub(r"[^a-z0-9]", "", n.lower()) in (want, want + "service")), None)


def scheme(value):
    m = re.match(r"\s*([a-z][a-z+]{2,12})://", str(value))
    return {"postgresql": "Postgres", "postgres": "Postgres", "redis": "Redis", "rediss": "Redis, encrypted", "http": "HTTP", "https": "HTTPS", "grpc": "gRPC", "amqp": "AMQP", "mongodb": "MongoDB", "mysql": "MySQL", "kafka": "Kafka", "clickhouse": "ClickHouse"}.get(re.split(r"\+", m[1])[0], "") if m else ""


def talk(proto, port):
    return " ".join(filter(None, [proto or ("port" if port else ""), str(port or "")]))


class Text(str):
    """A value that remembers which file it stands in."""
    def __new__(cls, t, file):
        x = str.__new__(cls, t)
        x.file = file
        return x


def loc(f, n):
    """file:line. A number out of values.yaml points there, not at the template that uses it."""
    return f"{getattr(n, 'file', None) or f}:{int(n or 1)}"


def num(v):
    try: return int(float(str(v)))
    except (TypeError, ValueError): return None


def kind_of(h, name, image, built=False):
    """service, data or gate, from the image it runs."""
    img = re.split(r"[:@]", (image or "").split("/")[-1])[0]
    if not built:
        for pat, kind, nm in h.IMAGE:
            if re.search(rf"(^|[-_/])({pat})", img, re.I) and not re.search(r"exporter|operator|proxy$|insight|-ui$|bouncer", img, re.I): return kind, nm
    if re.search(r"exporter|operator|-ui$|bouncer|backup|proxy|init|migrat", name, re.I): return "service", ""
    return ("data", "") if DBNAME.search(name) or STORE.match(name) else ("service", "")


# ------------------------------------------------------------------ Kubernetes

WORK = ("Deployment", "StatefulSet", "DaemonSet", "Rollout", "CronJob", "Job")


OWNED = [("cnpg.io|zalan|postgres|crunchydata", "Cluster|postgresql|Postgres\w*", "Postgres"), ("redis", "Redis\w*", "Redis"), ("strimzi", "Kafka", "Kafka"), ("clickhouse", "ClickHouse(Cluster|Installation)", "ClickHouse"),
         ("elastic|opensearch", "Elasticsearch|OpenSearchCluster", "Search index"), ("mongodb", "MongoDB\w*", "MongoDB"), ("rabbitmq", "RabbitmqCluster", "RabbitMQ"), ("mysql|mariadb|percona", "InnoDBCluster|MySQL\w*|MariaDB|Percona\w*Cluster", "MySQL")]


def kubernetes(h, docs, name, where, reads=None, needs=()):
    """docs: [(file, document)]. The first of two things with the same name wins. needs: charts this one installs too, but which aren't in the repo."""
    s = Setup(name, where, "pod")
    seen, work, svcs, maps, uses, scalers, owned, charts = set(), {}, {}, {}, defaultdict(dict), [], {}, {}
    flat, live = [], set()
    for f, d in [y for f, d in docs for y in ([(f, x) for x in dig(d, "items", default=[]) if isinstance(x, dict)] if dig(d, "kind") == "List" else [(f, d)])]:
        k, nm = dig(d, "kind"), dig(d, "metadata", "name")
        if not isinstance(k, str) or not isinstance(nm, str) or (k, nm) in seen: continue
        if re.search(r"test|delete", str(dig(d, "metadata", "annotations", "helm.sh/hook", default=""))): continue
        seen.add((k, nm))
        flat.append((f, d))
        if k in WORK: live.add(os.path.dirname(f))
    for f, d in flat:
        k, nm = d["kind"], d["metadata"]["name"]
        src = f"{f}:{getattr(d, 'line', 1)}"
        if k in WORK:
            spec = dig(d, "spec", "jobTemplate", "spec") if k == "CronJob" else dig(d, "spec")
            pod = dig(spec, "template", "spec", default={})
            cs = [c for c in dig(pod, "containers", default=[]) if isinstance(c, dict)]
            if not cs: continue
            total = lambda want, what, conv: round(sum(filter(None, (conv(dig(c, "resources", want, what)) for c in cs))), 3)
            lim, req = [total("limits", "cpu", h.cpu), total("limits", "memory", h.gb)], [total("requests", "cpu", h.cpu), total("requests", "memory", h.gb)]
            gpu = sum(num(v) or 0 for c in cs for kk, v in (dig(c, "resources", "limits", default={}) or {}).items() if "gpu" in kk)
            n = num(dig(d, "spec", "replicas"))
            line = next((getattr(d["spec"], "at", {}).get("replicas") for _ in [0] if isinstance(dig(d, "spec"), dict)), None)
            rl = next((next((v for v in c["resources"].at.values() if getattr(v, "file", None)), None) or c.at["resources"] for c in cs if c.at.get("resources") and isinstance(c.get("resources"), M.Map) and c["resources"]), None)
            kind, prod = kind_of(h, nm, dig(cs[0], "image"))
            work[nm] = {"labels": dig(spec, "template", "metadata", "labels", default={}) or {}, "pod": pod, "cs": cs, "src": src, "file": f}
            s.node(nm, nm, kind, on=k, prod=prod if prod and prod.lower() not in nm.lower() else "", run=[1 if n is None else n, lim[0] or req[0], lim[1] or req[1], gpu, 0], req=req if any(req) and req != lim else None, lim=lim if any(lim) else None,
                   each="machine" if k == "DaemonSet" else dig(d, "spec", "schedule") if k == "CronJob" else "", unset=1 if n is None and k in ("Deployment", "StatefulSet", "Rollout") else None, **{"from": loc(f, rl or line or getattr(d, "line", 1)), "copies_from": loc(f, line) if line else "", "_run": [(dig(c, "image"), None, words(dig(c, "command", default=[]) or []) + " " + words(dig(c, "args", default=[]) or [])) for c in cs]})
        elif k == "Service":
            svcs[nm] = {"sel": dig(d, "spec", "selector", default={}) or {}, "type": dig(d, "spec", "type"), "headless": dig(d, "spec", "clusterIP") == "None", "src": src,
                        "ports": [(str(dig(p, "port", default="")), str(dig(p, "targetPort", default="") or ""), str(dig(p, "name", default="") or ""), str(dig(p, "nodePort", default="") or "")) for p in dig(d, "spec", "ports", default=[]) if isinstance(p, dict)]}
        elif k in ("ConfigMap", "Secret"): maps[nm] = (dig(d, "data" if k == "ConfigMap" else "stringData", default={}) or {}, f)
        elif k in ("HorizontalPodAutoscaler", "ScaledObject"):
            ms = [f"{dig(m, 'resource', 'target', 'averageUtilization')}% {'CPU' if dig(m, 'resource', 'name') == 'cpu' else dig(m, 'resource', 'name')}" for m in dig(d, "spec", "metrics", default=[]) if dig(m, "resource", "target", "averageUtilization")] + ([f"{dig(d, 'spec', 'targetCPUUtilizationPercentage')}% CPU"] if dig(d, "spec", "targetCPUUtilizationPercentage") else [])
            scalers.append((dig(d, "spec", "scaleTargetRef", "name", default=nm), num(dig(d, "spec", "minReplicas") or dig(d, "spec", "minReplicaCount")), num(dig(d, "spec", "maxReplicas") or dig(d, "spec", "maxReplicaCount")), src, " and ".join(ms)))
        else:
            prod = next((p for api, kd, p in OWNED if re.search(api, str(d.get("apiVersion"))) and re.fullmatch(kd, k)), None)
            if prod:  # a database that an operator runs
                n = num(dig(d, "spec", "instances") or dig(d, "spec", "replicas") or dig(d, "spec", "numberOfInstances") or dig(d, "spec", "kafka", "replicas"))
                res = dig(d, "spec", "resources", default={}) or {}
                q = lambda what, conv: conv(dig(res, "limits", what) or dig(res, "requests", what)) or 0
                line = next((v for a, v in getattr(d.get("spec"), "at", {}).items() if a in ("instances", "replicas", "numberOfInstances")), None)
                s.node(nm, prod if not any(n["n"] == prod for n in s.nodes.values()) else nm, "data", on=f"{k}, run by an operator", prod=prod, run=[n or 1, q("cpu", h.cpu), q("memory", h.gb), 0, 0], fixed=1, **{"from": loc(f, line or getattr(d, "line", 1))})
                owned[nm] = nm
    for x in needs:  # installed along with it, but the chart itself lives somewhere else
        kind, prod = kind_of(h, x["alias"], x["name"] + " " + x["alias"])
        kind, prod = next(((k, p) for pat, k, p in h.IMAGE if re.search(pat, x["name"] + " " + x["alias"], re.I)), ("", ""))
        if not kind or re.search(r"operator|crds?$|exporter|cloudnative|cnpg", x["name"], re.I) or any(n.get("prod") == prod for n in s.nodes.values()): continue
        v = x["values"] if isinstance(x["values"], dict) else {}
        body = v if isinstance(v.get("resources"), dict) else next((y for y in v.values() if isinstance(y, dict) and isinstance(y.get("resources"), dict)), {})
        res = body.get("resources") or {}
        q = lambda what, conv: conv(dig(res, "limits", what) or dig(res, "requests", what)) or 0
        size = [num(body.get("replicas") or body.get("replicaCount") or v.get("replicas") or v.get("replicaCount")) or 1, q("cpu", h.cpu), q("memory", h.gb), 0, 0]
        id = ("in/" if kind == "gate" else "chart/") + x["alias"]
        s.node(id, prod if kind == "data" and prod not in ("Search index", "File store", "Vector DB") else x["alias"], kind, on=f"{x['name']} chart", prod=prod, run=size if any(size[1:]) and kind == "data" else None, fixed=1, **{"from": loc(x["from"].rsplit(":", 1)[0], body.at.get("resources")) if any(size[1:]) and getattr(body, "at", {}).get("resources") else x["from"]})
        charts[x["alias"]] = id
        for r in {y for _, y in strings(v)} & set(maps):  # its settings mount one of our config files
            uses[r][id] = "file"
    for t, lo, hi, src, at in scalers:
        if t in s.nodes and s.nodes[t].get("run") and hi: s.nodes[t]["run"][0], s.nodes[t]["run"][4] = lo or 1, hi; s.nodes[t].update(scale=src, when=at); s.nodes[t].pop("unset", None)

    def behind(svc):
        x = svcs.get(svc)
        if not x: return [svc] if svc in work else []
        if x["sel"]:
            hit = [w for w, v in work.items() if all(str(v["labels"].get(a)) == str(b) for a, b in x["sel"].items())]
            if hit: return hit
        return [svc] if svc in work else []
    names = set(svcs) | {w for w in work if s.nodes[w]["on"] == "StatefulSet"}
    py = lambda w: any(re.search(r"python|uvicorn|gunicorn|celery|\.py\b", x[2]) for x in s.nodes[w].get("_run", []))

    def proto(svc, port):
        n = next((q[2] for q in svcs.get(svc, {}).get("ports", []) if q[0] == port), "").lower()
        return "gRPC" if "grpc" in n else "HTTP" if "http" in n else ""

    def spare(value, key):
        """An address of something an operator or another chart sets up. Its exact name isn't in the repo, so the start of the name or the setting's own name has to say it."""
        host = re.sub(r"^\w[\w+]*://|^[^@/]*@", "", str(value).strip())
        port = (re.match(r"[\w.-]+:(\d{2,5})\b", host) or [0, ""])[1]
        host = re.split(r"[.:/,\s]", host)[0]
        if not host or not re.search(r"HOST|ADDR|URL|URI|ENDPOINT|SERVER|BROKER|DSN", key): return None
        for nm, id in owned.items():
            if host == nm or re.fullmatch(re.escape(nm) + r"-(rw|ro|r|pooler|primary|master|headless|repl)", host): return id, port
        for nm, id in charts.items():
            if re.search(rf"(^|[^a-z0-9]){re.escape(nm)}([^a-z0-9]|$)", host) or named(key, {nm}): return id, port
        for id in [*charts.values(), *owned.values()]:  # postgresql, postgres and pg are one product under three names
            pat = next((p for p, _, nm in h.IMAGE if nm == s.nodes[id].get("prod")), None)
            if pat and re.search(rf"(^|[^a-z0-9])({pat})([^a-z0-9]|$)", host) and sum(n.get("prod") == s.nodes[id].get("prod") for n in s.nodes.values()) == 1: return id, port

    def reach(w, key, value, src, note="", kind="address"):
        got = spare(value, key) if (owned or charts) and not hosts(value, key, names) else None
        if got: s.wire(w, got[0], kind, src, talk(scheme(value), got[1]), "", [note or key])
        for svc, port in hosts(value, key, names):
            ports = svcs.get(svc, {}).get("ports", [])
            port = port or (ports[0][0] if len(ports) == 1 else "")
            for t in behind(svc):
                s.wire(w, t, kind, src, talk(scheme(value) or proto(svc, port), port), "" if svc not in svcs else f"DNS name {svc}, no balancing" if svcs[svc]["headless"] else f"Service {svc}", [note or key])
    for w, v in work.items():
        for c in v["cs"]:
            for e in dig(c, "env", default=[]) or []:
                if not isinstance(e, dict): continue
                if isinstance(e.get("value"), str): reach(w, str(e.get("name")), e["value"], loc(v["file"], e.at.get("value", e.line)))
                hid = named(str(e.get("name")), names) if dig(e, "valueFrom", "secretKeyRef") else None
                for t in behind(hid) if hid else []: s.wire(w, t, "address", loc(v["file"], e.line), "", f"Service {hid}" if hid in svcs else "", [str(e["name"])])
                ref = dig(e, "valueFrom", "configMapKeyRef")
                if ref and dig(ref, "name") in maps:
                    d, f = maps[ref["name"]]
                    if isinstance(d.get(ref.get("key")), str): reach(w, str(e.get("name")), d[ref["key"]], loc(f, d.at.get(ref["key"], d.line)), kind="address" if not reads or reads(w, str(e.get("name"))) else "name")
            for e in dig(c, "envFrom", default=[]) or []:
                r = dig(e, "configMapRef", "name") or dig(e, "secretRef", "name")
                if r in maps: uses[r][w] = "env"
            for a in (dig(c, "args", default=[]) or []) + (dig(c, "command", default=[]) or []):
                if isinstance(a, str) and len(a) < 4000: reach(w, "ADDR", a, v["src"], a.split("=")[0][:60] if a.startswith("-") else "start command")
        for c in dig(v["pod"], "initContainers", default=[]) or []:  # "wait until the database answers" is start order, not a call
            line = words(dig(c, "command", default=[]) or []) + " " + words(dig(c, "args", default=[]) or []) if isinstance(c, dict) else ""
            for tok in set(re.findall(r"[\w.-]+[: ]\d{2,5}\b", line)):
                h_, p_ = re.split(r"[: ]", tok)[:2]
                hit = [t for svc, _ in hosts(f"//{h_}:{p_}", "", names) for t in behind(svc)] or [x[0] for x in [spare(h_, "WAIT_HOST")] if x]
                for t in hit: s.wire(w, t, "starts", loc(v["file"], getattr(c, "line", 1)), "waits for it")
        for vol in dig(v["pod"], "volumes", default=[]) or []:
            for r in [dig(vol, "configMap", "name"), dig(vol, "secret", "secretName")] + [dig(x, "configMap", "name") for x in dig(vol, "projected", "sources", default=[]) or []]:
                if r in maps: uses[r].setdefault(w, "file")
    for r, who in uses.items():
        d, f = maps[r]
        shared = set()
        about = {svc for k, t in d.items() if isinstance(t, str) for svc, _ in hosts(t[:20000], k, names)}  # a long list of addresses is for everybody
        for w, how in who.items():
            for k, t in d.items():
                if not isinstance(t, str): continue
                found = hosts(t, k, names) if how == "env" else hosts(t[:200000], "", names)
                far = spare(t, k) if how == "env" and not found and (owned or charts) else None
                if how == "file" and (owned or charts):
                    for i, ln in enumerate(t[:200000].split("\n")):
                        for tok in re.findall(r"[a-z][\w.-]*:\d{2,5}\b", ln):
                            x = None if hosts("//" + tok, "", names) else spare(tok, "CONFIG_HOST")
                            if x: s.wire(w, x[0], "name" if len(who) > 2 else "address", loc(f, d.at.get(k, 1)), talk("", x[1]), "", [f"config file {k}"])
                if not found and not far: continue
                knows = reads(w, k) if how == "env" and reads else None
                store = far or all(s.nodes[t2]["kind"] == "data" for svc, _ in found for t2 in behind(svc))
                if knows == "app" and store and not far and not py(w):  # the app as a whole reads it. Which of its programs does, nobody says
                    for svc, _ in found:
                        for t2 in behind(svc): s.wire(w, t2, "name", loc(f, d.at.get(k, 1)), "", "", [k])
                elif knows == "own" or knows == "app" and store or knows is None and len(who) <= (3 if how == "env" else 2): reach(w, k, t, loc(f, d.at.get(k, 1)), k if how == "env" else f"config file {k}", kind="name" if knows is None and how == "env" and len(about) > 2 else "address")
                elif knows != False: shared |= {t2 for svc, _ in found for t2 in behind(svc) if t2 != w}
        if shared: s.notes.append(f"{r} is one config shared by {len(who)} workloads, and it names {', '.join(sorted(shared)[:6])}{' and more' if len(shared) > 6 else ''}. It doesn't say which workload uses which, so those wires aren't drawn.")
    # ways in. An ingress in a folder of its own is usually an optional extra, so it only counts when nothing else lets requests in
    def gate(id, name, src, on): return s.node(id, name, "gate", on=on, fixed=1, **{"from": src})
    door = [(f, d) for f, d in flat if d["kind"] in ("Ingress", "HTTPRoute", "GRPCRoute", "VirtualService") or d["kind"] == "Service" and dig(d, "spec", "type") in ("LoadBalancer", "NodePort")]
    for f, d in [x for x in door if os.path.dirname(x[0]) in live] or door:
        k, nm = dig(d, "kind"), dig(d, "metadata", "name")
        src = f"{f}:{getattr(d, 'line', 1)}"
        if k == "Ingress":
            hit = []
            for r in dig(d, "spec", "rules", default=[]) or []:
                for p in dig(r, "http", "paths", default=[]) or []:
                    svc = dig(p, "backend", "service", "name") or dig(p, "backend", "serviceName")
                    hit += [(t, str(dig(p, "backend", "service", "port", "number") or dig(p, "backend", "servicePort") or dig(p, "backend", "service", "port", "name") or ""), dig(p, "path", default="/"), f"{f}:{getattr(p, 'line', 1)}") for t in behind(svc)]
            svc = dig(d, "spec", "defaultBackend", "service", "name")
            hit += [(t, "", "other paths", src) for t in behind(svc)]
            if hit:
                front = "HTTPS 443" if dig(d, "spec", "tls") else "HTTP 80"
                gate("in/" + nm, nm, src, "Ingress")
                for t, port, path, at in hit: s.wire("in/" + nm, t, "route", at, f"{front} → {port}" if port else front, "", [path])
        elif k in ("HTTPRoute", "GRPCRoute", "VirtualService"):
            up = [dig(p, "name") for p in dig(d, "spec", "parentRefs", default=[]) or []] or dig(d, "spec", "gateways", default=[]) or [nm]
            to = [(dig(b, "name") or str(dig(b, "destination", "host", default="")).split(".")[0], str(dig(b, "port") or dig(b, "destination", "port", "number") or "")) for r in (dig(d, "spec", "rules", default=[]) or []) + (dig(d, "spec", "http", default=[]) or []) for b in (dig(r, "backendRefs", default=[]) or []) + (dig(r, "route", default=[]) or [])]
            to = [(t, p) for svc, p in to for t in behind(svc)]
            for g in up:
                g = str(g).split("/")[-1]
                if to: gate("in/" + g, g, src, "Gateway")
                for t, p in to: s.wire("in/" + g, t, "route", src, talk("", p))
        elif k == "Service" and dig(d, "spec", "type") in ("LoadBalancer", "NodePort") and nm in svcs:
            ts = behind(nm)
            q = svcs[nm]["ports"]
            if ts and dig(d, "spec", "type") == "LoadBalancer":
                gate("in/" + nm, nm, src, "Load balancer")
                for t in ts: s.wire("in/" + nm, t, "route", src, ", ".join(f"{a} → {b}" if b and b != a else f"port {a}" for a, b, _, _ in q[:3]))
            elif ts and any(x[3] for x in q):
                s.node("clients", "Clients", "user")
                for t in ts: s.wire("clients", t, "route", src, f"port {next(x[3] for x in q if x[3])} on every machine")
    gates = [k for k, n in s.nodes.items() if n["kind"] == "gate" and k.startswith("in/")]
    if gates:
        s.node("clients", "Clients", "user")
        for g in gates: s.wire("clients", g, "route", s.nodes[g]["from"])
    if any(n.get("unset") for n in s.nodes.values()): s.notes.append("Where a file sets no number of replicas, Kubernetes runs 1.")
    return s.tidy()


# ------------------------------------------------------------------ Docker Compose

def compose(h, f, doc, name, reads=None):
    s = Setup(name, f, "container")
    sv, home = {}, {}

    def take(f, doc, deep=0):
        for k, v in (dig(doc, "services", default={}) or {}).items():
            if isinstance(v, dict) and k not in sv: sv[k], home[k] = v, (f, doc["services"].at.get(k, 1))
        for x in dig(doc, "include", default=[]) or []:
            for q in ([x] if isinstance(x, str) else (lambda y: y if isinstance(y, list) else [y])(dig(x, "path", default=[]))):
                g = os.path.normpath(os.path.join(os.path.dirname(f), str(q))).replace(os.sep, "/")
                if deep < 4 and not g.startswith("..") and (h.root / g).is_file():
                    for d in load(h.read(h.root, g))[:1]: take(g, d, deep + 1)
    take(f, doc)
    default = lambda v: re.sub(r"\$\{[\w]+:?-([^{}]*)\}", r"\1", str(v))
    on_now = set()
    for p in ("env.example", ".env.example", ".env.sample", ".env.template", "env.template", ".env.dist"):  # only the one setting that says which profiles are on
        p = h.root / os.path.dirname(f) / p
        m = re.search(r"(?m)^COMPOSE_PROFILES=(.*)$", h.read(p.parent, p.name)) if p.is_file() else None
        if m:
            sets = dict(re.findall(r"(?m)^([A-Z_]+)=([\w.-]+)\s*$", h.read(p.parent, p.name)))
            on_now = {x.strip() for x in re.sub(r"\$\{(\w+)(?::?-([^{}]*))?\}", lambda q: sets.get(q[1]) or q[2] or "", m[1]).strip("\"' ").split(",") if x.strip()}
            break
    for k, v in sv.items():
        lim, req = dig(v, "deploy", "resources", "limits", default={}) or {}, dig(v, "deploy", "resources", "reservations", default={}) or {}
        gpu = sum(num(dig(d, "count", default=1)) or 1 for d in dig(req, "devices", default=[]) or [] if "gpu" in str(dig(d, "capabilities")))
        c, g = h.cpu(default(dig(lim, "cpus") or v.get("cpus") or dig(req, "cpus") or "")) or 0, h.gb(default(dig(lim, "memory") or v.get("mem_limit") or dig(req, "memory") or "").upper().rstrip("B")) or 0
        n = num(default(dig(v, "deploy", "replicas") or v.get("scale") or 1))
        kind, prod = kind_of(h, k, default(v.get("image") or ""), bool(v.get("build")) and not v.get("image"))
        s.node(k, k, kind, on="Container", prod=prod if prod and prod.lower() not in k.lower() else "", run=[1 if n is None else n, c, g, gpu, 0], **{"from": f"{home[k][0]}:{home[k][1]}"})
        b = v.get("build")
        ctx = dig(b, "context", default=".") if isinstance(b, dict) else b
        ctx = os.path.normpath(os.path.join(os.path.dirname(home[k][0]), default(ctx))).replace(os.sep, "/") if ctx else None
        ctx = "" if ctx == "." else None if ctx and ctx.startswith("..") else ctx
        s.nodes[k]["_run"] = [(default(v.get("image") or ""), (ctx, default(dig(b, "dockerfile", default="") if isinstance(b, dict) else ""), default(dig(b, "target", default="") if isinstance(b, dict) else "")) if ctx is not None else None, words(v.get("entrypoint")) + " " + words(v.get("command")))]
        prof = [str(x) for x in (v["profiles"] if isinstance(v.get("profiles"), list) else [v["profiles"]] if v.get("profiles") else [])]
        if prof and not set(prof) & on_now: s.nodes[k]["opt"] = "Off by default. Starts with the profile " + " or ".join(prof)
    seen_conf, opened = set(), {}
    for k, v in sv.items():
        f = home[k][0]
        here = os.path.dirname(f)
        env = v.get("environment") or {}
        items = [(a, b, env.at.get(a, 0)) for a, b in env.items()] if isinstance(env, dict) else [(*(str(x).split("=", 1) + [""])[:2], env.at[i]) for i, x in enumerate(env)]
        own_env = {x[0] for x in items}
        for ef in (v.get("env_file") if isinstance(v.get("env_file"), list) else [v["env_file"]] if v.get("env_file") else []):  # defaults kept in a file of their own. Never one that may hold real secrets
            ef = os.path.normpath(os.path.join(here, str(dig(ef, "path", default="") if isinstance(ef, dict) else ef))).replace(os.sep, "/")
            if ef.startswith("..") or h.SECRET_FILE.search(ef) or not (h.root / ef).is_file(): continue
            for i, ln in enumerate(h.read(h.root, ef).split("\n")[:3000], 1):
                m = re.match(r"\s*([A-Z][A-Z0-9_]+)=(.+)", ln)
                if m and m[1] not in own_env and HOSTY.search(m[1]): items.append((m[1], Text(m[2].strip().strip("\"'"), ef), i))
        items += [("ADDR", x, v.at.get(what, 0)) for what in ("command", "entrypoint") for x in ([v[what]] if isinstance(v.get(what), str) else v.get(what) or []) if isinstance(x, str)]
        for key, val, no in items:
            if val in (None, "") or "${" in default(val):
                t = named(key, set(sv))
                if t: s.wire(k, t, "address", f"{f}:{no}", "", "", [key])
            if not isinstance(val, str): continue
            val = Text(default(val), getattr(val, "file", f))
            for t, port in hosts(val, key, set(sv)):
                s.wire(k, t, "name" if getattr(val, "file", f) != f and sum(getattr(val, "file", "").endswith("/" + str(x).split("/")[-1]) for o in sv.values() for x in ([y if isinstance(y, str) else dig(y, "path", default="") for y in o["env_file"]] if isinstance(o.get("env_file"), list) else [o.get("env_file") or ""])) > 2 else "address", f"{getattr(val, 'file', f)}:{no}", talk(scheme(val), port), "Docker shares it between the copies" if s.nodes[t]["run"][0] > 1 else "", [key if key != "ADDR" else "start command"])
        dep = v.get("depends_on") or []
        for t in dep: s.wire(k, str(t), "starts", f"{f}:{v.at.get('depends_on', 0)}", "starts after it")
        for vol in v.get("volumes") or []:  # a mounted nginx.conf says where requests go
            vol = f"{dig(vol, 'source', default='')}:" if isinstance(vol, dict) else vol
            m = re.match(r"((?:\.{1,2}/)*[\w./-]+\.(?:conf|cfg|ya?ml|toml|json|template)|(?:\.{1,2}/)*[\w./-]*Caddyfile|\.{1,2}/[\w./-]+):", str(vol))
            if not m or h.SECRET_FILE.search(m[1]): continue
            p = os.path.normpath(os.path.join(here, m[1])).replace(os.sep, "/")
            if p.startswith(".."): continue
            many = sorted(f for f in h.files if os.path.dirname(f) == p and re.search(r"\.(conf|cfg|template)$", f) and not h.SECRET_FILE.search(f))[:8] if (h.root / p).is_dir() and s.nodes[k]["kind"] == "gate" else [p]
            known = {a: default(b) for a, b, _ in items if b}
            crowd = sum(1 for o in sv.values() for x in o.get("volumes") or [] if (dig(x, "source", default="") if isinstance(x, dict) else str(x).split(":")[0]) == m[1])
            for p in many:
                t = h.read(h.root, p) if (h.root / p).is_file() else ""
                if not t or len(t) > 200000 or (k, p) in seen_conf: continue
                seen_conf.add((k, p))
                for i, ln in enumerate(t.split("\n"), 1):
                    if re.match(r"\s*(#|//)", ln): continue
                    ln = re.sub(r"\$\{(\w+)\}", lambda m: known.get(m[1], m[0]), ln)
                    for t2, port in hosts(ln, "", set(sv)): s.wire(k, t2, "route" if s.nodes[k]["kind"] == "gate" else "name" if crowd > 2 else "address", f"{p}:{i}", talk(scheme(ln.split()[-1]) if ln.split() else "", port), "", [p.split("/")[-1]])
        for p in v.get("ports") or []:
            a = default(dig(p, "published") or "") if isinstance(p, dict) else default(p).split("/")[0]
            b = str(dig(p, "target") or "") if isinstance(p, dict) else ""
            if not isinstance(p, dict):
                q = a.split(":")
                a, b = (q[-2], q[-1]) if len(q) > 1 else ("", q[-1])
            local = not isinstance(p, dict) and default(p).startswith(("127.", "localhost"))
            var = lambda x: re.sub(r"\$\{?(\w+)[^}]*\}?", r"\1", x)
            say = f"{var(a)} → {var(b)}" if a and a != b else f"port {var(b)}"
            opened.setdefault(k, []).append((f"{f}:{v.at.get('ports', 0)}", say, local, bool(a)))
    watch = re.compile(r"prometheus|grafana|jaeger|otel|loki|tempo|exporter|cadvisor|portainer|adminer|admin|kafka-?ui|mailpit|mailhog|dashboards|kibana", re.I)  # tools that look at everything don't make it internal
    called = {b for (a, b), w in s.wires.items() if s.nodes[a]["kind"] in ("service", "gate") and w["kind"] not in ("starts", "name") and not watch.search(a)}
    if any(not watch.search(k) and s.nodes[k]["kind"] in ("service", "gate") for k in opened): opened = {k: v for k, v in opened.items() if not watch.search(k)}
    opened = {k: v for k, v in opened.items() if not s.nodes[k].get("opt")} or opened
    front = [k for k in opened if s.nodes[k]["kind"] == "gate" or k not in called and s.nodes[k]["kind"] == "service"] or sorted((k for k in opened if s.nodes[k]["kind"] == "service"), key=lambda k: (not re.search(r"proxy|gateway|nginx|traefik|envoy|caddy", k, re.I), sum((b == k) - (a == k) for a, b in s.wires)))[:1]
    if any(not local for k in front for _, _, local, _ in opened[k]): front = [k for k in front if any(not local for _, _, local, _ in opened[k])]  # ports for the machine itself, such as health checks, are no way in
    for k, ps in opened.items():
        if k in front:
            s.node("clients", "Clients", "user")
            for src, say, local, _ in ps: s.wire("clients", k, "route", src, say, "", ["only from the same machine"] if local else [])
        elif not s.nodes[k].get("also"): s.nodes[k]["also"] = "Also open on the host: " + ", ".join(say for _, say, _, _ in ps[:3])
    return s.tidy()


# ------------------------------------------------------------------ Terraform

class Unknown:
    def __bool__(self): return False


UNK = Unknown()
# type: (kind, what it is, word for one copy)
TYPES = {
    "aws_ecs_service": ("service", "ECS service", "task"), "aws_lambda_function": ("service", "Lambda function", ""), "aws_autoscaling_group": ("service", "EC2 group", "machine"), "aws_instance": ("service", "EC2 machine", "machine"), "aws_apprunner_service": ("service", "App Runner", "instance"),
    "aws_lb": ("gate", "Load balancer", ""), "aws_alb": ("gate", "Load balancer", ""), "aws_elb": ("gate", "Load balancer", ""), "aws_apigatewayv2_api": ("gate", "API Gateway", ""), "aws_api_gateway_rest_api": ("gate", "API Gateway", ""), "aws_cloudfront_distribution": ("gate", "CloudFront", ""),
    "aws_rds_cluster": ("data", "RDS", ""), "aws_db_instance": ("data", "RDS", ""), "aws_docdb_cluster": ("data", "DocumentDB", ""), "aws_elasticache_cluster": ("data", "ElastiCache", ""), "aws_elasticache_replication_group": ("data", "ElastiCache", ""), "aws_elasticache_serverless_cache": ("data", "ElastiCache", ""), "aws_dynamodb_table": ("data", "DynamoDB", ""),
    "aws_sqs_queue": ("data", "SQS queue", ""), "aws_sns_topic": ("data", "SNS topic", ""), "aws_s3_bucket": ("data", "S3 bucket", ""), "aws_msk_cluster": ("data", "Kafka (MSK)", ""), "aws_mq_broker": ("data", "Amazon MQ", ""), "aws_opensearch_domain": ("data", "OpenSearch", ""), "aws_kinesis_stream": ("data", "Kinesis", ""), "aws_efs_file_system": ("data", "EFS", ""),
    "google_cloud_run_v2_service": ("service", "Cloud Run", "instance"), "google_cloud_run_service": ("service", "Cloud Run", "instance"), "google_cloudfunctions2_function": ("service", "Cloud Function", ""), "google_sql_database_instance": ("data", "Cloud SQL", ""), "google_redis_instance": ("data", "Memorystore", ""), "google_redis_cluster": ("data", "Memorystore", ""), "google_storage_bucket": ("data", "Storage bucket", ""), "google_pubsub_topic": ("data", "Pub/Sub topic", ""), "google_spanner_instance": ("data", "Spanner", ""),
    "google_compute_global_forwarding_rule": ("gate", "Load balancer", ""), "google_compute_forwarding_rule": ("gate", "Load balancer", ""),
    "azurerm_container_app": ("service", "Container App", "replica"), "azurerm_linux_web_app": ("service", "App Service", ""), "azurerm_linux_function_app": ("service", "Function App", ""), "azurerm_postgresql_flexible_server": ("data", "Postgres", ""), "azurerm_mssql_server": ("data", "SQL Server", ""), "azurerm_redis_cache": ("data", "Redis", ""), "azurerm_cosmosdb_account": ("data", "Cosmos DB", ""), "azurerm_storage_account": ("data", "Storage account", ""), "azurerm_servicebus_namespace": ("data", "Service Bus", ""), "azurerm_application_gateway": ("gate", "Application Gateway", ""), "azurerm_api_management": ("gate", "API Management", "")}
REGISTRY = [(r"/alb/|/elb/", "aws_lb"), (r"/rds-aurora/", "aws_rds_cluster"), (r"/rds/", "aws_db_instance"), (r"elasticache", "aws_elasticache_replication_group"), (r"/dynamodb-table/", "aws_dynamodb_table"), (r"/sqs/", "aws_sqs_queue"), (r"/sns/", "aws_sns_topic"), (r"/s3-bucket/", "aws_s3_bucket"), (r"/lambda/", "aws_lambda_function"), (r"/msk", "aws_msk_cluster"), (r"/cloudfront/", "aws_cloudfront_distribution"), (r"/apigateway", "aws_apigatewayv2_api")]
GLUE = re.compile(r"aws_ecs_task_definition|aws_launch_template|aws_s3_object|aws_ssm_parameter|google_compute_(region_)?(target_https?_proxy|url_map|backend_service|network_endpoint_group|global_network_endpoint_group)|google_sql_database$|azurerm_container_registry_task")
HIDDEN = {"aws_secretsmanager_secret", "aws_secretsmanager_secret_version", "aws_ssm_parameter", "google_secret_manager_secret", "google_secret_manager_secret_version"}
SKIP = {"depends_on", "lifecycle", "vpc_config", "network_configuration", "vpc_access", "security_groups", "vpc_security_group_ids", "subnets", "subnet_ids", "subnet_id", "tags", "logConfiguration", "execution_role_arn", "task_role_arn", "role", "iam_role", "cluster", "kms_key_arn", "kms_key_id", "service_account", "placement_constraints", "service_connect_configuration", "service_registries", "logging_config", "tracing_config", "provisioner", "connection", "access_logs", "iam_instance_profile"}


class Mod:
    def __init__(self, tf, d, path=(), args=None, parent=None, call=""):
        self.tf, self.dir, self.path, self.args, self.parent, self.call = tf, d, path, args or {}, parent, call
        self.res, self.vars, self.locals, self.outs, self.kids, self.outside, self.data = {}, {}, {}, {}, {}, {}, {}
        for f, b in tf.dirs.get(d, []):
            for t, l, body, no in b.blocks:
                if t == "resource" and len(l) == 2: self.res[(l[0], l[1])] = (body, f, no)
                elif t == "variable" and l: self.vars[l[0]] = (body.attrs.get("default") or (None,))[0]
                elif t == "output" and l: self.outs[l[0]] = (body.attrs.get("value") or ("null",))[0]
                elif t == "locals":
                    for k, (e, n) in body.attrs.items(): self.locals[k] = e
        for f, b in tf.dirs.get(d, []):
            for l, body, no in b.get("module"):
                src = str(M.unquote((body.attrs.get("source") or ('""',))[0]))
                args = {k: e for k, (e, _) in body.attrs.items() if k not in ("source", "version", "providers", "depends_on", "count", "for_each")}
                if src.startswith(".") and len(path) < 6:
                    sub = os.path.normpath(os.path.join(d, src)).replace(os.sep, "/")
                    sub = "" if sub == "." else sub
                    if self.count(body) != 0: self.kids[l[0]] = Mod(tf, sub, path + (l[0],), args, self, l[0])
                else:
                    self.outside[l[0]] = (src, body, f, no)

    def peer(self, name):
        """The folder next door that puts this value out."""
        name = self.tf.alias.get(name, name)
        hit = [m for d, m in self.tf.peers.items() if m is not self and name in m.outs]
        return (hit[0], hit[0].outs[name]) if len(hit) == 1 else (None, None)

    def count(self, body):
        for k in ("count", "for_each"):
            if k in body.attrs:
                v = self.val(body.attrs[k][0])
                if v == 0 or v is None or isinstance(v, (list, dict)) and not v: return 0
                return v if isinstance(v, int) and k == "count" else len(v) if isinstance(v, (list, dict)) and k == "for_each" else 1
        return 1

    # An expression is only followed as far as it is needed. ('in', module, names, x) is an expression together with where it was written.
    def open(self, a, loc=None, d=0):
        loc = loc or {}
        if d > 40 or not isinstance(a, tuple): return self, a, loc
        k = a[0]
        if k == "in": return a[1].open(a[3], a[2], d + 1)
        if k == "name" and a[1] in loc: return self.open(loc[a[1]], {}, d + 1)
        if k == "if":
            c = self.val(a[1], loc, d + 1)
            if c is not UNK: return self.open(a[2] if c else a[3], loc, d + 1)
        if k == "call":
            if a[1] in ("jsonencode", "jsondecode", "tolist", "toset", "tomap", "nonsensitive", "sensitive", "try", "yamldecode", "one", "flatten", "compact", "distinct") and a[2]: return self.open(a[2][0], loc, d + 1)
            if a[1] in ("concat", "merge"):
                out = []
                for x in a[2]:
                    m, y, l2 = self.open(x, loc, d + 1)
                    if y and y[0] in ("list", "obj"): out += [("in", m, l2, z) for z in y[1]] if y[0] == "list" else [(("in", m, l2, p), ("in", m, l2, q)) for p, q in y[1]]
                    elif a[1] == "concat" and y != ("lit", None): out.append(("in", m, l2, y))
                return self, ("list" if a[1] == "concat" else "obj", out), {}
        if k == "for":
            m, c, l2 = self.open(a[2], loc, d + 1)
            pairs = [(p, q) for p, q in c[1]] if c and c[0] == "obj" else [(("lit", i), q) for i, q in enumerate(c[1])] if c and c[0] == "list" else None
            if pairs is not None and len(pairs) < 200:
                out = []
                for p, q in pairs:
                    bind = dict(loc)
                    for nm, x in zip(a[1], (p, q) if len(a[1]) > 1 else (q,)): bind[nm] = ("in", m, l2, x)
                    if len(a[3]) == 1: out.append(("in", self, bind, a[3][0]))
                    elif len(a[3]) == 2 and not (a[3][1][0] == "bin" and a[3][1][1] in ("==", "!=")) and a[3][1][0] != "un": out.append((("in", self, bind, a[3][0]), ("in", self, bind, a[3][1])))
                    else: out.append(("in", self, bind, a[3][0]))
                return self, ("obj" if out and isinstance(out[0], tuple) and out[0][0] != "in" else "list", out), {}
        if k in ("get", "idx"):
            base = a[1]
            if k == "get" and base == ("name", "var"):
                if a[2] in self.args and self.parent: return self.parent.open(M.parse(self.args[a[2]]), {}, d + 1)
                x = self.vars.get(a[2])
                if x is None and not self.parent:
                    m, y = self.peer(a[2])
                    if m: return m.open(M.parse(y), {}, d + 1)
                return (self, M.parse(x), {}) if x is not None else (self, a, loc)
            if k == "get" and base[0] == "get" and base[2] == "outputs" and "terraform_remote_state" in str(base[1]):
                m, y = self.peer(a[2])
                return m.open(M.parse(y), {}, d + 1) if m else (self, a, loc)
            if k == "get" and base == ("name", "local") and a[2] in self.locals: return self.open(M.parse(self.locals[a[2]]), {}, d + 1)
            if k == "get" and base[0] == "get" and base[1] == ("name", "module") and base[2] in self.kids:
                m = self.kids[base[2]]
                return m.open(M.parse(m.outs[a[2]]), {}, d + 1) if a[2] in m.outs else (self, a, loc)
            root = base
            while root[0] in ("get", "idx"): root = root[1]
            if root[0] == "name" and root[1] not in ("var", "local", "module") and root[1] not in loc: return self, a, loc  # a resource
            m, b, l2 = self.open(base, loc, d + 1)
            if b and b is not base:
                want = a[2] if k == "get" else self.val(a[2], loc, d + 1)
                if want is UNK and b[0] == "obj":  # a table with a row for each environment: production is the one to show
                    ks = [m.val(p, l2, d + 1) for p, _ in b[1]]
                    want = next((x for x in ks if isinstance(x, str) and re.fullmatch(r"prod\w*|prd|live", x, re.I)), UNK)
                    if want is not UNK: self.tf.prod = True
                if b[0] == "obj" and isinstance(want, str):
                    for p, q in b[1]:
                        if m.val(p, l2, d + 1) == want: return m.open(q, l2, d + 1)
                if b[0] == "list" and isinstance(want, int) and want < len(b[1]): return m.open(b[1][want], l2, d + 1)
                if b[0] in ("get", "idx"): return m, (k, b, a[2]), l2
        return self, a, loc

    def val(self, a, loc=None, d=0):
        """The plain value of an expression with every variable at its default, or UNK."""
        if isinstance(a, str): a = M.parse(a)
        if d > 40 or a is None: return UNK
        m, a, loc = self.open(a, loc, d)
        if m is not self: return m.val(a, loc, d + 1)
        k = a[0]
        if k == "lit": return a[1]
        if k == "str":
            out = [x if isinstance(x, str) else self.val(x, loc, d + 1) for x in a[1]]
            if len(out) == 1: return out[0]
            return UNK if any(x is UNK or isinstance(x, (list, dict)) for x in out) else "".join("" if x is None else str(x).lower() if isinstance(x, bool) else str(x) for x in out)
        if k == "list": return [self.val(x, loc, d + 1) for x in a[1]]
        if k == "obj": return {str(self.val(p, loc, d + 1)): self.val(q, loc, d + 1) for p, q in a[1]}
        if k == "un":
            v = self.val(a[2], loc, d + 1)
            return UNK if v is UNK else (not v if a[1] == "!" else -v if isinstance(v, (int, float)) else UNK)
        if k == "bin":
            x, y = self.val(a[2], loc, d + 1), self.val(a[3], loc, d + 1)
            if a[1] == "&&" and (x is False or y is False): return False
            if a[1] == "||" and (x is True or y is True): return True
            if x is UNK or y is UNK: return UNK
            try:
                return {"==": lambda: x == y, "!=": lambda: x != y, "&&": lambda: bool(x and y), "||": lambda: bool(x or y), "<": lambda: x < y, ">": lambda: x > y, "<=": lambda: x <= y, ">=": lambda: x >= y,
                        "+": lambda: x + y, "-": lambda: x - y, "*": lambda: x * y, "/": lambda: x / y, "%": lambda: x % y}[a[1]]()
            except (TypeError, ZeroDivisionError): return UNK
        if k == "call":
            v = [self.val(x, loc, d + 1) for x in a[2]]
            if a[1] in ("coalesce", "coalescelist"): return next((x for x in v if x is not None and x != "" and x is not UNK), UNK)
            if any(x is UNK for x in v): return UNK
            try:
                return {"tostring": lambda: str(v[0]), "tonumber": lambda: float(v[0]) if "." in str(v[0]) else int(v[0]), "max": lambda: max(v), "min": lambda: min(v), "length": lambda: len(v[0]), "lower": lambda: v[0].lower(), "upper": lambda: v[0].upper(), "ceil": lambda: int(-(-v[0] // 1)), "floor": lambda: int(v[0] // 1),
                        "contains": lambda: v[1] in v[0], "keys": lambda: sorted(v[0]), "values": lambda: list(v[0].values()), "join": lambda: str(v[0]).join(map(str, v[1])), "lookup": lambda: v[0].get(v[1], v[2] if len(v) > 2 else None), "element": lambda: v[0][v[1] % len(v[0])],
                        "chunklist": lambda: [v[0][i:i + v[1]] for i in range(0, len(v[0]), v[1])], "format": lambda: v[0] % tuple(v[1:]), "replace": lambda: v[0].replace(v[1], v[2]), "trimspace": lambda: v[0].strip(), "split": lambda: v[1].split(v[0])}[a[1]]()
            except (KeyError, TypeError, ValueError, IndexError, AttributeError): return UNK
        return UNK

    def refs(self, a, loc=None, key="", d=0):
        """Every resource an expression points at: (module, type, name, the setting it is under, address scheme)."""
        if isinstance(a, str): a = M.parse(a)
        if d > 40 or not isinstance(a, tuple): return
        m, a, loc = self.open(a, loc, d)
        if m is not self: yield from m.refs(a, loc, key, d + 1); return
        k = a[0]
        if k == "str":
            sc = scheme(a[1][0]) if a[1] and isinstance(a[1][0], str) else ""
            for x in a[1]:
                if not isinstance(x, str):
                    for r in self.refs(x, loc, key, d + 1): yield (*r[:4], sc or r[4])
        elif k == "list":
            for x in a[1]: yield from self.refs(x, loc, key, d + 1)
        elif k == "obj":
            ks = [(self.val(p, loc, d + 1), q) for p, q in a[1]]
            by = {p: q for p, q in ks if isinstance(p, str)}
            if "name" in by and ("value" in by or "valueFrom" in by):
                n = self.val(by["name"], loc, d + 1)
                yield from self.refs(by.get("value") or by["valueFrom"], loc, n if isinstance(n, str) else key, d + 1)
            else:
                for p, q in ks:
                    if p in SKIP: continue
                    yield from self.refs(q, loc, p if isinstance(p, str) and re.fullmatch(r"[A-Z][A-Z0-9_]+", p) else key, d + 1)
        elif k in ("get", "idx"):
            chain, r = [], a
            while r[0] in ("get", "idx"):
                if r[0] == "get": chain.append(r[2])
                r = r[1]
            if r[0] == "name" and chain:
                t, n = r[1], chain[-1]
                # the identifier of a database is a label for logs and policies. Its endpoint is what a program connects to
                tag = "(label)" if len(chain) > 1 and re.search(r"^(cluster_|db_)?(identifier|id|name|arn|resource_id)$|engine|tags|security_group|^port$", str(chain[0])) and (t == "module" or re.search(r"rds|db_instance|elasticache|opensearch|elasticsearch|docdb|redshift|msk|sql_database", t)) else ""
                if t == "module" and n in self.outside: yield self, "module", n, key, ""
                elif (t, n) in self.res: yield self, t, n, key, tag
        elif k == "if":
            yield from self.refs(a[2], loc, key, d + 1); yield from self.refs(a[3], loc, key, d + 1)
        elif k == "call":
            for x in a[2]: yield from self.refs(x, loc, key, d + 1)
        elif k == "bin": yield from self.refs(a[2], loc, key, d + 1); yield from self.refs(a[3], loc, key, d + 1)
        elif k == "for":
            for x in (a[2], *a[3][:2]): yield from self.refs(x, loc, key, d + 1)


def product(engine, t, on):
    e = str(engine or "").lower()
    return next((v for k, v in (("postgres", "Postgres"), ("mysql", "MySQL"), ("mariadb", "MariaDB"), ("valkey", "Valkey"), ("redis", "Redis"), ("memcached", "Memcached")) if k in e), "") or ("Redis" if "redis" in t or "elasticache" in t else on)


def blocks(m, body, *want):
    """Nested blocks, with dynamic ones opened, and those switched off by default left out."""
    for t, l, b, no in body.blocks:
        if t == "dynamic" and l and (not want or l[0] in want):
            x = b.attrs.get("for_each", (("name", "?"), 0))[0]
            m2, e, loc = m.open(M.parse(x) if isinstance(x, str) else x)
            it = str(m.val(b.attrs["iterator"][0])) if "iterator" in b.attrs else l[0]
            each = [(("lit", i), x) for i, x in enumerate(e[1])] if e[0] == "list" else e[1] if e[0] == "obj" else None
            if each is None and "for_each" in b.attrs and m.val(("in", m2, loc, e)) in (None, 0): continue
            for p, q in (each[:60] if each is not None else [(None, None)]):
                bind = {it: ("obj", [(("str", ["key"]), ("in", m2, loc, p)), (("str", ["value"]), ("in", m2, loc, q))])} if p else {}
                for _, c, n2 in b.get("content"): yield l[0], bound(m, c, bind), n2
        elif t != "dynamic" and (not want or t in want): yield t, b, no


def bound(m, body, loc):
    """A block with the names of the loop around it filled in."""
    if not loc: return body
    b = M.Body()
    b.attrs = {k: (("in", m, loc, M.parse(e) if isinstance(e, str) else e), no) for k, (e, no) in body.attrs.items()}
    b.blocks = [(t, l, bound(m, c, loc), no) for t, l, c, no in body.blocks]
    return b


def deep(m, body, *path):
    """First value found down a path of blocks and one setting."""
    if len(path) == 1:
        if path[0] not in body.attrs: return None
        v = m.val(body.attrs[path[0]][0])
        return None if v is UNK else v
    for _, b, _ in blocks(m, body, path[0]):
        v = deep(m, b, *path[1:])
        if v is not None: return v


class Terraform:
    def __init__(self, h, files):
        self.h, self.dirs, self.alias, self.peers = h, defaultdict(list), {}, {}
        for f in files: self.dirs[os.path.dirname(f)].append((f, M.Hcl(h.read(h.root, f)).body()))
        used = set()
        for d, bs in self.dirs.items():
            if h.SIDE.search(d + "/"): continue
            for f, b in bs:
                for l, body, no in b.get("module"):
                    src = M.unquote((body.attrs.get("source") or ('""',))[0])
                    if src.startswith("."): used.add(os.path.normpath(os.path.join(d, src)).replace(os.sep, "/"))
        self.roots = [d for d in sorted(self.dirs) if d not in used and not h.SIDE.search(d + "/")]

    def setups(self): return [s for s in (self.setup(g) for g in self.groups()) if s]

    ENV = re.compile(r"(^|[-_/])(dev\w*|test\w*|stag\w*|sandbox|uat|qa|preprod|nonprod|demo|local|prod\w*|prd|live)(?=$|[-_/])", re.I)

    def groups(self):
        """Networks in one folder, services in the next: root folders that use each other's outputs are one system. Copies for other environments are left out."""
        by = defaultdict(list)
        for d in self.roots: by[self.ENV.sub("*", d)].append(d)
        roots = [min(ds, key=lambda d: (not re.search(r"(^|[-_/])(prod\w*|prd|live)($|[-_/])", d, re.I) or bool(re.search(r"non|pre", d, re.I)), d)) for ds in by.values()]
        gives, wants, self.alias = defaultdict(set), {}, {}
        for f in self.h.files:  # Terragrunt names the output that fills a variable
            if f.endswith("terragrunt.hcl"):
                for a, b in re.findall(r"(\w+)\s*=\s*dependency\.\w+\.outputs\.(\w+)", self.h.read(self.h.root, f)): self.alias.setdefault(a, b)
        for d in roots:
            wants[d] = set()
            for _, b in self.dirs[d]:
                for l, body, _ in b.get("output"): gives[l[0]].add(d)
                for l, body, _ in b.get("variable"):
                    if "default" not in body.attrs: wants[d] |= {l[0], self.alias.get(l[0], l[0])}
            for f, _ in self.dirs[d]: wants[d] |= set(re.findall(r"terraform_remote_state\.\w+(?:\[[^\]]*\])?\.outputs\.(\w+)", self.h.read(self.h.root, f)))
        up = {d: d for d in roots}

        def top(d):
            while up[d] != d: d = up[d]
            return d
        for d, ws in wants.items():
            for w in ws:
                src = gives.get(w, set()) - {d}
                if len(src) == 1: up[top(d)] = top(src.pop())
        out = defaultdict(list)
        for d in roots: out[top(d)].append(d)
        return list(out.values())

    def mods(self, m):
        yield m
        for k in m.kids.values(): yield from self.mods(k)

    def setup(self, ds):
        d = os.path.commonpath(ds) if len(ds) > 1 and all(ds) else ds[0] if len(ds) == 1 else ""
        self.peers = {}
        if len(ds) == 1: root = Mod(self, ds[0])
        else:
            root = Mod(self, "\0nothing")
            for x in ds: self.peers[x] = root.kids[x] = Mod(self, x, (x,), {}, None, x)
        s = Setup("", d or ".", "task")
        ids, every = {}, [(m, t, n, *x) for m in self.mods(root) for (t, n), x in m.res.items()]
        for m, t, n, body, f, no in every:
            if t in TYPES and m.count(body) != 0: ids[(m.path, t, n)] = self.node(s, m, t, n, body, f, no)
        for m in self.mods(root):
            for n, (src, body, f, no) in m.outside.items():
                t = next((t for p, t in REGISTRY if re.search(p, src + "/")), None)
                if t and m.count(body) != 0:
                    kind, on, word = TYPES[t]
                    port = ""
                    if kind == "gate":
                        for k in ("http_tcp_listeners", "https_listeners", "listeners"):
                            v = m.val(body.attrs[k][0]) if k in body.attrs else None
                            for q in (v.values() if isinstance(v, dict) else v if isinstance(v, list) else []):
                                if isinstance(q, dict) and isinstance(q.get("port"), (int, str)): port = ", ".join(filter(None, [port, talk(q.get("protocol") if isinstance(q.get("protocol"), str) else "HTTPS" if "https" in k else "HTTP", q["port"])]))
                    ids[(m.path, "module", n)] = s.node("/".join(m.path + (n,)), on if kind == "gate" else n, kind, on=on, prod=product(deep(m, body, "engine"), t, on) if kind == "data" else "", port=port, size=deep(m, body, "instance_class") or deep(m, body, "node_type") or deep(m, body, "instance_type"), **{"from": f"{f}:{no}"})["id"]
        if not any(n["kind"] in ("service", "gate") for n in s.nodes.values()): return None
        idof = lambda r: ids.get((r[0].path, r[1], r[2]))
        of = {(m.path, t, n): (m, body, f, no) for m, t, n, body, f, no in every if m.count(body) != 0}

        def follow(m, body, f, seen=(), key=""):
            """Everything a service's settings point at, through task definitions and the like."""
            for k, (e, no) in body.attrs.items():
                if k in SKIP: continue
                for r in m.refs(e, None, key or (k if k.isupper() else "")):
                    k2 = (r[0].path, r[1], r[2])
                    if r[1] in HIDDEN:
                        for m2, t2, n2, b2, f2, no2 in every:
                            if t2 in HIDDEN and m2.path == r[0].path and (n2 == r[2] and t2 == r[1] or any(q[1:3] == r[1:3] for q in m2.refs((b2.attrs.get("secret_id") or b2.attrs.get("secret") or ('""', 0))[0]))):
                                for a in ("secret_string", "secret_data", "value"):
                                    if a in b2.attrs:
                                        for q in m2.refs(b2.attrs[a][0]): yield (*q[:3], r[3], q[4]), f"{f2}:{b2.attrs[a][1]}"
                        continue
                    if GLUE.match(r[1]) and k2 in of and k2 not in seen:
                        m2, b2, f2, n2 = of[k2]
                        yield from follow(m2, b2, f2, seen + (k2,))
                    else: yield r, f"{f}:{no}"
            for t, b, no in blocks(m, body):
                if t in SKIP or t == "load_balancer": continue
                nm = m.val(b.attrs["name"][0]) if t == "env" and "name" in b.attrs else key
                yield from follow(m, b, f, seen, nm if isinstance(nm, str) else key)
        for (p, t, n), id in list(ids.items()):
            if t == "module":
                m = next(x for x in self.mods(root) if x.path == p)
                src, body, f, no = m.outside[n]
            else: m, body, f, no = of[(p, t, n)]
            kind = s.nodes[id]["kind"]
            if kind == "data" or t in ("aws_lb", "aws_alb"): continue
            for r, src in follow(m, body, f):
                b = idof(r)
                if not b or b == id: continue
                to = s.nodes[b]
                if r[4] == "(label)":
                    if kind != "gate": s.wire(id, b, "name", src, "", "", [r[3]])
                    continue
                if to["kind"] == "gate" and kind != "gate":
                    if r[3]: s.wire(id, b, "address", src, r[4], "", [r[3]])
                    continue
                s.wire(id, b, "route" if kind == "gate" else "address" if r[3] else "name", src, talk(r[4], to.get("port", "")), to.get("shared", "") if kind != "gate" else "", [r[3]])
        self.balancers(s, every, ids, idof, of)
        for m, t, n, body, f, no in every:  # one thing that only exists to join two others
            join = {"aws_lambda_event_source_mapping": ("event_source_arn", "function_name", "hands over messages", "queue"), "aws_apigatewayv2_integration": ("api_id", "integration_uri", "HTTPS", "route"), "aws_api_gateway_integration": ("rest_api_id", "uri", "HTTPS", "route"), "aws_sns_topic_subscription": ("topic_arn", "endpoint", "passes messages on", "queue")}.get(t)
            if join and m.count(body) != 0 and join[0] in body.attrs and join[1] in body.attrs:
                for a in m.refs(body.attrs[join[0]][0]):
                    for b in m.refs(body.attrs[join[1]][0]):
                        if idof(a) and idof(b): s.wire(idof(a), idof(b), join[3], f"{f}:{no}", join[2])
            if t == "aws_appautoscaling_target" and m.count(body) != 0 and "resource_id" in body.attrs:
                lo, hi = deep(m, body, "min_capacity"), deep(m, body, "max_capacity")
                for r in m.refs(body.attrs["resource_id"][0]):
                    if r[1] == "aws_ecs_service" and idof(r) and num(hi) and num(lo) is not None:
                        x = s.nodes[idof(r)]
                        x.pop("loose", None)
                        x["run"][0], x["run"][4], x["scale"] = num(lo) or 1, num(hi), f"{f}:{body.attrs['max_capacity'][1]}"
                        when = []
                        for m2, t2, n2, b2, f2, no2 in every:
                            if t2 == "aws_appautoscaling_policy" and m2.count(b2) != 0 and any(q[1:3] == (t, n) for q in m2.refs(b2.attrs.get("resource_id", ('""',))[0])):
                                c = next((c for _, c, _ in blocks(m2, b2, "target_tracking_scaling_policy_configuration")), None)
                                w, v = (deep(m2, c, "predefined_metric_specification", "predefined_metric_type"), deep(m2, c, "target_value")) if c else (None, None)
                                if w and v and "Utilization" in w: when.append(f"{num(v)}% {'CPU' if 'CPU' in w else 'memory'}")
                        x["when"] = " and ".join(when)
            if t in ("aws_eks_node_group", "google_container_node_pool") and m.count(body) != 0:
                z = m.val(body.attrs["instance_types"][0]) if "instance_types" in body.attrs else deep(m, body, "node_config", "machine_type")
                c = [deep(m, body, "scaling_config", q) for q in ("min_size", "desired_size", "max_size")] if t[0] == "a" else [deep(m, body, "autoscaling", "min_node_count"), deep(m, body, "node_count"), deep(m, body, "autoscaling", "max_node_count")]
                if any(c) or z: s.notes.append(f"Machines for Kubernetes: {c[1] or c[0] or '?'}{f' (up to {c[2]})' if c[2] else ''} × {', '.join(z) if isinstance(z, list) and all(isinstance(q, str) for q in z) else z if isinstance(z, str) else 'size not set here'}. {f}:{no}")
        ins = [k for k, n in s.nodes.items() if n["kind"] == "gate" and not any(b == k for _, b in s.wires)]
        for k in ins:
            if any(a == k for a, _ in s.wires):
                s.node("clients", "Clients", "user")
                s.wire("clients", k, "route", s.nodes[k]["from"], s.nodes[k].get("port", ""), "", ["only inside the private network"] if s.nodes[k].get("inside") else [])
        for f, no in {(f, no) for m in self.mods(root) for f, b in self.dirs.get(m.dir, []) for no in [0] if f.endswith("variables.tf")}:
            s.notes.append("Numbers are the defaults written in the Terraform variables. A tfvars file or a pipeline can override them; those aren't read, because they can hold secrets.")
            break
        ons = Counter(n["on"] for n in s.nodes.values() if n["kind"] == "service")
        prov = {"aws": "AWS", "google": "Google", "azurerm": "Azure"}
        who = Counter(t.split("_")[0] for _, t, _ in ids if t != "module").most_common(1)
        if len(ons) > 1: s.name = prov.get(who[0][0], "Terraform") if who else "Terraform"
        else: s.name = " ".join(filter(None, [prov.get(who[0][0], "") if who else "", (ons.most_common(1)[0][0].replace(" service", "").replace(" function", "") if ons else "")])) or "Terraform"
        if not any(n["kind"] == "service" for n in s.nodes.values()): return None
        if getattr(self, "prod", False): s.notes.append("Where a value differs by environment, this shows production.")
        if len(ds) > 1:  # the same module used by several folders: say which folder a box belongs to
            seen_n = Counter(n["n"] for n in s.nodes.values() if n["kind"] != "user")
            for k, n in s.nodes.items():
                at = next((x for x in sorted(ds, key=len, reverse=True) if k.startswith(x + "/")), None)
                if seen_n[n["n"]] > 1 and at: n["n"] = f"{(at[len(d) + 1:] if d and at.startswith(d + '/') else at).split('/')[0]} {n['n']}"
        if any(n.get("loose") for n in s.nodes.values()): s.notes.append("Some services don't have their number of copies in the files. It comes from outside, such as a pipeline, so it is left open here.")
        lines = {}
        for m in self.mods(root):
            for f, _ in self.dirs.get(m.dir, []):
                for i, ln in enumerate(self.h.read(self.h.root, f).split("\n"), 1):
                    q = re.match(r"""\s*(?:\{\s*)?(?:name\s*=\s*)?"?([A-Z][A-Z0-9_]{3,})"?\s*(?:[=:,}]|$)""", ln)
                    if q: lines.setdefault(q[1], []).append(f"{f}:{i}")
        for w in s.wires.values():
            at = next((lines[k] for k in w["more"] if len(lines.get(k, [])) == 1), None)
            if at: w["from"] = at[0]
        for n in s.nodes.values():
            for k in ("shared", "inside"): n.pop(k, None)
            if n["kind"] != "gate": n.pop("port", None)
        return s.tidy()

    def balancers(self, s, every, ids, idof, of):
        """Load balancer > listener > rule > target group > service."""
        fronts, groups = defaultdict(list), defaultdict(list)
        for m, t, n, body, f, no in every:
            if t in ("aws_lb_listener", "aws_alb_listener") and m.count(body) != 0 and "load_balancer_arn" in body.attrs:
                for r in m.refs(body.attrs["load_balancer_arn"][0]):
                    if idof(r): fronts[(m.path, t, n)].append((idof(r), " ".join(filter(None, [str(deep(m, body, "protocol") or "HTTP"), str(deep(m, body, "port") or "")]))))
        for m, t, n, body, f, no in every:
            if t == "aws_ecs_service" and idof((m, t, n)):
                for _, b, no2 in blocks(m, body, "load_balancer"):
                    for r in m.refs(b.attrs.get("target_group_arn", ('""',))[0]): groups[(r[0].path, r[1], r[2])].append((idof((m, t, n)), deep(m, b, "container_port"), f"{f}:{no2}"))
            if t in ("aws_lb_target_group_attachment", "aws_autoscaling_attachment") and m.count(body) != 0:
                g, w = body.attrs.get("target_group_arn") or body.attrs.get("lb_target_group_arn"), body.attrs.get("target_id") or body.attrs.get("autoscaling_group_name")
                for r in m.refs(g[0]) if g and w else []:
                    for x in m.refs(w[0]):
                        if idof(x): groups[(r[0].path, r[1], r[2])].append((idof(x), deep(m, body, "port"), f"{f}:{no}"))
            if t == "aws_autoscaling_group" and idof((m, t, n)) and "target_group_arns" in body.attrs:
                for r in m.refs(body.attrs["target_group_arns"][0]): groups[(r[0].path, r[1], r[2])].append((idof((m, t, n)), None, f"{f}:{no}"))

        def join(fr, m, e, src, more):
            for r in m.refs(e):
                g = (r[0].path, r[1], r[2])
                port = deep(of[g][0], of[g][1], "port") if g in of else None
                for svc, cp, at in groups.get(g, []):
                    for lb, front in fronts.get(fr, []): s.wire(lb, svc, "route", src, f"{front} → {cp or port}" if cp or port else front, "", more)
        for m, t, n, body, f, no in every:
            if m.count(body) == 0: continue
            if t in ("aws_lb_listener", "aws_alb_listener"):
                for _, b, no2 in blocks(m, body, "default_action"):
                    if "target_group_arn" in b.attrs: join((m.path, t, n), m, b.attrs["target_group_arn"][0], f"{f}:{no2}", ["other paths"])
                    for _, c, _ in blocks(m, b, "forward"):
                        for _, g, _ in blocks(m, c, "target_group"): join((m.path, t, n), m, g.attrs.get("arn", ('""',))[0], f"{f}:{no2}", ["other paths"])
            elif t in ("aws_lb_listener_rule", "aws_alb_listener_rule"):
                paths = [str(v) for _, c, _ in blocks(m, body, "condition") for what in ("path_pattern", "host_header") for _, p, _ in blocks(m, c, what) for v in (deep(m, p, "values") or []) if isinstance(v, str)]
                if not paths and "for_each" in body.attrs:
                    each = m.val(body.attrs["for_each"][0])
                    for v in (each.values() if isinstance(each, dict) else each if isinstance(each, list) else []): paths += [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]
                for r in m.refs(body.attrs.get("listener_arn", ('""',))[0]):
                    for _, b, no2 in blocks(m, body, "action"):
                        if "target_group_arn" in b.attrs: join((r[0].path, r[1], r[2]), m, b.attrs["target_group_arn"][0], f"{f}:{no}", paths or ["by path rule"])
        for (p, t, n), id in ids.items():  # a load balancer that is a registry module: its groups are lists inside it
            if s.nodes[id]["kind"] != "gate" or t != "module": continue
            for svc, cp, at in groups.get((p, t, n), []): s.wire(id, svc, "route", at, f"port {cp}" if cp else "")
        for lbs in fronts.values():
            for lb, front in lbs:
                x = s.nodes[lb]
                if front not in x.get("port", ""): x["port"] = ", ".join(filter(None, [x.get("port"), front]))

    def node(self, s, m, t, n, body, f, no):
        kind, on, word = TYPES[t]
        g = lambda *p: deep(m, body, *p)
        plain = n not in ("this", "main", "default", "self")
        label, tail = "", ""
        for k in ("name", "function_name", "identifier", "cluster_identifier", "replication_group_id", "bucket", "service_name"):
            if k in body.attrs:
                a = M.parse(body.attrs[k][0])
                v = m.val(a)
                if a[0] == "str" and len(a[1]) > 1 and isinstance(a[1][-1], str): tail = a[1][-1].strip("-_/. ")
                label = v if isinstance(v, str) else ""
                break
        name = tail or label or (n if plain else m.call or on)
        x = {"on": on, "unit": word, "from": f"{f}:{no}"}
        many = m.count(body)
        if t == "aws_ecs_service":
            td = next((r for r in m.refs(body.attrs["task_definition"][0]) if r[1] == "aws_ecs_task_definition"), None) if "task_definition" in body.attrs else None
            c = mem = 0
            if td:
                m2, (b2, f2, no2) = td[0], td[0].res[(td[1], td[2])]
                c, mem = num(deep(m2, b2, "cpu")) or 0, num(deep(m2, b2, "memory")) or 0
                x["from"] = f"{f2}:{b2.attrs['cpu'][1] if 'cpu' in b2.attrs else no2}"
                if not c and "container_definitions" in b2.attrs:
                    v = m2.val(b2.attrs["container_definitions"][0])
                    if isinstance(v, list): c, mem = sum(num(dig(q, "cpu")) or 0 for q in v), sum(num(dig(q, "memory")) or 0 for q in v)
                if "FARGATE" in str(g("launch_type")) + str(m2.val(b2.attrs["requires_compatibilities"][0]) if "requires_compatibilities" in b2.attrs else ""): x["on"] = "ECS Fargate"
            want = num(g("desired_count"))
            x["run"] = [1 if want is None else want, round(c / 1024, 3), round(mem / 1024, 3), 0, 0]
            if want is None: x["loose"] = 1
            if "desired_count" in body.attrs: x["copies_from"] = f"{f}:{body.attrs['desired_count'][1]}"
            if g("service_connect_configuration", "enabled"): x["shared"] = "ECS Service Connect"
        elif t in ("aws_instance", "aws_autoscaling_group"):
            lo, want, hi = num(g("min_size")), num(g("desired_capacity")), num(g("max_size"))
            x["size"] = g("instance_type")
            for r in (m.refs(body.attrs["launch_configuration"][0]) if "launch_configuration" in body.attrs else []):
                b2 = r[0].res.get((r[1], r[2]))
                if b2: x["size"] = x["size"] or deep(r[0], b2[0], "instance_type")
            for _, b, _ in blocks(m, body, "launch_template"):
                for r in m.refs(b.attrs.get("id", ('""',))[0]):
                    b2 = r[0].res.get((r[1], r[2]))
                    if b2: x["size"] = x["size"] or deep(r[0], b2[0], "instance_type")
            x["run"] = [want or lo or (many if t == "aws_instance" else 1), 0, 0, 0, hi if hi and hi > (want or lo or 1) else 0]
        elif t == "aws_lambda_function": x["run"], x["size"] = [0, 0, 0, 0, 0], f"{num(g('memory_size')) or 128} MB for each call"
        elif t == "aws_apprunner_service":
            u = lambda v, d: (lambda q: q / 1024 if q >= 100 else q)(float(re.sub(r"[^\d.]", "", str(v)) or 0)) if v else d
            x["run"] = [1, u(g("instance_configuration", "cpu"), 1), u(g("instance_configuration", "memory"), 2), 0, 0]
        elif t.startswith("google_cloud_run"):
            tc = next((c for _, a, _ in blocks(m, body, "template") for _, c, _ in ([*blocks(m, a, "containers")] or [z for _, sp, _ in blocks(m, a, "spec") for z in blocks(m, sp, "containers")])), None)
            lim = next((m.val(r.attrs["limits"][0]) for _, r, _ in blocks(m, tc, "resources") if "limits" in r.attrs), {}) if tc else {}
            lim = lim if isinstance(lim, dict) else {}
            lo, hi = num(g("template", "scaling", "min_instance_count")), num(g("template", "scaling", "max_instance_count"))
            pick = lambda k: lim.get(k) if lim.get(k) is not UNK else None
            x["run"] = [lo or 0, self.h.cpu(pick("cpu")) or 0, self.h.gb(pick("memory")) or 0, 0, hi or 0]
        elif t == "azurerm_container_app": x["run"] = [num(g("template", "min_replicas")) or 0, self.h.cpu(g("template", "container", "cpu")) or 0, self.h.gb(g("template", "container", "memory")) or 0, 0, num(g("template", "max_replicas")) or 0]
        elif kind == "data":
            prod = product(g("engine") or g("database_version"), t, on)
            x["prod"], x["port"] = prod, g("port") or ""
            size, copies = g("instance_class") or g("node_type") or g("settings", "tier") or g("tier") or g("sku_name") or "", num(g("num_cache_clusters") or g("num_cache_nodes") or g("replicas_per_node_group")) or 0
            if t == "aws_rds_cluster":
                kids = [(m2, b2) for m2 in self.mods(m) for (t2, n2), (b2, _, _) in m2.res.items() if t2 == "aws_rds_cluster_instance" and m2.count(b2) != 0 and any(r[1:3] == (t, n) for r in m2.refs(b2.attrs.get("cluster_identifier", ('""',))[0]))]
                copies = sum(m2.count(b2) for m2, b2 in kids)
                size = next((deep(m2, b2, "instance_class") for m2, b2 in kids if deep(m2, b2, "instance_class")), size)
                lo, hi = g("serverlessv2_scaling_configuration", "min_capacity"), g("serverlessv2_scaling_configuration", "max_capacity")
                if hi: size = f"{lo} to {hi} ACU"
            x["size"] = f"{copies} × {size}" if copies > 1 and size else str(size)
            if not (tail or plain): name = prod
        if t in ("aws_lb", "aws_alb", "aws_elb") or "forwarding_rule" in t:
            name = "Load balancer"
            if g("port_range"): x["port"] = f"port {g('port_range')}"
            if g("internal") is True: x["inside"] = 1
        elif kind == "gate" and not tail and not plain: name = on
        id = "/".join(m.path + (t.split("_", 1)[1], n))
        return s.node(id, name, kind, fixed=1 if kind != "service" else None, **x)["id"]


# ------------------------------------------------------------------ CloudFormation

CFN = {"AWS::ECS::Service": "aws_ecs_service", "AWS::Lambda::Function": "aws_lambda_function", "AWS::Serverless::Function": "aws_lambda_function", "AWS::AutoScaling::AutoScalingGroup": "aws_autoscaling_group", "AWS::EC2::Instance": "aws_instance", "AWS::ElasticLoadBalancingV2::LoadBalancer": "aws_lb", "AWS::ApiGatewayV2::Api": "aws_apigatewayv2_api", "AWS::ApiGateway::RestApi": "aws_api_gateway_rest_api", "AWS::Serverless::Api": "aws_api_gateway_rest_api", "AWS::CloudFront::Distribution": "aws_cloudfront_distribution",
       "AWS::RDS::DBCluster": "aws_rds_cluster", "AWS::RDS::DBInstance": "aws_db_instance", "AWS::ElastiCache::ReplicationGroup": "aws_elasticache_replication_group", "AWS::ElastiCache::CacheCluster": "aws_elasticache_cluster", "AWS::DynamoDB::Table": "aws_dynamodb_table", "AWS::Serverless::SimpleTable": "aws_dynamodb_table", "AWS::SQS::Queue": "aws_sqs_queue", "AWS::SNS::Topic": "aws_sns_topic", "AWS::S3::Bucket": "aws_s3_bucket", "AWS::MSK::Cluster": "aws_msk_cluster", "AWS::Kinesis::Stream": "aws_kinesis_stream", "AWS::OpenSearchService::Domain": "aws_opensearch_domain"}


class Stack:
    """One template, with the values its parent stack passes in."""
    def __init__(self, f, doc, every, args=None, parent=None, path=()):
        self.f, self.res, self.args, self.parent, self.path, self.kids = f, dig(doc, "Resources", default={}) or {}, args or {}, parent, path, {}
        self.par = {k: dig(v, "Default") for k, v in (dig(doc, "Parameters", default={}) or {}).items()}
        self.outs = dig(doc, "Outputs", default={}) or {}
        for k, v in self.res.items():
            if dig(v, "Type") in ("AWS::CloudFormation::Stack", "AWS::Serverless::Application") and len(path) < 6:
                u = next((t for _, t in strings(dig(v, "Properties", "TemplateURL") or dig(v, "Properties", "Location"))), "")
                m = max((g for g, _ in every if u.split("?")[0].endswith("/" + g) or u.endswith(g.split("/")[-1]) and u), key=lambda g: (u.endswith(g), len(os.path.commonprefix([g[::-1], u[::-1]]))), default=None)
                if m and m != f: self.kids[k] = Stack(m, dict(every)[m], every, dig(v, "Properties", "Parameters", default={}) or {}, self, path + (k,))

    def all(self):
        yield self
        for k in self.kids.values(): yield from k.all()

    def val(self, x, d=0):
        if isinstance(x, dict):
            r = x.get("Ref")
            if isinstance(r, str) and d < 20:
                if r in self.args and self.parent: return self.parent.val(self.args[r], d + 1)
                return self.par.get(r)
            return None
        return x if isinstance(x, str) else None

    def refs(self, x, key="", d=0):
        """(stack, resource, setting, scheme) for everything a value points at, through parameters and nested outputs."""
        if d > 40: return
        if isinstance(x, dict):
            if isinstance(x.get("Ref"), str): yield from self.name(x["Ref"], "", key, "", d)
            elif "Fn::GetAtt" in x:
                g = x["Fn::GetAtt"]
                g = g if isinstance(g, str) else ".".join(map(str, g or [""]))
                yield from self.name(g.split(".")[0], g.partition(".")[2], key, "", d)
            elif "Fn::Sub" in x:
                t = x["Fn::Sub"] if isinstance(x["Fn::Sub"], str) else str((x["Fn::Sub"] or [""])[0])
                for m in re.finditer(r"\$\{([\w]+)(?:\.([\w.]+))?\}", t): yield from self.name(m[1], m[2] or "", key, scheme(t), d)
            elif "Name" in x and ("Value" in x or "ValueFrom" in x): yield from self.refs(x.get("Value") or x.get("ValueFrom"), str(x["Name"]), d + 1)
            else:
                for k, v in x.items():
                    if k not in CFN_SKIP: yield from self.refs(v, k if re.fullmatch(r"[A-Z][A-Z0-9]*_[A-Z0-9_]+", k) else key, d + 1)
        elif isinstance(x, list):
            for v in x: yield from self.refs(v, key, d + 1)

    def name(self, r, attr, key, sc, d):
        if r in self.kids and attr.startswith("Outputs."):
            k = self.kids[r]
            for q in k.refs(dig(k.outs, attr[8:], "Value"), key, d + 1): yield (*q[:3], q[3] or sc)
        elif r in self.res: yield self, r, key, sc
        elif r in self.args and self.parent:
            for q in self.parent.refs(self.args[r], key, d + 1): yield (*q[:3], q[3] or sc)


CFN_SKIP = {"DependsOn", "SecurityGroups", "NetworkConfiguration", "VpcConfig", "Role", "ExecutionRoleArn", "TaskRoleArn", "LogConfiguration", "Policies", "Tags", "Cluster", "LoadBalancers", "Subnets", "ServiceRegistries", "Events", "PlacementStrategies", "Metadata"}


def cloudformation(h, files):
    s = Setup("AWS CloudFormation", files[0][0] if len(files) == 1 else os.path.commonpath([f for f, _ in files]), "task")
    inside = {k.f for f, d in files for k in Stack(f, d, files).kids.values()}
    stacks = [k for f, d in files if f not in inside for k in Stack(f, d, files).all()]
    res = {(k.path, k.f, r): (k, str(dig(v, "Type")), dig(v, "Properties", default={}) or {}, f"{k.f}:{k.res.at.get(r, 1)}") for k in stacks for r, v in k.res.items() if isinstance(v, dict)}
    key = lambda q: (q[0].path, q[0].f, q[1])
    first = lambda k, x: next((key(q) for q in k.refs(x)), None)
    ids = {}
    for rk, (k, t, p, src) in res.items():
        if t not in CFN: continue
        tt = CFN[t]
        kind, on, word = TYPES[tt]
        x, name = {"on": on, "unit": word, "from": src}, rk[2]
        num2 = lambda *q: num(k.val(dig(p, *q)))
        if tt == "aws_ecs_service":
            tk, _, td, tsrc = res.get(first(k, dig(p, "TaskDefinition")), (k, "", {}, src))
            units = lambda v: (lambda q: q if q >= 100 else q * 1024)(float(re.sub(r"[^\d.]", "", str(v)) or 0)) if v else 0
            cs = dig(td, "ContainerDefinitions", default=[]) or []
            c, g = units(tk.val(dig(td, "Cpu"))) or sum(units(tk.val(dig(q, "Cpu"))) for q in cs), units(tk.val(dig(td, "Memory"))) or sum(units(tk.val(dig(q, "Memory"))) for q in cs)
            x["run"], x["from"] = [num2("DesiredCount") or 1, round(c / 1024, 3), round(g / 1024, 3), 0, 0], f"{tk.f}:{getattr(td, 'at', {}).get('Cpu')}" if dig(td, "Cpu") else tsrc
            if dig(p, "DesiredCount"): x["copies_from"] = f"{k.f}:{p.at.get('DesiredCount')}"
            if "FARGATE" in str(dig(p, "LaunchType")) + str(dig(td, "RequiresCompatibilities")): x["on"] = "ECS Fargate"
            own = k.val(dig(p, "ServiceName")) or k.val(dig(td, "Family")) or (k.val(dig(cs[0], "Name")) if len(cs) == 1 else None)
            if re.fullmatch(r"(ecs)?(app|web)?service\d*", name, re.I): name = own or (k.path[-1] if k.path else name)
        elif tt == "aws_lambda_function": x["run"], x["size"] = [0, 0, 0, 0, 0], f"{num2('MemorySize') or 128} MB for each call"
        elif tt in ("aws_autoscaling_group", "aws_instance"):
            lk, _, lt, _ = res.get(first(k, dig(p, "LaunchTemplate") or dig(p, "LaunchConfigurationName")), (k, "", {}, src))
            lo, hi = num2("DesiredCapacity") or num2("MinSize") or 1, num2("MaxSize") or 0
            x["run"], x["size"] = [lo, 0, 0, 0, hi if hi > lo else 0], k.val(dig(p, "InstanceType")) or lk.val(dig(lt, "InstanceType") or dig(lt, "LaunchTemplateData", "InstanceType"))
        elif kind == "data":
            x["prod"] = product(k.val(dig(p, "Engine")), tt, on)
            n, z = num2("NumCacheClusters") or num2("NumCacheNodes") or 0, k.val(dig(p, "DBInstanceClass") or dig(p, "CacheNodeType")) or ""
            x["size"] = f"{n} × {z}" if n > 1 and z else z
        id = "/".join((*k.path, k.f, rk[2]))
        ids[rk] = id
        if kind == "service" and name == rk[2]: name = re.sub(r"(?<=[a-z0-9])(?=[A-Z][a-z])", " ", re.sub(r"(Service|Function)$", "", name) or name)
        s.node(id, "Load balancer" if tt == "aws_lb" else re.sub(r"(?<=[a-z0-9])(?=[A-Z][a-z])", "-", name) if kind == "data" else name, kind, fixed=1 if kind != "service" else None, **x)
    fronts, groups = {}, defaultdict(list)
    for rk, (k, t, p, src) in res.items():
        if t == "AWS::ElasticLoadBalancingV2::Listener": fronts[rk] = (ids.get(first(k, dig(p, "LoadBalancerArn"))), talk(k.val(dig(p, "Protocol")) or "HTTP", k.val(dig(p, "Port"))))
        elif t == "AWS::ECS::Service":
            for x in dig(p, "LoadBalancers", default=[]) or []: groups[first(k, dig(x, "TargetGroupArn"))].append((ids[rk], k.val(dig(x, "ContainerPort"))))
        elif t == "AWS::AutoScaling::AutoScalingGroup":
            for g in dig(p, "TargetGroupARNs", default=[]) or []: groups[first(k, g)].append((ids[rk], None))
        elif t == "AWS::ApplicationAutoScaling::ScalableTarget":
            for q in k.refs(dig(p, "ResourceId")):
                n = s.nodes.get(ids.get(key(q)))
                hi = num(k.val(dig(p, "MaxCapacity")))
                if n and n.get("run") and hi: n["run"][0], n["run"][4], n["scale"] = num(k.val(dig(p, "MinCapacity"))) or 1, hi, src
    for rk, (k, t, p, src) in res.items():
        if t in ("AWS::ElasticLoadBalancingV2::Listener", "AWS::ElasticLoadBalancingV2::ListenerRule"):
            lb, front = fronts.get(rk) or fronts.get(first(k, dig(p, "ListenerArn"))) or (None, "")
            paths = [str(k.val(v)) for c in dig(p, "Conditions", default=[]) or [] for v in (dig(c, "Values", default=[]) or dig(c, "PathPatternConfig", "Values", default=[]) or [])] or ["other paths"]
            for a in (dig(p, "DefaultActions", default=[]) or []) + (dig(p, "Actions", default=[]) or []):
                for q in k.refs(a):
                    for svc, port in groups.get(key(q), []): s.wire(lb, svc, "route", src, f"{front} → {port}" if port else front, "", paths)
        me = ids.get(rk)
        if me and s.nodes[me]["kind"] == "service":
            tk, _, td, tsrc = res.get(first(k, dig(p, "TaskDefinition")), (k, "", {}, src)) if t == "AWS::ECS::Service" else (k, "", {}, src)
            for own, body, at in ((k, p, src), (tk, td, tsrc)):
                for q in own.refs(body):
                    to = ids.get(key(q))
                    if to and (s.nodes[to]["kind"] != "gate" or q[2]): s.wire(me, to, "address" if q[2] else "name", at, q[3], "", [q[2]])
            for e in (dig(p, "Events", default={}) or {}).values():
                for q in k.refs(dig(e, "Properties")):
                    to = ids.get(key(q))
                    if to: s.wire(to, me, "queue" if s.nodes[to]["kind"] == "data" else "route", src, "hands over messages" if s.nodes[to]["kind"] == "data" else "HTTPS")
        if t == "AWS::Lambda::EventSourceMapping": s.wire(ids.get(first(k, dig(p, "EventSourceArn"))), ids.get(first(k, dig(p, "FunctionName"))), "queue", src, "hands over messages")
    for g in [g for g, n in s.nodes.items() if n["kind"] == "gate" and any(a == g for a, _ in s.wires) and not any(b == g and s.nodes[a]["kind"] == "gate" for a, b in s.wires)]:
        s.node("clients", "Clients", "user")
        s.wire("clients", g, "route", s.nodes[g]["from"], ", ".join(fr for lb, fr in fronts.values() if lb == g))
    s.notes.append("Numbers are the defaults written in the templates. A deployment can override them.")
    return s.tidy()


# ------------------------------------------------------------------ all of them

def rendered(h, chart):
    """`helm template`, if this machine has Helm. It only works on local files; charts with missing dependencies are skipped."""
    exe = shutil.which("helm")
    if not exe: return None
    try: r = subprocess.run([exe, "template", gotmpl.release(h, chart), str(h.root / chart)], capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError): return None
    return r.stdout if r.returncode == 0 and r.stdout.strip() else None


def helm_docs(h, chart, text):
    """Documents out of rendered Helm output, each tied back to the template it came from."""
    out, up = [], os.path.dirname(chart)
    for part in re.split(r"(?m)^---\s*$", text):
        m = re.search(r"^# Source: (\S+)", part, re.M)
        f = f"{up}/{m[1]}".lstrip("/") if m and (h.root / up / m[1]).exists() else chart
        out += [(f, d) for d in load(part) if isinstance(d, dict)]
    return out


def flat_line(x, n):
    """Real Helm doesn't say which line of a template wrote what, so all of it points at the start of the resource."""
    if isinstance(x, M.Map):
        x.line, x.at = n, {k: n for k in x.at}
        for v in x.values(): flat_line(v, n)
    elif isinstance(x, list):
        if getattr(x, "at", None): x.at = [n for _ in x.at]
        for v in x: flat_line(v, n)
    return x


def helm(h, chart):
    """(documents, charts it needs that aren't here, templates that couldn't be read). Real Helm decides what is there, when it is installed and the chart renders."""
    kept = h.__dict__.setdefault("helm", {})
    if chart in kept: return kept[chart]
    try: docs, needs, bad = gotmpl.documents(h, chart, name=None)
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError, IndexError): docs, needs, bad = [], [], [chart]
    t = rendered(h, chart)
    if t:
        key = lambda d: (d.get("kind"), dig(d, "metadata", "name"))
        mine, out = {key(d): (f, d) for f, d in docs}, []
        for f, d in helm_docs(h, chart, t):
            m = mine.get(key(d))
            at = m[1].line if m else next((i for i, l in enumerate(h.read(h.root, f).split("\n"), 1) if l.startswith("kind:")), 1)
            out.append(m if m and m[1].get("spec") == d.get("spec") and m[1].get("data") == d.get("data") else (f, flat_line(d, at)))
        docs, bad = out, []
    kept[chart] = docs, needs, bad
    return kept[chart]


def name_of(d): return dig(d, "metadata", "name")


def kustomize(h, picked):
    """[(file, document)] of the overlay that runs in production, with its patches, images and numbers of copies applied, or None.
    Reads local files only, the way `kubectl kustomize` would put them together."""
    ks = [f for f in h.files if re.search(r"(^|/)kustomization\.ya?ml$", f) and (not h.SIDE.search(f) or picked(f))]
    if not ks: return None, ""
    here = {os.path.dirname(f): next((d for d in load(h.read(h.root, f)) if isinstance(d, dict)), {}) for f in ks}
    norm = lambda d, x: os.path.normpath(os.path.join(d, str(x))).replace(os.sep, "/")
    kids = {d: [norm(d, x) for key in ("resources", "bases", "components") for x in dig(k, key, default=[]) or [] if isinstance(x, str) and "://" not in x] for d, k in here.items()}
    inner = {x for xs in kids.values() for x in xs}

    def put(a, b):
        for k, v in b.items():
            if v is None: a.pop(k, None)
            elif isinstance(v, dict) and isinstance(a.get(k), dict): put(a[k], v)
            elif isinstance(v, list) and isinstance(a.get(k), list) and v and all(isinstance(x, dict) and "name" in x for x in v):
                for x in v:
                    y = next((y for y in a[k] if isinstance(y, dict) and y.get("name") == x["name"]), None)
                    if y is not None: put(y, x)
                    else: a[k].append(x)
            else: a[k] = v
            if isinstance(a, M.Map) and k in getattr(b, "at", {}) and k in a: a.at[k] = gotmpl.Line(b.at[k], getattr(b, "src", None) or getattr(b.at[k], "file", None))

    def tag(x, f):
        if isinstance(x, M.Map):
            x.at = {k: gotmpl.Line(v, f) for k, v in x.at.items()}
            for v in x.values(): tag(v, f)
        elif isinstance(x, list):
            for v in x: tag(v, f)
        return x

    def make(d, deep=0):
        if deep > 8 or d not in here: return []
        k, out = here[d], []
        f0 = next(f for f in ks if os.path.dirname(f) == d)
        for x in kids[d]:
            if x in here: out += make(x, deep + 1)
            elif x in known:
                for y in load(h.read(h.root, x)):
                    for z in (dig(y, "items", default=[]) if dig(y, "kind") == "List" else [y]):
                        if isinstance(z, M.Map) and z.get("kind"): out.append((x, z))
        name = lambda y: dig(y, "metadata", "name")
        for p in [("", x) for x in dig(k, "patchesStrategicMerge", default=[]) or []] + [(dig(x, "target", default={}) or {}, dig(x, "path") or dig(x, "patch")) for key in ("patches", "patchesJson6902") for x in dig(k, key, default=[]) or [] if isinstance(x, dict)]:
            to, body = p
            if not isinstance(body, str): continue
            at = norm(d, body) if "\n" not in body else None
            t = h.read(h.root, at) if at in known else body if at is None else ""
            for y in load(t):
                if isinstance(y, M.Map) and y.get("kind"):
                    tag(y, at or f0)
                    for f, z in out:
                        if z.get("kind") == y["kind"] and name(z) == name(y): put(z, {a: b for a, b in y.items() if a not in ("apiVersion", "kind")})
                        elif to and dig(to, "kind") == z.get("kind") and re.fullmatch(str(dig(to, "name") or ".*"), str(name(z))) and not name(y): put(z, y)
                elif isinstance(y, list):  # JSON patch: only what matters here
                    for o in y:
                        if dig(o, "path") == "/spec/replicas" and dig(o, "op") in ("add", "replace"):
                            for f, z in out:
                                if (not to or z.get("kind") == (dig(to, "kind") or z.get("kind")) and re.fullmatch(str(dig(to, "name") or ".*"), str(name(z)))) and isinstance(z.get("spec"), M.Map):
                                    z["spec"]["replicas"] = o["value"]; z["spec"].at["replicas"] = gotmpl.Line(getattr(o, "line", 1), at or f0)
        for x in dig(k, "replicas", default=[]) or []:
            for f, z in out:
                if name(z) == dig(x, "name") and isinstance(z.get("spec"), M.Map) and z.get("kind") in WORK:
                    z["spec"]["replicas"] = str(dig(x, "count")); z["spec"].at["replicas"] = gotmpl.Line(getattr(x, "line", 1), f0)
        return out
    known = set(h.files)
    tops = [d for d in here if d not in inner and dig(here[d], "kind") != "Component"]  # a component is an extra that somebody has to ask for
    if any(picked(f) for f in h.files if f.endswith((".yaml", ".yml"))) and not any(picked(d + "/kustomization.yaml") for d in tops): return None, ""  # somebody chose another folder
    want = [d for d in tops if picked(d + "/kustomization.yaml")] or [d for d in tops if re.search(r"(^|/|-)(prod\w*|prd|live)(/|-|$)", d, re.I) and not re.search(r"non-?prod|pre-?prod", d, re.I)] or [d for d in tops if not re.search(r"(^|/|-)(dev|staging|stage|test\w*|local|qa|uat|minikube|kind|ci|e2e|sandbox)(/|-|$)", d, re.I)] or tops
    docs, used, there = [], [], set()
    made = {d: make(d) for d in want}
    apps = {d: {name_of(y) for _, y in got if y.get("kind") in WORK} for d, got in made.items()}
    for d in sorted(want, key=lambda d: (-len(apps[d]), d)):  # overlays that repeat what is already there are other versions of it
        if apps[d] and len(apps[d] & there) < .3 * len(apps[d]): docs += made[d]; used.append(d); there |= apps[d]
    if not docs: return None, ""
    return docs, f"Put together from {', '.join(used[:4])}{f' and {len(used) - 4} more' if len(used) > 4 else ''}, the way kubectl would."


def one_variant(docs, picked, include):
    """Test suites and overlays often hold dozens of complete copies of one system. Drawing them on top of each other would be nonsense."""
    has = defaultdict(set)
    for f, d in docs:
        if dig(d, "kind") in WORK and isinstance(dig(d, "metadata", "name"), str): has[f].add(d["metadata"]["name"])
    mine = set().union(*[has[f] for f in has if picked(f)]) if include else set()
    if len(mine) > 2:  # someone chose a folder: keep it, and only what overlaps with it
        by = defaultdict(set)
        for f in has: by[os.path.dirname(f)] |= has[f]
        ok = {d for d, w in by.items() if len(w & mine) >= .3 * len(w)}
        return [(f, d) for f, d in docs if picked(f) or os.path.dirname(f) in ok], ""
    drop, note = set(), ""
    for folder in {os.path.dirname(f) for f in has}:
        fs = [f for f in has if os.path.dirname(f) == folder]
        n = Counter(w for f in fs for w in has[f])
        if len(fs) > 2 and sum(1 for c in n.values() if c > 2) > .3 * len(n):
            best = max(fs, key=lambda f: (bool(re.search(r"prod|default", f.rsplit("/", 1)[-1], re.I)), len(has[f]), -len(f)))
            drop |= set(fs) - {best}
            note = f"{folder} holds {len(fs)} versions of this system. This one is {best.rsplit('/', 1)[-1]}."
    return [(f, d) for f, d in docs if f not in drop], note


def setups(h, reads=None, include=()):
    """Every way this repo deploys itself, best described first."""
    out, k8s, extra, charts, tf, cfn, comp, build = [], [], [], [], [], [], [], []
    files = [f for f in h.files if not h.SECRET_FILE.search(f) or re.search(r"secrets?\.ya?ml$", f)]
    picked = lambda f: any(f == p or f.startswith(p.rstrip("/") + "/") for p in include)
    for f in files:
        if f.endswith("/Chart.yaml") or f == "Chart.yaml": charts.append(os.path.dirname(f) or ".")
    for f in files:
        low, side = f.lower(), bool(h.SIDE.search(f)) and not picked(f)
        if low.endswith(".tf"): tf.append(f); continue
        if not low.endswith((".yml", ".yaml", ".template")): continue
        chart = next((c for c in charts if f.startswith(c + "/")), None)
        if chart and not picked(f): continue
        if low.endswith(".template"): f, low = f, low
        if side and not re.search(r"(^|/)(docker-)?compose[^/]*$", low) or re.search(r"/(overlays|components|variants)/", "/" + f) and not picked(f): continue
        try:
            if os.path.getsize(h.root / f) > 3_000_000: continue
        except OSError: continue
        t = h.read(h.root, f)
        if re.search(r"^(services|include):", t, re.M) and re.search(r"(^|/)(docker-)?compose[^/]*\.ya?ml$", low):
            d = next((d for d in load(t) if isinstance(d, dict)), None)
            if d and not side: comp.append((f, d))
            elif d: build.append((f, d))
        elif re.search(r"^Resources:", t, re.M) and "AWS::" in t: cfn += [(f, d) for d in load(t) if isinstance(d, dict)]
        elif re.search(r"^\s*(- )?kind:", t, re.M) and "{{" not in t: k8s += [(f, d) for d in load(t) if isinstance(d, dict)]
    kust, how = kustomize(h, picked)
    if kust:
        a = kubernetes(h, kust, "Kubernetes, Kustomize", os.path.commonpath([f for f, d in kust if dig(d, "kind") in WORK]), reads)
        b = kubernetes(h, one_variant(k8s, picked, include)[0], "", "", reads) if k8s else None
        if not b or len(a.wires) >= .6 * len(b.wires) and len(a.nodes) >= .4 * len(b.nodes) and a.score() >= (.3 if re.search(r"(/|-|\b)(prod\w*|prd|live)\b", how) else .9) * b.score():
            a.notes.append(how)
            out.append(a)
            k8s = []
    if k8s:
        k8s, skipped = one_variant(k8s, picked, include)
    if k8s:
        depth = Counter(os.path.dirname(f) for f, d in k8s if dig(d, "kind") in WORK)
        k8s.sort(key=lambda x: (not picked(x[0]), -depth[os.path.dirname(x[0])], x[0]))
        where = os.path.commonpath([f for f, d in k8s if dig(d, "kind") in WORK]) if depth else ""
        out.append(kubernetes(h, k8s, "Kubernetes", where, reads))
        if skipped: out[-1].notes.append(skipped)
    small = []
    for c in charts: helm(h, c)
    charts = [c for c in charts if c not in h.__dict__.get("nested", ())]  # already drawn as part of the chart that includes it
    for c in sorted(charts, key=lambda c: c.count("/")):
        if any(c != o and c.startswith(o + "/") for o in charts): continue
        docs, needs, bad = helm(h, c)
        s = kubernetes(h, docs, "Kubernetes, Helm", c, reads, needs)
        if bad:
            s.partial, s.name = True, s.name + " (partial)"
            s.notes.append(f"Partial: {len(bad)} template{'s' if len(bad) > 1 else ''} could not be read, such as {bad[0].split('/')[-1]}.")
        away = [x["alias"] for x in needs]
        if away: s.notes.append(f"It also installs {', '.join(away)} from charts that aren't in this repo.")
        n = sum(1 for x in s.nodes.values() if x["kind"] == "service")
        if n > 2 or len(charts) == 1 and n: out.append(s)
        elif n: small.append((c, s))
    if len(small) > 1:  # one chart for each service: together they are the system
        up = os.path.commonpath([c for c, _ in small])
        s = Setup(small[0][1].name, up, "pod")
        s.partial = small[0][1].partial
        for c, x in small:
            for k, n in x.nodes.items(): s.nodes.setdefault(k, n)
            s.wires.update(x.wires)
        s.notes = sorted({n for _, x in small for n in x.notes})
        out.append(s)
    elif small: out.append(small[0][1])
    if tf: out += Terraform(h, tf).setups()
    if cfn: out.append(cloudformation(h, cfn))
    for f, d in comp + build:  # one Compose file runs the image, another says how it is built
        for k, v in (dig(d, "services", default={}) or {}).items():
            b = v.get("build") if isinstance(v, dict) else None
            if not b or not getattr(h, "starts", None): continue
            ctx = os.path.normpath(os.path.join(os.path.dirname(f), str(dig(b, "context", default=".") if isinstance(b, dict) else b))).replace(os.sep, "/")
            if ctx.startswith("..") or not (h.root / ctx).is_dir(): continue  # a copy of the file that lives elsewhere
            for n in {str(v.get("image") or ""), k}: h.starts.learn(n, "" if ctx == "." else ctx, str(dig(b, "dockerfile", default="") if isinstance(b, dict) else ""), str(dig(b, "target", default="") if isinstance(b, dict) else ""))
    comp.sort(key=lambda x: (bool(re.search(r"(dev|test|override|build|local|tracing|quick)", x[0].rsplit("/", 1)[-1], re.I)), x[0].count("/"), -(len(dig(x[1], "services", default={}) or {}) + 3 * len(dig(x[1], "include", default=[]) or []))))
    if comp:
        best = max(comp[:4], key=lambda x: (len(dig(x[1], "services", default={}) or {}) + 3 * len(dig(x[1], "include", default=[]) or [])) - 3 * x[0].count("/") - (4 if re.search(r"(dev|test|override|build|local|tracing)", x[0].rsplit("/", 1)[-1], re.I) else 0))
        out.append(compose(h, best[0], best[1], "Docker Compose", reads))
        if len(comp) > 1: out[-1].notes.append(f"{len(comp) - 1} other Compose file{'s' if len(comp) > 2 else ''} in the repo {'are' if len(comp) > 2 else 'is'} not shown.")
    out = [s for s in out if sum(1 for n in s.nodes.values() if n["kind"] != "user") > 1 and (s.wires or any(n.get("run") and n["run"][1] for n in s.nodes.values()))]
    out.sort(key=lambda s: -s.score())
    seen = Counter()
    for s in out:
        seen[s.name] += 1
        if seen[s.name] > 1: s.name += f" ({s.where.split('/')[-1] or seen[s.name]})"
    return out[:6]
