import urllib.parse

from ..db import get_setting, rows, set_setting
from ..http import ApiError, route
from ..services import store
from ..services.builder import part_master, sheet_boxes
from ..services.defaults import load_settings


@route("POST", r"/api/upload")
def upload(req):
    name = urllib.parse.unquote(req.arg("name", "upload"))
    data = req._body_bytes
    if not data:
        raise ApiError("Empty file.")
    return store.ingest(name, data)


@route("GET", r"/api/batches")
def list_batches(req):
    return rows("SELECT b.id, b.name, b.uploaded_at, COUNT(r.id) runs FROM batches b "
                "LEFT JOIN chep_runs r ON r.batch_id=b.id GROUP BY b.id ORDER BY b.id DESC LIMIT 100")


@route("GET", r"/api/batches/(?P<id>\d+)")
def get_batch(req):
    b = store.get_batch(int(req.params["id"]))
    settings, master = load_settings(), part_master()
    sheets = []
    for s in b["parsed"]["sheets"]:
        d = {k: s[k] for k in ("name", "title", "plant", "date", "selected", "size_columns", "unknown_sizes")}
        d.update(lines=len(s["lines"]), cheps=sum(ln["chep"] for ln in s["lines"]), boxes=sheet_boxes(s, settings, master))
        sheets.append(d)
    return dict(id=b["id"], name=b["name"], uploaded_at=b["uploaded_at"], sheets=sheets,
                skipped=b["parsed"]["skipped"], latest=b["parsed"]["latest"])


@route("POST", r"/api/batches/(?P<id>\d+)/reread")
def reread(req):
    store.reparse(int(req.params["id"]))
    return get_batch(req)


@route("POST", r"/api/batches/(?P<id>\d+)/preview")
def preview(req):
    return store.preview(int(req.params["id"]), req.json)


@route("POST", r"/api/batches/(?P<id>\d+)/generate")
def generate(req):
    r = store.generate(int(req.params["id"]), req.json)
    from ...db import log
    log("chep", "CHEP file saved", f"{r['file_name']}: {r['summary'].get('invoices')} invoices, {r['summary'].get('rows')} rows")
    return r


@route("POST", r"/api/batches/clear")
def clear_page(req):
    """Refresh on the Create page: the page goes back to empty. Nothing is deleted - the packing
    lists stay in the database (History needs them); they are just not opened again."""
    last = rows("SELECT id FROM batches ORDER BY id DESC LIMIT 1")
    set_setting("create_cleared", last[0]["id"] if last else 0)
    return dict(ok=True)


@route("GET", r"/api/bootstrap")
def bootstrap(req):
    last = rows("SELECT id FROM batches ORDER BY id DESC LIMIT 1")
    if last and last[0]["id"] <= int(get_setting("create_cleared", 0) or 0):
        last = []  # page was cleared with Refresh - open empty until a new packing list comes
    from .. import config
    return dict(settings=load_settings(), template=store.template_summary(), db_mode=config.db_mode(),
                last_batch=last[0]["id"] if last else None,
                counts=dict(parts=len(part_master()),
                            runs=rows("SELECT COUNT(*) n FROM chep_runs")[0]["n"]))


# ---------------------------------------------------------------- packing list history
@route("GET", r"/api/packing")
def packing_history(req):
    """Every packing list uploaded, newest first, with its sheets (plant, date, invoices, boxes by size)."""
    import json
    settings, master = load_settings(), part_master()
    out = []
    for b in rows("SELECT b.id, b.name, b.uploaded_at, b.parsed, (b.data IS NOT NULL OR b.stored <> '') has_file, "
                  "(SELECT COUNT(*) FROM chep_runs r WHERE r.batch_id=b.id) runs FROM batches b ORDER BY b.id DESC LIMIT 300"):
        try:
            parsed = json.loads(b.pop("parsed") or "{}")
        except ValueError:
            parsed = {}
        sh = parsed.get("sheets") or []
        latest = parsed.get("latest")
        b["latest"] = latest
        b["sheets"] = [dict(name=s["name"], plant=s.get("plant"), date=s.get("date"), lines=len(s["lines"]),
                            cheps=sum(ln["chep"] for ln in s["lines"]), boxes=sheet_boxes(s, settings, master),
                            current=bool(not latest or s.get("date") == latest))
                       for s in sh]
        out.append(b)
    return out


@route("GET", r"/api/packing/(?P<id>\d+)/file")
def packing_file(req):
    """The packing list file as it was uploaded."""
    import os
    import urllib.parse as up
    from ..db import one
    from ..http import Response
    b = one("SELECT name, stored, data FROM batches WHERE id=?", (int(req.params["id"]),))
    if not b:
        raise ApiError("Packing list not found", 404)
    data = bytes(b["data"]) if b["data"] else None
    if data is None and b["stored"] and os.path.exists(b["stored"]):
        with open(b["stored"], "rb") as fh:
            data = fh.read()
    if data is None:
        raise ApiError("The file itself was not kept for this packing list.", 404)
    fn = b["name"] or "packing list.xls"
    ct = "application/vnd.ms-excel" if fn.lower().endswith(".xls") else \
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(data, content_type=ct, headers={
        "Content-Disposition": f"attachment; filename=\"{fn}\"; filename*=UTF-8''{up.quote(fn)}"})


@route("GET", r"/api/boxes/monthly")
def boxes_monthly(req):
    """CHEP boxes and lids sent per month and size, from the CHEP files made (History), and the carton boxes from
    the packing lists uploaded. Every size and lid in Settings is listed, even at 0. An invoice is counted once
    even when it is in two files (combined / sent again)."""
    import json
    settings = load_settings()
    types = [t for t in settings["types"] if t.get("pallet")]
    pallets = {str(t["pallet"]).strip(): str(t["code"]) for t in types}
    lids = {}
    for t in types:
        if t.get("lid"):
            lids.setdefault(str(t["lid"]).strip(), []).append(str(t["pallet"]).strip()[-5:])
    seen, months = set(), {}

    def month(k):
        return months.setdefault(k, dict(month=k, total=0, by_size={}, by_plant={}, lids=0, by_lid={}, cartons=0,
                                         carton_invoices=0, carton_by_plant={}))
    for r in rows("SELECT id, doc_date, created_at, rows FROM chep_runs ORDER BY id"):
        try:
            rs = json.loads(r["rows"] or "[]")
        except ValueError:
            continue
        for x in rs:
            sku = str(x.get("sku") or "").strip()
            if sku not in pallets and sku not in lids:
                continue
            key = (str(x.get("invoice") or "").split("/")[0].strip(), sku, x.get("plant"), str(x.get("type") or ""))
            if key in seen:
                continue
            seen.add(key)
            d = str(x.get("doc_date") or r["doc_date"] or r["created_at"] or "")[:7]
            if len(d) != 7:
                continue
            m = month(d)
            n = int(round(float(x.get("qty") or 0)))
            if sku in lids:
                m["lids"] += n
                m["by_lid"][sku[-5:]] = m["by_lid"].get(sku[-5:], 0) + n
                continue
            box = sku[-5:]
            m["total"] += n
            m["by_size"][box] = m["by_size"].get(box, 0) + n
            m["by_plant"][x.get("plant") or "?"] = m["by_plant"].get(x.get("plant") or "?", 0) + n
    # carton boxes: the CARTON column of every packing list uploaded
    cseen = set()
    for b in rows("SELECT id, parsed FROM batches ORDER BY id"):
        try:
            p = json.loads(b["parsed"] or "{}")
        except ValueError:
            continue
        for sh in p.get("sheets") or []:
            for ln in sh.get("lines") or []:
                n = int(ln.get("carton") or 0)
                if n <= 0:
                    continue
                key = (str(ln.get("invoice") or "").split("/")[0].strip() or f"{b['id']}|{ln.get('key')}", sh.get("plant"))
                if key in cseen:
                    continue
                cseen.add(key)
                d = str(sh.get("date") or ln.get("inv_date") or "")[:7]     # the dispatch date (invoice dates have typos)
                if len(d) != 7:
                    continue
                m = month(d)
                m["cartons"] += n
                m["carton_invoices"] += 1
                pl = sh.get("plant") or "?"
                m["carton_by_plant"][pl] = m["carton_by_plant"].get(pl, 0) + n
    first = min((k for k, m in months.items() if m["total"]), default="")
    for k in [k for k, m in months.items() if not m["total"] and k < first]:
        months.pop(k)        # a packing list with a wrong date years back (2024-07 ...): not a real month
    sizes = [dict(code=c, box=p[-5:]) for p, c in pallets.items()]
    lid_list = [dict(lid=k[-5:], sku=k, boxes=v) for k, v in lids.items()]
    return dict(months=[months[k] for k in sorted(months)], sizes=sizes, lids=lid_list)
