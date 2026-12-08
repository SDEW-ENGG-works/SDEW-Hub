"""Shirdi Sai Engineering Works: its DCs to Sri Durga Engineering Works and the tax invoice made every 10 days.

The steps (as Shirdi Sai does them today, sample invoices 00022 - 00024 of Nov 2026):
  1. a DC for each lot sent to SDEW: part numbers, quantity, the part's rate
  2. on the 10th, 20th and last day of the month, one TAX INVOICE for the DCs of those days
     (1-10, 11-20, 21-end), GST 18 % as CGST 9 % + SGST 9 %, grand total rounded to the rupee.
DC and invoice numbers start again at 1 every April (financial year). The rates of the 62 parts and the DCs /
invoices of Nov 2026 are taken from the three sample invoices (seed.json), once.
"""
import calendar
import html
import json
import os
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from ..db import get_db, get_setting, log, one, rows, set_setting

HSN = "7306"
GST = 18
SELF = dict(name="SHIRDI SAI ENGINEERING WORKS",
            lines=["No 200A , SIDCO Ind. Estate 8th Street North Phase",
                   "Pattaravakkam ,  Ambattur , Chennai - 600 098.",
                   "Phone : 98411 51999 E-Mail ID : vmssew@gmail.com"],
            gstin="33ADOFS8965M1Z2")
BUYER = dict(name="Sri Durga Engineering Works",
             lines=["No 156, SIDCO Industrial Estate", "Pattravakkam", "Ambattur , Chennai - 600 98."],
             gstin="33AMCPP7725P1ZJ")
COPIES = {"original": "Orginal For Buyer", "accounts": "Accounts Copy"}   # as on the sample invoices
SEED = os.path.join(os.path.dirname(__file__), "seed.json")
_seeded = False


# ------------------------------------------------------------------ small helpers
def _user():
    try:
        from ..db import CURRENT_USER
        return CURRENT_USER.get() or ""
    except Exception:  # noqa: BLE001
        return ""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def r2(v):
    """Round to paise, half up (as Shirdi Sai's billing does: 12.345 -> 12.35)."""
    return float(Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def fy_of(iso):
    """'2026-11-10' -> '2026-27' (April to March)."""
    d = date.fromisoformat(str(iso)[:10])
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y}-{str(y + 1)[2:]}"


def _iso(dmy_):
    d, m, y = dmy_.split("-")
    return f"{y}-{m}-{d}"


def period_of(iso):
    """The 10-day billing period a date falls in: 1-10, 11-20, 21-end of month -> (from, to)."""
    d = date.fromisoformat(str(iso)[:10])
    last = calendar.monthrange(d.year, d.month)[1]
    a, b = (1, 10) if d.day <= 10 else (11, 20) if d.day <= 20 else (21, last)
    return d.replace(day=a).isoformat(), d.replace(day=b).isoformat()


def period_label(f, t):
    a, b = date.fromisoformat(f), date.fromisoformat(t)
    return f"{a.day} - {b.day} {b:%b %Y}"


# ------------------------------------------------------------------ the sample data, once
def ensure():
    global _seeded
    if _seeded:
        return
    if not get_setting("ssew.seeded_v1"):
        _seed()
    _seeded = True


def _seed():
    """DCs 00166 - 00186 and invoices 00022 - 00024 (Nov 2026) and the rate of every part on them."""
    try:
        with open(SEED, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError:
        return
    con = get_db()
    if one("SELECT id FROM ss_dcs LIMIT 1") or one("SELECT id FROM ss_invoices LIMIT 1"):
        set_setting("ssew.seeded_v1", True)
        return
    parts = {}
    for inv in data["invoices"]:
        iso = _iso(inv["inv_date"])
        f, t = period_of(iso)
        dcs = {}
        for ln in inv["lines"]:
            dcs.setdefault((ln["dc"], ln["dc_date"]), []).append(
                dict(part=ln["part"], descr=ln["descr"], hsn=ln["hsn"] or HSN, qty=ln["qty"], rate=ln["rate"],
                     value=ln["value"]))
            parts[ln["part"]] = dict(descr=ln["descr"], rate=ln["rate"], last=_iso(ln["dc_date"]))
        cur = con.execute("INSERT INTO ss_invoices(inv_no, fy, inv_date, period_from, period_to, status, created_by, "
                          "created_at) VALUES(?,?,?,?,?,'saved','(from the sample invoice)',?)",
                          (int(inv["inv_no"]), fy_of(iso), iso, f, t, _now()))
        inv_id = cur.lastrowid
        for (no, dd), lines in dcs.items():
            di = _iso(dd)
            con.execute("INSERT INTO ss_dcs(dc_no, fy, dc_date, lines, qty, value, invoice_id, status, created_by, "
                        "created_at) VALUES(?,?,?,?,?,?,?,'saved','(from the sample invoice)',?)",
                        (int(no), fy_of(di), di, json.dumps(lines), sum(x["qty"] for x in lines),
                         r2(sum(x["value"] for x in lines)), inv_id, _now()))
        _total_invoice(inv_id)
    for p, x in parts.items():
        con.execute("INSERT OR IGNORE INTO ss_parts(part, descr, hsn, rate, last, updated_at) VALUES(?,?,?,?,?,?)",
                    (p, x["descr"], HSN, x["rate"], x["last"], _now()))
    con.commit()
    set_setting("ssew.seeded_v1", True)


# ------------------------------------------------------------------ numbers
def next_dc_no(iso=None):
    fy = fy_of(iso or date.today().isoformat())
    return int((one("SELECT MAX(dc_no) n FROM ss_dcs WHERE fy=?", (fy,)) or {}).get("n") or 0) + 1


def next_inv_no(iso=None):
    fy = fy_of(iso or date.today().isoformat())
    return int((one("SELECT MAX(inv_no) n FROM ss_invoices WHERE fy=?", (fy,)) or {}).get("n") or 0) + 1


def no5(n):
    return f"{int(n or 0):05d}"


# ------------------------------------------------------------------ parts and rates
def parts(q=""):
    """Parts with every word typed (part no or description, any order), most used first."""
    ensure()
    words = [w for w in re.split(r"\s+", (q or "").strip().upper()) if w][:6]
    cond = " AND ".join(["UPPER(part || ' ' || COALESCE(descr,'')) LIKE ?"] * len(words)) or "1=1"
    return rows(f"SELECT * FROM ss_parts WHERE {cond} ORDER BY last DESC, part LIMIT 300",
                tuple(f"%{w}%" for w in words))


def save_part(b):
    part = re.sub(r"\s+", " ", str(b.get("part") or "")).strip()
    if not part:
        raise ValueError("Give the part number")
    rate = _num(b.get("rate"))
    get_db().execute("INSERT INTO ss_parts(part, descr, hsn, rate, last, updated_at) VALUES(?,?,?,?,?,?) "
                     "ON CONFLICT(part) DO UPDATE SET descr=excluded.descr, hsn=excluded.hsn, rate=excluded.rate, "
                     "updated_at=excluded.updated_at",
                     (part, str(b.get("descr") or "").strip(), str(b.get("hsn") or HSN).strip(), rate,
                      date.today().isoformat(), _now()))
    get_db().commit()
    log("ssew", "Part rate", f"{part} rate {rate}")
    return one("SELECT * FROM ss_parts WHERE part=?", (part,))


# ------------------------------------------------------------------ DCs
def _clean_lines(lines):
    out = []
    for ln in lines or []:
        part = re.sub(r"\s+", " ", str(ln.get("part") or "")).strip()
        if not part:
            continue
        qty, rate = _num(ln.get("qty")), _num(ln.get("rate"))
        out.append(dict(part=part, descr=str(ln.get("descr") or "").strip(), hsn=str(ln.get("hsn") or HSN).strip(),
                        qty=qty, rate=rate, value=r2(qty * rate) if qty is not None and rate is not None else None))
    return out


def save_dc(b, dc_id=None):
    ensure()
    dc_date = str(b.get("dc_date") or "").strip()[:10]
    lines = _clean_lines(b.get("lines"))
    errs = [] if dc_date else ["Give the DC date"]
    if not lines:
        errs.append("Add at least one part")
    for i, ln in enumerate(lines, 1):
        if not ln["qty"]:
            errs.append(f"Line {i} ({ln['part']}): give the quantity")
        if ln["rate"] is None:
            errs.append(f"Line {i} ({ln['part']}): give the rate")
    if errs:
        raise ValueError("; ".join(errs))
    con = get_db()
    qty, value = sum(x["qty"] for x in lines), r2(sum(x["value"] for x in lines))
    vals = (dc_date, fy_of(dc_date), str(b.get("vehicle_no") or "").strip().upper().replace(" ", ""),
            str(b.get("note") or "").strip(), json.dumps(lines), qty, value)
    if dc_id:
        old = one("SELECT * FROM ss_dcs WHERE id=?", (dc_id,))
        if not old:
            raise LookupError("DC not found")
        if old["status"] == "cancelled":
            raise ValueError(f"DC {no5(old['dc_no'])} is cancelled")
        if old["invoice_id"]:
            inv = one("SELECT inv_no FROM ss_invoices WHERE id=?", (old["invoice_id"],)) or {}
            raise ValueError(f"DC {no5(old['dc_no'])} is on invoice {no5(inv.get('inv_no'))}: delete that invoice "
                             "first, change the DC, then make the invoice again")
        if fy_of(old["dc_date"]) != fy_of(dc_date):
            raise ValueError("A DC cannot move to another financial year; make a new DC")
        con.execute("UPDATE ss_dcs SET dc_date=?, fy=?, vehicle_no=?, note=?, lines=?, qty=?, value=?, updated_by=?, "
                    "updated_at=? WHERE id=?", vals + (_user(), _now(), dc_id))
        no, what = old["dc_no"], "changed"
    else:
        no = next_dc_no(dc_date)
        cur = con.execute("INSERT INTO ss_dcs(dc_no, dc_date, fy, vehicle_no, note, lines, qty, value, status, "
                          "created_by, created_at) VALUES(?,?,?,?,?,?,?,?,'saved',?,?)",
                          (no,) + vals + (_user(), _now()))
        dc_id, what = cur.lastrowid, "made"
    # the rate / description used is the part's rate from now on
    for ln in lines:
        con.execute("INSERT INTO ss_parts(part, descr, hsn, rate, last, updated_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(part) DO UPDATE SET descr=excluded.descr, hsn=excluded.hsn, rate=excluded.rate, "
                    "last=MAX(COALESCE(ss_parts.last,''), excluded.last), updated_at=excluded.updated_at",
                    (ln["part"], ln["descr"], ln["hsn"], ln["rate"], dc_date, _now()))
    con.commit()
    log("ssew", f"Shirdi Sai DC {what}", f"DC {no5(no)} of {dc_date}: {qty:g} nos, Rs {value:,.2f}")
    return get_dc(dc_id)


def _dc_row(r):
    r = dict(r)
    r["lines"] = json.loads(r.get("lines") or "[]")
    r["no"] = no5(r["dc_no"])
    r["period_from"], r["period_to"] = period_of(r["dc_date"])
    return r


def get_dc(dc_id):
    ensure()
    r = one("SELECT d.*, i.inv_no FROM ss_dcs d LEFT JOIN ss_invoices i ON i.id=d.invoice_id WHERE d.id=?", (dc_id,))
    if not r:
        raise LookupError("DC not found")
    return _dc_row(r)


def delete_dc(dc_id):
    d = get_dc(dc_id)
    if d["invoice_id"]:
        raise ValueError(f"DC {d['no']} is on invoice {no5(d['inv_no'])}: delete that invoice first")
    get_db().execute("DELETE FROM ss_dcs WHERE id=?", (dc_id,))
    get_db().commit()
    log("ssew", "Shirdi Sai DC deleted", f"DC {d['no']} of {d['dc_date']}")
    return dict(deleted=d["no"])


def cancel_dc(dc_id, reason=""):
    d = get_dc(dc_id)
    if d["invoice_id"]:
        raise ValueError(f"DC {d['no']} is on invoice {no5(d['inv_no'])}: delete that invoice first")
    get_db().execute("UPDATE ss_dcs SET status='cancelled', cancel_reason=?, updated_by=?, updated_at=? WHERE id=?",
                     ((reason or "").strip(), _user(), _now(), dc_id))
    get_db().commit()
    log("ssew", "Shirdi Sai DC cancelled", f"DC {d['no']}" + (f": {reason}" if reason else ""))
    return get_dc(dc_id)


def dcs(q=""):
    ensure()
    like = f"%{(q or '').strip()}%"
    return [_dc_row(r) for r in rows(
        "SELECT d.*, i.inv_no FROM ss_dcs d LEFT JOIN ss_invoices i ON i.id=d.invoice_id "
        "WHERE (?='%%' OR printf('%05d', d.dc_no) LIKE ? OR d.lines LIKE ? OR d.vehicle_no LIKE ?) "
        "ORDER BY d.dc_date DESC, d.dc_no DESC LIMIT 500", (like, like, like, like))]


# ------------------------------------------------------------------ invoices
def _total_invoice(inv_id):
    """Bill value, CGST / SGST (9 % of each line, to the paisa, half up) and the grand total to the rupee."""
    lines = [ln for d in rows("SELECT lines FROM ss_dcs WHERE invoice_id=?", (inv_id,))
             for ln in json.loads(d["lines"] or "[]")]
    bill = r2(sum(Decimal(str(ln["value"] or 0)) for ln in lines))
    half = r2(sum(Decimal(str(r2(Decimal(str(ln["value"] or 0)) * Decimal(GST) / 200))) for ln in lines))
    exact = Decimal(str(bill)) + 2 * Decimal(str(half))
    total = float(exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    get_db().execute("UPDATE ss_invoices SET qty=?, bill=?, cgst=?, sgst=?, igst=0, round_off=?, total=? WHERE id=?",
                     (sum(ln["qty"] or 0 for ln in lines), bill, half, half, r2(Decimal(str(total)) - exact), total,
                      inv_id))


def periods():
    """The 10-day periods that have DCs not on any invoice yet, oldest first: what to bill next."""
    ensure()
    out = {}
    for d in rows("SELECT id, dc_no, dc_date, qty, value FROM ss_dcs WHERE invoice_id IS NULL AND status<>'cancelled' "
                  "ORDER BY dc_date, dc_no"):
        f, t = period_of(d["dc_date"])
        p = out.setdefault(f, dict(period_from=f, period_to=t, label=period_label(f, t), dcs=[], qty=0, value=0,
                                   due=t <= date.today().isoformat(), next_no=next_inv_no(t)))
        p["dcs"].append(dict(id=d["id"], no=no5(d["dc_no"]), dc_date=d["dc_date"], qty=d["qty"], value=d["value"]))
        p["qty"] += d["qty"] or 0
        p["value"] = r2(p["value"] + (d["value"] or 0))
    return list(out.values())


def make_invoice(b):
    """One invoice for the DCs of a 10-day period that are not billed yet (or the DCs ticked)."""
    ensure()
    f = str(b.get("period_from") or "")[:10]
    if not f:
        raise ValueError("Pick the period")
    f, t = period_of(f)
    inv_date = str(b.get("inv_date") or t)[:10]
    want = {int(x) for x in b.get("dc_ids") or []}
    found = rows("SELECT id, dc_no FROM ss_dcs WHERE invoice_id IS NULL AND status<>'cancelled' AND dc_date BETWEEN ? "
                 "AND ? ORDER BY dc_date, dc_no", (f, t))
    ids = [d["id"] for d in found if not want or d["id"] in want]
    if not ids:
        raise ValueError(f"No DC to bill for {period_label(f, t)}")
    no = next_inv_no(inv_date)
    con = get_db()
    cur = con.execute("INSERT INTO ss_invoices(inv_no, fy, inv_date, period_from, period_to, status, created_by, "
                      "created_at) VALUES(?,?,?,?,?,'saved',?,?)", (no, fy_of(inv_date), inv_date, f, t, _user(), _now()))
    inv_id = cur.lastrowid
    con.execute(f"UPDATE ss_dcs SET invoice_id=? WHERE id IN ({','.join('?' * len(ids))})", [inv_id] + ids)
    _total_invoice(inv_id)
    con.commit()
    inv = get_invoice(inv_id)
    log("ssew", "Shirdi Sai invoice made",
        f"Invoice {inv['no']} for {period_label(f, t)}: {len(ids)} DCs, Rs {inv['total']:,.2f}")
    return inv


def delete_invoice(inv_id):
    """Remove an invoice made by mistake: its DCs go back to 'to bill'."""
    inv = get_invoice(inv_id)
    con = get_db()
    con.execute("UPDATE ss_dcs SET invoice_id=NULL WHERE invoice_id=?", (inv_id,))
    con.execute("DELETE FROM ss_invoices WHERE id=?", (inv_id,))
    con.commit()
    log("ssew", "Shirdi Sai invoice deleted", f"Invoice {inv['no']} of {inv['inv_date']}, Rs {inv['total']:,.2f}")
    return dict(deleted=inv["no"])


def set_invoice_date(inv_id, inv_date):
    inv = get_invoice(inv_id)
    inv_date = str(inv_date or "")[:10]
    date.fromisoformat(inv_date)
    if fy_of(inv_date) != inv["fy"]:
        raise ValueError("The date must stay in the same financial year")
    get_db().execute("UPDATE ss_invoices SET inv_date=?, updated_by=?, updated_at=? WHERE id=?",
                     (inv_date, _user(), _now(), inv_id))
    get_db().commit()
    return get_invoice(inv_id)


def _inv_row(r):
    r = dict(r)
    r["no"] = no5(r["inv_no"])
    r["label"] = period_label(r["period_from"], r["period_to"])
    return r


def get_invoice(inv_id):
    ensure()
    r = one("SELECT * FROM ss_invoices WHERE id=?", (inv_id,))
    if not r:
        raise LookupError("Invoice not found")
    r = _inv_row(r)
    r["dcs"] = [_dc_row(d) for d in rows("SELECT * FROM ss_dcs WHERE invoice_id=? ORDER BY dc_no", (inv_id,))]
    return r


def invoices():
    ensure()
    out = [_inv_row(r) for r in rows("SELECT * FROM ss_invoices ORDER BY inv_date DESC, inv_no DESC LIMIT 300")]
    n = {r["invoice_id"]: r["n"] for r in rows("SELECT invoice_id, COUNT(*) n FROM ss_dcs WHERE invoice_id IS NOT NULL "
                                                 "GROUP BY invoice_id")}
    for r in out:
        r["n_dcs"] = n.get(r["id"], 0)
    return out


def meta():
    ensure()
    today = date.today().isoformat()
    return dict(today=today, next_dc=no5(next_dc_no()), next_inv=no5(next_inv_no()), hsn=HSN, gst=GST,
                fy=fy_of(today), periods=periods(), self=SELF, buyer=BUYER)


# ------------------------------------------------------------------ amount in words, as on the invoice
_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _w2(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))


def _w3(n):
    h, r = divmod(n, 100)
    return " ".join(x for x in ((_ONES[h] + " Hundred") if h else "", ("And " if h and r else "") + _w2(r) if r else "")
                    if x)


def words(amount):
    """353563 -> 'Three Lakh Fifty Three Thousand Five Hundred And Sixty Three Only'."""
    n = int(round(amount or 0))
    if not n:
        return "Zero Only"
    parts = []
    for size, name in ((10000000, "Crore"), (100000, "Lakh"), (1000, "Thousand")):
        q, n = divmod(n, size)
        if q:
            parts.append(f"{words(q)[:-5] if q >= 1000 else _w3(q)} {name}")
    if n:
        parts.append(_w3(n))
    return " ".join(parts) + " Only"


# ------------------------------------------------------------------ printed pages
def _d(iso):
    try:
        return date.fromisoformat(str(iso)[:10]).strftime("%d-%m-%Y")
    except (TypeError, ValueError):
        return iso or ""


def _n(v, dec=2):
    return "" if v is None else f"{v:.{dec}f}"


def _q(v):
    return "" if v is None else (f"{v:g}" if float(v).is_integer() else f"{v:.3f}".rstrip("0"))


_CSS = """
@page { size: A4; margin: 8mm; }
* { box-sizing: border-box; }
body { font-family: Arial, Helvetica, sans-serif; font-size: 10.5px; color: #000; margin: 0; background: #e5e7eb; }
.page { width: 194mm; height: 279mm; margin: 12px auto; background: #fff; padding: 5mm 4mm 3mm; position: relative;
        display: flex; flex-direction: column; break-after: page; page-break-after: always; overflow: hidden; }
.page:last-child { break-after: auto; page-break-after: auto; }
.top { display: flex; justify-content: center; position: relative; margin-bottom: 4px; }
.top h1 { font-size: 14px; letter-spacing: .45em; margin: 0; font-weight: bold; }
.top .copy { position: absolute; right: 2mm; top: 1px; font-style: italic; font-size: 10px; }
.frame { border: 1px solid #000; flex: 1; display: flex; flex-direction: column; }
.co { text-align: center; padding: 6px 0 4px; border-bottom: 1px solid #000; }
.co .nm { font-size: 17px; letter-spacing: .02em; }
.co .ad { font-size: 10px; line-height: 1.35; }
.co .gs { font-size: 13px; font-weight: bold; margin-top: 2px; }
.party { display: flex; border-bottom: 1px solid #000; }
.party .to { flex: 1; padding: 3px 5px; border-right: 1px solid #000; min-height: 34mm; }
.party .to u { font-family: 'Times New Roman', serif; font-size: 10.5px; }
.party .to .nm { font-weight: bold; font-style: italic; font-size: 11.5px; margin-top: 2px; }
.party .to .g { font-weight: bold; font-size: 12px; margin-top: 12px; }
.party .no { width: 36%; display: flex; flex-direction: column; }
.party .no div { padding: 10px 8px; border-bottom: 1px solid #000; font-size: 10.5px; }
.party .no div:last-child { border-bottom: 0; flex: 1; }
.party .no b { font-weight: normal; font-size: 13px; margin-left: 16px; }
table { border-collapse: collapse; width: 100%; }
.items { flex: 1; display: flex; flex-direction: column; }
.items table { height: 100%; }
.items th { border-bottom: 1px solid #000; border-right: 1px solid #000; font-size: 9.5px; padding: 3px 2px; }
.items th:last-child, .items td:last-child { border-right: 0; }
.items td { border-right: 1px solid #000; padding: 5px 3px 6px; vertical-align: top; font-size: 10px; }
.items .pt { font-style: italic; font-size: 10.5px; }
.items .ds { font-family: 'Times New Roman', serif; font-size: 9.5px; }
.items .gs { font-family: 'Times New Roman', serif; }
.items tr.fill td { height: 100%; }
.r { text-align: right; } .c { text-align: center; }
.tot { display: flex; border-top: 1px solid #000; }
.tot .w { flex: 1; border-right: 1px solid #000; }
.tot .k { width: 31%; }
.tot table td { padding: 5px 6px; font-family: 'Times New Roman', serif; font-size: 10.5px; }
.tot .gt td { font-family: Arial; font-weight: bold; font-size: 10.5px; border-top: 1px solid #000; padding: 8px 6px; }
.tot .gt td.r { font-size: 13px; }
.words { padding: 6px 4px; border-top: 1px solid #000; }
.words u { font-size: 10px; } .words div { margin-top: 10px; font-family: 'Times New Roman', serif; font-size: 10.5px; }
.sign { display: flex; border-top: 1px solid #000; height: 26mm; }
.sign div { flex: 1; display: flex; flex-direction: column; justify-content: space-between; padding: 4px 6px; font-size: 10px; }
.sign div + div { border-left: 1px solid #000; text-align: center; }
.pg { text-align: center; font-size: 10px; margin-top: 6px; font-family: 'Times New Roman', serif; }
.bar { text-align: center; margin: 10px; font-family: Arial; }
.bar.making { color: #334155; font-weight: bold; }
.bar.pv { background: #fef3c7; color: #92400e; padding: 8px; border-radius: 6px; max-width: 194mm; margin: 10px auto; font-weight: bold; }
.bar button { font-size: 14px; padding: 8px 18px; border-radius: 6px; border: 1px solid #be185d; background: #be185d; color: #fff; cursor: pointer; }
.cancel { position: absolute; top: 45%; left: 0; right: 0; text-align: center; font-size: 64px; color: rgba(220,38,38,.35);
          transform: rotate(-24deg); font-weight: bold; pointer-events: none; }
html.pdfmode, html.pdfmode body { overflow: hidden; }
body.pdfmode { margin: 0; background: #fff; }
body.pdfmode .page { margin: 0; }
body.pdfmode .bar:not(.making) { display: none; }
@media print { body { background: #fff; } .page { margin: 0; } .bar { display: none; } }
"""


def _shell(title, pages, mode, preview=False):
    e = html.escape
    bar = ('<div class="bar pv">PREVIEW - not saved yet. Close this tab and press Save DC to keep it.</div>' if preview
           else '<div class="bar"><button onclick="window.print()">Print</button></div>')
    script = ""
    if mode == "pdf":
        bar = '<div class="bar making" id="making">Making the PDF...</div>' + (bar if preview else "")
        # each .page drawn on its own A4 page of the PDF
        script = f"""<script src="/ssew/js/vendor/html2pdf.bundle.min.js"></script><script>
window.addEventListener('load', function () {{
  document.documentElement.classList.add('pdfmode'); document.body.classList.add('pdfmode'); window.scrollTo(0, 0);
  var pages = Array.prototype.slice.call(document.querySelectorAll('.page'));
  var opt = {{ margin: [8, 8, 8, 8], filename: {json.dumps(title + '.pdf')}, image: {{ type: 'jpeg', quality: 0.96 }},
    html2canvas: {{ scale: 2, useCORS: true, backgroundColor: '#ffffff', scrollX: 0, scrollY: 0 }},
    jsPDF: {{ unit: 'mm', format: 'a4', orientation: 'portrait' }}, pagebreak: {{ mode: ['avoid-all'] }} }};
  var w = html2pdf().set(opt).from(pages[0]).toPdf();
  pages.slice(1).forEach(function (p) {{
    w = w.get('pdf').then(function (pdf) {{ pdf.addPage(); }}).from(p).toContainer().toCanvas().toPdf();
  }});
  w.outputPdf('bloburl').then(function (u) {{ location.replace(u); }})
   .catch(function (err) {{ document.body.classList.remove('pdfmode'); document.documentElement.classList.remove('pdfmode');
     document.getElementById('making').textContent = 'Could not make the PDF: ' + err; }});
}});</script>"""
    elif mode == "print":
        script = """<script>window.addEventListener('load', function () { setTimeout(function () { window.print(); }, 250); });
window.addEventListener('afterprint', function () { setTimeout(function () { window.close(); }, 300); });</script>"""
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(title)}</title><style>{_CSS}</style></head>
<body>{bar}{''.join(pages)}{script}</body></html>"""


def _head(title, copy, no_label, no, date_label, dt):
    e = html.escape
    return f"""<div class="top"><h1>{e(title)}</h1><span class="copy">{e(copy)}</span></div>
<div class="frame"><div class="co"><div class="nm">{e(SELF['name'])}</div>
<div class="ad">{'<br>'.join(e(x) for x in SELF['lines'])}</div><div class="gs">GSTIN : {e(SELF['gstin'])}</div></div>
<div class="party"><div class="to"><u>Customer's Name &amp; Address :</u><div class="nm">{e(BUYER['name'])}</div>
{'<br>'.join(e(x) for x in BUYER['lines'])}<div class="g">GSTIN :{e(BUYER['gstin'])}</div></div>
<div class="no"><div>{no_label} &nbsp;&nbsp;: <b>{e(no)}</b></div><div>{date_label} &nbsp;: <b>{e(dt)}</b></div><div></div></div></div>"""


def _chunks(rows_, per=26, last=16):
    """Rows per page: up to 26, and at most 16 on the last page so the totals fit under them."""
    rem, out = list(rows_), []
    while len(rem) > last:
        n = min(per, len(rem) - 1)
        out.append(rem[:n])
        rem = rem[n:]
    out.append(rem)
    return out


def invoice_html(inv, copies=("original",), mode=""):
    """The TAX INVOICE as Shirdi Sai prints it: header on every page, totals and words on the last, Page x of y."""
    e = html.escape
    lines = [(d, ln) for d in inv["dcs"] for ln in d["lines"]]
    body_rows = []
    for i, (d, ln) in enumerate(lines, 1):
        body_rows.append(f"""<tr><td class="c">{i}</td><td class="c">{e(d['no'])}</td><td class="c">{_d(d['dc_date'])}</td>
<td><table><tr><td class="pt" style="border:0;padding:0;width:44%">{e(ln['part'])}</td><td class="ds" style="border:0;padding:0">{e(ln['descr'])}</td></tr></table></td>
<td class="c">{e(ln.get('hsn') or HSN)}</td><td class="r">{_q(ln['qty'])}</td><td class="r">{_n(ln['rate'])}</td>
<td class="gs">{GST}</td><td class="r">{_n(ln['value'])}</td></tr>""")
    chunks = _chunks(body_rows)
    cancelled = inv.get("status") == "cancelled"
    pages = []
    for copy in copies:
        for p, chunk in enumerate(chunks, 1):
            lastp = p == len(chunks)
            tot = ""
            if lastp:
                tot = f"""<div class="tot"><div class="w" style="display:flex;flex-direction:column">
<div style="display:flex;justify-content:flex-end;border-bottom:1px solid #000"><span style="padding:4px 10px;border-left:1px solid #000;font-family:'Times New Roman',serif">Total Qty</span><span style="padding:4px 10px;border-left:1px solid #000;width:20mm;text-align:right">{_q(inv['qty'])}</span></div>
<div class="words" style="border-top:0"><u>Amount in Words :</u><div>{e(words(inv['total']))}</div></div></div>
<div class="k"><table><tr><td>Bill Value</td><td class="r">{_n(inv['bill'])}</td></tr>
<tr><td>CGST Amount</td><td class="r">{_n(inv['cgst'])}</td></tr><tr><td>SGST Amount</td><td class="r">{_n(inv['sgst'])}</td></tr>
<tr><td>IGST Amount</td><td class="r">{_n(inv['igst']) if inv.get('igst') else ''}</td></tr>
<tr class="gt"><td>GRAND TOTAL<br>( Rounded Off )</td><td class="r">{_n(inv['total'])}</td></tr></table></div></div>
<div class="sign"><div><span></span><span>Receiver's Signature with Seal</span></div>
<div><span style="font-size:9px">For {e(SELF['name'])}</span><span>Authorised Signatory</span></div></div>"""
            pages.append(f"""<div class="page">{'<div class="cancel">CANCELLED</div>' if cancelled else ''}
{_head('TAX INVOICE', COPIES.get(copy, copy), 'Inv. No.', inv['no'], 'Inv. Date', _d(inv['inv_date']))}
<div class="items"><table><thead><tr><th style="width:5%">Srl</th><th style="width:8%">DC<br>No.</th><th style="width:10%">DC<br>Date</th>
<th>Description of Goods</th><th style="width:7%">HSN<br>Code</th><th style="width:7%">Qty in<br>Nos.</th><th style="width:8%">Rate</th>
<th style="width:5%">GST<br>%</th><th style="width:13%">Value</th></tr></thead>
<tbody>{''.join(chunk)}<tr class="fill"><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr></tbody></table></div>
{tot}</div><div class="pg">Page {p} of {len(chunks)}</div></div>""")
    return _shell(f"Shirdi Sai Invoice {inv['no']}", pages, mode)


def dc_html(d, mode="", preview=False):
    """The DC: the invoice's header, DELIVERY CHALLAN, part / description / HSN / quantity (no rates)."""
    e = html.escape
    body_rows = [f"""<tr><td class="c">{i}</td><td class="pt">{e(ln['part'])}</td><td class="ds">{e(ln['descr'])}</td>
<td class="c">{e(ln.get('hsn') or HSN)}</td><td class="r">{_q(ln['qty'])}</td></tr>""" for i, ln in enumerate(d["lines"], 1)]
    chunks = _chunks(body_rows, 30, 22)
    no = d.get("no") or no5(d.get("dc_no"))
    pages = []
    for p, chunk in enumerate(chunks, 1):
        lastp = p == len(chunks)
        tot = ""
        if lastp:
            tot = f"""<div class="tot"><div class="w" style="padding:5px 6px">{('Vehicle No : <b>' + e(d['vehicle_no']) + '</b>') if d.get('vehicle_no') else ''}</div>
<div class="k"><table><tr class="gt" style="border-top:0"><td style="border-top:0">Total Qty (Nos)</td><td class="r" style="border-top:0">{_q(d['qty'])}</td></tr></table></div></div>
<div class="sign"><div><span></span><span>Received the above goods in good condition<br><br>Receiver's Signature with Seal</span></div>
<div><span style="font-size:9px">For {e(SELF['name'])}</span><span>Authorised Signatory</span></div></div>"""
        pages.append(f"""<div class="page">{'<div class="cancel">CANCELLED</div>' if d.get('status') == 'cancelled' else ''}
{_head('DELIVERY CHALLAN', '', 'DC No.', no, 'DC Date', _d(d['dc_date']))}
<div class="items"><table><thead><tr><th style="width:6%">Srl</th><th style="width:22%">Part No.</th><th>Description of Goods</th>
<th style="width:10%">HSN<br>Code</th><th style="width:13%">Qty in<br>Nos.</th></tr></thead>
<tbody>{''.join(chunk)}<tr class="fill"><td></td><td></td><td></td><td></td><td></td></tr></tbody></table></div>
{tot}</div><div class="pg">Page {p} of {len(chunks)}</div></div>""")
    return _shell(f"Shirdi Sai DC {no}", pages, mode, preview)


def preview_dc(b, dc_id=None):
    lines = _clean_lines(b.get("lines"))
    if not lines:
        raise ValueError("Add at least one part to preview")
    dc_date = str(b.get("dc_date") or date.today().isoformat())[:10]
    old = one("SELECT dc_no FROM ss_dcs WHERE id=?", (dc_id,)) if dc_id else None
    d = dict(dc_no=old["dc_no"] if old else next_dc_no(dc_date), dc_date=dc_date, lines=lines,
             qty=sum(x["qty"] or 0 for x in lines), vehicle_no=str(b.get("vehicle_no") or "").upper())
    return dc_html(d, mode="pdf", preview=True)
