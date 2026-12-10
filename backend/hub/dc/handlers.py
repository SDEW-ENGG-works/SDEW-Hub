"""DC API.

  GET  /api/dc/meta             next DC number, parties, units
  GET  /api/dc/list?q=          the hub's DCs and the DCs pulled from Tally
  GET  /api/dc/party?name=      a party's address / GSTIN and the items last sent to it
  GET  /api/dc/items?q=&party=  items used on DCs with every word typed (this party's first, with unit / rate)
  POST /api/dc/preview?id=      the printed DC from the form, before saving
  DELETE /api/dc/notes/<id>     remove a DC made by mistake
  POST /api/dc/notes            new DC (next number)
  GET  /api/dc/notes/<id>       one DC
  PUT  /api/dc/notes/<id>       change a DC
  POST /api/dc/notes/<id>/cancel
  GET  /api/dc/notes/<id>/print the Delivery Note page; ?mode=pdf shows it as a PDF, ?mode=print opens the print box
  GET  /api/dc/master            the item master (+ how often / when each item was last on a DC)
  POST /api/dc/master            add an item;  PUT /api/dc/master/<id> change it
  POST /api/dc/master/delete     {ids: [...]} remove items
  POST /api/dc/master/history    copy the items of past DCs (Tally and hub) into the master
  POST /api/dc/master/import     {name, data: base64} an Excel / CSV of items
  GET  /api/dc/master/export     the master as CSV
"""
from . import Response, masters, route, service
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
    return service.meta()


@route("GET", r"/api/list")
def listing(req):
    return service.listing(req.arg("q"))


@route("GET", r"/api/party")
def party(req):
    return service.party(req.arg("name"))


@route("GET", r"/api/items")
def items(req):
    return dict(items=service.items(req.arg("q"), req.arg("party")))


@route("POST", r"/api/notes")
def create(req):
    return _err(service.save, req.json or {})


@route("GET", r"/api/notes/(?P<id>\d+)")
def get(req):
    return _err(service.get, int(req.params["id"]))


@route("PUT", r"/api/notes/(?P<id>\d+)")
def update(req):
    return _err(service.save, req.json or {}, int(req.params["id"]))


@route("POST", r"/api/notes/(?P<id>\d+)/cancel")
def cancel(req):
    return _err(service.cancel, int(req.params["id"]), (req.json or {}).get("reason", ""))


@route("GET", r"/api/notes/(?P<id>\d+)/print")
def print_page(req):
    d = _err(service.get, int(req.params["id"]))
    mode = req.arg("mode") if req.arg("mode") in ("pdf", "print") else ""
    return Response(service.print_html(d, mode=mode).encode("utf-8"), content_type="text/html; charset=utf-8")


@route("POST", r"/api/preview")
def preview(req):
    html = _err(service.preview, req.json or {}, int(req.arg("id") or 0) or None)
    return Response(html.encode("utf-8"), content_type="text/html; charset=utf-8")


@route("DELETE", r"/api/notes/(?P<id>\d+)")
def delete(req):
    return _err(service.delete, int(req.params["id"]))


@route("GET", r"/api/master")
def master_list(req):
    return masters.listing()


@route("POST", r"/api/master")
def master_add(req):
    return _err(masters.save, req.json or {})


@route("PUT", r"/api/master/(?P<id>\d+)")
def master_change(req):
    return _err(masters.save, req.json or {}, int(req.params["id"]))


@route("POST", r"/api/master/delete")
def master_delete(req):
    return _err(masters.delete, (req.json or {}).get("ids") or [])


@route("POST", r"/api/master/history")
def master_history(req):
    return masters.from_history()


@route("POST", r"/api/master/import")
def master_import(req):
    b = req.json or {}
    return _err(masters.import_file, b.get("name"), b.get("data"))


@route("GET", r"/api/master/export")
def master_export(req):
    return Response(masters.export_csv().encode("utf-8-sig"), content_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="dc-items.csv"'})
