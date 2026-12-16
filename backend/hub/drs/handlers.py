"""Pending DRs API.

  GET  /api/drs/summary     summary per plant (pending DRs, quantity, by status / age / part) and the pending lines
  POST /api/drs/refresh     fetch from TAFE Channel now; body {"done": [...]} carries on where the last call stopped
  GET  /api/drs/export      the pending lines as CSV
  GET  /api/drs/excel       the pending sheet in SDEW's own format (MDU / DBR PEN dd-mm-yyyy), ?plant=
                            (each download is kept in drs_downloads, with its time: the History tab)
  GET  /api/drs/history     the Excel files downloaded so far, newest first (no file contents)
  GET  /api/drs/history/<id> one of them again, the same file as downloaded then
"""
import csv
import io

from . import Response, route, service
from .. import config
from ..http import ApiError


@route("GET", r"/api/summary")
def summary(req):
    d = service.summary()
    return dict(d, stale=service.is_stale())


@route("POST", r"/api/refresh")
def refresh(req):
    b = req.json if req._body_bytes else {}
    lines = []
    try:
        r = service.refresh(budget=100 if config.ON_VERCEL else None, done=(b or {}).get("done"),
                            log=lambda m: lines.append(m))
    except Exception as e:  # noqa: BLE001
        raise ApiError(str(e))
    try:
        from ..db import log as activity
        if not r.get("more"):
            activity("drs", "Pending DRs fetched", f"{r['rows']} DR lines from TAFE Channel")
    except Exception:  # noqa: BLE001
        pass
    return dict(r, log=lines)


@route("GET", r"/api/export")
def export(req):
    d = service.summary()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Plant", "DR No", "Issue Date", "Issue Time", "PO", "Part", "Part Name", "Bin/Box", "Units",
                "Unit Size", "Quantity", "DR Status", "Delivery Type", "Arrival", "Age (days)", "Invoiced in hub"])
    for r in d["pending"]:
        w.writerow([r["plant"], r["dr_no"], r["issue_date"], r["issue_time"], r["order_no"], r["part"], r["part_name"],
                    r["bin"], r["req_units"], r["unit_size"], r["qty"], r["status"], r["delivery_type"], r["arrival"],
                    r["age"], "yes" if r.get("hub_done") else ""])
    resp = Response(buf.getvalue().encode("utf-8-sig"), content_type="text/csv; charset=utf-8")
    resp.headers["Content-Disposition"] = 'attachment; filename="Pending_DRs.csv"'
    return resp


@route("GET", r"/api/excel")
def excel(req):
    """SDEW's own pending sheet format (MDU PEN dd-mm-yyyy ...): ?plant=MDU / DBR / MEX / SBM / IBU, or all."""
    plant = req.arg("plant") or ""
    name, data = service.excel(plant)
    try:
        service.keep_download(plant, name, data)
    except Exception:  # noqa: BLE001 - the download must not fail because the history could not be written
        import traceback
        traceback.print_exc()
    resp = Response(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp.headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


@route("GET", r"/api/history")
def history(req):
    return dict(items=service.downloads())


@route("GET", r"/api/history/(?P<id>\d+)")
def history_file(req):
    r = service.download_file(int(req.params["id"]))
    if not r:
        raise ApiError("That download is not in the history any more.", 404)
    resp = Response(bytes(r["data"]), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp.headers["Content-Disposition"] = f'attachment; filename="{r["name"]}"'
    return resp
