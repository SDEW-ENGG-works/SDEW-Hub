"""Schedule vs supply: TAFE's schedule for a month against what TAFE asked for in DRs and what SDEW invoiced.

  Schedule   TAFE's revisions kept in this app (pr_tafe_rev / pr_tafe_lines): the firm month's quantity, latest
             (or first) revision of the month, for the plant.
  DR         TAFE's delivery requests as the Pending DRs app keeps them (tafe_drs, read only): quantity asked,
             by the DR's issue date.
  Supplied   SDEW's sales invoices to the plant's Tally party as the GRIN & Payments app pulls them from Tally
             (gp_tally_invoices / gp_tally_lines, read only; cancelled invoices left out), by invoice date.
The plant's Tally party comes from the Supplementary Bill's Settings > Plants (read only). Nothing in those apps is
changed; this only reads their tables (linked with Dinesh's approval, 17 Dec 2026).
"""
import io
from collections import OrderedDict, defaultdict
from datetime import datetime

from ..stores import files as SF
from . import service as S


def _months_between(m1, m2):
    y, m = map(int, m1.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= m2 and len(out) < 120:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _end(m):
    y, mo = map(int, m.split("-"))
    return f"{y + (mo == 12):04d}-{(mo % 12) + 1:02d}-01"


def _party(plant):
    return next((p["party"] for p in S.plants() if p["code"].upper() == plant), "")


def _safe(fn, default):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - another app's table may not exist on this database yet
        return default


# ------------------------------------------------------------------ the three sources
def _schedule(plant, months, which="latest"):
    """{month: {part key: [part, descr, qty]}} from the TAFE revisions kept for the plant."""
    out = {}
    order = "DESC" if which == "latest" else "ASC"
    for m in months:
        r = S._one(f"SELECT id, rev_no FROM pr_tafe_rev WHERE month=? AND plant=? ORDER BY rev_no {order} LIMIT 1", (m, plant))
        if r:
            out[m] = {k: list(v) for k, v in S._rev_qty(r["id"], m).items()}
            out[m]["__rev__"] = r["rev_no"]
    return out


def _supplied(plant, m1, m2):
    party = _party(plant)
    if not party:
        return {}
    rs = _safe(lambda: S._q(
        "SELECT substr(i.inv_date,1,7) m, l.part part, MAX(l.item_name) item, SUM(l.qty) q, COUNT(DISTINCT i.inv_key) n "
        "FROM gp_tally_invoices i JOIN gp_tally_lines l ON l.inv_key=i.inv_key "
        "WHERE i.party=? AND COALESCE(i.cancelled,0)=0 AND i.inv_date>=? AND i.inv_date<? GROUP BY 1,2",
        (party, m1 + "-01", _end(m2))), [])
    out = defaultdict(dict)
    for r in rs:
        k = SF.norm(r["part"])
        if k:
            out[r["m"]][k] = dict(part=r["part"], item=r["item"], qty=r["q"] or 0, invoices=r["n"])
    return out


def _drs(plant, m1, m2):
    rs = _safe(lambda: S._q(
        "SELECT substr(issue_date,1,7) m, part, MAX(part_name) name, SUM(qty) q, SUM(COALESCE(inv_qty,0)) iq, COUNT(*) n "
        "FROM tafe_drs WHERE plant=? AND issue_date>=? AND issue_date<? GROUP BY 1,2", (plant, m1 + "-01", _end(m2))), [])
    out = defaultdict(dict)
    for r in rs:
        k = SF.norm(r["part"])
        if k:
            out[r["m"]][k] = dict(part=r["part"], name=r["name"], qty=r["q"] or 0, inv_qty=r["iq"] or 0, drs=r["n"])
    return out


def sources(plant=None):
    """What each source holds and how fresh it is."""
    plant = S._plant(plant)
    party = _party(plant)
    t = _safe(lambda: S._one("SELECT MIN(inv_date) a, MAX(inv_date) b, MAX(pulled_at) p, COUNT(*) n FROM gp_tally_invoices "
                             "WHERE party=? AND COALESCE(cancelled,0)=0", (party,)), None) or {}
    d = _safe(lambda: S._one("SELECT MIN(issue_date) a, MAX(issue_date) b, MAX(fetched_at) p, COUNT(DISTINCT dr_no) n "
                             "FROM tafe_drs WHERE plant=?", (plant,)), None) or {}
    s = S._one("SELECT MIN(month) a, MAX(month) b, COUNT(*) n, MAX(created_at) p FROM pr_tafe_rev WHERE plant=?", (plant,)) or {}
    return dict(plant=plant, party=party,
                tally=dict(first=t.get("a"), last=t.get("b"), pulled_at=t.get("p"), invoices=t.get("n") or 0,
                           app="GRIN & Payments (Tally pull)"),
                drs=dict(first=d.get("a"), last=d.get("b"), fetched_at=d.get("p"), drs=d.get("n") or 0, app="Pending DRs"),
                schedule=dict(first=s.get("a"), last=s.get("b"), revisions=s.get("n") or 0, kept_at=s.get("p")))


# ------------------------------------------------------------------ the comparison
def compare(plant=None, m1=None, m2=None, part=None, which="latest"):
    plant = S._plant(plant)
    src = sources(plant)
    if not m2:
        m2 = max(x for x in [src["schedule"]["last"], (src["tally"]["last"] or "")[:7], (src["drs"]["last"] or "")[:7],
                             datetime.now().strftime("%Y-%m")] if x)
    m2 = S._month(m2)
    if not m1:
        y, m = map(int, m2.split("-"))
        y, m = (y, m - 11) if m > 11 else (y - 1, m + 1)     # the 12 months up to m2
        m1 = f"{y:04d}-{m:02d}"
    m1 = S._month(m1)
    if m1 > m2:
        raise ValueError("The first month is after the last month")
    months = _months_between(m1, m2)
    sched = _schedule(plant, months, which)
    sup = _supplied(plant, m1, m2)
    drs = _drs(plant, m1, m2)
    pk = SF.norm(part) if part else None

    names = {}
    for src_ in (sched, ):
        for m, parts in src_.items():
            for k, v in parts.items():
                if k != "__rev__":
                    names.setdefault(k, [v[0], v[1]])
    all_sched = set(names)

    def key_of(k):
        """A supplied / DR part to the schedule's part number (the same, or up to 2 more / less at the end)."""
        return S._match(k, all_sched) if all_sched else None

    rows, per_part = [], OrderedDict()

    def pp(k, part_no, descr):
        return per_part.setdefault(k, dict(part=part_no, descr=descr, schedule=0.0, dr=0.0, supplied=0.0, months=0))

    for m in months:
        sm = sched.get(m, {})
        keys = {k for k in sm if k != "__rev__"}
        row = dict(month=m, label=S.mon_label(m), rev=sm.get("__rev__"), schedule=None, dr=0.0, supplied=0.0,
                   supplied_sched=0.0, other_supplied=0.0, parts=len(keys), dr_count=0, invoices=0)
        if sm:
            row["schedule"] = 0.0
            for k in keys:
                if pk and k != pk and not S._match(pk, {k}):
                    continue
                row["schedule"] += sm[k][2] or 0
                p = pp(k, sm[k][0], sm[k][1])
                p["schedule"] += sm[k][2] or 0
                p["months"] += 1
        for k, v in drs.get(m, {}).items():
            sk = key_of(k) or k
            if pk and sk != pk and not S._match(pk, {sk}):
                continue
            row["dr"] += v["qty"]
            row["dr_count"] += v["drs"]
            pp(sk, *names.get(sk, [v["part"], v["name"]]))["dr"] += v["qty"]
        for k, v in sup.get(m, {}).items():
            sk = key_of(k) or k
            if pk and sk != pk and not S._match(pk, {sk}):
                continue
            row["supplied"] += v["qty"]
            row["invoices"] += v["invoices"]
            pp(sk, *names.get(sk, [v["part"], v["item"]]))["supplied"] += v["qty"]
            if sk in keys:
                row["supplied_sched"] += v["qty"]
            elif sm:
                row["other_supplied"] += v["qty"]
        row["supply_pct"] = round(row["supplied_sched"] / row["schedule"] * 100, 1) if row["schedule"] else None
        row["gap"] = (row["schedule"] - row["supplied_sched"]) if row["schedule"] is not None else None
        rows.append(row)

    parts = []
    for k, p in per_part.items():
        p["key"] = k
        p["supply_pct"] = round(p["supplied"] / p["schedule"] * 100, 1) if p["schedule"] else None
        p["gap"] = (p["schedule"] - p["supplied"]) if p["schedule"] else None
        parts.append(p)
    parts.sort(key=lambda p: (p["schedule"] == 0, -(p["gap"] or 0), -p["supplied"]))
    tot = dict(schedule=sum(r["schedule"] or 0 for r in rows), dr=sum(r["dr"] for r in rows),
               supplied=sum(r["supplied"] for r in rows), other_supplied=sum(r["other_supplied"] for r in rows))
    # the % only where the month has a schedule, and only for the parts in it
    with_s = [r for r in rows if r["schedule"]]
    tot["schedule_months"] = len(with_s)
    tot["supplied_in_sched_months"] = sum(r["supplied_sched"] for r in with_s)
    tot["supply_pct"] = round(tot["supplied_in_sched_months"] / tot["schedule"] * 100, 1) if tot["schedule"] else None
    notes = []
    no_sched = [r["label"] for r in rows if r["schedule"] is None]
    if no_sched:
        which_m = ", ".join(no_sched) if len(no_sched) <= 4 else f"{len(no_sched)} months ({no_sched[0]} … {no_sched[-1]})"
        notes.append(f"No TAFE schedule kept for {plant} in {which_m}: upload it in step 1, TAFE schedule (one file with a sheet per month is fine, under More options).")
    t, d = src["tally"], src["drs"]
    if t["first"] and m1 < t["first"][:7]:
        notes.append(f"Tally invoices in the hub start {t['first']}: supply before that shows 0.")
    if not t["first"]:
        notes.append(f"No Tally invoice for {plant} ({src['party'] or 'no Tally party set'}) in the hub yet.")
    if d["first"] and m1 < d["first"][:7]:
        notes.append(f"DRs in the hub start {d['first']}: DR before that shows 0.")
    return dict(plant=plant, party=src["party"], m1=m1, m2=m2, which=which, part=part or None, months=rows,
                parts=parts, totals=tot, sources=src, notes=notes,
                part_name=(names.get(pk) or [None, None])[1] if pk else None)


def compare_xlsx(plant=None, m1=None, m2=None, part=None, which="latest"):
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Font, PatternFill
    R = compare(plant, m1, m2, part, which)
    wb = Workbook()
    ws = wb.active
    ws.title = "By month"
    title = f"TAFE {R['plant']} schedule vs DR vs supplied, {S.mon_label(R['m1'])} to {S.mon_label(R['m2'])}"
    if R["part"]:
        title += f" - part {R['part']}"
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"Schedule: {'latest' if which == 'latest' else 'first'} TAFE revision of each month (firm month). "
               f"DR: Pending DRs app. Supplied: Tally invoices to {R['party']} (GRIN & Payments)."])
    ws.append([])
    head = ["Month", "TAFE revision", "Schedule", "DR raised", "Supplied (invoiced, all parts)",
            "Supplied of scheduled parts", "Supplied % of schedule", "Schedule - supplied", "Invoices", "DR lines"]
    ws.append(head)
    for c in ws[4]:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="DDEBF7")
    for r in R["months"]:
        ws.append([r["label"], f"R{r['rev']}" if r["rev"] else "none", r["schedule"], r["dr"], r["supplied"],
                   r["supplied_sched"] if r["schedule"] is not None else None, r["supply_pct"], r["gap"], r["invoices"], r["dr_count"]])
    n = len(R["months"])
    t = R["totals"]
    ws.append(["Total", "", t["schedule"], t["dr"], t["supplied"], t["supplied_in_sched_months"], t["supply_pct"],
               t["schedule"] - t["supplied_in_sched_months"]])
    ws.cell(ws.max_row, 1).font = Font(bold=True)
    for col, w in zip("ABCDEFGHIJ", (10, 13, 12, 12, 16, 16, 14, 14, 10, 9)):
        ws.column_dimensions[col].width = w
    if n:
        ch = BarChart()
        ch.type, ch.grouping, ch.title = "col", "clustered", "Schedule vs DR vs supplied (Nos)"
        ch.add_data(Reference(ws, min_col=3, max_col=5, min_row=4, max_row=4 + n), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=5, max_row=4 + n))
        ch.height, ch.width = 9, 22
        ws.add_chart(ch, f"L4")
    ws2 = wb.create_sheet("By part")
    ws2.append(["Part no", "Description", "Schedule", "DR raised", "Supplied", "Supplied % of schedule",
                "Schedule - supplied", "Months scheduled (0 = supplied, not in the schedule)"])
    for c in ws2[1]:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="DDEBF7")
    for p in R["parts"]:
        ws2.append([p["part"], p["descr"], p["schedule"], p["dr"], p["supplied"], p["supply_pct"], p["gap"], p["months"]])
    for col, w in zip("ABCDEFGH", (16, 34, 12, 12, 12, 14, 14, 10)):
        ws2.column_dimensions[col].width = w
    ws2.freeze_panes = "C2"
    if R["notes"]:
        ws3 = wb.create_sheet("Notes")
        for x in R["notes"]:
            ws3.append([x])
        ws3.column_dimensions["A"].width = 140
    out = io.BytesIO()
    wb.save(out)
    name = f"Schedule vs supply {R['plant']} {S.mon_label(R['m1'])} - {S.mon_label(R['m2'])}.xlsx".replace("'", " ")
    return out.getvalue(), name


# ------------------------------------------------------------------ old schedules: one sheet per month
def import_sheets(b):
    """A file with one sheet per month (e.g. DBR24_SCHEDULE.xlsx: JAN 24 ... DEC 24): each sheet's firm month is kept
    as a TAFE revision of that month, unless the month already has a revision with the same quantities."""
    content = S._b64(b.get("data"))
    plant = S._plant(b.get("plant"))
    name = b.get("name") or "schedule.xlsx"
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True)
        sheets = [ws.title for ws in wb.worksheets]
        wb.close()
    except Exception:
        raise ValueError(f"{name}: could not read the file (Excel)") from None
    found, seen = [], set()
    for sh in sheets:
        try:
            s = SF.read_schedule(content, name, sh)
        except ValueError:
            found.append(dict(sheet=sh, month=None, note="no Part no / month columns: skipped"))
            continue
        if s["sheet"] != sh:
            found.append(dict(sheet=sh, month=None, note="no Part no / month columns: skipped"))
            continue
        m = s["firm_month"]
        lines = [x for x in s["lines"] if x["month"] == m]
        q = {x["key"]: x["qty"] for x in lines}
        prev = S._one("SELECT id FROM pr_tafe_rev WHERE month=? AND plant=? ORDER BY rev_no DESC LIMIT 1", (m, plant))
        same = bool(prev) and {k: v[2] for k, v in S._rev_qty(prev["id"], m).items()} == q
        dup = m in seen
        seen.add(m)
        found.append(dict(sheet=sh, month=m, label=S.mon_label(m), parts=len(lines), total=sum(q.values()),
                          note="no quantities for this month: skipped" if not lines else ("already kept (same quantities)" if same
                               else ("a second sheet for this month" if dup else "")),
                          keep=bool(lines) and not same, lines=lines, months=s["months"]))
    kept = 0
    if b.get("save"):
        con = S._db()
        for f in found:
            if not f.get("month") or not f.get("keep"):
                continue
            last = S._one("SELECT MAX(rev_no) n FROM pr_tafe_rev WHERE month=? AND plant=?", (f["month"], plant))["n"] or 0
            cur = con.execute("INSERT INTO pr_tafe_rev(month, rev_no, label, file_name, sheet, months, received_on, note, "
                              "created_by, created_at, plant) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                              (f["month"], last + 1, f"sheet {f['sheet']}", name, f["sheet"],
                               __import__("json").dumps(f["months"]), f["month"] + "-01", "imported with the other sheets",
                               S._user(), S._now(), plant))
            rid = cur.lastrowid
            con.executemany("INSERT INTO pr_tafe_lines(rev_id, part, part_key, descr, month, qty) VALUES(?,?,?,?,?,?)",
                            [(rid, x["part"], x["key"], x["descr"], x["month"], x["qty"]) for x in f["lines"]])
            kept += 1
        con.commit()
        S.log("production", "TAFE schedules imported", f"{plant} {name}: {kept} month(s)")
    for f in found:
        f.pop("lines", None)
    return dict(plant=plant, file=name, sheets=found, kept=kept, saved=bool(b.get("save")))
