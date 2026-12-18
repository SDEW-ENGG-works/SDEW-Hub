"""DCs made in the hub: numbering, party details, item suggestions, the printed Delivery Note."""
import html
import json
import re
from datetime import date, datetime

from ..db import get_db, log, one, rows

UNITS = ["KGS", "MT", "NOS", "NO", "QTY", "METERS", "SET"]
JOB_LABEL = "JOB WORK - OUTSIDE"
HSN = "998898"
EWAY_LIMIT = 50000
HEAD = ("dc_date", "party", "address", "gstin", "state", "buyer_order_no", "buyer_order_date", "vehicle_no",
        "terms_delivery", "currency", "mode_payment", "reference", "other_ref", "dispatch_doc", "dispatched_through",
        "destination", "lr_no", "pieces", "packages", "total_nos", "total_kgs", "job_label", "eway_no", "note")
STATE_CODES = {"Tamil Nadu": "33", "Karnataka": "29", "Kerala": "32", "Andhra Pradesh": "37", "Telangana": "36",
               "Puducherry": "34", "Maharashtra": "27", "Madhya Pradesh": "23", "Gujarat": "24", "Delhi": "07"}


def ensure():
    """The tables (dc_notes, dc_parties) are in db.SCHEMA, made with the rest of the hub's tables."""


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


# ------------------------------------------------------------------ numbers
def last_tally_no():
    r = one("SELECT MAX(CAST(vno AS INTEGER)) n FROM tally_dc WHERE vno GLOB '[0-9]*'") or {}
    return int(r.get("n") or 0)


def next_no():
    ensure()
    hub = (one("SELECT MAX(dc_no) n FROM dc_notes") or {}).get("n") or 0
    return max(last_tally_no(), int(hub)) + 1


# ------------------------------------------------------------------ parties and items
def parties():
    """Every job-work party: from the hub's own DCs / party details, and the DCs pulled from Tally."""
    ensure()
    out = {}
    for r in rows("SELECT party, COUNT(*) n, MAX(vdate) last FROM tally_dc WHERE party<>'' GROUP BY party"):
        out[r["party"]] = dict(name=r["party"], dcs=r["n"], last=r["last"])
    for r in rows("SELECT party, COUNT(*) n, MAX(dc_date) last FROM dc_notes WHERE party<>'' GROUP BY party"):
        p = out.setdefault(r["party"], dict(name=r["party"], dcs=0, last=""))
        p["dcs"] += r["n"]
        p["last"] = max(p["last"] or "", r["last"] or "")
    for r in rows("SELECT name FROM dc_parties"):
        out.setdefault(r["name"], dict(name=r["name"], dcs=0, last=""))
    return sorted(out.values(), key=lambda p: (-(p["dcs"] or 0), p["name"]))


def party(name):
    """Address / GSTIN / state of a party (as last used), and the items last sent to it with their rate."""
    ensure()
    name = (name or "").strip()
    p = one("SELECT * FROM dc_parties WHERE name=?", (name,)) or {}
    if not p.get("gstin") or not p.get("address"):
        # what the hub hasn't been told comes from the party's Tally ledger (GSTIN, mailing address)
        g = one("SELECT gstin, address FROM gp_tally_ledgers WHERE name=? "
                "ORDER BY (address IS NOT NULL AND address<>'') DESC, (gstin<>'') DESC LIMIT 1", (name,))
        if g:
            p["gstin"] = p.get("gstin") or g["gstin"] or ""
            p["address"] = p.get("address") or g["address"] or ""
    gst = p.get("gstin") or ""
    state = p.get("state") or next((s for s, c in STATE_CODES.items() if gst[:2] == c), "") or "Tamil Nadu"
    items = {}
    for r in rows("SELECT l.item, l.unit, l.rate, d.vdate FROM tally_dc_lines l JOIN tally_dc d ON d.vkey=l.vkey "
                  "WHERE d.party=? ORDER BY d.vdate", (name,)):
        if r["item"]:
            items[r["item"]] = dict(item=r["item"], unit=r["unit"] or "", rate=r["rate"], last=r["vdate"], descr="")
    for d in rows("SELECT dc_date, lines FROM dc_notes WHERE party=? AND status<>'cancelled' ORDER BY dc_date", (name,)):
        for ln in json.loads(d["lines"] or "[]"):
            if ln.get("item"):
                items[ln["item"]] = dict(item=ln["item"], unit=ln.get("unit") or "", rate=ln.get("rate"),
                                         last=d["dc_date"], descr=ln.get("descr") or "")
    last = one("SELECT * FROM dc_notes WHERE party=? ORDER BY dc_date DESC, dc_no DESC LIMIT 1", (name,)) or {}
    return dict(name=name, address=p.get("address") or "", gstin=gst, state=state,
                items=sorted(items.values(), key=lambda x: x["last"] or "", reverse=True)[:60],
                last=dict(vehicle_no=last.get("vehicle_no") or "", job_label=last.get("job_label") or ""))


def items(q="", party_name="", limit=30):
    """Items used on any DC (Tally or hub) whose name has every word typed, in any order
    ("40 bar" finds "EN3B 40 MM BLACK BAR"). This party's items first, each with its last unit and rate."""
    words = [w for w in re.split(r"\s+", (q or "").strip().upper()) if w][:6]
    if not words:
        return []
    from . import masters
    if masters.count():   # the item master is in use: it is the list
        return masters.search(words, party_name, limit)
    cond = " AND ".join(["UPPER(item) LIKE ?"] * len(words))
    args = tuple(f"%{w}%" for w in words)
    found = {}
    for r in rows(f"SELECT l.item, l.unit, l.rate, l.descr, d.vdate, d.party FROM tally_dc_lines l JOIN tally_dc d ON d.vkey=l.vkey "
                  f"WHERE {cond.replace('item', 'l.item')} ORDER BY d.vdate", args):
        _seen(found, r["item"], r["unit"], r["rate"], r["vdate"], r["party"], r.get("descr") or "", party_name)
    for d in rows(f"SELECT dc_date, party, lines FROM dc_notes WHERE status<>'cancelled' AND "
                  f"{cond.replace('item', 'lines')} ORDER BY dc_date", args):
        for ln in json.loads(d["lines"] or "[]"):
            it = ln.get("item") or ""
            if it and all(w in it.upper() for w in words):
                _seen(found, it, ln.get("unit"), ln.get("rate"), d["dc_date"], d["party"], ln.get("descr") or "", party_name)
    out = sorted(found.values(), key=lambda x: (not x["mine"], -x["n"], x["item"]))
    return out[:limit]


def _seen(found, item, unit, rate, when, party_, descr, party_name):
    x = found.setdefault(item, dict(item=item, unit="", rate=None, descr="", n=0, mine=False, last=""))
    x["n"] += 1
    mine = bool(party_name) and party_ == party_name
    # the rate shown is this party's last rate if it ever had the item, else the last rate to anyone
    if mine or not x["mine"]:
        if (when or "") >= x["last"] or (mine and not x["mine"]):
            x.update(unit=unit or x["unit"], rate=rate, last=when or "", descr=descr or x["descr"])
    x["mine"] = x["mine"] or mine


# ------------------------------------------------------------------ DCs
def _clean_lines(lines):
    out = []
    for ln in lines or []:
        item = str(ln.get("item") or "").strip()
        if not item:
            continue
        qty, rate = _num(ln.get("qty")), _num(ln.get("rate"))
        amount = _num(ln.get("amount"))
        if amount is None and qty is not None and rate is not None:
            amount = round(qty * rate, 2)
        out.append(dict(item=item, descr=str(ln.get("descr") or "").strip(), hsn=str(ln.get("hsn") or HSN).strip(),
                        qty=qty, unit=str(ln.get("unit") or "").strip().upper(), rate=rate,
                        amount=round(amount, 2) if amount is not None else None))
    return out


def check(d):
    """-> list of problems that stop a save."""
    errs = []
    if not (d.get("party") or "").strip():
        errs.append("Pick the party")
    if not d.get("dc_date"):
        errs.append("Give the DC date")
    if not d["lines"]:
        errs.append("Add at least one item")
    for i, ln in enumerate(d["lines"], 1):
        if not ln["qty"]:
            errs.append(f"Item {i}: give the quantity")
        if not ln["unit"]:
            errs.append(f"Item {i}: give the unit (KGS, MT, NOS ...)")
    return errs


def warnings(d):
    w = []
    return w


def _prepare(b):
    d = {k: (str(b.get(k) or "").strip() if k not in ("pieces", "packages", "total_nos", "total_kgs") else
             str(b.get(k) or "").strip()) for k in HEAD}
    d["party"] = re.sub(r"\s+", " ", d["party"])
    d["vehicle_no"] = d["vehicle_no"].upper().replace(" ", "")
    d["job_label"] = d["job_label"] or JOB_LABEL
    d["currency"] = "USD" if d["currency"].upper() in ("USD", "$") else "INR"
    d["lines"] = _clean_lines(b.get("lines"))
    d["qty"] = round(sum(ln["qty"] or 0 for ln in d["lines"]), 3)
    d["amount"] = round(sum(ln["amount"] or 0 for ln in d["lines"]), 2)
    return d


def _remember_party(d):
    get_db().execute("INSERT INTO dc_parties(name, address, gstin, state, updated_at) VALUES(?,?,?,?,?) "
                     "ON CONFLICT(name) DO UPDATE SET address=excluded.address, gstin=excluded.gstin, "
                     "state=excluded.state, updated_at=excluded.updated_at",
                     (d["party"], d["address"], d["gstin"], d["state"], _now()))


def save(b, dc_id=None):
    """New DC (gets the next number) or a change to one. -> the DC."""
    ensure()
    d = _prepare(b)
    errs = check(d)
    if errs:
        raise ValueError("; ".join(errs))
    con = get_db()
    vals = [d[k] for k in HEAD] + [json.dumps(d["lines"]), d["qty"], d["amount"]]
    cols = list(HEAD) + ["lines", "qty", "amount"]
    if dc_id:
        old = one("SELECT * FROM dc_notes WHERE id=?", (dc_id,))
        if not old:
            raise LookupError("DC not found")
        if old["status"] == "cancelled":
            raise ValueError(f"DC {old['dc_no']} is cancelled")
        con.execute(f"UPDATE dc_notes SET {', '.join(c + '=?' for c in cols)}, updated_by=?, updated_at=? WHERE id=?",
                    vals + [_user(), _now(), dc_id])
        if old.get("tally_status") == "sent":
            con.execute("UPDATE dc_notes SET tally_status='changed' WHERE id=?", (dc_id,))   # to be sent again (Alter)
        no = old["dc_no"]
        what = "changed"
    else:
        no = int(b.get("dc_no") or 0) or next_no()
        if one("SELECT id FROM dc_notes WHERE dc_no=?", (no,)) or \
                one("SELECT vkey FROM tally_dc WHERE vno=?", (str(no),)):
            raise ValueError(f"DC number {no} is already used")
        cur = con.execute(f"INSERT INTO dc_notes(dc_no, {', '.join(cols)}, status, created_by, created_at) "
                          f"VALUES(?, {', '.join('?' * len(cols))}, 'saved', ?, ?)", [no] + vals + [_user(), _now()])
        dc_id = cur.lastrowid
        what = "made"
    _remember_party(d)
    from . import masters
    masters.remember(d["lines"], d["party"])
    con.commit()
    log("dc", f"DC {what}", f"DC {no} to {d['party']}, Rs {d['amount']:,.2f}")
    return get(dc_id)


def delete(dc_id):
    """Remove a DC for good (made by mistake). Its number is given again only if it was the last one."""
    d = one("SELECT * FROM dc_notes WHERE id=?", (dc_id,))
    if not d:
        raise LookupError("DC not found")
    get_db().execute("DELETE FROM dc_notes WHERE id=?", (dc_id,))
    get_db().commit()
    log("dc", "DC deleted", f"DC {d['dc_no']} to {d['party']}, Rs {d['amount'] or 0:,.2f}")
    return dict(deleted=d["dc_no"])


def preview(b, dc_id=None):  # noqa: C901
    """The printed DC from the form as it is now, before (or without) saving."""
    d = _prepare(b)
    if not d["lines"]:
        raise ValueError("Add at least one item to preview")
    old = one("SELECT dc_no, status FROM dc_notes WHERE id=?", (dc_id,)) if dc_id else None
    d.update(dc_no=old["dc_no"] if old else next_no(), status=(old or {}).get("status") or "saved")
    return print_html(d, preview=True, mode="pdf")


def cancel(dc_id, reason=""):
    ensure()
    d = one("SELECT * FROM dc_notes WHERE id=?", (dc_id,))
    if not d:
        raise LookupError("DC not found")
    get_db().execute("UPDATE dc_notes SET status='cancelled', cancel_reason=?, updated_by=?, updated_at=? WHERE id=?",
                     ((reason or "").strip(), _user(), _now(), dc_id))
    get_db().commit()
    log("dc", "DC cancelled", f"DC {d['dc_no']} to {d['party']}" + (f": {reason}" if reason else ""))
    return get(dc_id)


def _row(r):
    r = dict(r)
    r["lines"] = json.loads(r.get("lines") or "[]")
    r["warnings"] = warnings(r) if r.get("status") != "cancelled" else []
    return r


def get(dc_id):
    ensure()
    r = one("SELECT * FROM dc_notes WHERE id=?", (dc_id,))
    if not r:
        raise LookupError("DC not found")
    return _row(r)


def listing(q="", limit=300):
    """The hub's DCs and, below them, the DCs pulled from Tally (read-only), newest first."""
    ensure()
    try:
        from . import tally
        tally.template()          # one-time ledger fix: DCs sent without the item ledger show as "Changed"
    except Exception:  # noqa: BLE001
        pass
    like = f"%{(q or '').strip()}%"
    hub = [_row(r) for r in rows(
        "SELECT * FROM dc_notes WHERE (? = '%%' OR CAST(dc_no AS TEXT) LIKE ? OR party LIKE ? OR lines LIKE ? "
        "OR vehicle_no LIKE ? OR buyer_order_no LIKE ? OR terms_delivery LIKE ?) ORDER BY dc_no DESC LIMIT ?",
        (like, like, like, like, like, like, like, limit))]
    tq = "" if like == "%%" else ("WHERE d.vno LIKE ? OR d.party LIKE ? OR d.vkey IN "
                                  "(SELECT vkey FROM tally_dc_lines WHERE item LIKE ?)")
    targs = () if like == "%%" else (like, like, like)
    tally = rows(f"SELECT d.vkey, d.vno, d.vdate, d.party, d.qty, d.amount, d.cancelled FROM tally_dc d {tq} "
                 f"ORDER BY d.vdate DESC, CAST(d.vno AS INTEGER) DESC LIMIT ?", targs + (limit,))
    keys = [t["vkey"] for t in tally]
    lines = {}
    for i in range(0, len(keys), 200):
        part = keys[i:i + 200]
        for ln in rows(f"SELECT vkey, item, qty, unit, rate, amount FROM tally_dc_lines WHERE vkey IN "
                       f"({','.join('?' * len(part))}) ORDER BY vkey, seq", tuple(part)):
            lines.setdefault(ln["vkey"], []).append(ln)
    mine = {str(r["dc_no"]) for r in rows("SELECT dc_no FROM dc_notes")}
    for t in tally:
        t["lines"] = lines.get(t["vkey"], [])
        t["from_hub"] = t["vno"] in mine
    s = one("SELECT COUNT(*) n, MAX(dc_date) last FROM dc_notes WHERE status<>'cancelled'") or {}
    t = one("SELECT COUNT(*) n, MAX(vdate) last, MAX(pulled_at) pulled FROM tally_dc") or {}
    return dict(hub=hub, tally=tally, summary=dict(hub=s, tally=t, last_tally_no=last_tally_no(), next_no=next_no()))


def meta():
    ensure()
    return dict(next_no=next_no(), last_tally_no=last_tally_no(), parties=parties(), units=UNITS, job_label=JOB_LABEL,
                hsn=HSN, eway_limit=EWAY_LIMIT, states=list(STATE_CODES), today=date.today().isoformat())


# ------------------------------------------------------------------ the printed Delivery Note
_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _w2(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))


def _w3(n):
    h, r = divmod(n, 100)
    return ((_ONES[h] + " Hundred" + (" " if r else "")) if h else "") + (_w2(r) if r else "")


def words(amount):
    """84350 -> 'Eighty Four Thousand Three Hundred Fifty INR Only' (Indian grouping, as Tally prints it)."""
    rupees = int(round(amount or 0, 2))
    paise = int(round((amount or 0) * 100)) % 100
    if rupees == 0 and not paise:
        return "Zero INR Only"
    parts = []
    for size, name in ((10000000, "Crore"), (100000, "Lakh"), (1000, "Thousand")):
        q, rupees = divmod(rupees, size)
        if q:
            parts.append(f"{_w3(q) if q < 1000 else words(q).replace(' INR Only', '')} {name}")
    if rupees:
        parts.append(_w3(rupees))
    s = " ".join(parts) + " INR"
    if paise:
        s += f" and {_w2(paise)} paise"
    return s + " Only"


def words_usd(amount):
    """1540 -> 'US DOLLARS One Thousand Five Hundred Forty Only' (international grouping, as Tally prints dollars)."""
    dollars = int(round(amount or 0, 2))
    cents = int(round((amount or 0) * 100)) % 100
    parts, n = [], dollars
    for size, name in ((1000000000, "Billion"), (1000000, "Million"), (1000, "Thousand")):
        q, n = divmod(n, size)
        if q:
            parts.append(f"{_w3(q)} {name}")
    if n or not parts:
        parts.append(_w3(n) or "Zero")
    s = "US DOLLARS " + " ".join(parts)
    if cents:
        s += f" and {_w2(cents)} Cents"
    return s + " Only"


def _usd(v):
    return "" if v is None else ("-" if v < 0 else "") + f"$ {abs(v):,.2f}"


def _dt(iso):
    try:
        d = date.fromisoformat(str(iso)[:10])
        return f"{d.day}-{d:%b}-{d:%y}"
    except (TypeError, ValueError):
        return iso or ""


def _money(v):
    if v is None:
        return ""
    s = f"{abs(v):.2f}"
    whole, dec = s.split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        whole = f"{head},{tail}"
    return ("-" if v < 0 else "") + f"{whole}.{dec}"


def _qty(v, unit):
    if v is None:
        return ""
    dec = 4 if unit == "MT" else 2
    return f"{_money(v) if dec == 2 else f'{v:,.4f}'} {unit}".strip()


def print_html(d, preview=False, mode=""):  # noqa: C901
    """The Delivery Note as Tally prints it (DC 1717): one A4 page, ready for the browser's Print / Save as PDF."""
    e = lambda s: html.escape(str(s or ""))  # noqa: E731
    usd = (d.get("currency") or "INR") == "USD"
    m = _usd if usd else _money
    br = lambda s: "<br>".join(e(x) for x in str(s or "").split("\n"))  # noqa: E731
    state = (d.get("state") or "").strip()   # blank for a party outside India: no State line
    code = STATE_CODES.get(state, "")
    gst_row = f'<tr><td class="k">GSTIN/UIN</td><td>: {e(d["gstin"])}</td></tr>' if d.get("gstin") else ""
    if not (d.get("address") or "").strip() and d.get("party"):
        try:   # a DC saved without an address: print the one Tally / the hub has for the party now
            d = dict(d, address=party(d["party"]).get("address") or "")
        except Exception:
            pass
    party_block = (f'<b>{e(d["party"])}</b><br>{br(d["address"])}<table class="kv">{gst_row}'
                   + (f'<tr><td class="k">State Name</td><td>: {e(state)}{", Code : " + code if code else ""}</td></tr>' if state else '') + '</table>')
    units = {ln["unit"] for ln in d["lines"]}
    unit = units.pop() if len(units) == 1 else ""
    item_rows = []
    for i, ln in enumerate(d["lines"], 1):
        item_rows.append(f"""<tr class="it"><td class="c">{i}</td><td><b>{e(ln['item'])}</b>{
            f'<div class="ds">{br(ln["descr"])}</div>' if ln.get('descr') else ''}</td><td>{e(ln.get('hsn') or HSN)}</td>
            <td class="r"><b>{_qty(ln['qty'], ln['unit'])}</b></td><td class="r">{m(ln['rate'])}</td>
            <td>{e(ln['unit'])}</td><td class="r"><b>{m(ln['amount'])}</b></td></tr>""")
    hsns = {}
    for ln in d["lines"]:
        hsns[ln.get("hsn") or HSN] = hsns.get(ln.get("hsn") or HSN, 0) + (ln["amount"] or 0)
    hsn_rows = "".join(f'<tr><td style="padding:1px 4px">{e(h)}</td><td class="r">{m(v)}</td></tr>' for h, v in hsns.items())
    tod = br(d.get("terms_delivery"))
    cancelled = d.get("status") == "cancelled"
    label = e(d.get("job_label") or JOB_LABEL)
    cnt = [(k, d.get(f)) for k, f in (("No of Pieces", "pieces"), ("No of Packeges", "packages"), ("Total Nos", "total_nos"),
                                      ("Total Kgs", "total_kgs")) if str(d.get(f) or "").strip()]
    counts = (f'<tr><td></td><td class="small" style="padding-top:18px">'
              f'{"<br>".join(f"{k} : {e(v)}" for k, v in cnt)}</td><td></td><td></td><td></td><td></td><td></td></tr>') if cnt else ""
    name = f"DC {d['dc_no']} - {d['party']}"
    bar = ('<div class="bar pv">PREVIEW - not saved yet. Close this tab and press Save DC to keep it.</div>' if preview else
           '<div class="bar"><button onclick="window.print()">Print</button></div>')
    # mode "pdf": the page turns itself into a PDF and shows it (Preview); "print": opens the print box (Print)
    script = ""
    if mode == "pdf":
        bar = '<div class="bar making" id="making">Making the PDF...</div>' + (bar if preview else "")
        script = f"""<script src="/dc/js/vendor/html2pdf.bundle.min.js"></script><script>
window.addEventListener('load', function () {{
  var pg = document.querySelector('.page');
  // no scrollbar while the page is drawn: on Windows it takes ~17px and html2canvas then cuts the right side
  document.documentElement.classList.add('pdfmode'); document.body.classList.add('pdfmode');
  window.scrollTo(0, 0);
  html2pdf().set({{ margin: [8, 8, 8, 8], filename: {json.dumps(name + '.pdf')}, image: {{ type: 'jpeg', quality: 0.96 }},
      html2canvas: {{ scale: 2, useCORS: true, backgroundColor: '#ffffff', scrollX: 0, scrollY: 0 }}, jsPDF: {{ unit: 'mm', format: 'a4', orientation: 'portrait' }},
      pagebreak: {{ mode: ['avoid-all'] }} }})
    .from(pg).outputPdf('bloburl').then(function (u) {{ location.replace(u); }})
    .catch(function (e) {{ document.body.classList.remove('pdfmode'); document.documentElement.classList.remove('pdfmode'); document.getElementById('making').textContent = 'Could not make the PDF: ' + e; }});
}});</script>"""
    elif mode == "print":
        script = """<script>window.addEventListener('load', function () { setTimeout(function () { window.print(); }, 250); });
window.addEventListener('afterprint', function () { setTimeout(function () { window.close(); }, 300); });</script>"""
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(name)}</title>
<style>
@page {{ size: A4; margin: 10mm; }}
* {{ box-sizing: border-box; }}
body {{ font-family: Arial, Helvetica, sans-serif; font-size: 10.5px; color: #000; margin: 0; background: #e5e7eb; }}
.page {{ width: 190mm; min-height: 270mm; margin: 12px auto; background: #fff; padding: 6mm 6mm 4mm; position: relative; }}
h1 {{ text-align: center; font-size: 14px; margin: 0 0 4px; letter-spacing: .02em; }}
table {{ border-collapse: collapse; width: 100%; }}
.box {{ border: 1px solid #000; }}
.box td {{ vertical-align: top; }}
.grid > tbody > tr > td {{ border: 1px solid #000; padding: 2px 4px; }}
.lbl {{ font-size: 9.5px; }}
.v {{ font-weight: bold; font-size: 11px; min-height: 13px; }}
.co {{ display: flex; gap: 8px; align-items: flex-start; }}
.co img {{ width: 46px; }}
.co b {{ font-size: 11.5px; }}
.kv td {{ border: 0 !important; padding: 0 !important; font-size: 10.5px; }}
.kv td.k {{ width: 34%; }}
.items th {{ border: 1px solid #000; font-weight: normal; font-size: 9.5px; padding: 2px 3px; }}
.items td {{ border-left: 1px solid #000; border-right: 1px solid #000; padding: 3px 4px; vertical-align: top; }}
.items .it td {{ padding-top: 6px; }}
.items .ds {{ font-style: italic; padding-left: 14px; font-size: 10px; }}
.items .job td {{ padding-top: 14px; }}
.items .fill td {{ height: 100%; }}
.items .tot td {{ border: 1px solid #000; font-weight: bold; }}
.r {{ text-align: right; }} .c {{ text-align: center; }}
.job i {{ font-weight: bold; }}
.small {{ font-size: 9.5px; }}
.sign {{ text-align: center; font-family: 'Times New Roman', serif; }}
.sign img {{ width: 64mm; }}
.foot {{ text-align: center; font-size: 9.5px; margin-top: 3px; }}
.cancel {{ position: absolute; top: 45%; left: 0; right: 0; text-align: center; font-size: 64px; color: rgba(220,38,38,.35);
          transform: rotate(-24deg); font-weight: bold; pointer-events: none; }}
.bar {{ text-align: center; margin: 10px; font-family: Arial; }}
html.pdfmode, html.pdfmode body {{ overflow: hidden; }}
body.pdfmode {{ margin: 0; background: #fff; }}
body.pdfmode .page {{ margin: 0; padding: 0; width: 194mm; min-height: 0; }}
body.pdfmode .bar:not(.making) {{ display: none; }}
.bar.making {{ color: #334155; font-weight: bold; }}
.bar.pv {{ background: #fef3c7; color: #92400e; padding: 8px; border-radius: 6px; max-width: 190mm; margin: 10px auto; font-weight: bold; }}
.bar button {{ font-size: 14px; padding: 8px 18px; border-radius: 6px; border: 1px solid #1e3a5f; background: #1e3a5f; color: #fff; cursor: pointer; }}
@media print {{ body {{ background: #fff; }} .page {{ margin: 0; padding: 0; width: auto; min-height: 0; }} .bar {{ display: none; }} }}
</style></head><body>
{bar}
<div class="page">
{'<div class="cancel">CANCELLED</div>' if cancelled else ''}
<h1>DELIVERY NOTE</h1>
<table class="box grid">
<tr><td rowspan="3" style="width:52%"><div class="co"><img src="/dc/assets/dc-logo.png" alt="">
  <div><b>SRI DURGA ENGINEERING WORKS</b><br>NO : 156, 6TH STREET,<br>SIDCO INDUSTRIAL ESTATE<br>
  NORTH PHASE, PATTRAVAKKAM, AMBATTUR,<br>Chennai, Tamil Nadu, 600098<br>GSTIN/UIN: 33AMCPP7725P1ZJ<br>
  State Name : Tamil Nadu, Code : 33<br>E-Mail : vm_sde@yahoo.com</div></div></td>
  <td style="width:24%"><div class="lbl">Delivery Note No.</div><div class="v">{d['dc_no']}</div></td>
  <td><div class="lbl">Dated</div><div class="v">{_dt(d['dc_date'])}</div></td></tr>
<tr><td></td><td><div class="lbl">Mode/Terms of Payment</div><div class="v">{e(d.get('mode_payment'))}</div></td></tr>
<tr><td><div class="lbl">Reference No. &amp; Date.</div><div class="v">{e(d.get('reference'))}</div></td>
  <td><div class="lbl">Other References</div><div class="v">{e(d.get('other_ref'))}</div></td></tr>
<tr><td rowspan="3"><div class="lbl">Consignee (Ship to)</div>{party_block}</td>
  <td><div class="lbl">Buyer's Order No.</div><div class="v">{e(d.get('buyer_order_no'))}</div></td>
  <td><div class="lbl">Dated</div><div class="v">{_dt(d.get('buyer_order_date'))}</div></td></tr>
<tr><td><div class="lbl">Dispatch Doc No.</div><div class="v">{e(d.get('dispatch_doc'))}</div></td><td></td></tr>
<tr><td><div class="lbl">Dispatched through</div><div class="v">{e(d.get('dispatched_through'))}</div></td>
  <td><div class="lbl">Destination</div><div class="v">{e(d.get('destination'))}</div></td></tr>
<tr><td rowspan="2"><div class="lbl">Buyer (Bill to)</div>{party_block}</td>
  <td><div class="lbl">Bill of Lading/LR-RR No.</div><div class="v">{e(d.get('lr_no'))}</div></td>
  <td><div class="lbl">Motor Vehicle No.</div><div class="v">{e(d.get('vehicle_no'))}</div></td></tr>
<tr><td colspan="2"><div class="lbl">Terms of Delivery</div><div class="v">{tod}</div>{
  f'<div class="lbl" style="margin-top:3px">E-Way Bill No.</div><div class="v">{e(d["eway_no"])}</div>' if d.get('eway_no') else ''}</td></tr>
</table>
<table class="items" style="border:1px solid #000;border-top:0;height:118mm">
<thead><tr><th style="width:5%">Sl<br>No.</th><th>Description of<br>Goods and Services</th><th style="width:10%">HSN/SAC</th>
<th style="width:13%">Quantity</th><th style="width:9%">Rate</th><th style="width:6%">per</th><th style="width:14%">Amount</th></tr></thead>
<tbody>{''.join(item_rows)}
<tr class="job"><td></td><td class="r"><i>{label}</i></td><td>{e(HSN)}</td><td></td><td></td><td></td><td></td></tr>
{counts}
<tr class="fill"><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
<tr class="tot"><td></td><td class="r" style="font-weight:normal">Total</td><td></td><td class="r">{_qty(d['qty'], unit) if unit else ''}</td>
<td></td><td></td><td class="r" style="font-size:13px">{m(d['amount']) if usd else _money(d['amount']) + ' &#8377;'}</td></tr></tbody></table>
<table class="box grid" style="border-top:0">
<tr><td colspan="2"><span class="lbl">Amount Chargeable (in words)</span><span style="float:right" class="small"><i>E. &amp; O.E</i></span>
<div class="v">{e(words_usd(d['amount']) if usd else words(d['amount']))}</div></td></tr>
<tr><td colspan="2" style="padding:0"><table><tr><td class="c lbl" style="border-bottom:1px solid #000">HSN/SAC</td>
<td class="r lbl" style="width:16%;border-left:1px solid #000;border-bottom:1px solid #000">Taxable<br>Value</td></tr>
{hsn_rows.replace('<td class="r">', '<td class="r" style="border-left:1px solid #000">')}
<tr><td class="r"><b>Total</b></td><td class="r" style="border-left:1px solid #000"><b>{m(d['amount'])}</b></td></tr></table></td></tr>
<tr><td colspan="2" style="height:22mm"><span class="lbl">Tax Amount (in words) :</span> <b>NIL</b></td></tr>
<tr><td style="width:52%;vertical-align:bottom"><table class="kv"><tr><td class="k">Company's PAN</td><td>: <b>AMCPP7725P</b></td></tr></table>
Recd. in Good Condition</td><td class="sign"><img src="/dc/assets/dc-sign.png" alt="For Sri Durga Engineering Works - Authorised Signatory"></td></tr>
</table>
<div class="foot">This is a Computer Generated Document</div>
</div>{script}</body></html>"""
