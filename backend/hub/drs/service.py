"""Pending DRs: TAFE Channel's DR Itemwise Report (every TAFE plant) stored in tafe_drs, and the summary.

Every pending DR, however old (as TAFE Channel lists them): the last 90 days are always read, then the hub keeps
going back 10 days at a time while TAFE still shows pending DRs there, and stops after 30 days in a row with none
(at most MAX_DAYS back)."""
import time
from datetime import date, datetime, timedelta

from ..db import get_db, get_setting, rows, set_setting

DAYS = 90                      # always read (DRs per day, counts); older 30 days only while they hold pending DRs
SLICE = 10                     # days per search (TAFE allows 31, but a 30-day search can hang on its side): 9 per plant
EMPTY_STOP = 3                 # past the 90 days: stop after this many searches in a row with no pending DR (30 days)
MAX_DAYS = 720                 # never further back than this
PLANTS = ("MDU", "DBR", "MEX", "SBM", "IBU")
CODE_PLANT = {"1000": "MDU", "1030": "DBR", "1010": "MEX", "1041": "SBM", "1140": "IBU"}
LABELS = {"MDU": "Madurai K Patti 1000", "DBR": "Doddaballapur 1030", "MEX": "Madurai Exports 1010",
          "SBM": "Sembium II 1041", "IBU": "Intl Business Unit 1140"}
PENDING = ("OPEN", "PENDING FOR INVOICE UPDATION")
LR_WAIT = "PENDING FOR LR UPDATION"      # invoiced already, only the LR is not updated: not pending (SDEW's own list)
STALE_HOURS = 3                # the page fetches by itself when the data is older than this

COLS = {                       # report column -> our column
    "Delivery Request Number": "dr_no", "Issue Date": "issue_date", "Issue Time": "issue_time",
    "Order Number": "order_no", "PO Line Item No": "po_line", "Part Number": "part", "Part Name": "part_name",
    "Type of Bin/Box": "bin", "Request(Units)": "req_units", "Unit Size": "unit_size", "Quantity": "qty",
    "Invoice Qty.": "inv_qty", "Balance Qty.": "bal_qty", "Reason For Gap": "gap_reason", "DR Status": "status",
    "Delivery Type": "delivery_type", "Departure Date": "departure", "Arrival Date": "arrival",
    "DR Closed Date": "closed_on", "Plant": "plant_code",
}
NUMS = ("req_units", "unit_size", "qty", "inv_qty", "bal_qty")
DATES = ("issue_date", "departure", "arrival", "closed_on")


def _iso(v):
    s = str(v or "").strip()
    for f in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:10], f).date().isoformat()
        except ValueError:
            pass
    return s or None


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _txt(v):
    s = str(v if v is not None else "").strip()
    return s[:-2] if s.endswith(".0") and s[:-2].isdigit() else s


def parse(data):
    """The report's .xls -> list of dict rows (our column names)."""
    import xlrd
    book = xlrd.open_workbook(file_contents=data)
    sh = book.sheet_by_index(0)
    head = [str(h).strip() for h in sh.row_values(0)]
    idx = {COLS[h]: i for i, h in enumerate(head) if h in COLS}
    if "dr_no" not in idx or "status" not in idx:
        raise ValueError("Not the DR Itemwise Report (no Delivery Request Number / DR Status column)")
    out = []
    for r in range(1, sh.nrows):
        v = sh.row_values(r)
        d = {k: v[i] if i < len(v) else "" for k, i in idx.items()}
        raw = {k: str(d.get(k) or "").strip() for k in ("departure", "arrival")}   # with the time, for DR copies
        d = {k: (_num(x) if k in NUMS else _iso(x) if k in DATES else _txt(x)) for k, x in d.items()}
        d["dep_at"], d["arr_at"] = raw["departure"], raw["arrival"]
        if not d.get("dr_no"):
            continue
        d["status"] = (d.get("status") or "").upper()
        d["part"] = (d.get("part") or "").upper()
        out.append(d)
    return out


def store(plant, d1, d2, data_rows):
    """Replaces the plant's DRs issued d1..d2 with these rows."""
    con = get_db()
    now = datetime.now().isoformat(timespec="seconds")
    con.execute("DELETE FROM tafe_drs WHERE plant=? AND issue_date>=? AND issue_date<=?",
                (plant, d1.isoformat(), d2.isoformat()))
    cols = ["dr_no", "part", "plant", "issue_date", "issue_time", "order_no", "po_line", "part_name", "bin",
            "req_units", "unit_size", "qty", "inv_qty", "bal_qty", "gap_reason", "status", "delivery_type",
            "departure", "arrival", "closed_on", "fetched_at", "dep_at", "arr_at"]
    seen = set()
    batch = []
    for r in data_rows:
        key = (r["dr_no"], r.get("part") or "")
        if key in seen:
            continue
        seen.add(key)
        r = dict(r, plant=CODE_PLANT.get(r.get("plant_code") or "", plant), fetched_at=now)
        batch.append(tuple(r.get(c) for c in cols))
    if batch:
        con.executemany(f"INSERT OR REPLACE INTO tafe_drs({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                        batch)
    con.commit()
    return len(batch)


def _slice(plant, i, today=None):
    """The i-th 30 days of a plant, counted back from today (0 = the latest)."""
    end = (today or date.today()) - timedelta(days=SLICE * i)
    return plant, end - timedelta(days=SLICE - 1), end


def slices(today=None):
    """[(plant, d1, d2)] for the last 90 days (always read), newest first, each 30 days."""
    return [_slice(p, i, today) for p in PLANTS for i in range(DAYS // SLICE)]


def refresh(budget=None, done=None, log=print, session=None):
    """Fetch every slice not done yet (all of them, or until budget seconds pass). -> dict(ok, more, done, rows).

    Per plant: the last 90 days, then 30 days further back at a time while the slice still has pending DRs.
    done keeps the slices read ("MDU:2026-09-10") and "MDU:stop" once a plant is finished, so the website
    can carry on in the next call."""
    from . import portal
    t0 = time.time()
    done = list(done or [])
    try:
        s = session or portal.login(_env())
    except Exception as e:  # noqa: BLE001
        raise type(e)(f"Logging in to TAFE Channel from the hub's server: {e}") from e
    n = 0
    for plant in PLANTS:
        if f"{plant}:stop" in done:
            continue
        for i in range(MAX_DAYS // SLICE):
            _, d1, d2 = _slice(plant, i)
            key = f"{plant}:{d1.isoformat()}"
            if key in done:
                continue
            if budget and time.time() - t0 > budget:
                return dict(ok=True, more=True, done=done, rows=n)
            log(f"{plant} {d1:%d-%m-%Y} to {d2:%d-%m-%Y}: asking TAFE Channel…")
            try:
                data_rows = _fetch_range(portal, s, plant, d1, d2, log, deadline=(t0 + budget) if budget else None,
                                         days=f"{plant}:split:{d1.isoformat()}" in done)
            except _OutOfTime:      # this call's time is used up: the next call asks these days one at a time
                done.append(f"{plant}:split:{d1.isoformat()}")
                return dict(ok=True, more=True, done=done, rows=n)
            except portal.NoPlant:
                log(f"{plant}: TAFE Channel does not offer plant {portal.PLANTS[plant]} in the DR Itemwise Report - skipped")
                done.append(f"{plant}:stop")
                break
            except portal.PortalError as e:
                raise portal.PortalError(f"{plant} {d1:%d-%m-%Y} to {d2:%d-%m-%Y} (DR Itemwise Report, from the hub's server): {e}"
                                         + (f" {len([k for k in done if k.count(':') == 1 and not k.endswith('stop')])} searches were done "
                                            "before this and are kept." if done else "")) from e
            k = store(plant, d1, d2, data_rows)
            n += k
            pend = sum(1 for r in data_rows if (r.get("status") or "") in PENDING)
            log(f"{plant} {d1:%d-%m-%Y} to {d2:%d-%m-%Y}: {k} DR lines, {pend} pending")
            done.append(key)
            if not pend:
                done.append(f"{plant}:empty:{d1.isoformat()}")
            # past the 90 days and the last 30 days searched had no pending DR: stop
            if i >= DAYS // SLICE - 1 and i >= EMPTY_STOP - 1 and all(
                    f"{plant}:empty:{_slice(plant, j)[1].isoformat()}" in done for j in range(i - EMPTY_STOP + 1, i + 1)):
                done.append(f"{plant}:stop")
                break
        else:
            done.append(f"{plant}:stop")
    # DRs older than the oldest 30 days read for a plant are no longer checked: drop them
    con = get_db()
    for plant in PLANTS:
        starts = [k.split(":", 1)[1] for k in done if k.startswith(plant + ":") and k.count(":") == 1 and not k.endswith(":stop")]
        if starts:
            con.execute("DELETE FROM tafe_drs WHERE plant=? AND issue_date < ?", (plant, min(starts)))
    con.commit()
    set_setting("drs.fetched", datetime.now().isoformat(timespec="seconds"))
    return dict(ok=True, more=False, done=done, rows=n)


class _OutOfTime(Exception):
    pass


def _fetch_range(portal, s, plant, d1, d2, log, deadline=None, days=False):
    """The DR lines of d1..d2. When TAFE Channel does not answer a search, the days are split in two and asked again
    (down to 1 day), since a smaller search often answers when a bigger one hangs. days=True: one day at a time."""
    if days and d1 < d2:
        out, d = [], d1
        while d <= d2:
            out += _fetch_range(portal, s, plant, d, d, log, deadline)
            d += timedelta(days=1)
        return out
    if deadline and time.time() > deadline:
        raise _OutOfTime()
    try:
        got = portal.fetch(s, plant, d1, d2)
    except portal.NoPlant:
        raise
    except portal.PortalError as e:
        if d1 >= d2 or "did not answer" not in str(e):
            raise
        mid = d1 + timedelta(days=(d2 - d1).days // 2)
        log(f"{plant} {d1:%d-%m-%Y} to {d2:%d-%m-%Y}: no answer - asking in two smaller searches")
        return (_fetch_range(portal, s, plant, d1, mid, log, deadline)
                + _fetch_range(portal, s, plant, mid + timedelta(days=1), d2, log, deadline))
    return parse(got[1]) if got else []


def _env():
    from .. import config
    return config.read_env()


def _age(iso, today):
    try:
        return (today - date.fromisoformat(iso)).days
    except (TypeError, ValueError):
        return None


def summary():
    """Per plant: pending DR count, quantity, by status, by age, by part; and the pending lines."""
    from ..services.cache import cached
    return cached("drs.summary", ("tafe_drs", "drinv_drafts"), _summary, extra=date.today().isoformat() + "|v9")


def _summary():
    today = date.today()
    all_rows = rows("SELECT * FROM tafe_drs ORDER BY issue_date DESC, dr_no DESC")
    # done = invoiced: the invoice was sent to Tally from DR -> Invoice (counts at once, before TAFE updates the DR),
    # or TAFE no longer shows the DR as Open / Pending for invoice updation. The rest is pending.
    try:
        hub_done = {(r["dr_no"], (r["part"] or "").upper()) for r in rows(
            "SELECT dr_no, part FROM drinv_drafts WHERE status='sent' AND dr_no<>''")}
    except Exception:  # noqa: BLE001
        hub_done = set()
    plants = {}
    pending = []
    daily = {}                     # (issue date, plant) -> DR lines issued that day, and how many are still pending
    for r in all_rows:
        if r["issue_date"]:
            x = daily.setdefault((r["issue_date"], r["plant"] or "?"), dict(date=r["issue_date"], plant=r["plant"] or "?",
                                                                            drs=0, qty=0.0, pending=0, pending_qty=0.0))
            x["drs"] += 1
            x["qty"] += r["qty"] or 0
            if (r["status"] or "") in PENDING:
                x["pending"] += 1
                x["pending_qty"] += r["qty"] or 0
        p = plants.setdefault(r["plant"] or "?", dict(plant=r["plant"], drs=0, qty=0.0, pending=0, pending_qty=0.0,
                                                       status={}, age={"0-7": 0, "8-15": 0, "16-30": 0, "31+": 0},
                                                       oldest=None, parts={}))
        p["drs"] += 1
        p["qty"] += r["qty"] or 0
        st = r["status"] or "?"
        p["status"][st] = p["status"].get(st, 0) + 1
        if st == LR_WAIT:
            p["lr_wait"] = p.get("lr_wait", 0) + 1
        if st not in PENDING:
            continue
        # invoiced from the hub, TAFE not updated yet: still counted, so the totals are TAFE Channel's own count
        # (16 Dec 2026, Abhinav: "show the exact count in channel"); left out of the PEN sheet only
        inv_hub = (r["dr_no"], (r["part"] or "").upper()) in hub_done
        if inv_hub:
            p["hub_done"] = p.get("hub_done", 0) + 1
        q = r["qty"] or 0
        age = _age(r["issue_date"], today)
        p["pending"] += 1
        p["pending_qty"] += q
        if age is not None:
            p["age"]["0-7" if age <= 7 else "8-15" if age <= 15 else "16-30" if age <= 30 else "31+"] += 1
        if r["issue_date"] and (p["oldest"] is None or r["issue_date"] < p["oldest"]):
            p["oldest"] = r["issue_date"]
        pt = p["parts"].setdefault(r["part"], dict(part=r["part"], name=r["part_name"], drs=0, qty=0.0, oldest=None))
        pt["drs"] += 1
        pt["qty"] += q
        if r["issue_date"] and (pt["oldest"] is None or r["issue_date"] < pt["oldest"]):
            pt["oldest"] = r["issue_date"]
        pending.append(dict(dr_no=r["dr_no"], plant=r["plant"], issue_date=r["issue_date"], issue_time=r["issue_time"],
                            order_no=r["order_no"], part=r["part"], part_name=r["part_name"], bin=r["bin"],
                            unit_size=r["unit_size"], req_units=r["req_units"], qty=r["qty"], status=st,
                            delivery_type=r["delivery_type"], arrival=r["arrival"], age=age, hub_done=inv_hub))
    # invoices sent to Tally today from DR -> Invoice, per plant: TAFE DRs and manual DRs (MAN..), whatever day
    # the DR was issued - "invoiced today" on the cards (18 Dec 2026: DBR 22 + 3 manual, SBM 3)
    inv_today = {}
    try:
        for r in rows("SELECT plant, dr_no, part, qty FROM drinv_drafts WHERE status='sent' AND inv_date=?",
                      (today.isoformat(),)):
            x = inv_today.setdefault(r["plant"] or "?", dict(drs=0, manual=0, qty=0.0))
            x["manual" if (r["dr_no"] or "").upper().startswith("MAN") or not r["dr_no"] else "drs"] += 1
            x["qty"] += r["qty"] or 0
    except Exception:  # noqa: BLE001
        pass
    out = []
    for k in PLANTS + tuple(x for x in plants if x not in PLANTS):
        if k in plants:
            p = plants[k]
            p["parts"] = sorted(p["parts"].values(), key=lambda x: (-x["drs"], x["part"]))
            out.append(p)
    tot = dict(pending=sum(p["pending"] for p in out), pending_qty=sum(p["pending_qty"] for p in out),
               drs=sum(p["drs"] for p in out))
    return dict(plants=out, total=tot, pending=pending, inv_today=inv_today, statuses=list(PENDING), days=DAYS, labels=LABELS,
                order=list(PLANTS), daily=sorted(daily.values(), key=lambda x: (x["date"], x["plant"])),
                fetched=get_setting("drs.fetched"), stale_hours=STALE_HOURS,
                since=_since(pending, today), window=(today - timedelta(days=DAYS - 1)).isoformat(),
                today=today.isoformat())


def _since(pending, today):
    """From date on the page: the oldest pending DR (else the start of the 90 days)."""
    ds = [r["issue_date"] for r in pending if r.get("issue_date")]
    return min(ds) if ds else (today - timedelta(days=DAYS - 1)).isoformat()


def is_stale():
    f = get_setting("drs.fetched")
    try:
        return not f or (datetime.now() - datetime.fromisoformat(f)).total_seconds() > STALE_HOURS * 3600
    except ValueError:
        return True


def excel(plant=""):
    """The pending DRs as SDEW's own pending sheet ("MDU PEN 01-12-2026": S.NO, DR NO, Issue Date, Part Number,
    Part Name, Unit Size, Quantity - today's DRs first, then by part), one sheet per plant, each followed by its
    part summary (Sum of Quantity, Count of DR NO, Grand Total). -> (file name, xlsx bytes)"""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side

    d = summary()
    today = date.today()
    stamp = today.strftime("%d-%m-%Y")
    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    mid = Alignment(horizontal="center", vertical="center")
    wb = Workbook()
    wb.remove(wb.active)
    plants = [plant] if plant in PLANTS else \
        [p for p in PLANTS if p in ("MDU", "DBR") or any(r["plant"] == p for r in d["pending"])]

    def head(ws, title, cols, widths):
        ws.append([title])
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(cols))
        ws.cell(1, 1).font = Font(name="Arial", bold=True, size=15)
        ws.cell(1, 1).alignment = mid
        ws.row_dimensions[1].height = 24
        ws.append(cols)
        for c in range(1, len(cols) + 1):
            cell = ws.cell(2, c)
            cell.font = Font(name="Arial", bold=True, size=10)
            cell.border, cell.alignment = box, mid
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i)].width = w

    def body(ws, start):
        for row in ws.iter_rows(min_row=start, max_row=ws.max_row):
            for cell in row:
                cell.font = Font(name="Arial", size=10)
                cell.border, cell.alignment = box, mid

    for p in plants:
        lines = [r for r in d["pending"] if r["plant"] == p and not r.get("hub_done")]   # already invoiced: not sent
        t = today.isoformat()
        lines.sort(key=lambda r: (r["issue_date"] != t, r["part"] or "", r["issue_date"] or "", r["dr_no"] or ""))
        ws = wb.create_sheet(f"{p} PEN {stamp}")
        head(ws, f"{p} PEN {stamp}", ["S.NO", "DR NO", "Issue Date", "Part Number", "Part Name", "Unit Size", "Quantity"],
             [5, 10, 11, 14, 44, 8, 9])
        for i, r in enumerate(lines, 1):
            iso = r["issue_date"] or ""
            ws.append([i, r["dr_no"], f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else "", r["part"], r["part_name"],
                       r["unit_size"], r["qty"]])
        body(ws, 3)
        ws.freeze_panes = "A3"
        # the part summary (their Sheet2 pivot)
        ps = {}
        for r in lines:
            x = ps.setdefault(r["part"], [0.0, 0])
            x[0] += r["qty"] or 0
            x[1] += 1
        ws2 = wb.create_sheet(f"{p} by part")
        head(ws2, f"{p} PEN {stamp}", ["S.NO", "Part Number", "Sum of Quantity", "Count of DR NO"], [7, 33, 24, 23])
        for i, (part, (q, n)) in enumerate(sorted(ps.items()), 1):
            ws2.append([i, part, q, n])
        ws2.append([len(ps) + 1, "Grand Total", sum(v[0] for v in ps.values()), sum(v[1] for v in ps.values())])
        body(ws2, 3)
        for c in range(1, 5):
            ws2.cell(ws2.max_row, c).font = Font(name="Arial", size=10, bold=True)
    buf = io.BytesIO()
    wb.save(buf)
    name = f"{plant + ' ' if plant in PLANTS else ''}PEN {stamp}.xlsx"
    return name, buf.getvalue()


def keep_download(plant, name, data):
    """Keeps a downloaded PEN sheet (with its time, who, the DR count and the DR period) for the History tab."""
    from ..db import CURRENT_USER
    d = summary()
    lines = [r for r in d["pending"] if (plant not in PLANTS or r["plant"] == plant) and not r.get("hub_done")]
    con = get_db()
    con.execute("INSERT INTO drs_downloads(at, name, plant, user, drs, qty, since, upto, fetched, size, data) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (datetime.now().isoformat(timespec="seconds"), name, plant if plant in PLANTS else "",
                 CURRENT_USER.get() or "", len(lines), sum(r["qty"] or 0 for r in lines), d["since"],
                 date.today().isoformat(), d.get("fetched"), len(data), data))
    con.commit()


def downloads():
    return rows("SELECT id, at, name, plant, user, drs, qty, since, upto, fetched, size FROM drs_downloads "
                "ORDER BY at DESC, id DESC LIMIT 500")


def download_file(i):
    r = rows("SELECT name, data FROM drs_downloads WHERE id=?", (i,))
    return r[0] if r else None
