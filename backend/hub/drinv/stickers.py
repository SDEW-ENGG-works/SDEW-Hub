"""Packing tag stickers for the invoices made on DR -> Invoice (Stickers tab).

One sticker per box, as the office prints them today (green "SRI DURGA ENGINEERING WORKS / PACKING TAG":
part no, part name, quantity, invoice, date, customer). The boxes of an invoice are its Pkgs (packages) and the
quantity on each sticker its Pcs (pieces per package); both can be changed here. When the boxes times the
quantity per box is not the invoice quantity, the last box gets what is left. A manual invoice's 2nd, 3rd ...
parts are one box each until changed. Printing marks the stickers printed (with who and when) so the
not-printed list shows only what is left.
"""
import html
import json
from datetime import date, datetime, timedelta

from ..db import CURRENT_USER, get_db, get_setting, log, one, rows, set_setting
from . import service

DEFAULT_SIZE = dict(width=100, height=70, layout="label", cols=2, rows=4)   # mm; label = one sticker per page


def ensure():
    """The table is in db.SCHEMA (drinv_stickers): only what was changed / printed here is kept."""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _name(item_name, descr=""):
    """'4252951M02- STAND PIPE' -> 'STAND PIPE' (the Tally item name after the part no), else the DR description."""
    n = (item_name or "").strip()
    if "-" in n:
        return n.split("-", 1)[1].strip().upper()
    return (descr or n).strip().upper()


def _n(v):
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return None


def boxes_of(total, boxes, per_box):
    """-> the quantity on each box: per_box on every box, the last box whatever is left of the total."""
    boxes = int(boxes or 0)
    if boxes <= 0:
        return []
    if not per_box:
        if not total:
            return [None] * boxes
        per_box = -(-float(total) // boxes)            # round up so the boxes cover the total
    per_box = float(per_box)
    out = [per_box] * boxes
    if total:
        last = float(total) - per_box * (boxes - 1)
        if 0 < last != per_box:
            out[-1] = last
    return [_n(x) for x in out]


def settings():
    s = dict(DEFAULT_SIZE)
    s.update(get_setting("drinv.stickers", {}) or {})
    return s


def save_settings(b):
    s = settings()
    for k in ("width", "height", "cols", "rows"):
        if k in b:
            v = _n(b.get(k))
            if not v or v <= 0:
                raise ValueError(f"Give the {k}")
            s[k] = v
    if b.get("layout") in ("label", "a4"):
        s["layout"] = b["layout"]
    set_setting("drinv.stickers", s)
    return s


def listing(since="", until="", plant=""):
    """Every numbered invoice (one row per part) with its boxes, quantity per box and whether it was printed."""
    since = since or (date.today() - timedelta(days=30)).isoformat()
    args = [since]
    q = ("SELECT * FROM drinv_drafts WHERE inv_no<>'' AND inv_no IS NOT NULL AND COALESCE(inv_date,'')>=?")
    if until:
        q += " AND inv_date<=?"
        args.append(until)
    if plant:
        q += " AND plant=?"
        args.append(plant)
    ds = rows(q + " ORDER BY inv_date DESC, inv_no DESC", tuple(args))
    saved = {}
    if ds:
        ids = [d["id"] for d in ds]
        for i in range(0, len(ids), 300):
            part = ids[i:i + 300]
            for r in rows(f"SELECT * FROM drinv_stickers WHERE draft_id IN ({','.join('?' * len(part))})", tuple(part)):
                saved[(r["draft_id"], r["line"])] = r
    cfg = service.config()
    out = []
    for d in ds:
        cust = service.plant_cfg(cfg, d.get("plant")).get("durgaparty") or (f"TAFE/{d['plant']}" if d.get("plant") else
                                                                            d.get("party") or "")
        for n, ln in enumerate(service.all_lines(d)):
            s = saved.get((d["id"], n)) or {}
            total = _n(ln.get("qty"))
            boxes = _n(s.get("boxes")) if s.get("boxes") is not None else (_n(d.get("packages")) if n == 0 else 1)
            per = _n(s.get("per_box")) if s.get("per_box") is not None else (_n(d.get("pieces")) if n == 0 else total)
            each = boxes_of(total, boxes, per)
            out.append(dict(key=f"{d['id']}:{n}", draft_id=d["id"], line=n, inv_no=d["inv_no"], inv_date=d.get("inv_date"),
                            plant=d.get("plant") or "", customer=cust, part=(ln.get("part") or "").strip(),
                            name=s.get("name") or _name(ln.get("item_name"), ln.get("descr")), total=total, boxes=boxes,
                            per_box=per, each=each, odd=bool(total and each and sum(x or 0 for x in each) != total),
                            status=d.get("status"), dr_no=d.get("dr_no"), changed=bool(s.get("boxes") is not None or
                                                                                      s.get("per_box") is not None or s.get("name")),
                            printed_at=s.get("printed_at"), printed_by=s.get("printed_by"), prints=s.get("prints") or 0))
    plants = sorted({r["plant"] for r in rows("SELECT DISTINCT plant FROM drinv_drafts WHERE inv_no<>''") if r["plant"]})
    return dict(stickers=out, since=since, until=until, plants=plants, settings=settings())


def _key(k):
    a, b = str(k).split(":")
    return int(a), int(b)


def change(key, b):
    """Boxes, quantity per box or the part name of one invoice line (blank = back to the invoice's own)."""
    did, line = _key(key)
    if not one("SELECT id FROM drinv_drafts WHERE id=?", (did,)):
        raise LookupError("Invoice not found")
    cur = one("SELECT * FROM drinv_stickers WHERE draft_id=? AND line=?", (did, line)) or {}
    vals = dict(boxes=cur.get("boxes"), per_box=cur.get("per_box"), name=cur.get("name"))
    for k in ("boxes", "per_box"):
        if k in b:
            v = b.get(k)
            vals[k] = None if v in ("", None) else _n(v)
            if vals[k] is not None and vals[k] < 0:
                raise ValueError("Give a number 0 or more")
    if "name" in b:
        vals["name"] = (str(b.get("name") or "").strip().upper()) or None
    get_db().execute("INSERT INTO drinv_stickers(draft_id, line, boxes, per_box, name, updated_at) VALUES(?,?,?,?,?,?) "
                     "ON CONFLICT(draft_id, line) DO UPDATE SET boxes=excluded.boxes, per_box=excluded.per_box, "
                     "name=excluded.name, updated_at=excluded.updated_at",
                     (did, line, vals["boxes"], vals["per_box"], vals["name"], _now()))
    get_db().commit()
    return next((s for s in listing(since="0000")["stickers"] if s["key"] == key), {})


def _pick(keys):
    want = {_key(k) for k in keys}
    if not want:
        raise ValueError("Pick the invoices to print")
    return [s for s in listing(since="0000")["stickers"] if (s["draft_id"], s["line"]) in want]


def mark_printed(keys):
    ss = _pick(keys)
    con, who = get_db(), CURRENT_USER.get() or ""
    for s in ss:
        con.execute("INSERT INTO drinv_stickers(draft_id, line, printed_at, printed_by, prints, updated_at) "
                    "VALUES(?,?,?,?,1,?) ON CONFLICT(draft_id, line) DO UPDATE SET printed_at=excluded.printed_at, "
                    "printed_by=excluded.printed_by, prints=COALESCE(drinv_stickers.prints,0)+1",
                    (s["draft_id"], s["line"], _now(), who, _now()))
    con.commit()
    n = sum(len(s["each"]) for s in ss)
    log("drinv", "Stickers printed", f"{n} stickers for {len({s['inv_no'] for s in ss})} invoice(s): "
        + ", ".join(sorted({s['inv_no'] for s in ss}))[:300])
    return dict(marked=len(ss), stickers=n)


def unmark(keys):
    for did, line in {_key(k) for k in keys}:
        get_db().execute("UPDATE drinv_stickers SET printed_at=NULL, printed_by=NULL WHERE draft_id=? AND line=?",
                         (did, line))
    get_db().commit()
    return dict(ok=True)


def _date(iso):
    try:
        d = date.fromisoformat(str(iso)[:10])
        return f"{d.day:02d}-{d:%b}-{d:%y}"
    except (TypeError, ValueError):
        return iso or ""


def print_html(keys, mode="print"):
    """The stickers, one per box, in the packing tag layout; label printer (one per page) or A4 sheets."""
    ss = _pick(keys)
    order = {k: i for i, k in enumerate(keys)}
    ss.sort(key=lambda s: order.get(s["key"], 0))
    st = settings()
    w, h = float(st["width"]), float(st["height"])
    e = html.escape
    tags = []
    for s in ss:
        for q in s["each"]:
            tags.append(f"""<div class="tag"><div class="hd">SRI DURGA ENGINEERING WORKS<br>PACKING TAG</div>
<table><tr><td class="k">PART NO</td><td class="c">:</td><td class="v big">{e(s['part'])}</td></tr>
<tr><td class="k">PART NAME</td><td class="c">:</td><td class="v nm">{e(s['name'])}</td></tr>
<tr><td class="k">QUANTITY</td><td class="c">:</td><td class="v big">{e(str(q if q is not None else ''))} NOS</td></tr>
<tr><td class="k">INVOICE</td><td class="c">:</td><td class="v big">{e(s['inv_no'])}</td></tr>
<tr><td class="k">DATE</td><td class="c">:</td><td class="v big">{e(_date(s['inv_date']))}</td></tr>
<tr><td class="k">CUSTOMER</td><td class="c">:</td><td class="v big">{e(s['customer'])}</td></tr></table></div>""")
    if not tags:
        raise ValueError("No box to print: give the number of boxes first")
    fs = h / 70.0          # text grows / shrinks with the sticker height (designed for 70 mm)
    if st["layout"] == "a4":
        cols, rws = int(st["cols"]), int(st["rows"])
        per = cols * rws
        sheets = ["".join(tags[i:i + per]) for i in range(0, len(tags), per)]
        body = "".join(f'<div class="sheet">{x}</div>' for x in sheets)
        page = f"@page {{ size: A4; margin: 8mm; }} .sheet {{ display: grid; grid-template-columns: repeat({cols}, {w}mm); " \
               f"grid-auto-rows: {h}mm; gap: 2mm; break-after: page; }} .sheet:last-child {{ break-after: auto; }}"
    else:
        body = "".join(tags)
        page = f"@page {{ size: {w}mm {h}mm; margin: 0; }} .tag {{ break-after: page; }} .tag:last-child {{ break-after: auto; }}"
    auto = ("""<script>window.addEventListener('load', function () { setTimeout(function () { window.print(); }, 300); });</script>"""
            if mode == "print" else "")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Stickers - {len(tags)}</title><style>
{page}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: 'Arial Narrow', Arial, Helvetica, sans-serif; color: #000; }}
.tag {{ width: {w}mm; height: {h}mm; padding: {3 * fs:.1f}mm {4 * fs:.1f}mm; overflow: hidden; }}
.hd {{ text-align: center; font-weight: bold; font-size: {12.5 * fs:.1f}pt; line-height: 1.15; margin-bottom: {1.5 * fs:.1f}mm; }}
table {{ border-collapse: collapse; width: 100%; }}
td {{ padding: {0.6 * fs:.2f}mm 0; vertical-align: middle; font-weight: bold; line-height: 1.05; }}
.k {{ font-size: {13.5 * fs:.1f}pt; white-space: nowrap; width: 1%; }}
.c {{ font-size: {13.5 * fs:.1f}pt; width: 1%; padding: 0 {1.5 * fs:.1f}mm; }}
.big {{ font-size: {19.5 * fs:.1f}pt; }}
.nm {{ font-size: {14 * fs:.1f}pt; }}
.bar {{ font-family: Arial; text-align: center; padding: 10px; background: #f1f5f9; }}
.bar button {{ font-size: 14px; padding: 8px 18px; border-radius: 6px; border: 0; background: #1e3a5f; color: #fff; cursor: pointer; }}
@media screen {{ body {{ background: #e5e7eb; }} .tag {{ background: #86efac; margin: 10px auto; }}
  .sheet {{ background: #fff; width: 210mm; margin: 10px auto; padding: 8mm; }} .sheet .tag {{ margin: 0; }} }}
@media print {{ .bar {{ display: none; }} }}
</style></head><body><div class="bar">{len(tags)} sticker(s) · {e(st['layout'] == 'a4' and f"A4 sheets, {st['cols']} x {st['rows']}" or f"{st['width']} x {st['height']} mm labels")}
 &nbsp; <button onclick="window.print()">Print</button></div>{body}{auto}</body></html>"""
