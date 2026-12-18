"""Stores API.

  GET  /api/stores/meta                    counts, suggestions (items, suppliers, people), allowance
  GET  /api/stores/moves?kind=&q=&from=&to=&removed=   entries, newest first
  POST /api/stores/moves                   {kind: IN|OUT, item, nos, kgs, mtrs, party, dept, ref, mdate, mtime, note}
  PUT  /api/stores/moves/<id>              change an entry
  POST /api/stores/moves/<id>/remove       remove (kept, shown under Removed);  /restore puts it back
  GET  /api/stores/stock?q=                stock in stores now, per item
  GET  /api/stores/item?key=               one item: every entry with the running stock, by supplier
  POST /api/stores/count                   {item, nos|kgs|mtrs, mdate, note} shelf count
  GET  /api/stores/data                    BOM / cutting details / opening stock loaded, raw material sizes
  POST /api/stores/load/opening            {name, data(base64), mdate, save}
  POST /api/stores/load/bom                {files: [{name, data}], save}
  POST /api/stores/load/cutting            {name, data, save}
  PUT  /api/stores/rm                      {name, std_len | kg_per_m}
  PUT  /api/stores/settings                {allowance_pct} and / or {safety_pct} (safety stock, % of the month's need)
  PUT  /api/stores/bom/<id>                {kg_pp, cut_mm}  where the files leave them out
  GET  /api/stores/schedules               uploaded schedules;  POST {name, data, title, sheet, save}
  DELETE /api/stores/schedules/<id>
  GET  /api/stores/schedules/<id>/report?month=&allowance=&safety=   the requirement (+ safety stock)
  GET  /api/stores/schedules/<id>/report.xlsx?month=&allowance=   the same as Excel
  GET  /api/stores/master?q=&kind=         master data: every part / raw material with stock now, in / out
  POST /api/stores/master                  {part_no, name, kind, unit, ...} add an item
  PUT  /api/stores/master/<key>            change name, kind, unit, raw material, spec, cut, kg/pc, supplier, min stock, note
  GET  /api/stores/master.xlsx?kind=       the master as Excel
  From Tally (tally.py): Purchase / Receipt Note vouchers -> 'came in'
  GET  /api/stores/tally/plan?from=&to=&company=   the requests, half a month each
  POST /api/stores/tally                   (PC hub) {xml} post it to this PC's Tally; the website uses the Tally bridge
  POST /api/stores/tally/save              {from, to, company, text|gz} Tally's answer to one request
  POST /api/stores/tally/done              {from, to, company, lines, new} the pull is finished
  GET  /api/stores/tally/lines?status=new|taken|skipped|all&q=&from=&to=
  POST /api/stores/tally/take              {lines: [{vkey, seq, item}]} -> 'came in' entries
  POST /api/stores/tally/skip              {lines: [{vkey, seq}], undo}
  From Production (requests.py): what the shop floor will collect for a task assigned in Production
  GET  /api/stores/requests?show=open|done|all&q=   requests with what was given and what is still to give
  GET  /api/stores/requests/count          {open}: waiting or partly collected
  POST /api/stores/requests/<id>/give      {party, mdate, mtime, dept, note, lines: [{line_id, nos, kgs, mtrs}]}
                                           -> Given out entries linked to the request
  POST /api/stores/requests/<id>/close     {note} mark collected;  {reopen: true} open it again
  GET  /api/stores/seeds                   seed files (bom.json ... intercom_flow.json): in the database? loaded?
  POST /api/stores/seeds                   {files: [{name, data(base64), gz}]} keep them in the database and load them
"""
import base64
import gzip
import re
import urllib.parse

from . import Response, route, service
from . import tally as stally
from ..http import ApiError


def _err(fn, *a):
    try:
        return fn(*a)
    except ValueError as e:
        raise ApiError(str(e))
    except LookupError as e:
        raise ApiError(str(e), 404)


@route("GET", r"/api/meta")
def meta(req):
    d = service.data_status()
    return dict(suggestions=service.suggestions(), allowance_pct=d["allowance_pct"], safety_pct=d["safety_pct"],
                bom_main_parts=d["bom_main_parts"], cutting=d["cutting"], opening=d["opening"])


@route("GET", r"/api/moves")
def moves(req):
    return service.moves(req.arg("kind"), req.arg("q"), req.arg("from"), req.arg("to"), req.flag("removed"))


@route("POST", r"/api/moves")
def add_move(req):
    return _err(service.add_move, req.json or {})


@route("PUT", r"/api/moves/(?P<id>\d+)")
def update_move(req):
    return _err(service.update_move, int(req.params["id"]), req.json or {})


@route("POST", r"/api/moves/(?P<id>\d+)/remove")
def remove_move(req):
    return _err(service.set_removed, int(req.params["id"]), True)


@route("POST", r"/api/moves/(?P<id>\d+)/restore")
def restore_move(req):
    return _err(service.set_removed, int(req.params["id"]), False)


@route("GET", r"/api/stock")
def stock(req):
    return service.stock(req.arg("q"))


@route("GET", r"/api/item")
def item(req):
    return _err(service.item_history, req.arg("key"))


@route("POST", r"/api/count")
def count(req):
    return _err(service.count_item, req.json or {})


@route("GET", r"/api/data")
def data(req):
    return service.data_status()


@route("POST", r"/api/load/opening")
def load_opening(req):
    return _err(service.load_opening, req.json or {})


@route("POST", r"/api/load/bom")
def load_bom(req):
    return _err(service.load_bom, req.json or {})


@route("POST", r"/api/load/cutting")
def load_cutting(req):
    return _err(service.load_cutting, req.json or {})


@route("PUT", r"/api/rm")
def set_rm(req):
    return _err(service.set_rm, req.json or {})


@route("PUT", r"/api/settings")
def settings(req):
    return _err(service.set_allowance, req.json or {})


@route("PUT", r"/api/bom/(?P<id>\d+)")
def bom_line(req):
    return _err(service.set_bom_line, int(req.params["id"]), req.json or {})


@route("GET", r"/api/schedules")
def schedules(req):
    return service.schedules()


@route("POST", r"/api/schedules")
def add_schedule(req):
    return _err(service.add_schedule, req.json or {})


@route("DELETE", r"/api/schedules/(?P<id>\d+)")
def delete_schedule(req):
    return _err(service.delete_schedule, int(req.params["id"]))


@route("GET", r"/api/schedules/(?P<id>\d+)/report")
def report(req):
    return _err(service.report, int(req.params["id"]), req.arg("month") or None, req.arg("allowance") or None,
                req.arg("safety") or None)


@route("GET", r"/api/schedules/(?P<id>\d+)/report\.xlsx")
def report_xlsx(req):
    data, name = _err(service.report_xlsx, int(req.params["id"]), req.arg("month") or None, req.arg("allowance") or None,
                      req.arg("safety") or None)
    safe = re.sub(r"[^A-Za-z0-9 ._-]", "", name)
    return Response(data, 200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    {"Content-Disposition": f'attachment; filename="{safe}"; filename*=UTF-8\'\'{urllib.parse.quote(name)}'})


@route("GET", r"/api/master")
def master(req):
    return service.master(req.arg("q"), req.arg("kind"), req.flag("below"))


@route("POST", r"/api/master")
def add_item(req):
    return _err(service.add_item, req.json or {})


@route("PUT", r"/api/master/(?P<key>[^/]+)")
def update_item(req):
    return _err(service.update_item, urllib.parse.unquote(req.params["key"]), req.json or {})


@route("GET", r"/api/master\.xlsx")
def master_xlsx(req):
    data, name = service.master_xlsx(req.arg("kind"))
    return Response(data, 200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    {"Content-Disposition": f'attachment; filename="{name}"'})


@route("GET", r"/api/seeds")
def seeds_status(req):
    return service.seed_status()


@route("POST", r"/api/seeds")
def seeds_upload(req):
    return _err(service.upload_seeds, req.json or {})


# ---------------------------------------------------------------- from Tally
def _text(b):
    if b.get("gz"):
        try:
            return gzip.decompress(base64.b64decode(b["gz"])).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            raise ApiError("Tally's answer could not be read")
    return b.get("text") or ""


@route("GET", r"/api/tally/plan")
def tally_plan(req):
    return _err(stally.plan, req.arg("from"), req.arg("to"), req.arg("company", None))


@route("POST", r"/api/tally")
def tally_proxy(req):
    return dict(text=_err(stally.proxy, (req.json or {}).get("xml")))


@route("POST", r"/api/tally/save")
def tally_save(req):
    b = req.json or {}
    return _err(stally.save, _text(b), b.get("from"), b.get("to"), b.get("company") or "")


@route("POST", r"/api/tally/done")
def tally_done(req):
    b = req.json or {}
    return stally.finish(b.get("company") or "", b.get("from"), b.get("to"), b)


@route("GET", r"/api/tally/lines")
def tally_lines(req):
    return stally.lines(req.arg("status") or "new", req.arg("q"), req.arg("from"), req.arg("to"))


@route("POST", r"/api/tally/take")
def tally_take(req):
    return _err(stally.take, req.json or {})


@route("POST", r"/api/tally/skip")
def tally_skip(req):
    return _err(stally.skip, req.json or {})


# ------------------------------------------------------------------ from Production (requests.py)
from . import requests as sreq  # noqa: E402


@route("GET", r"/api/requests")
def requests_list(req):
    return sreq.requests(req.arg("show") or "open", req.arg("q"))


@route("GET", r"/api/requests/count")
def requests_count(req):
    return dict(open=sreq.open_count())


@route("POST", r"/api/requests/(?P<id>\d+)/give")
def requests_give(req):
    return _err(sreq.give, int(req.params["id"]), req.json or {})


@route("POST", r"/api/requests/(?P<id>\d+)/close")
def requests_close(req):
    return _err(sreq.close, int(req.params["id"]), req.json or {})
