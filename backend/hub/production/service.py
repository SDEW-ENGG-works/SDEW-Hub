"""Production: TAFE schedule revisions and SDEW's own month schedule (draft -> released, with versions).

Tables (own, pr_*):
  pr_tafe_rev     one row per TAFE schedule revision received (month it is for, revision no, file, date received)
  pr_tafe_lines   its parts and quantities, per month column of the file
  pr_sched        SDEW's schedule for a month: version, DRAFT / RELEASED / SUPERSEDED, what it was started from,
                  the Stores schedule it was sent to
  pr_sched_lines  its lines: part, qty, reason, customer, note
A released schedule is written into the Stores app's schedules (st_sched / st_sched_lines) through the Stores app's
own code, so its Schedule report and the 'Parts to procure' here use the same BOM and stock.
"""
import base64
import io
import json
from collections import OrderedDict
from datetime import date, datetime

from ..db import get_db, log, one, read_many, rows
from ..stores import files as SF
from ..stores import service as SS

REASONS = ("TAFE schedule", "TAFE pending / backlog", "Forecast", "Other customer", "Other")
STATUS = ("DRAFT", "RELEASED", "SUPERSEDED")

_TABLES = [
    """CREATE TABLE IF NOT EXISTS pr_tafe_rev(
        id INTEGER PRIMARY KEY AUTOINCREMENT, month TEXT, rev_no INTEGER, label TEXT, file_name TEXT, sheet TEXT,
        months TEXT, received_on TEXT, note TEXT, created_by TEXT, created_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS pr_tafe_lines(
        id INTEGER PRIMARY KEY AUTOINCREMENT, rev_id INTEGER, part TEXT, part_key TEXT, descr TEXT, month TEXT,
        qty REAL)""",
    "CREATE INDEX IF NOT EXISTS ix_pr_tafe_lines ON pr_tafe_lines(rev_id)",
    """CREATE TABLE IF NOT EXISTS pr_sched(
        id INTEGER PRIMARY KEY AUTOINCREMENT, month TEXT, version INTEGER, status TEXT, based_on TEXT, note TEXT,
        created_by TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT, released_by TEXT, released_at TEXT,
        stores_sched_id INTEGER)""",
    """CREATE TABLE IF NOT EXISTS pr_sched_lines(
        id INTEGER PRIMARY KEY AUTOINCREMENT, sched_id INTEGER, line_no INTEGER, part TEXT, part_key TEXT,
        descr TEXT, qty REAL, reason TEXT, customer TEXT, note TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_pr_sched_lines ON pr_sched_lines(sched_id)",
]
_ready = False


def _db():
    global _ready
    con = get_db()
    if not _ready:
        for sql in _TABLES:
            con.execute(sql)
        con.commit()
        # 17 Dec 2026: TAFE schedules and SDEW schedules are per plant (DBR, MDU ...); earlier rows were DBR
        for table in ("pr_tafe_rev", "pr_sched"):
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})").fetchall()]
            if "plant" not in cols:
                try:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN plant TEXT")
                    con.commit()
                except Exception as e:  # noqa: BLE001
                    if "duplicate column" not in str(e).lower():
                        raise
            con.execute(f"UPDATE {table} SET plant='DBR' WHERE plant IS NULL OR plant=''")
        con.commit()
        _ready = True
    return con


def plants():
    """TAFE plants with their Tally party (the Supplementary Bill's Settings > Plants, read only)."""
    try:
        from ..grin.services.defaults import plants as _p
        out = [dict(code=p["code"], party=p.get("party") or "") for p in _p() if p.get("code")]
    except Exception:  # noqa: BLE001
        out = []
    return out or [dict(code="DBR", party=""), dict(code="MDU", party="")]


def _plant(v):
    p = SF.txt(v).upper() or "DBR"
    codes = [x["code"].upper() for x in plants()]
    if p not in codes:
        raise ValueError(f"Plant must be one of {', '.join(codes)}")
    return p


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


def _month(v):
    m = SF.month_of(v) if v else None
    if not m:
        raise ValueError("Choose the month (e.g. 2026-12)")
    return m


def mon_label(m):
    try:
        return datetime.strptime(m, "%Y-%m").strftime("%b'%y")
    except (TypeError, ValueError):
        return m or ""


def _b64(data):
    try:
        return base64.b64decode((data or "").split(",")[-1])
    except Exception:  # noqa: BLE001
        raise ValueError("The file could not be read")


def _match(key, keys):
    """A part in another list: the same number, or the same with up to 2 letters / digits more or less at the end
    (1827A0270169 = 1827A02701), as in the Stores app."""
    if key in keys:
        return key
    best = None
    for k in keys:
        a, b = (k, key) if len(k) <= len(key) else (key, k)
        if len(a) >= 8 and b.startswith(a) and len(b) - len(a) <= 2 and (best is None or len(k) > len(best)):
            best = k
    return best


# ------------------------------------------------------------------ TAFE revisions
def upload_tafe(b):
    """Check (save false) or keep (save true) one TAFE revision. Its month is the firm month of the file unless
    chosen; the revision number follows the last one kept for that month."""
    content = _b64(b.get("data"))
    s = SF.read_schedule(content, b.get("name") or "schedule.xlsx", b.get("sheet") or None)
    month = SF.month_of(b.get("month")) if b.get("month") else s["firm_month"]
    plant = _plant(b.get("plant"))
    if month not in s["months"]:
        raise ValueError(f"The file has no column for {mon_label(month)}; it has {', '.join(mon_label(x) for x in s['months'])}")
    last = _one("SELECT MAX(rev_no) n FROM pr_tafe_rev WHERE month=? AND plant=?", (month, plant))["n"] or 0
    lines = [x for x in s["lines"] if x["month"] == month]
    if not lines:
        raise ValueError(f"The {mon_label(month)} column of sheet \"{s['sheet']}\" has no quantities: nothing to keep. "
                         "Check that it is the right sheet and that the quantities are numbers.")
    prev = _one("SELECT id FROM pr_tafe_rev WHERE month=? AND plant=? ORDER BY rev_no DESC LIMIT 1", (month, plant))
    changes = _diff(_rev_qty(prev["id"], month) if prev else {}, {x["key"]: (x["part"], x["descr"], x["qty"]) for x in lines})
    res = dict(sheet=s["sheet"], sheets=s["sheets"], months=s["months"], month=month, plant=plant, rev_no=last + 1,
               parts=len(lines), total=sum(x["qty"] for x in lines), changes=changes, saved=False,
               compared_with=f"R{last}" if prev else None)
    if not b.get("save"):
        return res
    received = (b.get("received_on") or date.today().isoformat())[:10]
    con = _db()
    cur = con.execute("INSERT INTO pr_tafe_rev(month, rev_no, label, file_name, sheet, months, received_on, note, created_by, "
                      "created_at, plant) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (month, last + 1, SF.txt(b.get("label"))[:100] or None, b.get("name"), s["sheet"],
                       json.dumps(s["months"]), received, SF.txt(b.get("note"))[:500] or None, _user(), _now(), plant))
    rid = cur.lastrowid
    con.executemany("INSERT INTO pr_tafe_lines(rev_id, part, part_key, descr, month, qty) VALUES(?,?,?,?,?,?)",
                    [(rid, x["part"], x["key"], x["descr"], x["month"], x["qty"]) for x in s["lines"]])
    con.commit()
    log("production", "TAFE schedule revision kept", f"{plant} {mon_label(month)} R{last + 1}: {len(lines)} parts")
    res.update(saved=True, id=rid)
    return res


def _rev_qty(rid, month, rows_=None):
    out = OrderedDict()
    if rows_ is None:
        rows_ = _q("SELECT part, part_key, descr, qty FROM pr_tafe_lines WHERE rev_id=? AND month=? ORDER BY id", (rid, month))
    for r in rows_:
        p = out.get(r["part_key"])
        out[r["part_key"]] = (r["part"], r["descr"], (p[2] if p else 0) + (r["qty"] or 0))
    return out


def _diff(old, new):
    """What changed from one revision to the next: added, removed, quantity up / down."""
    out = []
    for k, (part, descr, q) in new.items():
        o = old.get(k)
        if not o:
            out.append(dict(part=part, descr=descr, old=None, new=q, change="added"))
        elif abs((o[2] or 0) - q) > 1e-9:
            out.append(dict(part=part, descr=descr, old=o[2], new=q, change="up" if q > o[2] else "down"))
    for k, (part, descr, q) in old.items():
        if k not in new:
            out.append(dict(part=part, descr=descr, old=q, new=None, change="removed"))
    return out


def tafe_revs(month=None, plant=None):
    conds, args = [], []
    if month:
        conds.append("month=?"); args.append(_month(month))
    if plant:
        conds.append("plant=?"); args.append(_plant(plant))
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    args = tuple(args)
    out = _q(f"SELECT * FROM pr_tafe_rev {where} ORDER BY month DESC, rev_no DESC", args)
    for r in out:
        t = _one("SELECT COUNT(DISTINCT part_key) n, SUM(qty) q FROM pr_tafe_lines WHERE rev_id=? AND month=?",
                 (r["id"], r["month"]))
        r.update(parts=t["n"] or 0, total=t["q"] or 0, month_label=mon_label(r["month"]),
                 months=[mon_label(x) for x in json.loads(r["months"] or "[]")])
    return dict(revisions=out)


def delete_tafe(rid):
    r = _one("SELECT * FROM pr_tafe_rev WHERE id=?", (rid,))
    if not r:
        raise LookupError("Revision not found")
    con = _db()
    con.execute("DELETE FROM pr_tafe_lines WHERE rev_id=?", (rid,))
    con.execute("DELETE FROM pr_tafe_rev WHERE id=?", (rid,))
    con.commit()
    log("production", "TAFE schedule revision removed", f"{r['plant']} {mon_label(r['month'])} R{r['rev_no']}")
    return dict(ok=True)


def tafe_compare(month, plant=None):
    """Every part of every revision for the month, one column per revision, and what changed in the last one."""
    month, plant = _month(month), _plant(plant)
    revs = _q("SELECT * FROM pr_tafe_rev WHERE month=? AND plant=? ORDER BY rev_no", (month, plant))
    parts = OrderedDict()
    for i, r in enumerate(revs):
        for k, (part, descr, q) in _rev_qty(r["id"], month).items():
            p = parts.setdefault(k, dict(part=part, descr=descr, qty=[None] * len(revs)))
            p["qty"][i] = q
            p["descr"] = p["descr"] or descr
    out = []
    for p in parts.values():
        q = p["qty"]
        last, before = (q[-1], q[-2]) if len(q) >= 2 else (q[-1] if q else None, None)
        p["changed"] = len(q) >= 2 and (last or 0) != (before or 0)
        out.append(p)
    return dict(month=month, month_label=mon_label(month), plant=plant,
                revisions=[dict(id=r["id"], rev_no=r["rev_no"], label=r["label"], received_on=r["received_on"],
                                file_name=r["file_name"]) for r in revs], parts=out)


# ------------------------------------------------------------------ SDEW schedules
def months():
    ms = {r["month"] for r in _q("SELECT DISTINCT month FROM pr_tafe_rev")} | {r["month"] for r in _q("SELECT DISTINCT month FROM pr_sched")}
    try:
        parts = SS._q("SELECT main, MAX(main_name) name FROM st_bom GROUP BY main ORDER BY main")
    except Exception:  # noqa: BLE001
        parts = []
    return dict(months=[dict(month=m, label=mon_label(m)) for m in sorted(ms, reverse=True)], reasons=list(REASONS),
                parts=[dict(part=p["main"], name=p["name"]) for p in parts if p["main"]], plants=plants())


def schedules(month=None, plant=None):
    conds, args = [], []
    if month:
        conds.append("month=?"); args.append(_month(month))
    if plant:
        conds.append("plant=?"); args.append(_plant(plant))
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    out = _q(f"SELECT * FROM pr_sched {where} ORDER BY month DESC, plant, version DESC", tuple(args))
    for s in out:
        t = _one("SELECT COUNT(*) n, SUM(qty) q FROM pr_sched_lines WHERE sched_id=?", (s["id"],))
        s.update(lines=t["n"] or 0, total=t["q"] or 0, month_label=mon_label(s["month"]))
    return dict(schedules=out)


def _sched(sid):
    s = _one("SELECT * FROM pr_sched WHERE id=?", (sid,))
    if not s:
        raise LookupError("Schedule not found")
    return s


def create_schedule(b):
    """A new DRAFT for a month: from a TAFE revision, from another SDEW schedule (copy), or blank."""
    month, plant = _month(b.get("month")), _plant(b.get("plant"))
    start = b.get("start") or "blank"
    rid, fid = int(b.get("rev_id") or 0) if start == "tafe" else 0, int(b.get("from_id") or 0) if start == "copy" else 0
    _db()
    # every read in one trip to the cloud database (each was a round trip of its own)
    ver_row, rev_rows, rev_lines, src_rows, src_lines = read_many([
        ("SELECT MAX(version) v, MAX(CASE WHEN status='DRAFT' THEN 1 ELSE 0 END) draft FROM pr_sched WHERE month=? AND plant=?",
         (month, plant)),
        ("SELECT * FROM pr_tafe_rev WHERE id=?", (rid,)),
        ("SELECT part, part_key, descr, qty FROM pr_tafe_lines WHERE rev_id=? AND month=? ORDER BY id", (rid, month)),
        ("SELECT * FROM pr_sched WHERE id=?", (fid,)),
        ("SELECT * FROM pr_sched_lines WHERE sched_id=? ORDER BY line_no", (fid,))])
    if ver_row and ver_row[0]["draft"]:
        raise ValueError(f"{plant} {mon_label(month)} already has a draft: open it, or delete it first")
    lines, based = [], "Blank"
    if start == "tafe":
        r = rev_rows[0] if rev_rows else None
        if not r:
            raise ValueError("Choose the TAFE revision to start from")
        if (r["plant"] or "DBR") != plant:
            raise ValueError(f"That TAFE revision is for {r['plant']}, not {plant}")
        for k, (part, descr, q) in _rev_qty(r["id"], month, rev_lines).items():
            lines.append(dict(part=part, part_key=k, descr=descr, qty=q, reason="TAFE schedule", customer="TAFE", note=None))
        if not lines:
            raise ValueError(f"TAFE R{r['rev_no']} has no quantities for {mon_label(month)}")
        based = f"TAFE {plant} {mon_label(r['month'])} R{r['rev_no']}" + (f" ({r['label']})" if r["label"] else "")
    elif start == "copy":
        if not src_rows:
            raise LookupError("Schedule not found")
        src = src_rows[0]
        for x in src_lines:
            lines.append(dict(part=x["part"], part_key=x["part_key"], descr=x["descr"], qty=x["qty"], reason=x["reason"],
                              customer=x["customer"], note=x["note"]))
        based = f"SDEW {src['plant']} {mon_label(src['month'])} V{src['version']}"
    ver = ((ver_row[0]["v"] if ver_row else 0) or 0) + 1
    con = _db()
    cur = con.execute("INSERT INTO pr_sched(month, version, status, based_on, note, created_by, created_at, updated_by, updated_at, plant) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?)", (month, ver, "DRAFT", based, SF.txt(b.get("note"))[:500] or None,
                                                      _user(), _now(), _user(), _now(), plant))
    sid = cur.lastrowid
    _write_lines(con, sid, lines)
    log("production", "SDEW schedule started", f"{plant} {mon_label(month)} V{ver} from {based}", commit=False)
    con.commit()
    return get_schedule(sid)


def _write_lines(con, sid, lines):
    con.execute("DELETE FROM pr_sched_lines WHERE sched_id=?", (sid,))
    con.executemany("INSERT INTO pr_sched_lines(sched_id, line_no, part, part_key, descr, qty, reason, customer, note) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    [(sid, i + 1, x["part"], x["part_key"], x["descr"], x["qty"], x["reason"], x["customer"], x["note"])
                     for i, x in enumerate(lines)])


def _clean(lines):
    out = []
    for i, x in enumerate(lines or []):
        part = SF.txt(x.get("part"))
        if not part:
            if any(SF.txt(x.get(f)) for f in ("qty", "descr", "note")):
                raise ValueError(f"Line {i + 1}: type the part number")
            continue
        try:
            q = float(str(x.get("qty") if x.get("qty") not in (None, "") else 0).replace(",", ""))
        except ValueError:
            raise ValueError(f"Line {i + 1} ({part}): quantity must be a number")
        if q < 0:
            raise ValueError(f"Line {i + 1} ({part}): quantity can't be below 0")
        reason = SF.txt(x.get("reason")) or "Other"
        if reason not in REASONS:
            raise ValueError(f"Line {i + 1} ({part}): reason must be one of {', '.join(REASONS)}")
        out.append(dict(part=part[:60], part_key=SF.norm(part), descr=SF.txt(x.get("descr"))[:200] or None, qty=q,
                        reason=reason, customer=SF.txt(x.get("customer"))[:100] or None,
                        note=SF.txt(x.get("note"))[:300] or None))
    return out


def save_schedule(sid, b):
    s = _sched(sid)
    if s["status"] != "DRAFT":
        raise ValueError("A released schedule can't be changed: press New version to make a draft from it")
    lines = _clean(b.get("lines"))
    con = _db()
    _write_lines(con, sid, lines)
    con.execute("UPDATE pr_sched SET note=?, updated_by=?, updated_at=? WHERE id=?",
                (SF.txt(b.get("note"))[:500] or None, _user(), _now(), sid))
    con.commit()
    return get_schedule(sid)


def delete_schedule(sid):
    s = _sched(sid)
    if s["status"] != "DRAFT":
        raise ValueError("Only a draft can be deleted; released versions are kept")
    con = _db()
    con.execute("DELETE FROM pr_sched_lines WHERE sched_id=?", (sid,))
    con.execute("DELETE FROM pr_sched WHERE id=?", (sid,))
    con.commit()
    log("production", "SDEW schedule draft deleted", f"{s['plant']} {mon_label(s['month'])} V{s['version']}")
    return dict(ok=True)


_LATEST_REV = ("SELECT r.* FROM pr_tafe_rev r JOIN pr_sched s ON r.month=s.month AND r.plant=s.plant "
               "WHERE s.id=? ORDER BY r.rev_no DESC LIMIT 1")


def get_schedule(sid):
    """The schedule with, per line, TAFE's quantity in the latest revision for the month and the difference, and
    TAFE's parts it leaves out. Everything is read in one trip to the cloud database."""
    _db()
    try:
        SS._db()          # the Stores app's tables (BOM, schedules sent to Stores)
        stores = True
    except Exception:  # noqa: BLE001
        stores = False
    stmts = [("SELECT * FROM pr_sched WHERE id=?", (sid,)),
             ("SELECT * FROM pr_sched_lines WHERE sched_id=? ORDER BY line_no", (sid,)),
             (_LATEST_REV, (sid,)),
             (f"SELECT part, part_key, descr, qty FROM pr_tafe_lines WHERE rev_id=(SELECT id FROM ({_LATEST_REV})) "
              "AND month=(SELECT month FROM pr_sched WHERE id=?) ORDER BY id", (sid, sid))]
    if stores:
        stmts += [("SELECT DISTINCT main FROM st_bom", ()),
                  ("SELECT 1 x FROM st_sched WHERE id=(SELECT stores_sched_id FROM pr_sched WHERE id=?)", (sid,))]
    got = read_many(stmts)
    if not got[0]:
        raise LookupError("Schedule not found")
    s, lines, rev = got[0][0], got[1], (got[2][0] if got[2] else None)
    tafe = _rev_qty(rev["id"], s["month"], got[3]) if rev else {}
    mains = {r["main"] for r in got[4]} if stores else set()
    sdew_total = OrderedDict()
    for x in lines:
        k = _match(x["part_key"], tafe) if tafe else None
        x["tafe_key"] = k
        x["in_bom"] = bool(_match(x["part_key"], mains)) if mains else None
        sdew_total[k or x["part_key"]] = sdew_total.get(k or x["part_key"], 0) + (x["qty"] or 0)
    for x in lines:
        k = x.pop("tafe_key")
        x["tafe_qty"] = tafe[k][2] if k else None
        x["part_total"] = sdew_total[k or x["part_key"]]
    tafe_only = [dict(part=p, descr=d, qty=q) for k, (p, d, q) in tafe.items() if k not in sdew_total and q]
    by_reason = OrderedDict((r, 0.0) for r in REASONS)
    for x in lines:
        by_reason[x["reason"] or "Other"] = by_reason.get(x["reason"] or "Other", 0) + (x["qty"] or 0)
    s.update(month_label=mon_label(s["month"]), lines=lines, tafe_only=tafe_only,
             tafe_rev=dict(id=rev["id"], rev_no=rev["rev_no"], label=rev["label"], received_on=rev["received_on"]) if rev else None,
             totals=dict(lines=len(lines), parts=len({x["part_key"] for x in lines}), sdew=sum(x["qty"] or 0 for x in lines),
                         tafe=sum(q for _, _, q in tafe.values()), by_reason={k: v for k, v in by_reason.items() if v}),
             reasons=list(REASONS))
    if s["stores_sched_id"]:
        s["in_stores"] = bool(got[5]) if stores else False
    return s


def release(sid):
    """DRAFT -> RELEASED (the month's earlier released version -> SUPERSEDED) and sent to the Stores app."""
    _db()
    srow, all_lines = read_many([("SELECT * FROM pr_sched WHERE id=?", (sid,)),
                                 ("SELECT * FROM pr_sched_lines WHERE sched_id=? ORDER BY line_no", (sid,))])
    if not srow:
        raise LookupError("Schedule not found")
    s = srow[0]
    if s["status"] != "DRAFT":
        raise ValueError("Only a draft can be released")
    lines = [x for x in all_lines if (x["qty"] or 0) > 0]
    if not lines:
        raise ValueError("The schedule has no quantities to release")
    SS._db()   # the Stores app's tables
    per = OrderedDict()
    for x in lines:
        p = per.setdefault(x["part_key"], dict(part=x["part"], descr=x["descr"], qty=0.0))
        p["qty"] += x["qty"]
        p["descr"] = p["descr"] or x["descr"]
    con = _db()
    name = f"SDEW schedule {s['plant']} {mon_label(s['month'])} V{s['version']}"
    cur = con.execute("INSERT INTO st_sched(name, file_name, sheet, months, firm_month, created_by, created_at) "
                      "VALUES(?,?,?,?,?,?,?)", (name, "Production app", None, json.dumps([s["month"]]), s["month"], _user(), _now()))
    st_id = cur.lastrowid
    con.executemany("INSERT INTO st_sched_lines(sched_id, part, part_key, descr, month, qty) VALUES(?,?,?,?,?,?)",
                    [(st_id, p["part"], k, p["descr"], s["month"], p["qty"]) for k, p in per.items()])
    con.execute("UPDATE pr_sched SET status='SUPERSEDED' WHERE month=? AND plant=? AND status='RELEASED'", (s["month"], s["plant"]))
    con.execute("UPDATE pr_sched SET status='RELEASED', released_by=?, released_at=?, stores_sched_id=? WHERE id=?",
                (_user(), _now(), st_id, sid))
    log("production", "SDEW schedule released to stores", f"{name}: {len(per)} parts", commit=False)
    log("stores", "Schedule received from Production", f"{name}: {len(per)} parts", commit=False)
    con.commit()
    return get_schedule(sid)


def new_version(sid):
    s = _sched(sid)
    if s["status"] == "DRAFT":
        raise ValueError("This is already a draft")
    return create_schedule(dict(month=s["month"], plant=s["plant"], start="copy", from_id=sid, note=s["note"]))


def schedule_xlsx(sid):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    s = get_schedule(sid)
    wb = Workbook()
    ws = wb.active
    ws.title = f"SDEW {s['plant']} {s['month_label']} V{s['version']}".replace("'", " ")[:31]
    ws.append([f"SDEW schedule {s['plant']} {s['month_label']} - version {s['version']} ({s['status'].title()})"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"Started from {s['based_on']}" + (f"; released by {s['released_by']} on {s['released_at'][:16].replace('T', ' ')}"
                                                  if s["released_at"] else "") + (f". Note: {s['note']}" if s["note"] else "")])
    tr = s["tafe_rev"]
    ws.append([])
    head = ["#", "Part no", "Description", "SDEW qty",
            f"TAFE qty (R{tr['rev_no']})" if tr else "TAFE qty", "Difference", "Reason", "Customer", "Note", "In BOM"]
    ws.append(head)
    for c in ws[4]:
        c.font, c.fill, c.alignment = Font(bold=True), PatternFill("solid", fgColor="DDEBF7"), Alignment(wrap_text=True)
    for i, x in enumerate(s["lines"], 1):
        ws.append([i, x["part"], x["descr"], x["qty"], x["tafe_qty"],
                   (x["part_total"] - x["tafe_qty"]) if x["tafe_qty"] is not None else None,
                   x["reason"], x["customer"], x["note"], "" if x["in_bom"] in (True, None) else "NOT IN BOM"])
    if s["tafe_only"]:
        ws.append([])
        ws.append(["", "In TAFE's schedule, not in SDEW's:"])
        ws.cell(ws.max_row, 2).font = Font(bold=True)
        for x in s["tafe_only"]:
            ws.append(["", x["part"], x["descr"], 0, x["qty"], -x["qty"]])
    ws.append([])
    ws.append(["", "Total", "", s["totals"]["sdew"], s["totals"]["tafe"] or None])
    ws.cell(ws.max_row, 2).font = Font(bold=True)
    for col, w in zip("ABCDEFGHIJ", (5, 16, 34, 11, 13, 11, 22, 16, 30, 12)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "C5"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), f"SDEW schedule {s['plant']} {s['month_label']} V{s['version']}.xlsx".replace("'", " ")


# ------------------------------------------------------------------ parts to procure (from the Stores app)
def _stores_id(sid):
    s = _sched(sid)
    if s["status"] == "DRAFT" or not s["stores_sched_id"]:
        raise ValueError("Release the schedule first: Stores checks a released schedule")
    if not SS._one("SELECT 1 x FROM st_sched WHERE id=?", (s["stores_sched_id"],)):
        raise ValueError("Stores no longer has this schedule (it was deleted there). Release a new version.")
    return s


def procure(sid, allowance_pct=None, safety=None):
    s = _stores_id(sid)
    r = SS.report(s["stores_sched_id"], s["month"], allowance_pct, safety)
    r["production"] = dict(id=s["id"], month=s["month"], plant=s["plant"], month_label=mon_label(s["month"]), version=s["version"],
                           status=s["status"])
    return r


def procure_xlsx(sid, allowance_pct=None, safety=None):
    s = _stores_id(sid)
    return SS.report_xlsx(s["stores_sched_id"], s["month"], allowance_pct, safety)
