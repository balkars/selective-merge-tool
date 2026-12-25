"""Lays out a wiring picture so it stays readable however big the system is.

Left to right: where requests come in, what handles them, what they are stored in. Wires that go to the same place share one
line, things wired the same way share one box, and what is left out of the overview is counted, never hidden in silence.
"""
import os
import re
from collections import Counter, defaultdict

W, GAP, BUS, LANE = 200, 18, 10, 9
MANY = 26  # wires; above this the overview starts leaving out what can be worked out from the rest


def words(run, word):
    """'4 tasks × 2 CPU'. Only what the files say."""
    c, cpu, gb, gpu, top = run
    word = word or "copy"
    many = lambda n: word if n == 1 else "copies" if word == "copy" else word + ("es" if word.endswith("ss") else "s")
    n = f"{c} to {top} {many(top)}" if top > c else f"{c} {many(c)}"
    size = f" × {cpu:g} CPU" if cpu else f", {memory(gb)}" if gb else ""
    return n + size + (f", {gpu} GPU" if gpu else "")


def memory(gb): return f"{round(gb, 1):g} GB" if gb >= 1 else f"{round(gb * 1024)} MB"


def fact(n, word):
    if n.get("loose") and n.get("run"): return (f"{n['run'][1]:g} CPU each, " if n["run"][1] else "") + "count not set"
    if n.get("run") and (n["run"][0] or n["run"][4]): return words(n["run"], n.get("unit") or word)
    what = " ".join(x for x in (n.get("prod"), n.get("size")) if x and x.lower() not in n["n"].lower())
    if n["kind"] == "gate": what = n.get("port") or ""
    return what or (n.get("on") if n.get("on") != n["n"] else "") or ""


def alike(nodes, wires):
    """Boxes with the same neighbours and the same size become one stack."""
    into, out = defaultdict(set), defaultdict(set)
    for a, b in wires: out[a].add(b); into[b].add(a)
    sets = defaultdict(list)
    for k, n in nodes.items():
        if n["kind"] in ("service", "data"): sets[(n["kind"], frozenset(into[k]), frozenset(out[k]), str(n.get("run")), n.get("size"))].append(k)
    stacks, of = {}, {}
    for ks in sets.values():
        stem = {re.sub(r"[-_](?:zone[-_])?(?:[a-z]|\d+)$", "", nodes[k]["n"]) for k in ks}
        if len(stem) > 1 and len(nodes) <= 20 and len(wires) <= MANY: continue  # in a small system every box has room for its own name
        if len(stem) > 1 and nodes[ks[0]]["kind"] == "data": continue  # Kafka and Postgres are not one thing
        if len(ks) < (2 if len(stem) == 1 else 3) or len(stem) > 1 and not (into[ks[0]] or out[ks[0]]): continue
        names = sorted(nodes[k]["n"] for k in ks)
        pre = re.sub(r"[^-_/ ]*$", "", os.path.commonprefix(names)).strip("-_/ ")
        if len(stem) == 1: pre = next(iter(stem))
        id = "stack/" + ks[0]
        stacks[id] = {"id": id, "n": f"{len(ks)} × {pre}" if len(pre) > 2 else names[0], "more": 0 if len(pre) > 2 else len(ks) - 1, "kind": nodes[ks[0]]["kind"], "of": sorted(ks, key=lambda k: nodes[k]["n"]), "run": nodes[ks[0]].get("run"), "size": nodes[ks[0]].get("size"), "on": nodes[ks[0]].get("on"), "prod": nodes[ks[0]].get("prod"), "unit": nodes[ks[0]].get("unit")}
        for k in ks: of[k] = id
    return stacks, of


def arrange(nodes, wires, word=""):
    """nodes {id: node}, wires {(a, b): wire} -> boxes, lines and what was left out."""
    WORD[0] = word
    once = {k: n for k, n in nodes.items() if n.get("on") in ("Job", "CronJob")}  # they come and go, so they don't belong in the picture of what is up
    off = {k: n for k, n in nodes.items() if n.get("opt") and k not in once}  # there, but not running unless someone asks for it
    if len(off) < len(nodes) - 2: once.update(off)
    aside = len({e for e in wires if e[0] in once or e[1] in once})
    tied = {x for e in wires for x in e if x not in once and (e[0] in once or e[1] in once)}
    nodes, wires = {k: n for k, n in nodes.items() if k not in once}, {e: w for e, w in wires.items() if e[0] not in once and e[1] not in once}
    stacks, of = alike(nodes, wires)
    N = {**{k: n for k, n in nodes.items() if k not in of}, **stacks}
    E = {}
    for (a, b), w in wires.items():
        k = (of.get(a, a), of.get(b, b))
        if k[0] != k[1]: E[k] = min(E.get(k, 9), {"route": 0, "address": 0, "queue": 0, "call": 0}.get(w["kind"], 1))
    total = len(E) + aside
    into, out = defaultdict(set), defaultdict(set)
    for a, b in E: out[a].add(b); into[b].add(a)
    joined = {x for e in E for x in e}
    # things nearly everything uses get a label, not a wire from everywhere
    apps = [k for k, n in N.items() if n["kind"] == "service"]
    shared = {}
    if total > MANY:
        for k in N:
            if len(into[k]) >= max(5, .34 * len(apps)) and sum(1 for (a, b), w in wires.items() if of.get(b, b) == k and w["kind"] != "starts") > 2 and N[k]["kind"] != "gate": shared[k] = len({a for (a, b), w in wires.items() if of.get(b, b) == k and w["kind"] != "starts"})
        keep = {e: v for e, v in E.items() if e[1] not in shared and not (e[0] in shared)}
        left = {x for e in keep for x in e}
        shared = {k: v for k, v in shared.items() if k not in left}
        E = keep
    if total > MANY:
        firm = {x for e, v in E.items() if not v for x in e}
        E = {e: v for e, v in E.items() if not v or not (e[0] in firm and e[1] in firm)}
    # a wire that only repeats a longer route can be left out of a crowded overview
    if len(E) > max(MANY, 1.5 * len(N)):
        nxt = defaultdict(set)
        for a, b in E: nxt[a].add(b)
        for a, b in sorted(E, key=lambda e: -E[e]):
            seen, todo = {a}, [x for x in nxt[a] if x != b]
            while todo:
                x = todo.pop()
                if x in seen: continue
                seen.add(x); todo += nxt[x] - seen
            if b in seen and N[b]["kind"] != "user": nxt[a].discard(b); E.pop((a, b))
    wired = {x for e in E for x in e}
    loose = [k for k in N if k not in wired and k not in shared]
    tied = {of.get(k, k) for k in tied}
    near = [k for k in loose if k in joined or k in tied]
    loose = [k for k in loose if k not in near]
    ids = [k for k in N if k in wired]
    boxes, lines = {}, []
    tall = lambda k: 62 if ((N.get(k) or once[k]).get("run") or [0, 0])[1] else 46
    width = W
    if ids: width, height = flow(ids, N, E, tall, boxes, lines)
    else: height = -40
    rows = [("Used by most of the others, so not wired up here", sorted(shared, key=lambda k: -shared[k])), ("Connected only to those above" if shared else "Connected only to the ones below", near), ("Run once, then stop", [k for k, n in once.items() if n["on"] == "Job"]), ("Run on a schedule", [k for k, n in once.items() if n["on"] == "CronJob"]), ("Off by default", [k for k, n in once.items() if n.get("opt")]), ("No connection found in the files" if joined else "", loose)]
    marks = []
    for title, ks in rows:
        if not ks: continue
        height += 46
        if title: marks.append([0, height, title]); height += 16
        x, h = 0, 0
        for k in ks:
            if x and x + W > max(width, 3 * (W + 24)): x, height, h = 0, height + h + 14, 0
            t = 62 if k in shared else tall(k)
            boxes[k] = [x, height, W, t]
            x += W + 24
            h = max(h, t)
            width = max(width, x - 24)
        height += h
    N = {**N, **once}
    out_boxes = []
    for k, (x, y, w, h) in boxes.items():
        n = N[k]
        q = {"id": k, "n": n["n"], "k": n["kind"], "t": f"+ {n['more']} wired the same" if n.get("more") else fact(n, word) + (" each" if n.get("of") and len(fact(n, word)) < 22 else ""), "b": [round(x), round(y), w, h]}
        if n.get("run") and n["run"][1]: q["run"] = n["run"]
        if n.get("of"): q["of"] = n["of"]
        if k in shared:
            sure = len({a for (a, b), w in wires.items() if of.get(b, b) == k and w["kind"] not in ("starts", "name")})
            q["users"] = f"used by {sure} others" if sure >= .5 * shared[k] else f"named in a config {shared[k]} share"
            q.pop("run", None)
        out_boxes.append(q)
    return {"w": round(width), "h": round(height), "boxes": out_boxes, "lines": lines, "marks": [[round(a), round(b), c] for a, b, c in marks], "shown": len(E), "total": total}


def widest(n):
    """Boxes are as wide as their words, so a long chain still fits on one screen."""
    t = f"+ {n['more']} wired the same" if n.get("more") else fact(n, n.get("word") or WORD[0]) + (" each" if n.get("of") else "")
    return max(76, min(W, 27 + round(7.25 * max(min(24, len(n["n"])), min(25, len(t))))))


WORD = ["copy"]


def flow(ids, N, E, tall, boxes, lines):
    into, out = defaultdict(set), defaultdict(set)
    for a, b in E: out[a].add(b); into[b].add(a)
    first = lambda k: ({"user": 0, "gate": 1}.get(N[k]["kind"], 2), len(into[k]) > 0, -len(out[k]), ids.index(k))
    # loops: a wire back to something still being followed is drawn backwards, and doesn't push anything along
    state, back = {}, set()

    def walk(a):
        state[a] = 1
        for b in sorted(out[a], key=first):
            if state.get(b) == 1: back.add((a, b))
            elif b not in state: walk(b)
        state[a] = 2
    for k in sorted(ids, key=first):
        if k not in state: walk(k)
    F = [e for e in E if e not in back]
    rank, order = {}, sorted(ids, key=first)

    def depth(k, busy=()):
        if k not in rank: rank[k] = 0 if k in busy else max([depth(a, busy + (k,)) + 1 for a, b in F if b == k] or [0])
        return rank[k]
    for k in order: depth(k)
    for k in order:  # something nobody calls sits right before what it calls
        if N[k]["kind"] not in ("user",) and not [1 for a, b in F if b == k] and out[k]: rank[k] = max(0, min(rank[b] for a, b in F if a == k) - 1) if any(a == k for a, b in F) else rank[k]
    end = lambda k: N[k]["kind"] in ("data", "outside") and not [1 for a, b in F if a == k]
    inner = [rank[k] for k in ids if not end(k)] or [0]
    deep = max(inner)
    if deep > 7:  # one column per step reads best; only very long chains are folded
        for k in ids: rank[k] = round(rank[k] * 7 / deep) if not end(k) else rank[k]
        deep = 7
    for k in ids:
        if end(k): rank[k] = deep + 1
    used = sorted(set(rank.values()))
    rank = {k: used.index(v) for k, v in rank.items()}
    n = len(used)
    col = [[k for k in order if rank[k] == c] for c in range(n)]
    big = max(len(c) for c in col)
    # one shared line per target; where it passes a column it takes a thin slot of its own
    fw, bw = defaultdict(list), defaultdict(list)
    for a, b in E: (fw if rank[a] < rank[b] else bw)[b].append(a)
    slots = [list(c) for c in col]
    for t, ss in fw.items():
        for c in range(min(rank[s] for s in ss) + 1, rank[t]): slots[c].append(("f", t, c))
    for t, ss in bw.items():
        for c in range(rank[t] + 1, max(rank[s] for s in ss)): slots[c].append(("b", t, c))
    nets = [[] for _ in range(n)]  # by gutter: (target, 'f' or 'b', left ends, right ends)
    for g in range(n):
        for t, ss in fw.items():
            left = [s for s in ss if rank[s] == g] + ([("f", t, g)] if ("f", t, g) in slots[g] else [])
            if left and rank[t] > g: nets[g].append((t, "f", left, [t if rank[t] == g + 1 else ("f", t, g + 1)]))
        for t, ss in bw.items():
            if rank[t] > g: continue
            right = [s for s in ss if rank[s] == g + 1] + ([("b", t, g + 1)] if g + 1 < n and ("b", t, g + 1) in slots[g + 1] else [])
            same = [s for s in ss if rank[s] == g == rank[t]]
            if right or same: nets[g].append((t, "b", right + same, [t if rank[t] == g else ("b", t, g)]))
    pairs = [[(a, b) if kind == "f" else (b, a) for t, kind, ls, rs in nets[g] for a in ls for b in rs if kind == "f" or a not in col[g]] for g in range(n)]

    def crossings():
        c = 0
        for g in range(n - 1):
            p, q = {x: i for i, x in enumerate(slots[g])}, {x: i for i, x in enumerate(slots[g + 1])}
            e = sorted((p[a], q[b]) for a, b in set(pairs[g]))
            c += sum(1 for i, (a, b) in enumerate(e) for a2, b2 in e[i + 1:] if a2 > a and b2 < b)
        return c
    near = defaultdict(list)
    for g in range(n - 1):
        for a, b in set(pairs[g]): near[(b, g + 1, -1)].append(a); near[(a, g, 1)].append(b)
    best, score = [list(s) for s in slots], crossings()
    for turn in range(24):
        for c in (range(1, n) if turn % 2 == 0 else range(n - 2, -1, -1)):
            side = -1 if turn % 2 == 0 else 1
            at = {x: i / max(1, len(slots[c + side]) - 1) for i, x in enumerate(slots[c + side])}
            here = {x: i / max(1, len(slots[c]) - 1) for i, x in enumerate(slots[c])}
            mean = {x: (lambda v: sum(v) / len(v) if v else here[x])([at[y] for y in near[(x, c, side)]]) for x in slots[c]}
            slots[c].sort(key=lambda x: (mean[x], here[x]))
        s = crossings()
        if s < score: best, score = [list(s) for s in slots], s
    slots = best
    # heights: pull everything towards its neighbours without overlapping
    h = lambda x: tall(x) if isinstance(x, str) else BUS
    gap = lambda a, b: (GAP if isinstance(a, str) and isinstance(b, str) else 9) + (h(a) + h(b)) / 2
    Y = {}
    for s in slots:
        y = 0
        for i, x in enumerate(s):
            y += gap(s[i - 1], x) if i else 0
            Y[x] = y
        for x in s: Y[x] -= y / 2
    for turn in range(16):
        for c in (range(n) if turn % 2 == 0 else range(n - 1, -1, -1)):
            s = slots[c]
            want = []
            for x in s:
                v = [Y[y] for side in ((-1, 1) if turn > 3 else (-1,) if turn % 2 == 0 else (1,)) for y in near[(x, c, side)]]
                want.append(sum(v) / len(v) if v else Y[x])
            off = [0]
            for i in range(1, len(s)): off.append(off[-1] + gap(s[i - 1], s[i]))
            run = []
            for i, x in enumerate(s):
                run.append([want[i] - off[i], 3 if isinstance(x, str) and near[(x, c, -1)] + near[(x, c, 1)] else 1, 1])
                while len(run) > 1 and run[-2][0] > run[-1][0]:
                    b, a = run.pop(), run.pop()
                    run.append([(a[0] * a[1] + b[0] * b[1]) / (a[1] + b[1]), a[1] + b[1], a[2] + b[2]])
            i = 0
            for v, _, m in run:
                for _ in range(m): Y[s[i]] = v + off[i]; i += 1
    for _ in range(3):
        for t, kind, cs in [(t, "f", range(min(rank[s] for s in ss) + 1, rank[t])) for t, ss in fw.items()] + [(t, "b", range(rank[t] + 1, max(rank[s] for s in ss))) for t, ss in bw.items()]:
            chain, lo, hi = [(kind, t, c) for c in cs], -9e9, 9e9
            if not chain: continue
            for x in chain:
                s = slots[x[2]]
                i = s.index(x)
                if i: lo = max(lo, Y[s[i - 1]] + gap(s[i - 1], x))
                if i + 1 < len(s): hi = min(hi, Y[s[i + 1]] - gap(x, s[i + 1]))
            if lo > hi: continue
            goal = Y[t] + (12 if kind == "b" else 0)
            ends = [Y[s] for s in (fw if kind == "f" else bw)[t]]
            goal = goal if lo <= goal <= hi else next((y for y in ends if lo <= y <= hi), sum(Y[x] for x in chain) / len(chain))
            for x in chain: Y[x] = min(hi, max(lo, goal))
    low = min(Y[x] - h(x) / 2 for x in Y)
    for x in Y: Y[x] = round(Y[x] - low)
    # vertical lanes between the columns
    wide = [max(widest(N[k]) for k in c) if c else 60 for c in col]
    x, X, lane = 0, [], [{} for _ in range(n)]
    entry = {}
    for g in range(n):
        X.append(x)
        ns = nets[g]
        yl = lambda t, kind, e, target: Y[e] + (0 if not isinstance(e, str) or (kind == "f") != (False) else 12)
        ends = []
        for t, kind, a, b in ns:
            ya = [Y[e] + (12 if kind == "b" and isinstance(e, str) and rank[e] != g else 0) for e in a]
            yb = [Y[e] + (12 if kind == "b" and isinstance(e, str) else 0) for e in b]
            ends.append([t, kind, a, b, ya, yb])

        def cost(o):
            c, pos = 0, {i: k for k, i in enumerate(o)}
            reach = {}
            for i, (t, kind, a, b, ya, yb) in enumerate(ends):
                ls = zip(a, ya) if kind == "f" else [(e, y) for e, y in zip(a, ya) if isinstance(e, str) and rank[e] == g] + list(zip(b, yb))
                rs = list(zip(b, yb)) if kind == "f" else [(e, y) for e, y in zip(a, ya) if not (isinstance(e, str) and rank[e] == g)]
                for e, y in ls: reach[(e, y)] = max(reach.get((e, y), -1), pos[i])
                for e, y in rs:
                    for j, q in enumerate(ends):
                        if pos[j] > pos[i] and min(q[4] + q[5]) < y < max(q[4] + q[5]): c += 1
            for (e, y), far in reach.items():
                for j, q in enumerate(ends):
                    if pos[j] < far and min(q[4] + q[5]) < y < max(q[4] + q[5]) and not (e in q[2] and y in q[4]): c += 1
                for i, q in enumerate(ends):
                    if q[1] == "f" and e not in q[2] and abs(q[5][0] - y) < 6 and pos[i] < far: c += 4
            return c
        o = sorted(range(len(ends)), key=lambda i: (ends[i][1] == "b", -abs(ends[i][5][0] - sum(ends[i][4]) / len(ends[i][4]))))
        c0 = cost(o) if len(o) > 1 else 0
        for _ in range(3 if len(o) < 26 else 1):
            moved = False
            for i in range(len(o)):
                for j in range(i + 1, len(o)):
                    p = list(o); p[i], p[j] = p[j], p[i]
                    c1 = cost(p)
                    if c1 < c0: o, c0, moved = p, c1, True
            if not moved: break
        pad = 20
        for k, i in enumerate(o): lane[g][(ends[i][0], ends[i][1])] = x + wide[g] + pad + k * LANE
        # two different lines must never lie on top of each other
        for t, kind, a, b, ya, yb in ends:
            if kind != "f": continue
            busy = [Y[e] for q in ends if q[0] != t for e in q[2] if (q[1] == "f" or isinstance(e, str) and rank[e] == g) and lane[g][(q[0], q[1])] > lane[g][(t, kind)]]
            level = [y - yb[0] for y in ya if abs(y - yb[0]) < 8]  # nearly level with a caller: make it exactly level
            entry[(t, g)] = yb[0] + next((d for d in (*level, 0, 8, -8, 14, -14) if all(abs(yb[0] + d - y) > 5 for y in busy)), 0) if isinstance(b[0], str) else yb[0]
        x += wide[g] + pad * 2 + max(0, len(o) - 1) * LANE + 6
    width = X[-1] + wide[-1] + (40 + len(nets[-1]) * LANE if nets[-1] else 0)
    for c in range(n):
        for k in col[c]: boxes[k] = [X[c], Y[k] - tall(k) / 2, wide[c], tall(k)]
    for (a, b), weak in E.items():
        pts = []
        if rank[a] < rank[b]:
            y = Y[a]
            pts.append((X[rank[a]] + wide[rank[a]], y))
            for g in range(rank[a], rank[b]):
                lx = lane[g][(b, "f")]
                y2 = entry[(b, g)] if g + 1 == rank[b] else Y[("f", b, g + 1)]
                pts += [(lx, y), (lx, y2)]
                y = y2
            pts.append((X[rank[b]], y))
        else:
            if rank[a] == rank[b]:
                lx = lane[rank[b]][(b, "b")]
                pts = [(X[rank[a]] + wide[rank[a]], Y[a]), (lx, Y[a]), (lx, Y[b] + 12), (X[rank[b]] + wide[rank[b]], Y[b] + 12)]
            else:
                y = Y[a] + 12
                pts.append((X[rank[a]], y))
                for g in range(rank[a] - 1, rank[b] - 1, -1):
                    lx = lane[g][(b, "b")]
                    y2 = Y[b] + 12 if g == rank[b] else Y[("b", b, g)]
                    pts += [(lx, y), (lx, y2)]
                    y = y2
                pts.append((X[rank[b]] + wide[rank[b]], y))
        clean = [pts[0]]
        for i, q in enumerate(pts[1:], 1):
            if q == clean[-1]: continue
            if len(clean) > 1 and (clean[-2][0] == clean[-1][0] == q[0] or clean[-2][1] == clean[-1][1] == q[1]): clean[-1] = q
            else: clean.append(q)
        lines.append([a, b, weak, [round(v) for q in clean for v in q]])
    return width, max(Y[k] + tall(k) / 2 for k in ids)
