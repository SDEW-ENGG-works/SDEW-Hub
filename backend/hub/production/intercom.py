"""Shop floor (the Intercom, rebuilt inside the Production app, 17 Dec 2026).

As in SDEW's Intercom (intercom-tivor): every main part has a flow colour -
  normal  Production -> Painting -> Dispatch
  blue    Production -> Dispatch
  yellow  Painting -> Dispatch
The planner picks a date and a main part, types the child-part counts (for production and / or for stock); the
assemblies follow from the BOM (the least of count / qty per assembly, all child parts needed); due date and time per
stage; assign. The Production, Painting and Dispatch boards tick tasks (or single child parts) done; a task overdue for
its stage shows as pending. Made-for-stock tasks wait on the Stock board until pushed to production, to the same or
another assembly; 'what can be built' suggests the assemblies the child parts in stock make.

Parts: the Stores app's BOM (st_bom, read only: main parts, child parts and qty per assembly) plus main parts added
here; flow colours from Intercom's DBR PART DETAILES (data\\production_seed\\intercom_flow.json), changeable here.
Dinesh, 17 Dec: no link to Stores stock (nothing is shown or taken out); 18 Dec: an assigned task becomes a request
in Stores > From Production (what will be collected), and the card shows Waiting / Partly collected / Collected - stock
still goes down only by the stores manager's Given out entry; the month's SDEW schedule (or TAFE's) is shown
beside the parts: schedule, assigned, done, balance. Own tables pr_ic_*; nothing else in the hub is changed.
"""
import json
import math
import uuid
from collections import OrderedDict, defaultdict
from datetime import date, datetime

from ..stores import files as SF
from . import service as S

COLORS = ("normal", "blue", "yellow")
FLOW = {"normal": "Production → Painting → Dispatch", "blue": "Production → Dispatch", "yellow": "Painting → Dispatch"}
SEED_DIR_NAME = "production_seed"

_TABLES = [
    """CREATE TABLE IF NOT EXISTS pr_ic_flow(
        part_key TEXT PRIMARY KEY, part TEXT, color TEXT, source TEXT, updated_by TEXT, updated_at TEXT, name TEXT)""",
    """CREATE TABLE IF NOT EXISTS pr_ic_main(
        part_key TEXT PRIMARY KEY, part TEXT, name TEXT, source TEXT, created_by TEXT, created_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS pr_ic_child(
        id INTEGER PRIMARY KEY AUTOINCREMENT, main_key TEXT, seq INTEGER, part TEXT, part_key TEXT, name TEXT,
        qty REAL)""",
    "CREATE INDEX IF NOT EXISTS ix_pr_ic_child ON pr_ic_child(main_key)",
    """CREATE TABLE IF NOT EXISTS pr_ic_names(part_key TEXT PRIMARY KEY, name TEXT, updated_by TEXT, updated_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS pr_ic_tasks(
        id TEXT PRIMARY KEY, main_key TEXT, part TEXT, name TEXT, plant TEXT, assigned_date TEXT,
        due_date TEXT, due_time TEXT, painting_due_date TEXT, painting_due_time TEXT, dispatch_due_date TEXT,
        dispatch_due_time TEXT, production_count REAL DEFAULT 0, stock_count REAL DEFAULT 0,
        stock_remaining REAL DEFAULT 0, color TEXT, status TEXT, production_ticked INTEGER DEFAULT 0,
        painting_ticked INTEGER DEFAULT 0, dispatch_ticked INTEGER DEFAULT 0, production_at TEXT, production_by TEXT,
        painting_at TEXT, painting_by TEXT, dispatch_at TEXT, dispatch_by TEXT, from_task TEXT, note TEXT,
        created_by TEXT, created_at TEXT, removed INTEGER DEFAULT 0, removed_by TEXT, removed_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_pr_ic_tasks_date ON pr_ic_tasks(assigned_date)",
    "CREATE INDEX IF NOT EXISTS ix_pr_ic_tasks_status ON pr_ic_tasks(status)",
    """CREATE TABLE IF NOT EXISTS pr_ic_items(
        id TEXT PRIMARY KEY, task_id TEXT, child_key TEXT, part TEXT, name TEXT, per_main REAL,
        production_count REAL DEFAULT 0, stock_count REAL DEFAULT 0, stock_remaining REAL DEFAULT 0,
        production_ticked INTEGER DEFAULT 0, painting_ticked INTEGER DEFAULT 0)""",
    "CREATE INDEX IF NOT EXISTS ix_pr_ic_items ON pr_ic_items(task_id)",
]
_ready = False


def _db():
    global _ready
    con = S._db()
    if not _ready:
        for sql in _TABLES:
            con.execute(sql)
        con.commit()
        if "name" not in [r[1] for r in con.execute("PRAGMA table_info(pr_ic_flow)").fetchall()]:
            try:
                con.execute("ALTER TABLE pr_ic_flow ADD COLUMN name TEXT")
                con.commit()
            except Exception as e:  # noqa: BLE001
                if "duplicate column" not in str(e).lower():
                    raise
        _ready = True
        try:
            _seed(con)
        except Exception:  # noqa: BLE001 - a bad seed file must never stop the app
            import traceback
            traceback.print_exc()
    return con


def _q(sql, args=()):
    _db()
    return S._q(sql, args)


def _one(sql, args=()):
    _db()
    return S._one(sql, args)


def _today():
    return date.today().isoformat()


def _day(v, label="Date", required=False):
    v = (v or "").strip()[:10]
    if not v:
        if required:
            raise ValueError(f"{label}: choose a date")
        return ""
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be yyyy-mm-dd")


def _count(v, label):
    if v in (None, ""):
        return 0.0
    try:
        n = float(str(v).replace(",", ""))
    except ValueError:
        raise ValueError(f"{label} must be a number")
    if n < 0 or n != int(n):
        raise ValueError(f"{label} must be a whole number, 0 or more")
    return n


# ------------------------------------------------------------------ flow colours from Intercom (seed, once)
def _seed(con):
    """intercom_flow.json (data\\production_seed\\ on the SDEW PC, else the copy in the database): {mains: [{part, name, color}], children: [[main, child part, child name]]}
    from Intercom's DBR PART DETAILES. Loaded when it is new or changed; colours set here on the screen are kept."""
    from ..stores import seeds
    h = seeds.current_hash(con, "intercom_flow.json")     # the PC folder, else the copy in the database
    if not h:
        return
    r = con.execute("SELECT value FROM settings WHERE key='production.seeded.intercom'").fetchone()
    if r and (json.loads(r[0]) or {}).get("hash") == h:
        return
    d, h = seeds.load(con, "intercom_flow.json")
    if not d:
        return
    bom = {x["main"] for x in S._q("SELECT DISTINCT main FROM st_bom")} if _has_bom() else set()
    now = S._now()
    n = 0
    for m in d.get("mains", []):
        k = SF.norm(m.get("part"))
        if not k:
            continue
        color = m.get("color") if m.get("color") in COLORS else "normal"
        con.execute("INSERT INTO pr_ic_flow(part_key, part, color, source, updated_by, updated_at, name) VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(part_key) DO UPDATE SET name=excluded.name, "
                    "color=CASE WHEN pr_ic_flow.source='Intercom' THEN excluded.color ELSE pr_ic_flow.color END",
                    (k, m.get("part"), color, "Intercom", "", now, SF.txt(m.get("name")) or None))
        if not S._match(k, bom) and not con.execute("SELECT 1 FROM pr_ic_main WHERE part_key=?", (k,)).fetchone():
            # an Intercom main part the BOM does not have: keep it with Intercom's child list (1 per assembly)
            con.execute("INSERT INTO pr_ic_main(part_key, part, name, source, created_by, created_at) VALUES(?,?,?,?,?,?)",
                        (k, m.get("part"), m.get("name"), "Intercom", "", now))
            kids = [c for c in d.get("children", []) if SF.norm(c[0]) == k and (c[1] or c[2])]
            con.executemany("INSERT INTO pr_ic_child(main_key, seq, part, part_key, name, qty) VALUES(?,?,?,?,?,?)",
                            [(k, i + 1, SF.txt(c[1]), SF.norm(c[1]), SF.txt(c[2]) or SF.txt(c[1]), 1)
                             for i, c in enumerate(kids)])
        n += 1
    con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("production.seeded.intercom", json.dumps(dict(hash=h, at=now, mains=n))))
    con.commit()
    S.log("production", "Intercom flow colours loaded", f"{n} main parts")


def _has_bom():
    try:
        S._q("SELECT 1 FROM st_bom LIMIT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ parts: Stores BOM + parts added here
def _parts():
    """OrderedDict main key -> {part, name, color, children: [{key, part, name, qty}], source}."""
    _db()
    fl = S._q("SELECT part_key, color, name FROM pr_ic_flow")
    flows = {r["part_key"]: r["color"] for r in fl}
    names = {r["part_key"]: r["name"] for r in fl if r["name"]}
    for r in S._q("SELECT part_key, MAX(descr) d FROM pr_tafe_lines WHERE descr IS NOT NULL AND descr!='' GROUP BY part_key"):
        names.setdefault(r["part_key"], r["d"])
    edited = {r["part_key"]: r["name"] for r in S._q("SELECT part_key, name FROM pr_ic_names")}
    out = OrderedDict()
    if _has_bom():
        for r in S._q("SELECT main, main_name, kind, code, name, per_main FROM st_bom ORDER BY main, line_no"):
            m = out.setdefault(r["main"], dict(key=r["main"], part=r["main"], name=r["main_name"], children=OrderedDict(),
                                               source="BOM"))
            m["name"] = m["name"] or r["main_name"]
            if not r["code"]:
                continue        # the main part's own pipe section: raw material, not a child part
            ck = SF.norm(r["code"])
            if not ck:
                continue
            c = m["children"].get(ck)
            if c:
                c["qty"] += r["per_main"] or 1
            else:
                m["children"][ck] = dict(key=ck, part=r["code"], name=r["name"], qty=r["per_main"] or 1,
                                         bought_out=r["kind"] == "BOUGHT")
    for r in S._q("SELECT * FROM pr_ic_main ORDER BY part_key"):
        m = out.setdefault(r["part_key"], dict(key=r["part_key"], part=r["part"], name=r["name"], children=OrderedDict(),
                                               source=r["source"] or "Added"))
        for c in S._q("SELECT * FROM pr_ic_child WHERE main_key=? ORDER BY seq", (r["part_key"],)):
            m["children"].setdefault(c["part_key"] or f"#{c['id']}", dict(key=c["part_key"] or f"#{c['id']}", part=c["part"],
                                                                         name=c["name"], qty=c["qty"] or 1, bought_out=False))
    for k, m in out.items():
        fk = k if k in flows else S._match(k, set(flows))
        m["color"] = flows.get(fk, "normal") if fk else "normal"
        m["name"] = edited.get(k) or m["name"] or names.get(k) or (names.get(fk) if fk else None)
        m["children"] = list(m["children"].values())
    return out


def parts(q=None):
    ps = _parts()
    qn = SF.norm(q) if q else ""
    qt = (q or "").strip().lower()
    out = []
    for m in ps.values():
        if q and qn not in m["key"] and qt not in (m["name"] or "").lower():
            continue
        out.append(dict(m, flow=FLOW[m["color"]]))
    counts = defaultdict(int)
    for m in ps.values():
        counts[m["color"]] += 1
    return dict(parts=out, colors=dict(counts), flows=FLOW)


def set_part(key, b):
    ps = _parts()
    k = SF.norm(key)
    if k not in ps:
        raise LookupError("Main part not found")
    con = _db()
    if "color" in b:
        color = b.get("color")
        if color not in COLORS:
            raise ValueError("Flow colour must be normal, blue or yellow")
        con.execute("INSERT INTO pr_ic_flow(part_key, part, color, source, updated_by, updated_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(part_key) DO UPDATE SET color=excluded.color, source=excluded.source, "
                    "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                    (k, ps[k]["part"], color, "Production app", S._user(), S._now()))
    if b.get("name"):
        con.execute("INSERT INTO pr_ic_names(part_key, name, updated_by, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(part_key) DO UPDATE SET name=excluded.name, updated_by=excluded.updated_by, "
                    "updated_at=excluded.updated_at", (k, SF.txt(b["name"])[:200], S._user(), S._now()))
    con.commit()
    S.log("production", "Shop floor part changed", f"{ps[k]['part']}: {b.get('color') or ''} {b.get('name') or ''}".strip())
    p = _parts()[k]
    return dict(p, flow=FLOW[p["color"]])


def add_part(b):
    part = SF.txt(b.get("part"))
    name = SF.txt(b.get("name"))
    if not part or not name:
        raise ValueError("Type the main part number and name")
    k = SF.norm(part)
    if k in _parts():
        raise ValueError(f"{part} is already in the parts list")
    color = b.get("color") or "normal"
    if color not in COLORS:
        raise ValueError("Flow colour must be normal, blue or yellow")
    kids = []
    for i, c in enumerate(b.get("children") or []):
        cn, cp = SF.txt(c.get("name")), SF.txt(c.get("part"))
        if not cn and not cp:
            continue
        kids.append((k, i + 1, cp or f"{part}-C{i + 1}", SF.norm(cp or f"{part}-C{i + 1}"), cn or cp,
                     _count(c.get("qty") or 1, f"Child {i + 1} qty") or 1))
    con = _db()
    con.execute("INSERT INTO pr_ic_main(part_key, part, name, source, created_by, created_at) VALUES(?,?,?,?,?,?)",
                (k, part, name, "Added", S._user(), S._now()))
    con.executemany("INSERT INTO pr_ic_child(main_key, seq, part, part_key, name, qty) VALUES(?,?,?,?,?,?)", kids)
    con.execute("INSERT INTO pr_ic_flow(part_key, part, color, source, updated_by, updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(part_key) DO UPDATE SET color=excluded.color", (k, part, color, "Production app", S._user(), S._now()))
    con.commit()
    S.log("production", "Shop floor part added", f"{part} {name}, {len(kids)} child parts")
    p = _parts()[k]
    return dict(p, flow=FLOW[p["color"]])


# ------------------------------------------------------------------ tasks
def _items(task_ids):
    out = defaultdict(list)
    if not task_ids:
        return out
    for i in range(0, len(task_ids), 300):
        part = task_ids[i:i + 300]
        for r in S._q(f"SELECT * FROM pr_ic_items WHERE task_id IN ({','.join('?' * len(part))}) ORDER BY rowid", tuple(part)):
            out[r["task_id"]].append(r)
    return out


def _decorate(ts):
    items = _items([t["id"] for t in ts])
    try:
        from ..stores import requests as stores_req
        sreq = stores_req.for_tasks([t["id"] for t in ts])
    except Exception:  # noqa: BLE001 - the boards never stop over Stores
        sreq = {}
    today = _today()
    for t in ts:
        t["child_items"] = items.get(t["id"], [])
        t["stores"] = sreq.get(t["id"])
        t["flow"] = FLOW.get(t["color"], FLOW["normal"])
        t["overdue_production"] = bool(t["due_date"] and t["due_date"] < today and not t["production_ticked"])
        t["overdue_painting"] = bool(t["painting_due_date"] and t["painting_due_date"] < today and not t["painting_ticked"])
        t["overdue_dispatch"] = bool(t["dispatch_due_date"] and t["dispatch_due_date"] < today and not t["dispatch_ticked"])
    return ts


STAGES = {
    # the same rules as Intercom's /api/tasks?stage=
    "production": "status IN ('assigned','in_production') AND color!='yellow' AND production_count>0",
    "painting": "status IN ('assigned','in_painting') AND (color='yellow' OR (color='normal' AND production_ticked=1))",
    "dispatch": "status='in_dispatch'",
    "stock": "stock_remaining>0",
    "done": "status='done'",
}


def tasks(stage=None, day=None, plant=None, d1=None, d2=None):
    conds, args = ["COALESCE(removed,0)=0"], []
    if stage:
        if stage not in STAGES:
            raise ValueError("stage must be production, painting, dispatch, stock or done")
        conds.append(STAGES[stage])
    if day:
        conds.append("assigned_date=?"); args.append(_day(day))
    if d1:
        conds.append("assigned_date>=?"); args.append(_day(d1))
    if d2:
        conds.append("assigned_date<=?"); args.append(_day(d2))
    if plant:
        conds.append("plant=?"); args.append(S._plant(plant))
    order = "dispatch_at DESC" if stage == "done" else "CASE WHEN due_date='' THEN 1 ELSE 0 END, due_date, assigned_date"
    ts = _q(f"SELECT * FROM pr_ic_tasks WHERE {' AND '.join(conds)} ORDER BY {order} LIMIT 2000", tuple(args))
    return dict(tasks=_decorate(ts), stage=stage, today=_today())


def _assemblies(children, counts, field):
    """Intercom's rule: assemblies = the least of count // qty over the child parts, only when every child part has a
    count; else 0."""
    if not children:
        return 0
    best = math.inf
    for c in children:
        n = counts.get(c["key"], {}).get(field, 0) or 0
        if n <= 0:
            return 0
        best = min(best, math.floor(n / (c["qty"] or 1)))
    return 0 if best is math.inf else best


def assign(b):
    """{main, assigned_date, plant, due_date, due_time, painting_due_date, painting_due_time, dispatch_due_date,
    dispatch_due_time, children: [{key, production, stock}], production_count, stock_count (no child parts),
    mode: production|stock|both}"""
    ps = _parts()
    k = SF.norm(b.get("main"))
    m = ps.get(k)
    if not m:
        raise ValueError("Choose the main part")
    plant = S._plant(b.get("plant"))
    ad = _day(b.get("assigned_date"), "Assigned date", required=True)
    mode = b.get("mode") or "both"
    if mode not in ("production", "stock", "both"):
        raise ValueError("mode must be production, stock or both")
    color = m["color"]
    has_prod, has_paint = color != "yellow", color != "blue"
    counts = {}
    for c in b.get("children") or []:
        ck = SF.norm(c.get("key"))
        counts[ck] = dict(production=_count(c.get("production"), f"{c.get('key')} production"),
                          stock=_count(c.get("stock"), f"{c.get('key')} stock"))
    if m["children"]:
        prod = _assemblies(m["children"], counts, "production")
        stock = _assemblies(m["children"], counts, "stock")
    else:
        prod = _count(b.get("production_count"), "Production count")
        stock = _count(b.get("stock_count"), "Stock count")
    if mode == "stock":
        prod = 0
    if mode == "production":
        stock = 0 if not m["children"] else stock
    if prod <= 0 and stock <= 0:
        raise ValueError("No assemblies: type a count for every child part (production and / or stock)")
    due = _day(b.get("due_date"), "Production due date") if has_prod and prod > 0 else ""
    if has_prod and prod > 0 and not due:
        raise ValueError("Set the production due date")
    t = dict(id=str(uuid.uuid4()), main_key=k, part=m["part"], name=m["name"], plant=plant, assigned_date=ad,
             due_date=due, due_time=SF.txt(b.get("due_time"))[:20] if due else "",
             painting_due_date=_day(b.get("painting_due_date"), "Painting due date") if has_paint else "",
             painting_due_time=SF.txt(b.get("painting_due_time"))[:20] if has_paint else "",
             dispatch_due_date=_day(b.get("dispatch_due_date"), "Dispatch due date"),
             dispatch_due_time=SF.txt(b.get("dispatch_due_time"))[:20],
             production_count=prod, stock_count=stock, stock_remaining=stock, color=color,
             status="in_painting" if color == "yellow" else "in_production", note=SF.txt(b.get("note"))[:300] or None)
    items = []
    for c in m["children"]:
        n = counts.get(c["key"], {})
        items.append((str(uuid.uuid4()), t["id"], c["key"], c["part"], c["name"], c["qty"],
                      0 if mode == "stock" else n.get("production", 0), n.get("stock", 0), n.get("stock", 0)))
    _insert(t, items)
    S.log("production", "Shop floor task assigned",
          f"{plant} {m['part']} on {ad}: production {prod:g}, stock {stock:g}")
    from ..stores import requests as stores_req    # Stores is told what will be collected (no stock is taken out)
    stores_req.from_task(t, items)
    return _decorate(_q("SELECT * FROM pr_ic_tasks WHERE id=?", (t["id"],)))[0]


def _insert(t, items):
    con = _db()
    cols = list(t) + ["created_by", "created_at"]
    con.execute(f"INSERT INTO pr_ic_tasks({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                tuple(t.values()) + (S._user(), S._now()))
    con.executemany("INSERT INTO pr_ic_items(id, task_id, child_key, part, name, per_main, production_count, stock_count, "
                    "stock_remaining) VALUES(?,?,?,?,?,?,?,?,?)", items)
    con.commit()


def _task(tid):
    t = _one("SELECT * FROM pr_ic_tasks WHERE id=? AND COALESCE(removed,0)=0", (tid,))
    if not t:
        raise LookupError("Task not found")
    return t


def tick(tid, b):
    """{action: production|painting|dispatch|child_production|child_painting, item_id}: Intercom's ticks."""
    t = _task(tid)
    a = b.get("action")
    con = _db()
    who, now = S._user(), S._now()
    if a == "production":
        if t["color"] == "yellow":
            raise ValueError("This part has no production stage")
        con.execute("UPDATE pr_ic_tasks SET production_ticked=1, production_at=?, production_by=?, "
                    "status=CASE WHEN color='blue' THEN 'in_dispatch' ELSE 'in_painting' END WHERE id=?", (now, who, tid))
        con.execute("UPDATE pr_ic_items SET production_ticked=1 WHERE task_id=?", (tid,))
    elif a == "painting":
        if t["color"] == "blue":
            raise ValueError("This part has no painting stage")
        con.execute("UPDATE pr_ic_tasks SET painting_ticked=1, painting_at=?, painting_by=?, status='in_dispatch' WHERE id=?",
                    (now, who, tid))
        con.execute("UPDATE pr_ic_items SET painting_ticked=1 WHERE task_id=?", (tid,))
    elif a == "dispatch":
        if t["status"] != "in_dispatch":
            raise ValueError("Not in dispatch yet")
        con.execute("UPDATE pr_ic_tasks SET dispatch_ticked=1, dispatch_at=?, dispatch_by=?, status='done' WHERE id=?",
                    (now, who, tid))
    elif a in ("child_production", "child_painting"):
        f = "production_ticked" if a == "child_production" else "painting_ticked"
        if not _one("SELECT 1 x FROM pr_ic_items WHERE id=? AND task_id=?", (b.get("item_id"), tid)):
            raise LookupError("Child part not found")
        con.execute(f"UPDATE pr_ic_items SET {f}=1 WHERE id=?", (b.get("item_id"),))
    else:
        raise ValueError("Unknown tick")
    con.commit()
    S.log("production", "Shop floor tick", f"{t['part']} {a.replace('_', ' ')}")
    return _decorate(_q("SELECT * FROM pr_ic_tasks WHERE id=?", (tid,)))[0]


def undo(tid, b):
    """Undo the last stage ticked (a mistake on the board): dispatch -> painting / production -> back."""
    t = _task(tid)
    con = _db()
    st = b.get("stage")
    if st == "dispatch" and t["dispatch_ticked"]:
        con.execute("UPDATE pr_ic_tasks SET dispatch_ticked=0, dispatch_at=NULL, dispatch_by=NULL, status='in_dispatch' WHERE id=?", (tid,))
    elif st == "painting" and t["painting_ticked"] and not t["dispatch_ticked"]:
        con.execute("UPDATE pr_ic_tasks SET painting_ticked=0, painting_at=NULL, painting_by=NULL, status='in_painting' WHERE id=?", (tid,))
        con.execute("UPDATE pr_ic_items SET painting_ticked=0 WHERE task_id=?", (tid,))
    elif st == "production" and t["production_ticked"] and not t["painting_ticked"] and not t["dispatch_ticked"]:
        con.execute("UPDATE pr_ic_tasks SET production_ticked=0, production_at=NULL, production_by=NULL, status='in_production' WHERE id=?", (tid,))
        con.execute("UPDATE pr_ic_items SET production_ticked=0 WHERE task_id=?", (tid,))
    else:
        raise ValueError("Only the last stage ticked can be undone")
    con.commit()
    S.log("production", "Shop floor tick undone", f"{t['part']} {st}")
    return _decorate(_q("SELECT * FROM pr_ic_tasks WHERE id=?", (tid,)))[0]


def remove(tid):
    t = _task(tid)
    con = _db()
    con.execute("UPDATE pr_ic_tasks SET removed=1, removed_by=?, removed_at=? WHERE id=?", (S._user(), S._now(), tid))
    con.commit()
    S.log("production", "Shop floor task removed", f"{t['part']} assigned {t['assigned_date']}")
    from ..stores import requests as stores_req
    stores_req.task_removed(tid)
    return dict(ok=True)


def push(tid, b):
    """Made-for-stock to production: {count, target} - the same assembly or another one (Intercom's push). The task's
    stock left goes down by count, its child parts in proportion; a new production task is made for the target."""
    t = _task(tid)
    n = _count(b.get("count"), "Push count")
    if n <= 0:
        raise ValueError("Push at least 1")
    if n > (t["stock_remaining"] or 0):
        raise ValueError(f"Only {t['stock_remaining']:g} left in stock on this task")
    ps = _parts()
    tk = SF.norm(b.get("target")) if b.get("target") else t["main_key"]
    m = ps.get(tk)
    if not m:
        raise ValueError("Target assembly not found")
    items = _q("SELECT * FROM pr_ic_items WHERE task_id=?", (tid,))
    before = t["stock_remaining"] or 0
    con = _db()
    new_id = str(uuid.uuid4())
    new_items = []
    by_key = {}
    for c in items:
        take = round((c["stock_remaining"] or 0) * n / before) if before and (c["stock_remaining"] or 0) > 0 else 0
        con.execute("UPDATE pr_ic_items SET stock_remaining=? WHERE id=?", (max(0, (c["stock_remaining"] or 0) - take), c["id"]))
        by_key[c["child_key"]] = take
    for c in m["children"]:
        q = by_key.get(c["key"], 0) if tk == t["main_key"] else (c["qty"] or 1) * n
        new_items.append((str(uuid.uuid4()), new_id, c["key"], c["part"], c["name"], c["qty"], q, 0, 0))
    con.execute("UPDATE pr_ic_tasks SET stock_remaining=? WHERE id=?", (before - n, tid))
    con.commit()
    nt = dict(id=new_id, main_key=tk, part=m["part"], name=m["name"], plant=t["plant"], assigned_date=_today(),
              due_date=_day(b.get("due_date")) or t["due_date"] or "", due_time=t["due_time"] or "",
              painting_due_date=t["painting_due_date"] or "", painting_due_time=t["painting_due_time"] or "",
              dispatch_due_date=t["dispatch_due_date"] or "", dispatch_due_time=t["dispatch_due_time"] or "",
              production_count=n, stock_count=0, stock_remaining=0, color=m["color"],
              status="in_painting" if m["color"] == "yellow" else "in_production", from_task=tid,
              note=f"from stock of {t['part']} ({t['assigned_date']})")
    _insert(nt, new_items)
    S.log("production", "Shop floor stock pushed", f"{n:g} of {t['part']} stock -> {m['part']} production")
    return dict(ok=True, new_task=_decorate(_q("SELECT * FROM pr_ic_tasks WHERE id=?", (new_id,)))[0], left=before - n)


def suggest(b):
    """What the child parts given can build: per main part using any of them, the most assemblies (Intercom's rule:
    only the child parts given count; a child part not given leaves 0)."""
    have = {}
    for c in b.get("child_parts") or []:
        k = SF.norm(c.get("key"))
        if k:
            have[k] = have.get(k, 0) + _count(c.get("count"), k)
    if not have:
        return dict(suggestions=[])
    out = []
    for m in _parts().values():
        if not m["children"] or not any(c["key"] in have for c in m["children"]):
            continue
        best, matched, det = math.inf, 0, []
        for c in m["children"]:
            av = have.get(c["key"], 0)
            pos = math.floor(av / (c["qty"] or 1))
            if c["key"] in have:
                matched += 1
            det.append(dict(key=c["key"], part=c["part"], name=c["name"], qty=c["qty"], available=av, possible=pos))
            best = min(best, pos)
        out.append(dict(main=m["key"], part=m["part"], name=m["name"], color=m["color"],
                        max_assemblies=0 if best is math.inf else best, matched=matched, total=len(m["children"]),
                        details=det))
    out.sort(key=lambda x: (-x["max_assemblies"], -x["matched"]))
    return dict(suggestions=out[:40])


def calendar(month, plant=None):
    m = S._month(month)
    args = [m + "%"]
    extra = ""
    if plant:
        extra, args = " AND plant=?", args + [S._plant(plant)]
    rs = _q("SELECT assigned_date d, COUNT(*) n, SUM(production_count) p, SUM(stock_count) s FROM pr_ic_tasks "
            f"WHERE assigned_date LIKE ? AND COALESCE(removed,0)=0{extra} GROUP BY assigned_date", tuple(args))
    return dict(month=m, days={r["d"]: dict(tasks=r["n"], production=r["p"] or 0, stock=r["s"] or 0) for r in rs})


# ------------------------------------------------------------------ the month's schedule beside the parts
def plan(plant=None, month=None):
    """Per main part: the month's schedule (SDEW released, else TAFE's latest revision), assigned to production this
    month, done (dispatched), balance."""
    plant = S._plant(plant)
    m = S._month(month or datetime.now().strftime("%Y-%m"))
    src, sched = None, {}
    s = S._one("SELECT * FROM pr_sched WHERE month=? AND plant=? AND status='RELEASED' ORDER BY version DESC LIMIT 1", (m, plant))
    if s:
        src = f"SDEW schedule {plant} {S.mon_label(m)} V{s['version']}"
        for x in S._q("SELECT part, part_key, descr, qty FROM pr_sched_lines WHERE sched_id=?", (s["id"],)):
            p = sched.setdefault(x["part_key"], dict(part=x["part"], descr=x["descr"], qty=0.0))
            p["qty"] += x["qty"] or 0
    else:
        r = S._one("SELECT * FROM pr_tafe_rev WHERE month=? AND plant=? ORDER BY rev_no DESC LIMIT 1", (m, plant))
        if r:
            src = f"TAFE schedule {plant} {S.mon_label(m)} R{r['rev_no']} (no SDEW schedule released)"
            for k, (part, descr, q) in S._rev_qty(r["id"], m).items():
                sched[k] = dict(part=part, descr=descr, qty=q)
    done, assigned = defaultdict(float), defaultdict(float)
    for t in _q("SELECT main_key, production_count, stock_count, status, assigned_date, dispatch_at FROM pr_ic_tasks "
                "WHERE plant=? AND COALESCE(removed,0)=0 AND (assigned_date LIKE ? OR dispatch_at LIKE ?)", (plant, m + "%", m + "%")):
        if (t["assigned_date"] or "").startswith(m):
            assigned[t["main_key"]] += t["production_count"] or 0
        if t["status"] == "done" and (t["dispatch_at"] or "").startswith(m):
            done[t["main_key"]] += t["production_count"] or 0
    keys = set(sched)
    out = {}
    for k in set(sched) | set(assigned) | set(done):
        sk = k if k in sched else (S._match(k, keys) if keys else None)
        row = out.setdefault(sk or k, dict(part=(sched.get(sk) or {}).get("part") or k, schedule=(sched.get(sk) or {}).get("qty"),
                                           assigned=0.0, done=0.0))
        row["assigned"] += assigned.get(k, 0)
        row["done"] += done.get(k, 0)
    for row in out.values():
        row["balance"] = (row["schedule"] - row["assigned"]) if row["schedule"] is not None else None
    return dict(plant=plant, month=m, month_label=S.mon_label(m), source=src, parts=out)
