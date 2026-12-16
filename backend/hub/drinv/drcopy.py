"""DR copies for DR -> Invoice (DR copies tab): TAFE's Delivery Request page, ticked and printed in bulk.

The page is laid out like the PDF TAFE Channel gives (DeliveryRequest_<DR>_<time>.pdf, checked on 12073265,
16 Dec 2026): "Delivery Request" and "Delivery Request (Vendor Copy)" on one A4, supplier / plant / times / DR no
at the top, then Order No, Part No, Part Name, Type of Bin / Box, Request (Unit), Shipped, Delay, Remark, Unit
Size, Qty. It is made from the DR Itemwise Report the Pending DRs app reads (tafe_drs), and for a DR uploaded
here as a PDF that is not in that report, from the DR -> Invoice line. Printing marks the DR printed (who, when).
"""
import html
from datetime import date, datetime, timedelta

from ..db import CURRENT_USER, get_db, log, rows
from . import service

SUPPLIER = "Sri Durga Engg Works"
PLANT_NAMES = {"1000": "Madurai Operations- K Patti Pl", "1030": "Doddaballapur Plant",
               "1010": "Madurai Exports Opr-K Patti Pl", "1041": "Sembium Plant - II",
               "1140": "International Business Unit"}
CODES = {"MDU": "1000", "DBR": "1030", "MEX": "1010", "SBM": "1041", "IBU": "1140"}
PENDING = ("OPEN", "PENDING FOR INVOICE UPDATION")



def ensure():
    """The table is in db.SCHEMA (drinv_drprints)."""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _n(v):
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return None


def _hub_done():
    """DR lines already invoiced from DR -> Invoice (sent to Tally): no longer pending, as on Pending DRs."""
    return {(r["dr_no"], (r["part"] or "").upper()) for r in rows(
        "SELECT dr_no, part FROM drinv_drafts WHERE status='sent' AND dr_no<>''")}


def _build(tafe, drafts, done=frozenset()):
    """dr_no -> DR (head + lines): the DR Itemwise Report rows, then DR -> Invoice lines of DRs not in it."""
    out = {}
    for r in tafe:
        d = out.setdefault(r["dr_no"], dict(dr_no=r["dr_no"], plant=r["plant"] or "", issue_date=r["issue_date"],
                                            issue_time=r.get("issue_time") or "", departure=r.get("departure"),
                                            arrival=r.get("arrival"), dep_at=r.get("dep_at") or "",
                                            arr_at=r.get("arr_at") or "", statuses=[], open=False, lines=[],
                                            source="tafe"))
        st = (r.get("status") or "").upper()
        if st not in d["statuses"]:
            d["statuses"].append(st)
        if st in PENDING and (r["dr_no"], (r.get("part") or "").upper()) not in done:
            d["open"] = True
        d["lines"].append(dict(order_no=r.get("order_no") or "", part=r.get("part") or "", part_name=r.get("part_name") or "",
                               bin=r.get("bin") or "", req=_n(r.get("req_units")), unit_size=_n(r.get("unit_size")),
                               qty=_n(r.get("qty")), inv_qty=_n(r.get("inv_qty"))))
    for r in drafts:
        if r["dr_no"] in out and out[r["dr_no"]]["source"] == "tafe":
            continue
        d = out.setdefault(r["dr_no"], dict(dr_no=r["dr_no"], plant=r.get("plant") or "",
                                            issue_date=(r.get("created_at") or "")[:10], issue_time="", departure=None,
                                            arrival=None, dep_at="", arr_at="", statuses=[], open=False, lines=[],
                                            source="upload"))
        st = "INVOICED" if r.get("inv_no") else "OPEN"
        if st not in d["statuses"]:
            d["statuses"].append(st)
        d["open"] = d["open"] or not r.get("inv_no")
        if any(l["part"] == (r.get("part") or "") for l in d["lines"]):
            continue
        d["lines"].append(dict(order_no=r.get("po_no") or "", part=r.get("part") or "", part_name=r.get("descr") or "",
                               bin=r.get("bin") or "", req=_n(r.get("dr_req")), unit_size=_n(r.get("dr_size")),
                               qty=_n(r.get("dr_qty")), inv_qty=None))
    return out


DRAFT_COLS = "dr_no, part, plant, po_no, descr, bin, dr_req, dr_size, dr_qty, inv_no, created_at"
TAFE_COLS = ("dr_no, part, plant, issue_date, issue_time, order_no, part_name, bin, req_units, unit_size, qty, "
             "inv_qty, status, departure, arrival, dep_at, arr_at")


def _window(since, until):
    """The DRs issued since..until plus every pending DR however old. Kept ready-made (hub_cache) until the
    DR Itemwise Report or DR -> Invoice changes, so opening the tab again reads one row, not thousands."""
    from ..services.cache import cached

    def make():
        ph = ",".join("?" * len(PENDING))
        tafe = rows(f"SELECT {TAFE_COLS} FROM tafe_drs WHERE (issue_date>=? AND issue_date<=?) OR status IN ({ph}) "
                    "ORDER BY issue_date DESC, dr_no DESC, part", (since, until) + PENDING)
        drafts = [r for r in rows(f"SELECT {DRAFT_COLS} FROM drinv_drafts WHERE COALESCE(dr_no,'')<>'' AND "
                                  "(COALESCE(inv_no,'')='' OR created_at>=?)", (since,))
                  if (r.get("created_at") or "")[:10] <= until or not r.get("inv_no")]
        done = _hub_done()
        drs = _build(tafe, drafts, done)
        inv = {}
        for r in rows("SELECT dr_no, inv_no FROM drinv_drafts WHERE COALESCE(inv_no,'')<>'' AND COALESCE(dr_no,'')<>'' "
                      "AND created_at>=?", ((date.fromisoformat(since) - timedelta(days=120)).isoformat(),)):
            inv.setdefault(r["dr_no"], set()).add(r["inv_no"])
        out = []
        for d in drs.values():
            st = d.pop("statuses")
            d.update(pending=d.pop("open"), status=", ".join(s for s in sorted(st) if s),
                     invoices=sorted(inv.get(d["dr_no"], ())), parts=", ".join(l["part"] for l in d["lines"]))
            out.append(d)
        out.sort(key=lambda d: (d["issue_date"] or "", d["dr_no"]), reverse=True)
        fetched = (rows("SELECT MAX(fetched_at) t FROM tafe_drs") or [{}])[0].get("t")
        return dict(drs=out, fetched=fetched)
    return cached("drinv.drcopies", ("tafe_drs", "drinv_drafts"), make, extra=f"{since}|{until}|v1")


def listing(since="", until=""):
    ensure()
    since = since or (date.today() - timedelta(days=30)).isoformat()
    until = until or date.today().isoformat()
    w = _window(since, until)
    printed = {r["dr_no"]: r for r in rows("SELECT dr_no, printed_at, printed_by, prints FROM drinv_drprints "
                                           "WHERE printed_at IS NOT NULL")}
    out = []
    for d in w["drs"]:
        p = printed.get(d["dr_no"]) or {}
        out.append(dict(d, printed_at=p.get("printed_at"), printed_by=p.get("printed_by"), prints=p.get("prints") or 0))
    plants = sorted({d["plant"] for d in out if d["plant"]})
    return dict(drs=out, since=since, until=until, plants=plants, fetched=w["fetched"])


def _pick(nos):
    """Only the DRs asked for (by number), not the whole list."""
    want = list(dict.fromkeys(str(n).strip() for n in nos if str(n).strip()))
    if not want:
        raise ValueError("Tick the DRs to print")
    tafe, drafts = [], []
    for i in range(0, len(want), 200):
        part = tuple(want[i:i + 200])
        q = ",".join("?" * len(part))
        tafe += rows(f"SELECT {TAFE_COLS} FROM tafe_drs WHERE dr_no IN ({q}) ORDER BY dr_no, part", part)
        drafts += rows(f"SELECT {DRAFT_COLS} FROM drinv_drafts WHERE dr_no IN ({q})", part)
    drs = _build(tafe, drafts)
    missing = [n for n in want if n not in drs]
    if missing:
        raise LookupError("Not found in Pending DRs or DR -> Invoice: " + ", ".join(missing[:10]))
    return [drs[n] for n in want]


def mark_printed(nos):
    ensure()
    ds = _pick(nos)
    con, who = get_db(), CURRENT_USER.get() or ""
    for d in ds:
        con.execute("INSERT INTO drinv_drprints(dr_no, printed_at, printed_by, prints) VALUES(?,?,?,1) "
                    "ON CONFLICT(dr_no) DO UPDATE SET printed_at=excluded.printed_at, printed_by=excluded.printed_by, "
                    "prints=COALESCE(drinv_drprints.prints,0)+1", (d["dr_no"], _now(), who))
    con.commit()
    service.log_event("DR copies printed", f"{len(ds)} DR(s): " + ", ".join(d["dr_no"] for d in ds)[:300])
    return dict(marked=len(ds))


def unmark(nos):
    ensure()
    nos = [str(n) for n in nos if str(n).strip()]
    for i in range(0, len(nos), 200):
        part = tuple(nos[i:i + 200])
        get_db().execute(f"UPDATE drinv_drprints SET printed_at=NULL, printed_by=NULL WHERE dr_no IN "
                         f"({','.join('?' * len(part))})", part)
    get_db().commit()
    if nos:
        service.log_event("DR copies back to Not printed", f"{len(nos)} DR(s): " + ", ".join(nos)[:300])
    return dict(ok=True, unmarked=len(nos))


def _dmy(iso):
    try:
        return date.fromisoformat(str(iso)[:10]).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return ""


def _when(raw, iso, hhmm=""):
    """'16:00 06/11/2026' as on TAFE's page: the time when the report gave one."""
    t = hhmm
    if raw and ":" in str(raw):
        for p in str(raw).replace("T", " ").split():
            if ":" in p:
                t = p[:5]
    d = _dmy(iso)
    return f"{t} {d}".strip() if d else ""


def _plant(code):
    c = CODES.get(code, code)
    return f"{PLANT_NAMES.get(c, code)} - {c}" if c else ""


def _num(v):
    return "" if v is None else str(v)


def print_html(nos, mode="print"):
    ds = _pick(nos)
    e = html.escape
    sup = f"{SUPPLIER} - {service.VENDOR_CODE}"
    stamp = datetime.now().strftime("%d/%m/%Y %H:%M")
    pages = []
    for d in ds:
        pl = _plant(d["plant"])
        head = f"""<table class="hd"><tr><td><b>Supplier :</b> {e(sup)}</td><td><b>Request :</b> {e(pl)}</td></tr>
<tr><td><b>Shipping Point :</b> {e(sup)}</td><td><b>Receiving Point :</b> {e(pl)}</td></tr>
<tr><td><b>Departure Time :</b> {e(_when(d['dep_at'], d['departure']))}</td><td><b>Arrival Time :</b> {e(_when(d['arr_at'], d['arrival']))}</td></tr>
<tr><td><b>Delivery Cycle :</b> </td><td><b>Issue Time :</b> {e(_when(d['issue_time'], d['issue_date'], (d['issue_time'] or '')[:5]))}</td></tr>
<tr><td><b>Delivery Request No. :</b> <span class="dr">{e(d['dr_no'])}</span></td><td><b>Supply chain :</b> </td></tr></table>"""
        body = "".join(f"""<tr><td>{e(l['order_no'])}</td><td>{e(l['part'])}</td><td>{e(l['part_name'])}</td>
<td class="c">{e(l['bin'])}</td><td class="r">{_num(l['req'])}</td><td></td><td></td><td></td><td class="r">{_num(l['unit_size'])}</td>
<td class="r">{_num(l['qty'])}</td></tr>""" for l in d["lines"])
        grid = f"""<table class="ln"><thead><tr><th>Order No.</th><th>Part No.</th><th>Part Name</th><th>Type of<br>Bin / Box</th>
<th>Request<br>(Unit)</th><th>Shipped<br>(Unit)</th><th>Delay<br>(Unit)</th><th>Remark</th><th>Unit<br>Size</th><th>Qty</th></tr></thead>
<tbody>{body}</tbody></table>
<div class="note">Note:<br><br>1. Delivery to be by Ns of Bin / Box<br><br>2. Delay to be made-up by next delivery window, otherwise be informed</div>"""
        copy = lambda title: f"""<div class="copy"><div class="top">{e(stamp)} &nbsp; Printed from SDEW Hub</div>
<div class="ttl">{title}</div>{head}{grid}</div>"""   # noqa: E731
        pages.append(f'<div class="page">{copy("Delivery Request")}<div class="cut"></div>'
                     f'{copy("Delivery Request (Vendor Copy)")}</div>')
    auto = ("<script>window.addEventListener('load', function () { setTimeout(function () { window.print(); }, 300); });"
            "</script>" if mode == "print" else "")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>DR copies - {len(ds)}</title><style>
@page {{ size: A4; margin: 10mm; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: Arial, Helvetica, sans-serif; font-size: 9pt; color: #000; }}
.page {{ break-after: page; height: 276mm; display: flex; flex-direction: column; }}
.page:last-child {{ break-after: auto; }}
.copy {{ flex: 1; overflow: hidden; }}
.top {{ font-size: 8pt; margin-bottom: 4mm; }}
.ttl {{ text-align: center; font-size: 13pt; font-weight: bold; margin-bottom: 3mm; }}
.hd {{ width: 100%; border-collapse: collapse; margin-bottom: 3mm; }}
.hd td {{ padding: .6mm 0; width: 50%; vertical-align: top; }}
.hd td:nth-child(2) {{ padding-left: 20mm; }}
.dr {{ font-weight: bold; font-size: 10pt; }}
.ln {{ width: 100%; border-collapse: collapse; }}
.ln th {{ font-weight: bold; text-align: left; border-bottom: 1px solid #000; padding: 1mm; vertical-align: bottom; font-size: 8.5pt; }}
.ln td {{ padding: 1.5mm 1mm; vertical-align: top; }}
.ln .r {{ text-align: right; }} .ln .c {{ text-align: center; }}
.note {{ margin-top: 8mm; font-size: 8.5pt; }}
.cut {{ border-top: 1px dotted #000; margin: 4mm 0; }}
.bar {{ text-align: center; padding: 10px; background: #f1f5f9; }}
.bar button {{ font-size: 14px; padding: 8px 18px; border-radius: 6px; border: 0; background: #1e3a5f; color: #fff; cursor: pointer; }}
@media screen {{ body {{ background: #e5e7eb; }} .page {{ background: #fff; width: 210mm; height: 297mm; margin: 10px auto; padding: 10mm; }} }}
@media print {{ .bar {{ display: none; }} }}
</style></head><body><div class="bar">{len(ds)} DR(s), one A4 each (TAFE copy + Vendor copy) &nbsp;
<button onclick="window.print()">Print</button></div>{''.join(pages)}{auto}</body></html>"""
