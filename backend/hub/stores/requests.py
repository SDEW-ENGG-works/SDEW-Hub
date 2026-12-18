"""Stores > From Production: what the shop floor will come to collect (Dinesh, 18-Dec-2026).

When the planner assigns a task on Production > Shop floor, Stores gets a request: the main part, how many, the child
parts (the counts typed on the task) and the raw material for them from the BOM (bar / tube by cut length, kg per
piece). Nothing leaves stores on its own: stock goes down only when the stores manager saves a Given out entry
(to whom, date, time) against the request when the person comes to collect. Each such entry is an ordinary OUT entry
in st_moves (it shows in the register and can be changed or removed as before), linked to its request line by
st_moves.req_line, so the request shows what was given and what is still to give:
  Waiting            nothing given yet
  Partly collected   some given
  Collected          every line given in full, or the stores manager marked it collected (e.g. a substitute given,
                     or the child parts were given instead of their raw material)
  Cancelled          Production removed the task (entries already given stay as they are)
Tables st_req (one per Production task) and st_req_lines.
"""
import json
from collections import OrderedDict, defaultdict
from datetime import datetime

from . import files as F
from . import service as S

_TABLES = [
    """CREATE TABLE IF NOT EXISTS st_req(
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, main TEXT, main_name TEXT, plant TEXT,
        assigned_date TEXT, due_date TEXT, due_time TEXT, production_count REAL, stock_count REAL, note TEXT,
        status TEXT DEFAULT 'open', closed_by TEXT, closed_at TEXT, close_note TEXT, created_by TEXT, created_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_st_req_task ON st_req(task_id)",
    """CREATE TABLE IF NOT EXISTS st_req_lines(
        id INTEGER PRIMARY KEY AUTOINCREMENT, req_id INTEGER, kind TEXT, item TEXT, item_key TEXT, name TEXT,
        nos REAL, kgs REAL, mtrs REAL, detail TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_st_req_lines ON st_req_lines(req_id)",
]
_ready = False
UNITS = S.UNITS


def _db():
    global _ready
    con = S._db()
    if not _ready:
        for sql in _TABLES:
            con.execute(sql)
        cols = [r[1] for r in con.execute("PRAGMA table_info(st_moves)").fetchall()]
        if "req_line" not in cols:
            try:
                con.execute("ALTER TABLE st_moves ADD COLUMN req_line INTEGER")
            except Exception as e:  # noqa: BLE001 - the website and the PC may add it at the same moment
                if "duplicate column" not in str(e).lower():
                    raise
        con.commit()
        _ready = True
    return con


def _r3(v):
    return round(v, 3) if v else None


# ------------------------------------------------------------------ made by Production
def _raw_material(con, main, children, assemblies):
    """[(rm_name, kgs, mtrs, detail)] for the child parts given (code -> pieces) and the main part's own pipe sections
    (assemblies x qty), from the BOM and the cutting details, as the Schedule report works them out."""
    bom = [dict(r) for r in con.execute("SELECT * FROM st_bom").fetchall() if F.norm(r["main"]) == F.norm(main)]
    if not bom:
        return []
    cuts = defaultdict(list)
    for c in con.execute("SELECT code, rm_name, rm_kind, cut_mm FROM st_cut").fetchall():
        cuts[c["code"]].append(dict(c))
    cut1 = {c: v[0] for c, v in cuts.items() if len({(x["rm_name"], x["cut_mm"]) for x in v}) == 1}
    kgm = {r["name"]: r["kg_per_m"] for r in con.execute("SELECT name, kg_per_m FROM st_rm").fetchall()}
    out = OrderedDict()
    for b in bom:
        if b["kind"] == "BOUGHT":
            continue
        if b["kind"] == "OWN" or not b["code"]:
            pieces = assemblies * (b["per_main"] or 1)
        else:
            pieces = children.get(F.norm(b["code"]), 0)
        if not pieces:
            continue
        rm_name, rm_kind, cut, kgpp = b["rm_name"], b["rm_kind"], b["cut_mm"], b["kg_pp"]
        cd = cut1.get(F.norm(b["code"])) if b["code"] else None
        if cd and cd["rm_name"]:
            rm_name, rm_kind = cd["rm_name"], cd["rm_kind"]
            if cd["cut_mm"]:
                cut, kgpp = cd["cut_mm"], None
        if not rm_name or rm_kind in ("part", "unknown", None):
            continue
        o = out.setdefault(rm_name, dict(kgs=0.0, mtrs=0.0, kg_ok=True, parts=[]))
        if rm_kind in F.LONG_STOCK and cut:
            o["mtrs"] += pieces * cut / 1000
        k = kgpp or (cut / 1000 * kgm[rm_name] if cut and kgm.get(rm_name) else None)
        if k:
            o["kgs"] += pieces * k
        else:
            o["kg_ok"] = False
        o["parts"].append(f"{b['code'] or 'own section'} {pieces:g} pcs" + (f" x {cut:g} mm" if cut else ""))
    res = []
    for n, o in out.items():
        # asked in one unit, as stores keeps it: kg where the kg of every piece is known, else metres
        kgs = _r3(o["kgs"]) if o["kg_ok"] and o["kgs"] else None
        mtrs = _r3(o["mtrs"]) if not kgs else None
        detail = "for " + "; ".join(o["parts"])
        if kgs and o["mtrs"]:
            detail += f" = {o['mtrs']:.2f} m"
        if not o["kg_ok"]:
            detail += " (kg not known for all)"
        res.append((n, kgs, mtrs, detail[:500]))
    return res


def from_task(t, items, user=None):
    """A Production task was assigned: Stores gets the request. Never raises (the task is saved already)."""
    try:
        con = _db()
        if con.execute("SELECT 1 FROM st_req WHERE task_id=?", (t["id"],)).fetchone():
            return None
        assemblies = (t.get("production_count") or 0) + (t.get("stock_count") or 0)
        children = OrderedDict()
        for it in items:
            # (id, task_id, child_key, part, name, per_main, production_count, stock_count, stock_remaining)
            n = (it[6] or 0) + (it[7] or 0)
            if n > 0:
                c = children.setdefault(it[2], dict(part=it[3], name=it[4], nos=0))
                c["nos"] += n
        now = S._now()
        cur = con.execute("INSERT INTO st_req(task_id, main, main_name, plant, assigned_date, due_date, due_time, "
                          "production_count, stock_count, note, status, created_by, created_at) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?,'open',?,?)",
                          (t["id"], t["part"], t.get("name"), t.get("plant"), t.get("assigned_date"), t.get("due_date"),
                           t.get("due_time"), t.get("production_count") or 0, t.get("stock_count") or 0, t.get("note"),
                           user or S._user(), now))
        rid = cur.lastrowid
        lines = []
        for k, c in children.items():
            item = f"{c['part']} {c['name']}".strip() if c["name"] and F.norm(c["name"]) != F.norm(c["part"]) else c["part"]
            lines.append((rid, "CHILD", item[:300], F.item_key(item) or k, c["name"], c["nos"], None, None, None))
        if not children and assemblies:
            lines.append((rid, "MAIN", t["part"], F.item_key(t["part"]), t.get("name"), assemblies, None, None,
                          "no child parts in the BOM"))
        for name, kgs, mtrs, detail in _raw_material(con, t["part"], {k: c["nos"] for k, c in children.items()}, assemblies):
            lines.append((rid, "RM", name, F.item_key(name), name, None, kgs, mtrs, detail))
        con.executemany("INSERT INTO st_req_lines(req_id, kind, item, item_key, name, nos, kgs, mtrs, detail) "
                        "VALUES(?,?,?,?,?,?,?,?,?)", lines)
        con.commit()
        S.log("stores", "Request from Production",
              f"#{rid} {t.get('plant') or ''} {t['part']}: {assemblies:g} assemblies, {len(lines)} lines", commit=False)
        con.commit()
        return rid
    except Exception:  # noqa: BLE001 - a Stores problem must never stop the shop floor
        import traceback
        traceback.print_exc()
        return None


def task_removed(task_id):
    """Production removed the task: its open request is cancelled (what was given stays)."""
    try:
        con = _db()
        r = con.execute("SELECT id FROM st_req WHERE task_id=? AND status='open'", (task_id,)).fetchone()
        if r:
            con.execute("UPDATE st_req SET status='cancelled', closed_by=?, closed_at=?, close_note=? WHERE id=?",
                        (S._user(), S._now(), "Production removed the task", r["id"]))
            con.commit()
            S.log("stores", "Request cancelled", f"#{r['id']}: Production removed the task", commit=False)
            con.commit()
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()


# ------------------------------------------------------------------ what was given
def _given(con, line_ids):
    out = defaultdict(lambda: dict(nos=0.0, kgs=0.0, mtrs=0.0, moves=[]))
    ids = list(line_ids)
    for i in range(0, len(ids), 300):
        part = ids[i:i + 300]
        for m in con.execute(f"SELECT * FROM st_moves WHERE removed=0 AND kind='OUT' AND req_line IN "
                             f"({','.join('?' * len(part))}) ORDER BY mdate, mtime, id", tuple(part)).fetchall():
            g = out[m["req_line"]]
            for u in UNITS:
                g[u] += m[u] or 0
            g["moves"].append(dict(id=m["id"], mdate=m["mdate"], mtime=m["mtime"], party=m["party"], item=m["item"],
                                   nos=m["nos"], kgs=m["kgs"], mtrs=m["mtrs"]))
    return out


def _line_state(ln, g):
    want = [u for u in UNITS if ln[u]]
    got = any(g[u] for u in UNITS)
    if not want:
        return "given" if got else "info"
    if all(g[u] >= ln[u] * 0.999 for u in want):
        return "given"
    return "partly" if got else "waiting"


def _state(r, lines):
    if r["status"] == "cancelled":
        return "cancelled"
    if r["status"] == "closed":
        return "collected"
    st = [ln["state"] for ln in lines if ln["state"] != "info"]
    if st and all(s == "given" for s in st):
        return "collected"
    return "partly" if any(s in ("given", "partly") for s in st) else "waiting"


STATE_TEXT = dict(waiting="Waiting", partly="Partly collected", collected="Collected", cancelled="Cancelled")


def _decorate(con, reqs):
    if not reqs:
        return []
    ids = [r["id"] for r in reqs]
    lines = defaultdict(list)
    for i in range(0, len(ids), 300):
        part = ids[i:i + 300]
        for ln in con.execute(f"SELECT * FROM st_req_lines WHERE req_id IN ({','.join('?' * len(part))}) ORDER BY id",
                              tuple(part)).fetchall():
            lines[ln["req_id"]].append(dict(ln))
    given = _given(con, [ln["id"] for v in lines.values() for ln in v])
    keys = list({ln["item_key"] for v in lines.values() for ln in v if ln["item_key"]})
    stock = S.stock_map(keys) if keys else {}
    for r in reqs:
        ls = lines.get(r["id"], [])
        for ln in ls:
            g = given[ln["id"]]
            ln["given"] = {u: _r3(g[u]) for u in UNITS}
            ln["moves"] = g["moves"]
            ln["state"] = _line_state(ln, g)
            ln["to_give"] = {u: (_r3(max(ln[u] - g[u], 0)) if ln[u] else None) for u in UNITS}
            ln["in_stores"] = stock.get(ln["item_key"])
        r["lines"] = ls
        r["state"] = _state(r, ls)
        r["state_text"] = STATE_TEXT[r["state"]]
    return reqs


def requests(show="open", q=""):
    """show: open (waiting or partly collected), done (collected / cancelled), all."""
    con = _db()
    where, args = [], []
    if show in ("open", "done"):
        where.append("status='open'" if show == "open" else "1=1")
    if q:
        where.append("(main LIKE ? OR main_name LIKE ? OR plant LIKE ? OR id IN (SELECT req_id FROM st_req_lines "
                     "WHERE item LIKE ? OR name LIKE ?))")
        args += [f"%{q}%"] * 5
    rs = [dict(r) for r in con.execute(f"SELECT * FROM st_req {'WHERE ' + ' AND '.join(where) if where else ''} "
                                       "ORDER BY id DESC LIMIT 300", tuple(args)).fetchall()]
    rs = _decorate(con, rs)
    if show == "open":
        rs = [r for r in rs if r["state"] in ("waiting", "partly")]
    elif show == "done":
        rs = [r for r in rs if r["state"] in ("collected", "cancelled")]
    return dict(requests=rs, open=open_count(con))


def open_count(con=None):
    con = con or _db()
    rs = [dict(r) for r in con.execute("SELECT * FROM st_req WHERE status='open'").fetchall()]
    return sum(1 for r in _decorate(con, rs) if r["state"] in ("waiting", "partly"))


def one(rid):
    con = _db()
    r = con.execute("SELECT * FROM st_req WHERE id=?", (rid,)).fetchone()
    if not r:
        raise LookupError("Request not found")
    return _decorate(con, [dict(r)])[0]


def for_tasks(task_ids):
    """{task id: (request id, state text)} for Production's shop-floor cards."""
    if not task_ids:
        return {}
    con = _db()
    out = {}
    ids = list(task_ids)
    for i in range(0, len(ids), 300):
        part = ids[i:i + 300]
        rs = [dict(r) for r in con.execute(f"SELECT * FROM st_req WHERE task_id IN ({','.join('?' * len(part))})",
                                           tuple(part)).fetchall()]
        for r in _decorate(con, rs):
            out[r["task_id"]] = dict(id=r["id"], state=r["state"], text=STATE_TEXT[r["state"]])
    return out


# ------------------------------------------------------------------ the stores manager
def give(rid, b):
    """{party, mdate, mtime, dept, note, lines: [{line_id, nos, kgs, mtrs}]}: Given out entries against the request,
    one per line with a quantity. Checked all together first (enough in stores), then saved."""
    r = one(rid)
    if r["state"] == "cancelled":
        raise ValueError("Production removed this task; give out on Daily entry if it is still needed")
    by_id = {ln["id"]: ln for ln in r["lines"]}
    todo = []
    for x in b.get("lines") or []:
        ln = by_id.get(int(x.get("line_id") or 0))
        if not ln:
            raise LookupError("Line not found on this request")
        body = dict(item=ln["item"], party=b.get("party"), mdate=b.get("mdate"), mtime=b.get("mtime"),
                    dept=b.get("dept"), ref=f"Production request #{rid}", note=b.get("note"),
                    **{u: x.get(u) for u in UNITS})
        if not any(S._num(x.get(u), u.title()) for u in UNITS):
            continue
        todo.append((ln, S._move_values(body, "OUT")))
    if not todo:
        raise ValueError("Type how many to give on at least one line")
    need = defaultdict(lambda: dict(nos=0.0, kgs=0.0, mtrs=0.0))
    for ln, v in todo:
        for u in UNITS:
            need[v["item_key"]][u] -= v[u] or 0
    for key, ch in need.items():
        S._not_below_zero(key, ch, f"Not enough in stores ({next(v['item'] for _, v in todo if v['item_key'] == key)})")
    con = _db()
    for ln, v in todo:
        con.execute("INSERT INTO st_moves(kind, mdate, mtime, item, item_key, nos, kgs, mtrs, party, dept, ref, note, "
                    "created_by, created_at, req_line) VALUES('OUT',?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (v["mdate"], v["mtime"], v["item"], v["item_key"], v["nos"], v["kgs"], v["mtrs"], v["party"],
                     v["dept"], v["ref"], v["note"], S._user(), S._now(), ln["id"]))
        S._master_add(con, v["item"], v["item_key"], "OUT entry")
    con.commit()
    S.log("stores", "Given out", f"request #{rid} {r['main']}: {len(todo)} line(s) to {todo[0][1]['party']}")
    return one(rid)


def close(rid, b):
    """Mark collected (with a note) or open again."""
    r = one(rid)
    if r["status"] == "cancelled":
        raise ValueError("Production removed this task")
    reopen = bool(b.get("reopen"))
    con = _db()
    if reopen:
        con.execute("UPDATE st_req SET status='open', closed_by=NULL, closed_at=NULL, close_note=NULL WHERE id=?", (rid,))
    else:
        con.execute("UPDATE st_req SET status='closed', closed_by=?, closed_at=?, close_note=? WHERE id=?",
                    (S._user(), S._now(), F.txt(b.get("note"))[:300] or None, rid))
    con.commit()
    S.log("stores", "Request opened again" if reopen else "Request marked collected", f"#{rid} {r['main']}")
    return one(rid)
