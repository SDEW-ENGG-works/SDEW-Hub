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


from .service import MANUAL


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
        if str(r.get("dr_no") or "").upper().startswith(MANUAL):
            continue            # a manual invoice (MAN..) has no DR: nothing to print

        d = out.setdefault(r["dr_no"], dict(dr_no=r["dr_no"], plant=r.get("plant") or "",
                                            issue_date=(r.get("created_at") or "")[:10], issue_time="", departure=None,
                                            arrival=None, dep_at="", arr_at="", statuses=[], open=False, lines=[],
                                            source="upload"))
        st = "INVOICED" if r.get("inv_no") else "OPEN"
        if st not in d["statuses"]:
            d["statuses"].append(st)
        d["open"] = d["open"] or not r.get("inv_no")
        for ln in _draft_lines(r):
            if not any(l["part"] == ln["part"] for l in d["lines"]):
                d["lines"].append(ln)
    return out


def _draft_lines(r):
    """A DR -> Invoice row as DR lines. An uploaded DR has its own bin / request / unit size / qty; a manual DR
    (MAN..) has none, so they come from the invoice: packages = request (units), qty / packages = unit size, the
    packing in the remarks = bin / box; a manual invoice's 2nd, 3rd ... parts are lines too."""
    from .service import extra_lines, parse_remarks
    qty, pk = _n(r.get("qty")), _n(r.get("packages"))
    pack = parse_remarks(r.get("remarks"))
    kind = {"crate": "CRATE", "carton": "CARTON BOX"}.get(pack.get("kind"), "")

    def line(part, name, q, first):
        req = _n(r.get("dr_req")) if first else None
        size = _n(r.get("dr_size")) if first else None
        dq = _n(r.get("dr_qty")) if first else None
        if dq is None:
            dq = q
        units = pk if first and pk else (1 if q else None)
        if req is None:
            req = units
        if size is None and dq and req:
            size = _n(dq / req)
        return dict(order_no=r.get("po_no") or "", part=part or "", part_name=name or "",
                    bin=(r.get("bin") if first else "") or kind, req=req, unit_size=size, qty=dq, inv_qty=None)
    out = [line(r.get("part"), r.get("descr"), qty, True)]
    for x in extra_lines(r):
        out.append(line(x.get("part"), x.get("descr") or x.get("item_name"), _n(x.get("qty")), False))
    return out


DRAFT_COLS = ("dr_no, part, plant, po_no, descr, bin, dr_req, dr_size, dr_qty, inv_no, created_at, qty, packages, "
              "remarks, extra")
TAFE_COLS = ("dr_no, part, plant, issue_date, issue_time, order_no, part_name, bin, req_units, unit_size, qty, "
             "inv_qty, status, departure, arrival, dep_at, arr_at")


def _window(since, until):
    """The DRs issued since..until plus every pending DR however old. Kept ready-made (hub_cache) until the
    DR Itemwise Report or DR -> Invoice changes, so opening the tab again reads one row, not thousands."""
    from ..services.cache import cached

    def make():
        ph = ",".join("?" * len(PENDING))
        sent_q = "SELECT dr_no FROM drinv_drafts WHERE status='sent' AND inv_date>=? AND inv_date<=? AND dr_no<>''"
        tafe = rows(f"SELECT {TAFE_COLS} FROM tafe_drs WHERE (issue_date>=? AND issue_date<=?) OR status IN ({ph}) "
                    f"OR dr_no IN ({sent_q}) ORDER BY issue_date DESC, dr_no DESC, part",
                    (since, until) + PENDING + (since, until))
        drafts = [r for r in rows(f"SELECT {DRAFT_COLS} FROM drinv_drafts WHERE COALESCE(dr_no,'')<>'' AND "
                                  "(COALESCE(inv_no,'')='' OR created_at>=? OR (status='sent' AND inv_date>=?))",
                                  (since, since))
                  if (r.get("created_at") or "")[:10] <= until or not r.get("inv_no")
                  or (since <= (r.get("inv_date") or "") <= until)]
        done = _hub_done()
        drs = _build(tafe, drafts, done)
        inv, sent = {}, {}
        for r in rows("SELECT dr_no, inv_no, inv_date, status FROM drinv_drafts WHERE COALESCE(inv_no,'')<>'' "
                      "AND COALESCE(dr_no,'')<>'' AND (created_at>=? OR inv_date>=?)",
                      ((date.fromisoformat(since) - timedelta(days=120)).isoformat(), since)):
            inv.setdefault(r["dr_no"], set()).add(r["inv_no"])
            if r["status"] == "sent":
                sent.setdefault(r["dr_no"], {})[r["inv_no"]] = r.get("inv_date") or ""
        out = []
        for d in drs.values():
            st = d.pop("statuses")
            si = sent.get(d["dr_no"]) or {}
            d.update(pending=d.pop("open"), status=", ".join(s for s in sorted(st) if s),
                     invoices=sorted(inv.get(d["dr_no"], ())), parts=", ".join(l["part"] for l in d["lines"]),
                     sent=bool(si), sent_invoices=[dict(inv_no=k, inv_date=v) for k, v in sorted(si.items())],
                     sent_date=max(si.values()) if si else "")
            out.append(d)
        out.sort(key=lambda d: (d["issue_date"] or "", d["dr_no"]), reverse=True)
        fetched = (rows("SELECT MAX(fetched_at) t FROM tafe_drs") or [{}])[0].get("t")
        return dict(drs=out, fetched=fetched)
    return cached("drinv.drcopies", ("tafe_drs", "drinv_drafts"), make, extra=f"{since}|{until}|v4")


def listing(since="", until=""):
    ensure()
    # no dates picked: every DR (the page opens with the dates blank, 17 Dec 2026)
    w = _window(since or "2000-01-01", until or "2999-12-31")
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


# TAFE's logo as on its DR PDF (top right of each copy)
TAFE_LOGO = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAGsAAAAeCAYAAAArUOB+AAAFXUlEQVR42u2baWwUZRzGf7Pd3R4ItNQArRgrAl8gREUjBhFQNIJXICBEKyDEA9BPHsRoFAwJVtAPJjUKCqmgETwCJmoMRkUNKURiRDHG0qggIEcptrR0t7szfuiz+Hac3e6222yr8ySTneO9Zp7/8fzfppbjOPjoHwj2dIC2p1b9Zz9OwZ8Rvps8hAnXD4e2GHTfri8FaoAB9thFE3JGlo8u8QRQpfN4Tj3LR1JMA14HRgK7ABuY1JMBA/43zTosYB3wuYh6FpgK/AGEfc/qLcQdokGrw6TTz1eXA48Cp4BrgYNAPnBbT5fje1Yq5AcoaY13ZBrr/N1LgGEpeg3U7wYRtRhoA0qA+32yegntpWHG7Gti5dEWKAolvMsGPgPmJOum3+PA08AbwBlgsnKYT1ZvIJYHRG0W7G+EmAMBC+AwME5S/CJgbJLuw4CbgK3yqm+AwT5ZvaUUbGgvy6fi+2ZWH2mBgjyMgFgvj/kRWOUSGAAV8r75wBXAb8BPuRYYXwMjMqwhAnqpecBe4EpZYFCp3AKqpaq8sBq4J805E3PNB5YCU9LslwccjVtMC0G0JGabecsBioAWoBZ4Ru8y2yBkH3BS77FM95pyTdZ1WRjjXclcE2uBbcAhj/YjZbmZYBgwJsN+FZZDgKBFNGCZ938FLgO+AmYBD8i7DgAfyRhulyosA96XQY/PNVnv6UPEjQRbDFzterk6o85IvPleYJFBVCPQAIzS9VbJXzf+Ms7rgN3yhGR1z3DgdyBm3N8N/AKEPPo4QCHgOHmWTdShKG6DdZ6wYtVNE4AZwHNa63rgVrWZonEqgbeAzcA1uSZrrse9EUrECVQDL3q0KwM2GdczFVYSVc1EYAHwZor59yi8DegksDt/+FM6v9i4v0XqbHASgluBlmDEJlIaou6CUIfI6MAQ4JjGe1yEfSKCVgDPqyieCURkEDP6ap01yHU9IEm7D1yE1ur8DklkZK1FKeaq1Ic9CZzwOE7KSzDGBHgFiOq5+zgBfAkQPBejuTTEukFhiHVKdQmPXAl8DLys6yojtEeAu4FzQCnwYF/cwQimYRQL5TmmN25WqDyrsBpQ9b9JCby7COuDORn2Sans9dsgY3pE+ataRjERuApYoqJ4DrC9P243DfQoEO9M0f4uecIuj2fbgSeBgiThzAaaPZ49BLym/OMVcZoBYoVBBja081hTlHUXFkI85m5brhBYA7wDrJFRLDQixsNGGD7c38iqMeY+Dux0eZ8jzxqvvTaAt1WE4spNR4Cfu7GG2VJ0BSkERiCWH1hacCzSPvpsOwwv6ghs/7RJSPywBMZO4FXl8XrgPpU2CeN4qYuQnhOy3Mqs0OUls4zr6Sosk43TKE8sl3ctc403NIN1mV50s47UhXHcWU7YojUvAJ3/qm7mvxuVZz9UPTcX2CiiRsqDp6su63MCI67qvlGF4BndL1GYaJL8rkpBVGKce4HTGmOxZPgPGqNJgiBdHNK8jWkcZ7rYcaiQyBilNewQKTdo3YMUCutF1Ebl5T6Xsw4YC8tTgkXqa6o+viUh0RV2KNZbCiFR7Wys1/NIBuuapPXYaRqyrfncIXKbIsRxyfWhkusrVCDHdZ6oMZcAX2RbtWXTs7xcvqWboaDV6E8Ptm7OZen95gHfAi8A+w0RUS0ZP05GtMa1b9gn66z/A9YCo4FPgeUy0GKjHNmQTaJ8snqOg8Atyqu2vCyh/tqyPZlPVnawRVtQG+n4cwhp5kWfrByhWUKi0qNc8cnqo6hNUmv6ZPU2HAuIOhTGHe89/X+j3PesHCHUZtNaFmZPcRja09oHjqh+PJ3ttVj+Pyb0H/wNxLFx41W6zLUAAAAASUVORK5CYII="
WIDTHS = (177, 177, 353, 152, 127, 127, 126, 128, 101, 100)     # the PDF's 10 columns (1568 in all)
MIN_ROWS = 5                                                       # the PDF always has 5 part rows


def _qr(text):
    """The DR number as a QR code (svg), as in the PDF's bottom right corner."""
    try:
        import segno
        return segno.make(str(text), error="m", micro=False).svg_inline(border=0, dark="#000", omitsize=True)
    except Exception:  # noqa: BLE001 - no QR library: the box stays empty
        return ""


def _copy(d, title, stamp, e):
    sup = f"{SUPPLIER} - {service.VENDOR_CODE}"
    pl = _plant(d["plant"])
    lines = list(d["lines"]) + [None] * max(0, MIN_ROWS - len(d["lines"]))
    body = []
    for i, l in enumerate(lines):
        cls = "g" if i % 2 == 0 else ""
        if l is None:
            body.append(f'<tr class="it {cls}">' + "<td></td>" * 10 + "</tr>")
            continue
        body.append(f"""<tr class="it {cls}"><td>{e(l['order_no'])}</td><td>{e(l['part'])}</td><td>{e(l['part_name'])}</td>
<td class="bin">{e(l['bin']).replace(' ', '<br>', 1)}</td><td><b>{_num(l['req'])}</b></td><td></td><td></td><td></td>
<td>{_num(l['unit_size'])}</td><td>{_num(l['qty'])}</td></tr>""")
    cols = "".join(f'<col style="width:{w / 15.68:.3f}%">' for w in WIDTHS)
    return f"""<div class="copy"><div class="top">{e(stamp)} &nbsp; Login By: {e(service.VENDOR_CODE)}</div>
<table class="dr">{cols}
<tr class="t"><td></td><td colspan="7" class="ttl">{title}</td><td colspan="2" class="logo"><img src="{TAFE_LOGO}" alt="TAFE"></td></tr>
<tr class="y big"><td colspan="4">Supplier : {e(sup)}</td><td colspan="6">Request : {e(pl)}</td></tr>
<tr class="i"><td colspan="4">Shipping Point : {e(sup)}</td><td colspan="6">Receiving Point : {e(pl)}</td></tr>
<tr class="i"><td colspan="4">Departure Time : {e(_when(d['dep_at'], d['departure']))}</td><td colspan="6">Arrival Time : {e(_when(d['arr_at'], d['arrival']))}</td></tr>
<tr class="i"><td colspan="4">Delivery Cycle : </td><td colspan="6">Issue Time : {e(_when(d['issue_time'], d['issue_date'], (d['issue_time'] or '')[:5]))}</td></tr>
<tr class="i"><td colspan="4" class="drno">Delivery Request No. : {e(d['dr_no'])}</td><td colspan="6">Supply chain : </td></tr>
<tr class="h"><td>Order No.</td><td>Part No.</td><td>Part Name</td><td>Type of<br>Bin / Box</td><td class="y">Request<br>(Unit)</td>
<td class="y">Shipped<br>(Unit)</td><td class="y">Delay<br>(Unit)</td><td>Remark</td><td>Unit<br>Size</td><td>Qty</td></tr>
{''.join(body)}
<tr class="n"><td colspan="8"><div>Note:</div><div>1. Delivery to be by Ns of Bin / Box</div>
<div>2. Delay to be made-up by next delivery window, otherwise be informed</div></td><td colspan="2" class="qr">{_qr(d['dr_no'])}</td></tr>
</table></div>"""


def print_html(nos, mode="print"):
    """TAFE's Delivery Request PDF, page for page: the DR and its Vendor Copy on one A4, a dotted cut line between."""
    ds = _pick(nos)
    e = html.escape
    stamp = datetime.now().strftime("%d/%m/%Y %H:%M")
    pages = "".join(f'<div class="page">{_copy(d, "Delivery Request", stamp, e)}<div class="cut"></div>'
                    f'{_copy(d, "Delivery Request (Vendor Copy)", stamp, e)}</div>' for d in ds)
    auto = ("<script>window.addEventListener('load', function () { setTimeout(function () { window.print(); }, 300); });"
            "</script>" if mode == "print" else "")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>DR copies - {len(ds)}</title><style>
@page {{ size: A4 portrait; margin: 0; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: Helvetica, Arial, sans-serif; color: #000; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
.page {{ width: 210mm; height: 296mm; padding: 6mm 5.3mm 0; break-after: page; overflow: hidden; }}
.page:last-child {{ break-after: auto; }}
.top {{ font-size: 6.5pt; font-weight: bold; margin: 0 0 3.4mm .2mm; }}
table.dr {{ width: 100%; border-collapse: collapse; table-layout: fixed; border: 1.4px solid #000; }}
.dr td {{ border: 1.1px solid #000; padding: 0 1.2mm; overflow: hidden; }}
.t td {{ height: 8.9mm; }}
.ttl {{ text-align: center; font-size: 14pt; }}
.logo {{ text-align: center; }} .logo img {{ height: 6.2mm; vertical-align: middle; }}
.y {{ background: #ffffcc; }}
tr.y td {{ background: #ffffcc; }}
.big td {{ font-size: 10.5pt; height: 6mm; }}
.i td {{ font-size: 9pt; height: 5.6mm; }}
.drno {{ font-weight: bold; font-size: 10.5pt !important; }}
.h td {{ text-align: center; font-size: 10pt; height: 10.4mm; line-height: 1.15; padding: 0 .4mm; }}
.it td {{ text-align: center; font-size: 7.6pt; height: 11.5mm; line-height: 1.1; }}
.it .bin {{ font-size: 7pt; }}
.it.g td {{ background: #c8c4c4; }}
.n td {{ font-size: 7.6pt; vertical-align: top; height: 18.8mm; padding: .3mm .4mm; }}
.n div {{ margin-bottom: 3.2mm; }}
.n .qr {{ text-align: left; vertical-align: middle; padding-left: 2.5mm; }}
.n .qr svg {{ width: 12mm; height: 12mm; }}
.cut {{ border-top: 1.4px dotted #000; margin: 10mm 0 11mm; }}
.bar {{ font-family: Arial; text-align: center; padding: 10px; background: #f1f5f9; }}
.bar button {{ font-size: 14px; padding: 8px 18px; border-radius: 6px; border: 0; background: #1e3a5f; color: #fff; cursor: pointer; }}
@media screen {{ body {{ background: #e5e7eb; }} .page {{ background: #fff; margin: 10px auto; }} }}
@media print {{ .bar {{ display: none; }} }}
</style></head><body><div class="bar">{len(ds)} DR(s), one A4 each (DR + Vendor Copy). Print on A4, Portrait, margins None.
&nbsp; <button onclick="window.print()">Print</button></div>{pages}{auto}</body></html>"""
