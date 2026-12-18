"""Stores: what came in (from which supplier), what was given out (to whom, when), what is in stores now, and for
an uploaded TAFE schedule what is still required (child parts, and the raw material for the short ones).

Its own tables (st_*), created here on first use, so nothing else in the hub changes:
  st_moves        every entry: IN (from a supplier), OUT (given for production), OPEN (opening stock), COUNT (a
                  shelf count: the difference to what the book shows). Never deleted - removed rows are kept.
  st_bom          what each main part is made of (BOM 2026-27 + DBR child-parts sheet): child parts, own pipe
                  sections, bought items, with raw material, cut length, kg per piece
  st_cut          CUTTING_DETAILS: the bar / tube each child part is cut from and its cutting length
  st_rm           raw material sizes: kg per metre and the length they are bought in
  st_sched, st_sched_lines   uploaded schedules
Stock of an item = OPEN + IN + COUNT - OUT, in Nos, Kgs and Mtrs.
"""
import base64
import io
import json
import math
import os
from collections import OrderedDict, defaultdict
from datetime import date, datetime

from ..db import get_db, get_setting, log, one, read_many, rows, set_setting
from . import files as F

SETTING_ALLOW = "stores.allowance_pct"
SETTING_SAFETY = "stores.safety_pct"      # safety stock: % of the month's requirement always kept in stores
SAFETY_DEFAULT = 15.0
KINDS = ("IN", "OUT", "OPEN", "COUNT")
UNITS = ("nos", "kgs", "mtrs")

_TABLES = [
    """CREATE TABLE IF NOT EXISTS st_moves(
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, mdate TEXT, mtime TEXT, item TEXT, item_key TEXT,
        nos REAL, kgs REAL, mtrs REAL, party TEXT, dept TEXT, ref TEXT, note TEXT,
        created_by TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT,
        removed INTEGER DEFAULT 0, removed_by TEXT, removed_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_st_moves_key ON st_moves(item_key)",
    "CREATE INDEX IF NOT EXISTS ix_st_moves_date ON st_moves(mdate)",
    """CREATE TABLE IF NOT EXISTS st_bom(
        id INTEGER PRIMARY KEY AUTOINCREMENT, main TEXT, main_name TEXT, line_no INTEGER, kind TEXT, code TEXT,
        name TEXT, per_main REAL, rm_written TEXT, rm_kind TEXT, rm_name TEXT, length_written TEXT, cut_mm REAL,
        kg_pp REAL, kg_from TEXT, supplier TEXT, source TEXT, edited INTEGER DEFAULT 0)""",
    "CREATE INDEX IF NOT EXISTS ix_st_bom_main ON st_bom(main)",
    """CREATE TABLE IF NOT EXISTS st_cut(
        id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, sheet TEXT, stock_written TEXT, grade TEXT,
        rm_kind TEXT, rm_name TEXT, cut_mm REAL, source_row INTEGER)""",
    "CREATE TABLE IF NOT EXISTS st_rm(name TEXT PRIMARY KEY, kind TEXT, kg_per_m REAL, std_len REAL)",
    """CREATE TABLE IF NOT EXISTS st_sched(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, file_name TEXT, sheet TEXT, months TEXT, firm_month TEXT,
        created_by TEXT, created_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS st_sched_lines(
        id INTEGER PRIMARY KEY AUTOINCREMENT, sched_id INTEGER, part TEXT, part_key TEXT, descr TEXT, month TEXT,
        qty REAL)""",
    "CREATE INDEX IF NOT EXISTS ix_st_sched_lines ON st_sched_lines(sched_id)",
    """CREATE TABLE IF NOT EXISTS st_items(
        item_key TEXT PRIMARY KEY, part_no TEXT, name TEXT, kind TEXT, unit TEXT, raw_material TEXT, spec TEXT,
        cut_mm REAL, kg_pp REAL, supplier TEXT, used_in TEXT, other_names TEXT, min_stock REAL, note TEXT,
        source TEXT, edited TEXT, created_at TEXT, updated_at TEXT, updated_by TEXT)""",
]
_ready = False


def _db():
    global _ready
    con = get_db()
    if not _ready:
        for sql in _TABLES:
            con.execute(sql)
        con.commit()
        _ready = True
        try:
            _seed(con)
        except Exception:  # noqa: BLE001 - a bad seed file must never stop the app
            import traceback
            traceback.print_exc()
    return con


# ------------------------------------------------------------------ the data SDEW gave, loaded once by itself
SEED_DIR_NAME = "stores_seed"     # data\stores_seed\ next to the hub's database (data\ is never pushed to GitHub)


def _seed(con):
    """The data SDEW gave: BOM + child-parts sheet (bom.json), cutting details (cutting.json), opening stock
    (opening.json) and the extra master data (master_extra.json), from data\\stores_seed\\ on the SDEW PC or, on the
    website, from the copies kept in the database (seeds.py; uploaded on BOM & data). Each file goes into the
    database once; a newer copy of a file (it changed) is loaded again (kg / lengths typed on the screen are kept; the
    opening stock is replaced, entries after it stay). Then the master data is built."""
    from . import seeds

    # what is kept and what was loaded, read in one trip (was two trips per file)
    seeds._table(con)
    kept, marks = read_many([("SELECT name, hash FROM st_seed_files", ()),
                             ("SELECT key, value FROM settings WHERE key LIKE 'stores.seeded.%'", ())])
    known = {r["name"]: r["hash"] for r in kept}
    marked = {r["key"]: r["value"] for r in marks}

    def state(key):
        v = marked.get(f"stores.seeded.{key}")
        try:
            return json.loads(v) if v else None
        except (TypeError, ValueError):
            return {}

    def mark(key, info):
        marked[f"stores.seeded.{key}"] = json.dumps(info)
        con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (f"stores.seeded.{key}", json.dumps(info)))
        con.commit()

    def read(name, key):
        """(dict, hash) when the seed file in use is not loaded yet, else (None, hash)."""
        h = seeds.current_hash(con, name, known)
        if not h or (state(key) or {}).get("hash") == h:
            return None, h
        return seeds.load(con, name)

    changed = False
    d, h = read("bom.json", "bom")
    if d:
        _save_bom(con, d["lines"], user="seed")
        mark("bom", dict(lines=len(d["lines"]), source=d.get("source"), hash=h, at=_now()))
        print(f"[Stores] BOM loaded from the seed file: {len(d['lines'])} lines")
        changed = True
    d, h = read("cutting.json", "cutting")
    if d:
        _save_cut(con, d["rows"])
        mark("cutting", dict(rows=len(d["rows"]), source=d.get("source"), hash=h, at=_now()))
        print(f"[Stores] cutting details loaded from the seed file: {len(d['rows'])} rows")
        changed = True
    d, h = read("opening.json", "opening")
    if d:
        _save_opening(con, d["lines"], d["date"], d.get("source") or "seed", user="seed")
        mark("opening", dict(lines=len(d["lines"]), date=d["date"], source=d.get("source"), hash=h, at=_now()))
        print(f"[Stores] opening stock loaded from the seed file: {len(d['lines'])} parts as on {d['date']}")
        changed = True
    h = seeds.current_hash(con, "master_extra.json", known)
    if changed or (h and (state("master") or {}).get("hash") != h):
        con.execute("DELETE FROM st_items WHERE (edited IS NULL OR edited='') AND min_stock IS NULL AND note IS NULL "
                    "AND kind <> 'NEW' AND source <> 'Added on the screen'")
        n = build_master(con, _extra(con))
        mark("master", dict(items=n, hash=h, at=_now()))
        print(f"[Stores] master data built: {n} items")
    _removed_lines(con)
    _approved_cuts(con)


def _q(sql, args=()):
    _db()
    return rows(sql, args)


def _one(sql, args=()):
    _db()
    return one(sql, args)


def _user():
    try:
        from ..db import CURRENT_USER
        return CURRENT_USER.get() or ""
    except Exception:  # noqa: BLE001
        return ""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _num(v, label, positive=False):
    if v in (None, ""):
        return None
    try:
        n = float(str(v).replace(",", "").strip())
    except ValueError:
        raise ValueError(f"{label} must be a number")
    if n < 0 or (positive and n == 0):
        raise ValueError(f"{label} must be more than 0")
    return n


def _day(v):
    v = (v or "").strip()[:10]
    if not v:
        return date.today().isoformat()
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise ValueError("Date must be yyyy-mm-dd")


def _b64(data):
    try:
        return base64.b64decode((data or "").split(",")[-1])
    except Exception:  # noqa: BLE001
        raise ValueError("The file could not be read")


def allowance():
    _db()
    v = get_setting(SETTING_ALLOW, 5)
    return float(v if v is not None else 5)


def safety_pct():
    """Safety stock % (Dinesh, 18-Dec-2026: 15 %; the procurement manager speaks of one third): this share of the
    month's requirement must still be in stores after the month's schedule is made."""
    _db()
    v = get_setting(SETTING_SAFETY, SAFETY_DEFAULT)
    return float(v if v is not None else SAFETY_DEFAULT)


def _pct_arg(v, default, label, top):
    p = default if v in (None, "") else float(v)
    if not 0 <= p <= top:
        raise ValueError(f"{label} must be 0 to {top:g} %")
    return p


# ------------------------------------------------------------------ stock
_STOCK_SQL = ("SELECT item_key k, SUM(CASE WHEN kind='OUT' THEN -COALESCE(nos,0) ELSE COALESCE(nos,0) END) nos, "
              "SUM(CASE WHEN kind='OUT' THEN -COALESCE(kgs,0) ELSE COALESCE(kgs,0) END) kgs, "
              "SUM(CASE WHEN kind='OUT' THEN -COALESCE(mtrs,0) ELSE COALESCE(mtrs,0) END) mtrs "
              "FROM st_moves WHERE removed=0 GROUP BY item_key")


def stock_map(keys=None, rows_=None):
    """{item key: {"nos", "kgs", "mtrs"}} now."""
    out = {r["k"]: {u: round(r[u] or 0, 3) for u in UNITS} for r in (_q(_STOCK_SQL) if rows_ is None else rows_)}
    return out if keys is None else {k: out.get(k, dict(nos=0, kgs=0, mtrs=0)) for k in keys}


_NAMES_SQL = [("SELECT item_key k, item FROM st_moves WHERE removed=0 ORDER BY id", ()),
              ("SELECT code, name FROM st_cut WHERE name IS NOT NULL", ()),
              ("SELECT code, name FROM st_bom WHERE code IS NOT NULL AND name IS NOT NULL", ()),
              ("SELECT main, main_name FROM st_bom WHERE main_name IS NOT NULL", ()),
              ("SELECT item_key, name FROM st_items WHERE name IS NOT NULL", ())]


def _names(got=None):
    """A name for each item key: the BOM, the cutting details, then what was typed.
    got: the rows of _NAMES_SQL already read (else read here, in one trip)."""
    if got is None:
        _db()
        got = read_many(_NAMES_SQL)
    moved, cut, bom, mains, master = got
    n = {}
    for r in moved:
        n[r["k"]] = r["item"]
    for r in cut:
        n.setdefault(r["code"], r["name"])
    for r in bom:
        n.setdefault(F.norm(r["code"]), r["name"])
    for r in mains:
        n.setdefault(r["main"], r["main_name"])
    for r in master:   # the master's name wins
        n[r["item_key"]] = r["name"]
    return n


def stock(q=""):
    q = F.norm(q)
    _db()
    got = read_many([(_STOCK_SQL, ()),            # everything in one trip to the cloud database
                     ("SELECT item_key k, MAX(CASE WHEN kind IN ('IN','OPEN') THEN mdate END) last_in, "
                      "MAX(CASE WHEN kind='OUT' THEN mdate END) last_out, MAX(item) item FROM st_moves WHERE removed=0 "
                      "GROUP BY item_key", ())] + _NAMES_SQL)
    s = stock_map(rows_=got[0])
    last = {r["k"]: r for r in got[1]}
    names = _names(got[2:])
    out = []
    for k, v in s.items():
        item = k if k in names else (last.get(k, {}).get("item") or k)
        if q and q not in F.norm(item) and q not in k and q not in F.norm(names.get(k) or ""):
            continue
        out.append(dict(key=k, item=item, name=names.get(k) if names.get(k) != item else None, **v,
                        last_in=last.get(k, {}).get("last_in"), last_out=last.get(k, {}).get("last_out")))
    out.sort(key=lambda r: r["item"])
    return dict(items=out, count=len(out))


def item_history(key):
    key = F.norm(key)
    moves = _q("SELECT * FROM st_moves WHERE item_key=? ORDER BY mdate, id", (key,))
    if not moves:
        raise LookupError("No entries for this item")
    run = dict(nos=0, kgs=0, mtrs=0)
    for m in moves:
        if not m["removed"]:
            sign = -1 if m["kind"] == "OUT" else 1
            for u in UNITS:
                run[u] = round(run[u] + sign * (m[u] or 0), 3)
        m["after"] = dict(run)
    by_party = defaultdict(lambda: dict(nos=0, kgs=0, mtrs=0))
    for m in moves:
        if m["kind"] == "IN" and not m["removed"]:
            for u in UNITS:
                by_party[m["party"] or "-"][u] += m[u] or 0
    return dict(key=key, item=moves[-1]["item"], stock=stock_map([key])[key], moves=moves,
                suppliers=[dict(party=p, **v) for p, v in by_party.items()])


# ------------------------------------------------------------------ entries
def _move_values(b, kind):
    item = F.txt(b.get("item"))
    if not item:
        raise ValueError("Type the part (part number and / or name)")
    key = F.item_key(item)
    vals = {u: _num(b.get(u), u.title()) for u in UNITS}
    if kind in ("IN", "OUT") and not any(vals.values()):
        raise ValueError("Type how many (Nos, Kgs or Mtrs)")
    party = F.txt(b.get("party"))
    if kind == "IN" and not party:
        raise ValueError("Type who it came from (supplier)")
    if kind == "OUT" and not party:
        raise ValueError("Type who it was given to")
    mtime = (b.get("mtime") or datetime.now().strftime("%H:%M"))[:5]
    return dict(kind=kind, mdate=_day(b.get("mdate")), mtime=mtime, item=item[:300], item_key=key, **vals,
                party=party[:200] or None, dept=F.txt(b.get("dept"))[:100] or None, ref=F.txt(b.get("ref"))[:100] or None,
                note=F.txt(b.get("note"))[:500] or None)


def _not_below_zero(key, change, what):
    s = stock_map([key])[key]
    for u in UNITS:
        if round(s[u] + change.get(u, 0), 3) < 0:
            raise ValueError(f"{what}: stores has only {s[u]:g} {u} of this item. Enter what came in first, "
                             f"or count it (Stock > Count).")


def add_move(b):
    kind = (b.get("kind") or "").upper()
    if kind not in ("IN", "OUT"):
        raise ValueError("kind must be IN or OUT")
    v = _move_values(b, kind)
    if kind == "OUT":
        _not_below_zero(v["item_key"], {u: -(v[u] or 0) for u in UNITS}, "Not enough in stores")
    con = _db()
    cur = con.execute("INSERT INTO st_moves(kind, mdate, mtime, item, item_key, nos, kgs, mtrs, party, dept, ref, note, "
                      "created_by, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (kind, v["mdate"], v["mtime"], v["item"], v["item_key"], v["nos"], v["kgs"], v["mtrs"], v["party"],
                       v["dept"], v["ref"], v["note"], _user(), _now()))
    _master_add(con, v["item"], v["item_key"], "IN entry" if kind == "IN" else "OUT entry",
                supplier=v["party"] if kind == "IN" else None)
    con.commit()
    qty = ", ".join(f"{v[u]:g} {u}" for u in UNITS if v[u])
    log("stores", "Came in" if kind == "IN" else "Given out",
        f"{v['item']}: {qty} {'from' if kind == 'IN' else 'to'} {v['party']}")
    return _one("SELECT * FROM st_moves WHERE id=?", (cur.lastrowid,))


def update_move(mid, b):
    m = _one("SELECT * FROM st_moves WHERE id=?", (mid,))
    if not m:
        raise LookupError("Entry not found")
    if m["kind"] not in ("IN", "OUT"):
        raise ValueError("Opening stock and counts are changed by loading or counting again")
    v = _move_values({**m, **b}, m["kind"])
    if not m["removed"]:
        sign = -1 if m["kind"] == "OUT" else 1
        if v["item_key"] == m["item_key"]:
            _not_below_zero(m["item_key"], {u: sign * ((v[u] or 0) - (m[u] or 0)) for u in UNITS}, "This change")
        else:
            _not_below_zero(m["item_key"], {u: -sign * (m[u] or 0) for u in UNITS}, "This change")
            _not_below_zero(v["item_key"], {u: sign * (v[u] or 0) for u in UNITS}, "This change")
    con = _db()
    con.execute("UPDATE st_moves SET mdate=?, mtime=?, item=?, item_key=?, nos=?, kgs=?, mtrs=?, party=?, dept=?, ref=?, "
                "note=?, updated_by=?, updated_at=? WHERE id=?",
                (v["mdate"], v["mtime"], v["item"], v["item_key"], v["nos"], v["kgs"], v["mtrs"], v["party"], v["dept"],
                 v["ref"], v["note"], _user(), _now(), mid))
    con.commit()
    log("stores", "Entry changed", f"#{mid} {v['item']}")
    return _one("SELECT * FROM st_moves WHERE id=?", (mid,))


def set_removed(mid, removed):
    m = _one("SELECT * FROM st_moves WHERE id=?", (mid,))
    if not m:
        raise LookupError("Entry not found")
    if bool(m["removed"]) == removed:
        return m
    sign = -1 if m["kind"] == "OUT" else 1
    flip = -1 if removed else 1
    _not_below_zero(m["item_key"], {u: flip * sign * (m[u] or 0) for u in UNITS},
                    "Removing this" if removed else "Putting this back")
    con = _db()
    con.execute("UPDATE st_moves SET removed=?, removed_by=?, removed_at=? WHERE id=?",
                (1 if removed else 0, _user() if removed else None, _now() if removed else None, mid))
    con.commit()
    log("stores", "Entry removed" if removed else "Entry put back", f"#{mid} {m['item']}")
    return _one("SELECT * FROM st_moves WHERE id=?", (mid,))


def moves(kind="", q="", dfrom="", dto="", removed=False, limit=500):
    where, args = ["removed=?"], [1 if removed else 0]
    if kind:
        where.append("kind=?")
        args.append(kind.upper())
    if dfrom:
        where.append("mdate>=?")
        args.append(dfrom)
    if dto:
        where.append("mdate<=?")
        args.append(dto)
    if q:
        where.append("(item LIKE ? OR party LIKE ? OR ref LIKE ? OR dept LIKE ?)")
        args += [f"%{q}%"] * 4
    data = _q(f"SELECT * FROM st_moves WHERE {' AND '.join(where)} ORDER BY mdate DESC, id DESC LIMIT {int(limit)}", args)
    return dict(moves=data, count=len(data))


def count_item(b):
    """A shelf count: the counted figure replaces what the book shows; the difference is kept as a COUNT entry."""
    item = F.txt(b.get("item"))
    if not item:
        raise ValueError("Type the part")
    key = F.item_key(item)
    counted = {u: _num(b.get(u), u.title()) for u in UNITS}
    if all(v is None for v in counted.values()):
        raise ValueError("Type the counted Nos, Kgs or Mtrs")
    now = stock_map([key])[key]
    diff = {u: (round(counted[u] - now[u], 3) if counted[u] is not None else None) for u in UNITS}
    if not any(diff[u] for u in UNITS):
        return dict(changed=False, stock=now)
    con = _db()
    con.execute("INSERT INTO st_moves(kind, mdate, mtime, item, item_key, nos, kgs, mtrs, note, created_by, created_at) "
                "VALUES('COUNT',?,?,?,?,?,?,?,?,?,?)",
                (_day(b.get("mdate")), datetime.now().strftime("%H:%M"), item[:300], key, diff["nos"], diff["kgs"],
                 diff["mtrs"], F.txt(b.get("note"))[:500] or f"counted; book showed {now}", _user(), _now()))
    _master_add(con, item, key, "Count")      # a part found on the shelf joins the master, as an entry's part does
    con.commit()
    log("stores", "Counted", f"{item}: " + ", ".join(f"{counted[u]:g} {u}" for u in UNITS if counted[u] is not None))
    return dict(changed=True, stock=stock_map([key])[key], difference=diff)


def suggestions():
    """Items, suppliers and people for the entry boxes."""
    _db()
    # the eight reads in one trip to the cloud database (each was a round trip of its own)
    moved, codes, mains, rms, master, sup, ppl, depts = read_many([
        ("SELECT item, item_key FROM st_moves WHERE removed=0 ORDER BY id DESC", ()),
        ("SELECT DISTINCT code, name FROM st_bom WHERE code IS NOT NULL AND kind IN ('CHILD','BOUGHT')", ()),
        ("SELECT DISTINCT main, main_name FROM st_bom", ()),
        ("SELECT name FROM st_rm ORDER BY name", ()),
        ("SELECT item_key, part_no, name FROM st_items ORDER BY item_key", ()),
        ("SELECT party, MAX(id) i FROM st_moves WHERE kind='IN' AND party IS NOT NULL GROUP BY party ORDER BY i DESC LIMIT 300", ()),
        ("SELECT party, MAX(id) i FROM st_moves WHERE kind='OUT' AND party IS NOT NULL GROUP BY party ORDER BY i DESC LIMIT 300", ()),
        ("SELECT DISTINCT dept FROM st_moves WHERE dept IS NOT NULL LIMIT 100", ())])
    items = OrderedDict()
    for r in moved:
        items.setdefault(r["item_key"], r["item"])
    for r in codes:
        k = F.norm(r["code"])
        if k not in items and len(k) >= 6:
            items[k] = f"{r['code']} {r['name'] or ''}".strip()
    for r in mains:
        items.setdefault(r["main"], f"{r['main']} {r['main_name'] or ''}".strip())
    for r in rms:
        items.setdefault(F.norm(r["name"]), r["name"])
    for r in master:
        items.setdefault(r["item_key"], f"{r['part_no'] or ''} {r['name'] or ''}".strip() or r["item_key"])
    sup = [r["party"] for r in sup]
    ppl = [r["party"] for r in ppl]
    depts = [r["dept"] for r in depts]
    return dict(items=list(items.values())[:5000], suppliers=sup, people=ppl, depts=depts)


# ------------------------------------------------------------------ loading SDEW's files
def _save_opening(con, lines, day, source, user=None):
    who = _user() if user is None else user
    con.execute("UPDATE st_moves SET removed=1, removed_by=?, removed_at=? WHERE kind='OPEN' AND removed=0", (who, _now()))
    rows_ = []
    for x in lines:
        item = f"{x['item']} {x['name']}".strip() if x.get("name") and F.item_key(x["item"]) == F.norm(x["item"]) else x["item"]
        rows_.append((day, "00:00", item[:300], F.item_key(x["item"]), x.get("nos"), x.get("kgs"), x.get("mtrs"),
                      f"opening stock from {source} row {x.get('row')}", who, _now()))
    if rows_:
        con.executemany("INSERT INTO st_moves(kind, mdate, mtime, item, item_key, nos, kgs, mtrs, note, created_by, created_at) "
                        "VALUES('OPEN',?,?,?,?,?,?,?,?,?,?)", rows_)
    con.commit()


def load_opening(b):
    """The opening stock list (e.g. Saravanan's cycle count, prepared: Part no, Name, New count). Loading again
    replaces the earlier opening stock."""
    content = _b64(b.get("data"))
    lines = F.read_counts(content, b.get("name") or "file.xlsx")
    day = _day(b.get("mdate"))
    old = _one("SELECT COUNT(*) n FROM st_moves WHERE kind='OPEN' AND removed=0")["n"]
    res = dict(lines=len(lines), replaces=old, date=day, items=len({F.item_key(x["item"]) for x in lines}),
               nos=round(sum(x["nos"] or 0 for x in lines), 3), sample=lines[:5], saved=False)
    if not b.get("save"):
        return res
    _save_opening(_db(), lines, day, b.get("name") or "file")
    build_master(_db(), _extra())
    log("stores", "Opening stock loaded", f"{len(lines)} items from {b.get('name')}")
    res["saved"] = True
    return res


def _save_rms(con, sizes):
    """New raw material sizes [(name, kind, kg per metre)] in one go (one read, one bulk insert)."""
    have = {r[0] for r in con.execute("SELECT name FROM st_rm").fetchall()}
    new, seen = [], set()
    for name, kind, kgm in sizes:
        if name and kind in F.LONG_STOCK + ("plate",) and name not in have and name not in seen:
            seen.add(name)
            new.append((name, kind, kgm, F.DEFAULT_LENGTH_MM.get(kind)))
    if new:
        con.executemany("INSERT INTO st_rm(name, kind, kg_per_m, std_len) VALUES(?,?,?,?)", new)


def _save_bom(con, lines, user=None):
    kept = {(r["main"], r["code"] or "", r["rm_written"] or ""): dict(r)
            for r in con.execute("SELECT * FROM st_bom WHERE edited=1").fetchall()}
    from . import removed_lines
    rows_ = []
    for ln in lines:
        if removed_lines.is_removed(ln):      # a line SDEW asked to leave out (removed_lines.py)
            continue
        e = kept.get((ln["main_part_no"], ln["code"] or "", ln["rm_written"] or ""))
        kg, cut, kg_from, edited = ln["kg_per_piece"], ln["cut_mm"], ln["kg_from"], 0
        if e:
            if e["kg_pp"] and not kg:
                kg, kg_from = e["kg_pp"], "ENTERED"
            if e["cut_mm"] and not cut:
                cut = e["cut_mm"]
            edited = 1
        rows_.append((ln["main_part_no"], ln["main_name"], ln["line_no"], ln["kind"], ln["code"], ln["name"], ln["per_main"],
                      ln["rm_written"], ln["rm_kind"], ln["rm_name"], ln["length_written"], cut, kg, kg_from,
                      ln["supplier"], ln["source"], edited))
    con.execute("DELETE FROM st_bom")
    con.executemany("INSERT INTO st_bom(main, main_name, line_no, kind, code, name, per_main, rm_written, rm_kind, rm_name, "
                    "length_written, cut_mm, kg_pp, kg_from, supplier, source, edited) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    rows_)
    _save_rms(con, [(ln["rm_name"], ln["rm_kind"], ln.get("_kgm")) for ln in lines])
    con.commit()
    _approved_cuts(con)


def _removed_lines(con):
    """BOM lines SDEW asked to leave out (removed_lines.py), deleted if a BOM loaded before still has them."""
    from . import removed_lines
    try:
        n = removed_lines.apply(con, log)
        if n:
            print(f"[Stores] removed {n} BOM line(s) SDEW asked to leave out")
    except Exception:  # noqa: BLE001 - never stop the app over it
        import traceback
        traceback.print_exc()


def _approved_cuts(con):
    """The cut lengths SDEW filled in and approved (approved_cuts.py), each written once onto its BOM line."""
    from . import approved_cuts
    try:
        for code, old, new, n in approved_cuts.apply(con, log):
            print(f"[Stores] approved cut length {code}: {new:g} mm" + (f" (was {old})" if old else "") + f", {n} BOM line(s)")
    except Exception:  # noqa: BLE001 - never stop the app over it
        import traceback
        traceback.print_exc()


def load_bom(b):
    """BOM 2026-27 and / or the DBR child-parts sheet. Replaces the BOM loaded before; kg / cut lengths typed on
    the screen are kept."""
    fl = [(_b64(f.get("data")), f.get("name") or "file.xlsx") for f in (b.get("files") or [])]
    if not fl:
        raise ValueError("Choose the BOM 2026-27 file and / or the child-parts sheet")
    lines, summary = F.read_bom(fl)
    summary["saved"] = False
    if not b.get("save"):
        return summary
    _save_bom(_db(), lines)
    build_master(_db(), _extra())
    log("stores", "BOM loaded", f"{summary['main_parts']} main parts, {summary['lines']} lines")
    summary["saved"] = True
    return summary


def _save_cut(con, cuts):
    con.execute("DELETE FROM st_cut")
    con.executemany("INSERT INTO st_cut(code, name, sheet, stock_written, grade, rm_kind, rm_name, cut_mm, source_row) "
                    "VALUES(?,?,?,?,?,?,?,?,?)", [(c["code"], c["name"], c["sheet"], c["stock_written"], c["grade"],
                                                  c["rm_kind"], c["rm_name"], c["cut_mm"], c["source_row"]) for c in cuts])
    _save_rms(con, [(c["rm_name"], c["rm_kind"], c.get("kg_per_m")) for c in cuts])
    con.commit()


def load_cutting(b):
    cuts = F.read_cutting(_b64(b.get("data")), b.get("name") or "file.xlsx")
    bom_codes = {F.norm(r["code"]) for r in _q("SELECT DISTINCT code FROM st_bom WHERE code IS NOT NULL")} | \
        {r["main"] for r in _q("SELECT DISTINCT main FROM st_bom")}
    by = defaultdict(list)
    for c in cuts:
        by[c["code"]].append(c)
    res = dict(rows=len(cuts), child_parts=len(by), with_cut_length=sum(1 for v in by.values() if any(x["cut_mm"] for x in v)),
               in_bom=sum(1 for c in by if c in bom_codes), not_in_bom=sorted(c for c in by if c not in bom_codes),
               listed_twice=sorted(c for c, v in by.items() if len({(x["rm_name"], x["cut_mm"]) for x in v}) > 1),
               saved=False)
    if not b.get("save"):
        return res
    _save_cut(_db(), cuts)
    build_master(_db(), _extra())
    log("stores", "Cutting details loaded", f"{len(by)} child parts")
    res["saved"] = True
    return res


def data_status():
    _db()
    bom, all_bom, cut, opening, rm = read_many([          # one trip to the cloud database
        ("SELECT COUNT(*) lines, COUNT(DISTINCT main) mains FROM st_bom", ()),
        ("SELECT * FROM st_bom", ()),
        ("SELECT COUNT(DISTINCT code) n FROM st_cut", ()),
        ("SELECT COUNT(*) n, MAX(mdate) d FROM st_moves WHERE kind='OPEN' AND removed=0", ()),
        ("SELECT * FROM st_rm ORDER BY kind, name", ())])
    bom = bom[0]
    need = sum(1 for r in all_bom if F.missing(_ln(r)))
    return dict(bom_main_parts=bom["mains"], bom_lines=bom["lines"], bom_needs_input=need,
                cutting=cut[0]["n"], opening=opening[0], rm_sizes=rm, allowance_pct=allowance(), safety_pct=safety_pct())


def seed_status():
    from . import seeds
    return dict(files=seeds.status(_db()))


def upload_seeds(b):
    """Seed files uploaded on BOM & data: [{name, data(base64), gz}] -> kept in the database, then loaded."""
    from . import seeds
    fl = b.get("files") or []
    if not fl:
        raise ValueError("Choose the seed files (bom.json, cutting.json, opening.json, master_extra.json, intercom_flow.json)")
    con = _db()
    got = []
    for f in fl:
        name = os.path.basename(F.txt(f.get("name"))).lower()
        got.append(seeds.put(con, name, f.get("data"), bool(f.get("gz"))))
    load_seeds(con)
    log("stores", "Seed files uploaded", ", ".join(f"{g['name']} ({g['rows']})" for g in got))
    return dict(uploaded=got, files=seeds.status(con))


def load_seeds(con=None):
    """Load what is new in the seed files now (Stores, then Production's flow colours, which need the BOM)."""
    con = con or _db()
    _seed(con)
    try:
        from ..production import intercom
        intercom._db()
        intercom._seed(con)
    except Exception:  # noqa: BLE001 - Production's colours must never stop the Stores load
        import traceback
        traceback.print_exc()


def set_rm(b):
    name = F.txt(b.get("name"))
    if not _one("SELECT 1 x FROM st_rm WHERE name=?", (name,)):
        raise LookupError("Raw material size not found")
    con = _db()
    if "std_len" in b:
        con.execute("UPDATE st_rm SET std_len=? WHERE name=?", (_num(b.get("std_len"), "Bought length"), name))
    if "kg_per_m" in b:
        con.execute("UPDATE st_rm SET kg_per_m=? WHERE name=?", (_num(b.get("kg_per_m"), "Kg per metre", True), name))
    con.commit()
    return _one("SELECT * FROM st_rm WHERE name=?", (name,))


def set_allowance(b):
    """{allowance_pct} and / or {safety_pct}."""
    out = {}
    _db()
    if "allowance_pct" in b:
        v = _num(b.get("allowance_pct"), "Allowance %")
        if v is None or v > 50:
            raise ValueError("Allowance must be 0 to 50 %")
        set_setting(SETTING_ALLOW, v)
        out["allowance_pct"] = v
    if "safety_pct" in b:
        v = _num(b.get("safety_pct"), "Safety stock %")
        if v is None or v > 100:
            raise ValueError("Safety stock must be 0 to 100 %")
        set_setting(SETTING_SAFETY, v)
        log("stores", "Safety stock changed", f"{v:g} % of the month's requirement")
        out["safety_pct"] = v
    if not out:
        raise ValueError("Nothing to save")
    return out


def set_bom_line(lid, b):
    r = _one("SELECT * FROM st_bom WHERE id=?", (lid,))
    if not r:
        raise LookupError("BOM line not found")
    kg = _num(b.get("kg_pp"), "Kg per piece") if "kg_pp" in b else r["kg_pp"]
    cut = _num(b.get("cut_mm"), "Cut length") if "cut_mm" in b else r["cut_mm"]
    con = _db()
    con.execute("UPDATE st_bom SET kg_pp=?, kg_from=?, cut_mm=?, edited=1 WHERE id=?",
                (kg or None, "ENTERED" if kg and "kg_pp" in b else r["kg_from"], cut or None, lid))
    con.commit()
    log("stores", "BOM line changed", f"{r['main']} {r['code'] or ''}: kg/pc {kg}, cut {cut}")
    return _one("SELECT * FROM st_bom WHERE id=?", (lid,))


# ------------------------------------------------------------------ schedules
def add_schedule(b):
    content = _b64(b.get("data"))
    s = F.read_schedule(content, b.get("name") or "schedule.xlsx", b.get("sheet") or None)
    total = {m: 0.0 for m in s["months"]}
    for ln in s["lines"]:
        total[ln["month"]] += ln["qty"]
    res = dict(sheet=s["sheet"], sheets=s["sheets"], months=s["months"], firm_month=s["firm_month"],
               parts=len({x["key"] for x in s["lines"]}), total=total, saved=False)
    if not b.get("save"):
        return res
    con = _db()
    cur = con.execute("INSERT INTO st_sched(name, file_name, sheet, months, firm_month, created_by, created_at) "
                      "VALUES(?,?,?,?,?,?,?)", (F.txt(b.get("title")) or (b.get("name") or "Schedule"), b.get("name"),
                                                s["sheet"], json.dumps(s["months"]), s["firm_month"], _user(), _now()))
    sid = cur.lastrowid
    for ln in s["lines"]:
        con.execute("INSERT INTO st_sched_lines(sched_id, part, part_key, descr, month, qty) VALUES(?,?,?,?,?,?)",
                    (sid, ln["part"], ln["key"], ln["descr"], ln["month"], ln["qty"]))
    con.commit()
    log("stores", "Schedule uploaded", f"{res['parts']} parts, months {', '.join(s['months'])}")
    res.update(saved=True, id=sid)
    return res


def schedules():
    out = _q("SELECT * FROM st_sched ORDER BY id DESC")
    for s in out:
        s["months"] = json.loads(s["months"] or "[]")
        s["parts"] = _one("SELECT COUNT(DISTINCT part_key) n FROM st_sched_lines WHERE sched_id=?", (s["id"],))["n"]
    return dict(schedules=out)


def delete_schedule(sid):
    if not _one("SELECT 1 x FROM st_sched WHERE id=?", (sid,)):
        raise LookupError("Schedule not found")
    con = _db()
    con.execute("DELETE FROM st_sched_lines WHERE sched_id=?", (sid,))
    con.execute("DELETE FROM st_sched WHERE id=?", (sid,))
    con.commit()
    log("stores", "Schedule deleted", f"#{sid}")
    return dict(ok=True)


def _ln(r):
    return dict(kind=r["kind"], rm_kind=r["rm_kind"], rm_name=r["rm_name"], cut_mm=r["cut_mm"], kg_per_piece=r["kg_pp"])


def _match(code, idx):
    if code in idx:
        return code
    best = None
    for m in idx:
        if len(m) >= 8 and code.startswith(m) and len(code) - len(m) <= 2 and (best is None or len(m) > len(best)):
            best = m
    return best


def _lengths(cuts, L, k):
    if not L:
        return None
    n = 0
    for cut, pcs in cuts.items():
        if pcs <= 0 or not cut:
            continue
        n += math.ceil(pcs * k * math.ceil(cut / L)) if cut >= L else math.ceil(pcs * k / math.floor(L / cut))
    return n


def report(sid, month=None, allowance_pct=None, safety=None):
    """What the schedule's month needs: main parts (less those already in stores), child parts (need, in stores,
    still required), and the raw material for the child parts still required (less raw material in stores).
    Safety stock (raw material and bought-out child parts): to buy = needed + safety stock - in stores, so the safety
    stock is still in stores after the month is made. Safety stock = the safety % of what the month needs, or the
    item's own min stock (Master data) where that is more."""
    s = _one("SELECT * FROM st_sched WHERE id=?", (sid,))
    if not s:
        raise LookupError("Schedule not found")
    months = json.loads(s["months"] or "[]")
    m = month or s["firm_month"] or (months[0] if months else None)
    if m not in months:
        raise ValueError(f"The schedule has no month {m}")
    pct = allowance() if allowance_pct in (None, "") else float(allowance_pct)
    if not 0 <= pct <= 50:
        raise ValueError("Allowance must be 0 to 50 %")
    k = 1 + pct / 100
    spct = _pct_arg(safety, safety_pct(), "Safety stock", 100)
    sf = spct / 100
    mins = {r["item_key"]: (r["min_stock"], r["unit"]) for r in _q("SELECT item_key, min_stock, unit FROM st_items "
                                                                    "WHERE min_stock IS NOT NULL AND min_stock > 0")}
    plan = OrderedDict()
    for ln in _q("SELECT * FROM st_sched_lines WHERE sched_id=? AND month=? ORDER BY id", (sid, m)):
        p = plan.setdefault(ln["part_key"], dict(part=ln["part"], descr=ln["descr"], qty=0.0))
        p["qty"] += ln["qty"] or 0
    idx = defaultdict(list)
    for r in _q("SELECT * FROM st_bom ORDER BY main, line_no"):
        idx[r["main"]].append(r)
    cuts = defaultdict(list)
    for c in _q("SELECT * FROM st_cut"):
        cuts[c["code"]].append(c)
    cut1 = {c: v[0] for c, v in cuts.items() if len({(x["rm_name"], x["cut_mm"]) for x in v}) == 1}
    sizes = {r["name"]: r for r in _q("SELECT * FROM st_rm")}
    stock = stock_map()
    st = lambda key: stock.get(key, dict(nos=0, kgs=0, mtrs=0))  # noqa: E731

    mains, child, needs, not_in_bom, uses = [], OrderedDict(), [], [], []
    for key, p in plan.items():
        in_st = st(key)["nos"]
        to_make = max(p["qty"] - max(in_st, 0), 0)
        bk = _match(key, idx)
        mains.append(dict(part=p["part"], name=p["descr"] or (idx[bk][0]["main_name"] if bk else None), planned=p["qty"],
                          in_stores=in_st, to_make=to_make, in_bom=bool(bk)))
        if not bk:
            not_in_bom.append(dict(part=p["part"], name=p["descr"], planned=p["qty"], to_make=to_make))
            continue
        for r in idx[bk]:
            pieces = to_make * (r["per_main"] or 1)
            # the raw material: the cutting details' bar / tube and cutting length where listed, else the BOM's
            rm_name, rm_kind, cut, kgpp, frm = r["rm_name"], r["rm_kind"], r["cut_mm"], r["kg_pp"], None
            ck = F.norm(r["code"]) if r["code"] else key
            cd = cut1.get(ck) or (cut1.get(bk) if not r["code"] else None)
            if r["kind"] != "BOUGHT" and cd and cd["rm_name"]:
                rm_name, rm_kind, frm = cd["rm_name"], cd["rm_kind"], cd["sheet"]
                if cd["cut_mm"]:
                    cut, kgpp = cd["cut_mm"], None
            if r["kind"] in ("CHILD", "BOUGHT"):
                c = child.setdefault(r["code"], dict(code=r["code"], name=r["name"], need=0.0, bought_out=r["kind"] == "BOUGHT",
                                                     made_from=set(), supplier=set(), used_in=[]))
                c["need"] += pieces
                c["name"] = c["name"] or r["name"]
                c["used_in"].append(f"{p['part']} x{(r['per_main'] or 1):g} = {pieces:,.0f}")
                if r["kind"] == "BOUGHT":
                    c["bought_out"] = True
                elif rm_name:
                    c["made_from"].add(rm_name)
                if r["supplier"]:
                    c["supplier"].add(r["supplier"])
            miss = F.missing(dict(kind=r["kind"], rm_kind=rm_kind, rm_name=rm_name, cut_mm=cut, kg_per_piece=kgpp))
            if miss and pieces:
                needs.append(dict(line_id=r["id"], main=p["part"], code=r["code"] or "(own pipe section)", name=r["name"],
                                  rm_written=r["rm_written"], length_written=r["length_written"], missing=miss,
                                  editable=rm_kind in F.LONG_STOCK + ("plate",)))
            if r["kind"] != "BOUGHT" and rm_name and rm_kind not in ("part", "unknown"):
                uses.append(dict(kind=r["kind"], code=r["code"], main=p["part"], pieces=pieces, rm_name=rm_name,
                                 rm_kind=rm_kind, cut=cut, kgpp=kgpp, frm=frm))

    for c in child.values():
        ck = F.norm(c["code"])
        c["in_stores"] = st(ck)["nos"]
        c["short"] = max(c["need"] - max(c["in_stores"], 0), 0)
        c["safety"] = None
        if c["bought_out"]:
            # bought out: the safety stock is ordered too (made parts: their raw material carries it)
            mn = mins.get(ck)
            c["safety"] = max(math.ceil(c["need"] * sf), mn[0] if mn and (mn[1] or "Nos") != "Kgs" else 0)
            c["short"] = max(c["need"] + c["safety"] - max(c["in_stores"], 0), 0)
        c["made_from"] = ", ".join(sorted(c["made_from"]))
        c["supplier"] = ", ".join(sorted(c["supplier"]))
        c["no_part_no"] = not ck or not any(ch.isdigit() for ch in ck) or " " in (c["code"] or "")
    share = {code: (c["short"] / c["need"] if c["need"] else 0) for code, c in child.items()}

    rm = OrderedDict()
    for u in uses:
        f = share.get(u["code"], 1.0) if u["kind"] == "CHILD" else 1.0
        pcs = u["pieces"] * f
        size = sizes.get(u["rm_name"]) or {}
        kgm = size.get("kg_per_m")
        metres = pcs * u["cut"] / 1000 if u["rm_kind"] in F.LONG_STOCK and u["cut"] else None
        kg = pcs * u["kgpp"] if u["kgpp"] else (metres * kgm if metres is not None and kgm else None)
        rname = u["rm_name"]
        if u["rm_kind"] == "plate" and F.sheet_thickness(rname):
            rname = f"Sheet {F.sheet_thickness(rname):g} mm"   # sheets are bought by thickness, whatever the grade text
        r = rm.setdefault(rname, dict(name=rname, aka=set(), kind=u["rm_kind"], type=F.KIND_LABEL.get(u["rm_kind"], u["rm_kind"]),
                                             kg_per_m=kgm, std_len=size.get("std_len"), pieces=0.0, metres=0.0, kg=0.0,
                                             no_kg=0, cuts=defaultdict(float), for_parts=[], from_cutting=0))
        r["aka"].add(u["rm_name"])
        r["pieces"] += pcs
        r["metres"] += metres or 0
        if kg is not None:
            r["kg"] += kg
        elif pcs:
            r["no_kg"] += 1
        if metres is not None:
            r["cuts"][u["cut"]] += pcs
        if u["frm"]:
            r["from_cutting"] += 1
        if pcs:
            r["for_parts"].append(f"{u['code'] or u['main'] + ' (own pipe)'}: {pcs:,.0f} pcs"
                                  + (f" x {u['cut']:g} mm" if u["cut"] else ""))
    raw = []
    for r in rm.values():
        if not r["pieces"]:
            continue
        s_ = st(F.norm(r["name"]))
        in_kg = (s_["kgs"] or 0) + ((s_["mtrs"] or 0) * r["kg_per_m"] if r["kg_per_m"] else 0)
        need_kg = r["kg"] * k
        mn = mins.get(F.norm(r["name"]))
        safety_kg = max(need_kg * sf, mn[0] if mn and (mn[1] or "Kgs") == "Kgs" else 0) if r["kg"] else None
        want_kg = need_kg + (safety_kg or 0)
        L = r["std_len"] if r["kind"] in F.LONG_STOCK else None
        sh = {}
        if r["kind"] == "plate":
            # sheets: Nos in stores are whole 1250 x 2500 sheets; Kgs are turned into sheets by SDEW's sheet table
            skg = F.sheet_kg(F.sheet_thickness(r["name"]))
            names = {F.norm(r["name"])} | {F.norm(a) for a in r["aka"]}
            in_kg = sum((st(n)["kgs"] or 0) + (st(n)["nos"] or 0) * (skg or 0) for n in names)
            sh = dict(sheet=f"{F.SHEET_SIZE} = {skg:g} kg" if skg else None, sheet_kg=skg,
                      sheets_in_stores=round(in_kg / skg, 1) if skg else None,
                      sheets_to_buy=math.ceil(max(want_kg - in_kg, 0) / skg) if skg and r["kg"] and not r["no_kg"] else None)
        lengths = sh.get("sheets_to_buy")
        lengths_note = None
        if r["kind"] != "plate":
            lengths = _lengths(r["cuts"], L, k * (1 + sf))
            if lengths is not None and in_kg > 0 and r["kg_per_m"] and L:
                # lengths for the month + safety stock, less the lengths stores already holds
                held = in_kg / (r["kg_per_m"] * L / 1000)
                lengths = max(math.ceil(lengths - held - 1e-9), 0)
                lengths_note = f"{held:.1f} length(s) in stores taken off"
        raw.append(dict(**sh, name=r["name"], type=r["type"], group=F.rm_group(r["kind"], r["name"], *r["aka"]), pieces=round(r["pieces"]), metres=round(r["metres"] * k, 2) or None,
                        kg=round(need_kg, 2) or None, in_stores_kg=round(in_kg, 2) or None,
                        safety_kg=round(safety_kg, 2) if safety_kg else None,
                        to_buy_kg=round(max(want_kg - in_kg, 0), 2) if r["kg"] else None,
                        lengths=lengths, lengths_note=lengths_note, aka=sorted(r["aka"]), std_len=L, kg_per_m=r["kg_per_m"],
                        no_kg=r["no_kg"], from_cutting=r["from_cutting"], for_parts="; ".join(r["for_parts"])))
    order = {x: i for i, x in enumerate(("tube", "round", "hex", "square", "flat", "plate"))}
    raw.sort(key=lambda x: (order.get(next((kk for kk, v in F.KIND_LABEL.items() if v == x["type"]), ""), 9), x["name"]))
    children = sorted(child.values(), key=lambda c: (c["bought_out"], c["code"] or ""))
    by_type = defaultdict(float)
    for r in raw:
        by_type[r["type"]] += r["to_buy_kg"] or 0
    groups = OrderedDict((g, dict(group=g, items=0, kg=0.0, metres=0.0, safety_kg=0.0, to_buy_kg=0.0, no_kg=0))
                         for g in F.RM_GROUPS)
    for r in raw:
        g = groups[r["group"]]
        g["items"] += 1
        g["kg"] += r["kg"] or 0
        g["metres"] += r["metres"] or 0
        g["to_buy_kg"] += r["to_buy_kg"] or 0
        g["safety_kg"] += r["safety_kg"] or 0
        g["no_kg"] += 1 if (r["no_kg"] or not r["kg"]) else 0
    rm_groups = [dict(g, kg=round(g["kg"], 2), metres=round(g["metres"], 2), to_buy_kg=round(g["to_buy_kg"], 2),
                      safety_kg=round(g["safety_kg"], 2))
                 for g in groups.values()]
    return dict(schedule=dict(id=s["id"], name=s["name"], file_name=s["file_name"]), month=m, months=months,
                allowance_pct=pct, safety_pct=spct, mains=mains, child_parts=children, raw_material=raw, rm_groups=rm_groups, needs_input=needs,
                not_in_bom=not_in_bom, to_buy_kg_by_type={t: round(v, 1) for t, v in by_type.items()},
                summary=dict(main_parts=len(mains), planned=sum(x["planned"] for x in mains),
                             to_make=sum(x["to_make"] for x in mains), child_parts=len(children),
                             short=sum(1 for c in children if c["short"] > 0),
                             bought_out_short=sum(1 for c in children if c["short"] > 0 and c["bought_out"]),
                             raw_sizes=len(raw)))


def _sheet_note(r):
    t = f"{r['sheets_in_stores']:g} sheet(s) in stores" if r.get("sheets_in_stores") else "no sheets in stores"
    if r["no_kg"]:
        t += (f"; {r['no_kg']} part(s) cut by the supplier from whole sheets (pieces per sheet not fixed): "
              "give the pieces and sheets to the supplier")
    return t


def report_xlsx(sid, month=None, allowance_pct=None, safety=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    R = report(sid, month, allowance_pct, safety)
    pct, mon, spct = R["allowance_pct"], R["month"], R["safety_pct"]
    wb = Workbook()
    fill, red = PatternFill("solid", fgColor="DDEBF7"), PatternFill("solid", fgColor="F8D7DA")

    def sheet(ws, head, data, widths):
        ws.append(head)
        for c in ws[1]:
            c.font, c.fill, c.alignment = Font(bold=True), fill, Alignment(wrap_text=True, vertical="top")
        for r in data:
            ws.append(r)
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i)].width = w
        ws.freeze_panes = "B2"

    ws = wb.active
    ws.title = "Still required"
    sheet(ws, ["Child part no", "Name", "Made / bought out", f"Needed for {mon}", f"Safety stock {spct:g}% (bought out)",
               "In stores", "Still required / to order", "Used in (main part x per piece = count)", "Made from (raw material)",
               "Supplier"],
          [[c["code"], c["name"], "Bought out" if c["bought_out"] else "Made from our raw material", round(c["need"]),
            c.get("safety"), round(c["in_stores"]), round(c["short"]), "; ".join(c["used_in"]), c["made_from"], c["supplier"]]
           for c in R["child_parts"] if c["short"] > 0], (18, 32, 16, 12, 12, 10, 12, 60, 28, 26))
    for row in ws.iter_rows(min_row=2):
        row[6].fill = red
    ws = wb.create_sheet("All child parts")
    sheet(ws, ["Child part no", "Name", "Made / bought out", f"Needed for {mon}", f"Safety stock {spct:g}%", "In stores",
               "Still required / to order", "Used in", "Made from", "Supplier"],
          [[c["code"], c["name"], "Bought out" if c["bought_out"] else "Made", round(c["need"]), c.get("safety"),
            round(c["in_stores"]), round(c["short"]), "; ".join(c["used_in"]), c["made_from"], c["supplier"]]
           for c in R["child_parts"]],
          (18, 32, 12, 12, 12, 10, 12, 60, 28, 26))
    ws = wb.create_sheet("Raw material to buy")
    sheet(ws, ["Raw material", "Kind", "Pieces to make", f"Metres +{pct:g}%", f"Kg needed +{pct:g}%",
               f"Safety stock kg ({spct:g}%)", "Kg in stores", "Kg to buy (needed + safety - in stores)", "Bought length (mm) / sheet", f"Lengths / sheets to buy (+{pct:g}%)", "Kg per metre", "Note", "For"],
          [[r["name"], r.get("group") or r["type"], r["pieces"], r["metres"], r["kg"], r.get("safety_kg"), r["in_stores_kg"],
            r["to_buy_kg"], r.get("sheet") or r["std_len"],
            r["lengths"], round(r["kg_per_m"], 4) if r["kg_per_m"] else None,
            "; ".join(x for x in [_sheet_note(r) if r.get("sheet_kg") else (f"{r['no_kg']} part(s) without kg" if r["no_kg"] else ""),
                                  "size and length from cutting details" if r["from_cutting"] else ""] if x),
            r["for_parts"]] for r in R["raw_material"]]
          + [[]] + [[f"Total {g['group']}", f"{g['items']} size(s)", None, g["metres"] or None, g["kg"] or None,
                     g.get("safety_kg") or None, None, g["to_buy_kg"] or None, None, None, None, f"{g['no_kg']} size(s) without kg" if g["no_kg"] else ""]
                    for g in R.get("rm_groups", []) if g["items"]],
          (30, 13, 11, 11, 12, 12, 11, 14, 11, 12, 10, 30, 70))
    ws = wb.create_sheet("Main parts")
    sheet(ws, ["Main part", "Name", f"Planned {mon}", "In stores", "To make", "In the BOM"],
          [[x["part"], x["name"], x["planned"], x["in_stores"], x["to_make"], "yes" if x["in_bom"] else "NO - load its BOM"]
           for x in R["mains"]], (16, 34, 12, 10, 10, 18))
    ws = wb.create_sheet("Needs input")
    sheet(ws, ["Main part", "Child part", "Raw material as written", "Length as written", "What is missing"],
          [[n["main"], n["code"], n["rm_written"], n["length_written"], n["missing"]] for n in R["needs_input"]]
          + [[x["part"], "", "", "", "not in the BOM: nothing worked out for it"] for x in R["not_in_bom"]],
          (16, 30, 34, 16, 50))
    ws = wb.create_sheet("How it was worked out")
    S = R["summary"]
    for t in [f"Schedule: {R['schedule']['name']} - {mon}: {S['main_parts']} main parts, {S['planned']:,.0f} planned, "
              f"{S['to_make']:,.0f} to make after the main parts already in stores.",
              f"Child parts: {S['child_parts']}, still required: {S['short']} ({S['bought_out_short']} bought out).",
              "Needed = (planned - main parts in stores) x pieces per main part (BOM 2026-27 + DBR child-parts sheet).",
              "Still required = needed - in stores (stores book: opening stock + came in + counts - given out).",
              "Raw material: only for the child parts still required (made from SDEW's raw material) and the main parts' "
              "own pipe sections; bought-out parts need none. Bar / tube and cutting length from CUTTING_DETAILS where "
              "listed, else the BOM's size and finish length; kg from the BOM's kg per piece where there is no cutting "
              f"length. {pct:g}% allowance added. Raw material in stores (Kgs, or Mtrs x kg per metre) is taken off.",
              f"Safety stock: {R['safety_pct']:g}% of what the month needs (or the item's own min stock in Master data, "
              "where that is more) is kept in stores, for the raw material and the bought-out child parts. To buy = "
              "needed + safety stock - in stores, so the safety stock is still in stores after the month is made.",
              "Lengths to buy: whole pieces per bought length, per cut length (needed + safety stock), rounded up, less "
              "the lengths stores already holds.",
              f"Sheet metal: standard sheet {F.SHEET_SIZE}; one sheet weighs "
              + ", ".join(f"{t:g} mm {w:g} kg" for t, w in F.SHEET_KG.items())
              + ". Sheet parts are cut by the supplier from whole sheets, so they show pieces and sheets in stores; "
              "sheets to buy only where every part has a kg per piece."]:
        ws.append([t])
    ws.column_dimensions["A"].width = 150
    out = io.BytesIO()
    wb.save(out)
    name = f"Stores requirement {R['schedule']['name']} {mon}.xlsx".replace("/", "-")
    return out.getvalue(), name


# ------------------------------------------------------------------ master data: every part and raw material
MASTER_FIELDS = ("name", "unit", "kind", "raw_material", "spec", "cut_mm", "kg_pp", "supplier", "min_stock", "note",
                 "other_names")
KIND_NAMES = {"MAIN": "Main part", "CHILD": "Child part (made)", "BOUGHT": "Bought out", "RAW": "Raw material",
              "OTHER": "Other part", "NEW": "New (from an entry)"}


def _extra(con=None):
    """master_extra.json (sheet parts, the shop's own names): the PC folder, else the copy in the database."""
    from . import seeds
    try:
        d, _ = seeds.load(con or _db(), "master_extra.json")
    except Exception:  # noqa: BLE001 - a bad copy must not stop the master being built
        d = None
    return d or {}


def _master_add(con, item, key, source, supplier=None):
    """An item typed in an entry that the master does not have yet joins it (kind NEW)."""
    if not key or con.execute("SELECT 1 FROM st_items WHERE item_key=?", (key,)).fetchone():
        return
    first = item.split(" ")[0]
    part = first if F.norm(first) == key else None
    name = item[len(first):].strip() if part else item
    con.execute("INSERT INTO st_items(item_key, part_no, name, kind, unit, supplier, source, created_at, updated_at, updated_by) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)", (key, part, name or None, "NEW", None, supplier, source, _now(), _now(), _user()))


def build_master(con, extra=None):
    """One row per part / raw material from everything loaded: BOM 2026-27 + child-parts sheet (main parts, child
    parts, bought out, with raw material, cut length, kg per piece, supplier, used in), cutting details (bar / tube
    and cutting length), SHEET PARTS (sheet thickness and grade), the shop's own names (MDU list), raw material sizes
    and the opening stock. Fields changed on the screen (edited) are kept when it is built again."""
    extra = extra or {}
    items = OrderedDict()

    def put(key, **kw):
        if not key:
            return None
        it = items.setdefault(key, dict(item_key=key, part_no=None, name=None, kind=None, unit=None, raw_material=None,
                                        spec=None, cut_mm=None, kg_pp=None, supplier=set(), used_in=set(),
                                        other_names=set(), source=set()))
        for k, v in kw.items():
            if v in (None, "", set()):
                continue
            if isinstance(it.get(k), set):
                it[k] |= v if isinstance(v, set) else {v}
            elif it.get(k) in (None, ""):
                it[k] = v
        return it

    bom = [dict(r) for r in con.execute("SELECT * FROM st_bom ORDER BY main, line_no").fetchall()]
    for r in bom:
        put(r["main"], part_no=r["main"], name=r["main_name"], kind="MAIN", unit="Nos", source="BOM")
    for r in bom:
        if r["kind"] in ("CHILD", "BOUGHT") and r["code"]:
            key = F.norm(r["code"])
            put(key, part_no=r["code"], name=r["name"], kind="BOUGHT" if r["kind"] == "BOUGHT" else "CHILD", unit="Nos",
                raw_material=r["rm_name"] if r["kind"] == "CHILD" else "Supplier's own material",
                spec=r["rm_written"], cut_mm=r["cut_mm"], kg_pp=r["kg_pp"], supplier=r["supplier"],
                used_in=f"{r['main']} x{(r['per_main'] or 1):g}", source="BOM")
            if r["kind"] == "BOUGHT":
                items[key]["kind"] = "BOUGHT"
        elif r["kind"] == "OWN" and r["rm_name"]:
            put(F.norm(r["rm_name"]), used_in=f"{r['main']} (own pipe, {r['cut_mm'] or '?'} mm)")
    for c in con.execute("SELECT * FROM st_cut").fetchall():
        c = dict(c)
        it = items.get(c["code"])
        if it is None:
            it = put(c["code"], part_no=c["code"], name=c["name"], kind="MAIN" if c["sheet"] == "PIPES" and c["code"] in items else "CHILD",
                     unit="Nos", source="Cutting details")
        if it is not None and c["rm_name"]:
            it["raw_material"] = c["rm_name"]
            if c["cut_mm"]:
                it["cut_mm"] = c["cut_mm"]
            it["spec"] = it["spec"] or c["grade"]
            it["source"].add("Cutting details")
    for sp in extra.get("sheet_parts", []):
        it = put(sp["code"], part_no=sp["code"], name=sp.get("name"), kind="CHILD", unit="Nos", source="Sheet parts")
        if it is not None:
            it["spec"] = it["spec"] or sp.get("spec")
            if not it["raw_material"] and sp.get("spec"):
                it["raw_material"] = f"Sheet: {sp['spec']}"
    for nk in extra.get("nicknames", []):
        if nk["code"] in items:
            items[nk["code"]]["other_names"].add(nk["nickname"])
        else:
            put(nk["code"], part_no=nk["code"], name=nk["nickname"], kind="OTHER", unit="Nos", source="MDU list")
    for r in con.execute("SELECT * FROM st_rm").fetchall():
        r = dict(r)
        put(F.norm(r["name"]), name=r["name"], kind="RAW", unit="Kgs",
            spec=(f"{r['kg_per_m']:.4f} kg/m" if r["kg_per_m"] else None), source="Raw material sizes")
    for m in con.execute("SELECT item, item_key FROM st_moves WHERE removed=0 AND kind='OPEN'").fetchall():
        m = dict(m)
        first = m["item"].split(" ")[0]
        put(m["item_key"], part_no=first if F.norm(first) == m["item_key"] else None,
            name=m["item"][len(first):].strip() or m["item"], kind="OTHER", unit="Nos", source="Opening stock")
        items[m["item_key"]]["source"].add("Opening stock")

    old = {r["item_key"]: dict(r) for r in con.execute("SELECT * FROM st_items").fetchall()}
    now = _now()
    inserts = []
    for key, it in items.items():
        row = {k: (", ".join(sorted(v)) if isinstance(v, set) else v) for k, v in it.items()}
        o = old.get(key)
        if o:
            for f in (o.get("edited") or "").split(","):     # what was changed on the screen stays
                if f:
                    row[f] = o.get(f)
            row["min_stock"], row["note"] = o.get("min_stock"), o.get("note")
            con.execute("UPDATE st_items SET part_no=?, name=?, kind=?, unit=?, raw_material=?, spec=?, cut_mm=?, kg_pp=?, "
                        "supplier=?, used_in=?, other_names=?, min_stock=?, note=?, source=?, updated_at=? WHERE item_key=?",
                        (row["part_no"], row["name"], row["kind"], row["unit"], row["raw_material"], row["spec"], row["cut_mm"],
                         row["kg_pp"], row["supplier"] or None, row["used_in"] or None, row["other_names"] or None,
                         row["min_stock"], row["note"], row["source"], now, key))
        else:
            inserts.append((key, row["part_no"], row["name"], row["kind"], row["unit"], row["raw_material"], row["spec"],
                            row["cut_mm"], row["kg_pp"], row["supplier"] or None, row["used_in"] or None,
                            row["other_names"] or None, row["source"], now, now, "master"))
    if inserts:
        con.executemany("INSERT INTO st_items(item_key, part_no, name, kind, unit, raw_material, spec, cut_mm, kg_pp, supplier, "
                        "used_in, other_names, source, created_at, updated_at, updated_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        inserts)
    con.commit()
    return len(items)


def safety_levels(month=None):
    """What stores should always hold this month: the safety % of the month's requirement, per item (bought-out
    child parts in Nos, raw material in Kgs; made child parts carry it in their raw material). The month's requirement: the SDEW schedules released by Production for the month (all
    plants), else the newest schedule uploaded in Stores that has the month. {month, pct, schedules, levels}"""
    month = month or date.today().strftime("%Y-%m")
    pct = safety_pct()
    sids = []
    try:
        sids = [r["stores_sched_id"] for r in _q("SELECT stores_sched_id FROM pr_sched WHERE status='RELEASED' AND month=? "
                                                 "AND stores_sched_id IS NOT NULL", (month,))]
    except Exception:  # noqa: BLE001 - Production not used yet
        sids = []
    if not sids:
        for r in _q("SELECT id, months FROM st_sched ORDER BY id DESC LIMIT 100"):
            try:
                if month in json.loads(r["months"] or "[]"):
                    sids = [r["id"]]
                    break
            except (TypeError, ValueError):
                continue
    levels, names = defaultdict(float), []
    units = {}
    keys = {r["item_key"] for r in _q("SELECT item_key FROM st_items")}
    for sid in sids:
        try:
            R = report(sid, month, None, pct)
        except (LookupError, ValueError):
            continue
        names.append(R["schedule"]["name"])
        for c in R["child_parts"]:
            if c["need"] and c["bought_out"]:      # made parts: their raw material carries the safety stock
                k = F.norm(c["code"])
                levels[k] += c["need"] * pct / 100
                units[k] = "Nos"
        for r in R["raw_material"]:
            if r["kg"]:
                # the master item of this size: its name, or a name it was written under (sheets: "Sheet/plate 6 mm")
                k = next((F.norm(n) for n in [r["name"], *(r.get("aka") or [])] if F.norm(n) in keys), F.norm(r["name"]))
                levels[k] += r["kg"] * pct / 100
                units[k] = "Kgs"
    return dict(month=month, pct=pct, schedules=names,
                levels={k: dict(level=round(v, 2), unit=units[k]) for k, v in levels.items()})


def master(q="", kind="", below=False):
    """The master with what stores holds now, and how much came in / went out since the opening stock; each item's
    safety stock (the safety % of this month's requirement, or its own min stock where that is more) and whether
    stores holds less."""
    _db()
    stock = stock_map()
    try:
        SL = safety_levels()
    except Exception:  # noqa: BLE001 - the master still opens
        import traceback
        traceback.print_exc()
        SL = dict(month=None, pct=safety_pct(), schedules=[], levels={})
    moves = {r["k"]: r for r in _q(
        "SELECT item_key k, SUM(CASE WHEN kind='OPEN' THEN COALESCE(nos,0) ELSE 0 END) opening, "
        "SUM(CASE WHEN kind='IN' THEN COALESCE(nos,0) ELSE 0 END) came_in, "
        "SUM(CASE WHEN kind='OUT' THEN COALESCE(nos,0) ELSE 0 END) given_out, "
        "SUM(CASE WHEN kind='COUNT' THEN COALESCE(nos,0) ELSE 0 END) counted, "
        "MAX(CASE WHEN kind='IN' THEN mdate END) last_in, MAX(CASE WHEN kind='OUT' THEN mdate END) last_out "
        "FROM st_moves WHERE removed=0 GROUP BY item_key")}
    qn = F.norm(q)
    out, counts = [], defaultdict(int)
    for it in _q("SELECT * FROM st_items ORDER BY kind, item_key"):
        counts[it["kind"]] += 1
        if kind and it["kind"] != kind:
            continue
        hay = F.norm(" ".join(str(it.get(f) or "") for f in ("item_key", "part_no", "name", "other_names", "raw_material", "used_in", "supplier")))
        if qn and qn not in hay:
            continue
        s = stock.get(it["item_key"], dict(nos=0, kgs=0, mtrs=0))
        m = moves.get(it["item_key"], {})
        lv = SL["levels"].get(it["item_key"])
        unit = (lv or {}).get("unit") or ("Kgs" if it["unit"] == "Kgs" or it["kind"] == "RAW" else "Nos")
        level, frm = (lv["level"], f"{SL['pct']:g}% of the month's need") if lv and lv["level"] else (None, None)
        if it["min_stock"] and (level is None or it["min_stock"] > level):
            level, frm = it["min_stock"], "min stock (Master data)"
        have = _have(it, s, unit)
        low = bool(level) and round(have, 3) < round(level, 3)
        if below and not low:
            continue
        out.append({**it, "safety_level": level, "safety_unit": unit if level else None, "safety_from": frm, "kind_name": KIND_NAMES.get(it["kind"], it["kind"]), "stock": s,
                    "opening": m.get("opening") or 0, "came_in": m.get("came_in") or 0, "given_out": m.get("given_out") or 0,
                    "counted": m.get("counted") or 0, "last_in": m.get("last_in"), "last_out": m.get("last_out"), "low": low})
    n_below = sum(1 for x in out if x["low"]) if below else None
    return dict(items=out, count=len(out), kinds={k: dict(name=KIND_NAMES.get(k, k), n=v) for k, v in counts.items()},
                safety=dict(month=SL["month"], pct=SL["pct"], schedules=SL["schedules"]),
                below=n_below if below else _count_below(SL, stock))


def _have(it, s, unit):
    """What stores holds in the unit of the safety level: sheets kept in Nos count at their weight."""
    if unit != "Kgs":
        return s["nos"]
    kg = s["kgs"] or 0
    if s["nos"] and it.get("kind") == "RAW" and "SHEET" in (it.get("name") or it.get("item_key") or "").upper():
        t = F.sheet_thickness(it.get("name") or it.get("item_key") or "")
        skg = F.sheet_kg(t) if t else None
        if skg:
            kg += s["nos"] * skg
    return kg


def _count_below(SL, stock):
    n = 0
    for it in _q("SELECT item_key, name, kind, unit, min_stock FROM st_items"):
        lv = SL["levels"].get(it["item_key"])
        level = lv["level"] if lv and lv["level"] else None
        unit = (lv or {}).get("unit") or ("Kgs" if it["unit"] == "Kgs" or it["kind"] == "RAW" else "Nos")
        if it["min_stock"] and (level is None or it["min_stock"] > level):
            level = it["min_stock"]
        s = stock.get(it["item_key"], dict(nos=0, kgs=0, mtrs=0))
        if level and round(_have(it, s, unit), 3) < round(level, 3):
            n += 1
    return n


def update_item(key, b):
    it = _one("SELECT * FROM st_items WHERE item_key=?", (key,))
    if not it:
        raise LookupError("Not in the master")
    sets, edited = {}, set(filter(None, (it["edited"] or "").split(",")))
    for f in MASTER_FIELDS:
        if f not in b:
            continue
        v = b[f]
        if f in ("cut_mm", "kg_pp", "min_stock"):
            v = _num(v, f.replace("_", " "))
        elif f == "kind":
            v = (v or "").upper()
            if v not in KIND_NAMES:
                raise ValueError("Kind must be one of " + ", ".join(KIND_NAMES))
        else:
            v = F.txt(v)[:500] or None
        sets[f] = v
        if f not in ("min_stock", "note"):
            edited.add(f)
    if not sets:
        return it
    con = _db()
    con.execute(f"UPDATE st_items SET {', '.join(f + '=?' for f in sets)}, edited=?, updated_at=?, updated_by=? WHERE item_key=?",
                (*sets.values(), ",".join(sorted(edited)), _now(), _user(), key))
    con.commit()
    log("stores", "Master changed", f"{key}: " + ", ".join(f"{k} = {v}" for k, v in sets.items()))
    return _one("SELECT * FROM st_items WHERE item_key=?", (key,))


def add_item(b):
    item = F.txt(b.get("part_no") or b.get("name"))
    if not item:
        raise ValueError("Type the part number or the name")
    key = F.item_key(item)
    if _one("SELECT 1 x FROM st_items WHERE item_key=?", (key,)):
        raise ValueError(f"{item} is already in the master")
    con = _db()
    con.execute("INSERT INTO st_items(item_key, part_no, name, kind, unit, source, created_at, updated_at, updated_by) "
                "VALUES(?,?,?,?,?,?,?,?,?)", (key, F.txt(b.get("part_no")) or None, F.txt(b.get("name")) or None,
                                             (b.get("kind") or "OTHER").upper(), b.get("unit") or "Nos", "Added on the screen",
                                             _now(), _now(), _user()))
    con.commit()
    update_item(key, {k: v for k, v in b.items() if k in MASTER_FIELDS and k not in ("name",)})
    log("stores", "Master item added", item)
    return _one("SELECT * FROM st_items WHERE item_key=?", (key,))


def master_xlsx(kind=""):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    M = master("", kind)
    wb = Workbook()
    ws = wb.active
    ws.title = "Stores master"
    head = ["Part no / item", "Name", "Kind", "In stores now (Nos)", "Kgs", "Mtrs", "Opening (03-Dec count)", "Came in",
            "Given out", "Count corrections", "Last came in", "Last given out", "Min stock", "Safety stock now", "Below safety stock",
            "Raw material", "Grade / spec", "Cut length (mm)", "Kg per piece", "Supplier", "Used in (main part x per piece)", "Shop names", "Source", "Note"]
    ws.append(head)
    for c in ws[1]:
        c.font, c.fill, c.alignment = Font(bold=True), PatternFill("solid", fgColor="DDEBF7"), Alignment(wrap_text=True, vertical="top")
    for it in M["items"]:
        s = it["stock"]
        ws.append([it["part_no"] or it["item_key"], it["name"], it["kind_name"], s["nos"], s["kgs"] or None, s["mtrs"] or None,
                   it["opening"] or None, it["came_in"] or None, it["given_out"] or None, it["counted"] or None,
                   it["last_in"], it["last_out"], it["min_stock"],
                   f"{it['safety_level']:g} {it['safety_unit']} ({it['safety_from']})" if it["safety_level"] else None,
                   "BELOW" if it["low"] else None, it["raw_material"], it["spec"], it["cut_mm"], it["kg_pp"],
                   it["supplier"], it["used_in"], it["other_names"], it["source"], it["note"]])
    for i, w in enumerate((16, 30, 16, 12, 9, 9, 12, 10, 10, 10, 12, 12, 9, 30, 10, 28, 26, 10, 10, 24, 40, 24, 22, 24)):
        ws.column_dimensions[ws.cell(1, i + 1).column_letter].width = w
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), f"Stores master {date.today().isoformat()}.xlsx"
