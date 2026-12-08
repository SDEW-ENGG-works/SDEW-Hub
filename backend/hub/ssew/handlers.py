"""Shirdi Sai API.

  GET  /api/ssew/meta                 next DC / invoice numbers, the 10-day periods with DCs to bill
  GET  /api/ssew/parts?q=             parts with their rate (every word typed, any order)
  POST /api/ssew/parts                add a part or change its rate
  GET  /api/ssew/dcs?q=               DCs, newest first
  POST /api/ssew/dcs                  new DC          GET/PUT/DELETE /api/ssew/dcs/<id>
  POST /api/ssew/dcs/<id>/cancel
  GET  /api/ssew/dcs/<id>/print       ?mode=pdf (Preview) or print
  POST /api/ssew/dc-preview?id=       the DC from the form, before saving
  GET  /api/ssew/invoices             invoices, newest first
  POST /api/ssew/invoices             make the invoice for a period {period_from, inv_date, dc_ids?}
  GET/DELETE /api/ssew/invoices/<id>  PUT changes the invoice date
  GET  /api/ssew/invoices/<id>/print  ?mode=pdf|print &copy=original|accounts|both
"""
from . import Response, route, service
from ..http import ApiError


def _err(fn, *a):
    try:
        return fn(*a)
    except ValueError as e:
        raise ApiError(str(e))
    except LookupError as e:
        raise ApiError(str(e), 404)


def _page(text):
    return Response(text.encode("utf-8"), content_type="text/html; charset=utf-8")


def _mode(req):
    return req.arg("mode") if req.arg("mode") in ("pdf", "print") else ""


@route("GET", r"/api/meta")
def meta(req):
    return service.meta()


@route("GET", r"/api/parts")
def parts(req):
    return dict(parts=service.parts(req.arg("q")))


@route("POST", r"/api/parts")
def save_part(req):
    return _err(service.save_part, req.json or {})


@route("GET", r"/api/dcs")
def dcs(req):
    return dict(dcs=service.dcs(req.arg("q")))


@route("POST", r"/api/dcs")
def new_dc(req):
    return _err(service.save_dc, req.json or {})


@route("GET", r"/api/dcs/(?P<id>\d+)")
def get_dc(req):
    return _err(service.get_dc, int(req.params["id"]))


@route("PUT", r"/api/dcs/(?P<id>\d+)")
def change_dc(req):
    return _err(service.save_dc, req.json or {}, int(req.params["id"]))


@route("DELETE", r"/api/dcs/(?P<id>\d+)")
def delete_dc(req):
    return _err(service.delete_dc, int(req.params["id"]))


@route("POST", r"/api/dcs/(?P<id>\d+)/cancel")
def cancel_dc(req):
    return _err(service.cancel_dc, int(req.params["id"]), (req.json or {}).get("reason", ""))


@route("GET", r"/api/dcs/(?P<id>\d+)/print")
def print_dc(req):
    return _page(service.dc_html(_err(service.get_dc, int(req.params["id"])), mode=_mode(req)))


@route("POST", r"/api/dc-preview")
def preview_dc(req):
    return _page(_err(service.preview_dc, req.json or {}, int(req.arg("id") or 0) or None))


@route("GET", r"/api/invoices")
def invoices(req):
    return dict(invoices=service.invoices(), periods=service.periods())


@route("POST", r"/api/invoices")
def make_invoice(req):
    return _err(service.make_invoice, req.json or {})


@route("GET", r"/api/invoices/(?P<id>\d+)")
def get_invoice(req):
    return _err(service.get_invoice, int(req.params["id"]))


@route("PUT", r"/api/invoices/(?P<id>\d+)")
def change_invoice(req):
    return _err(service.set_invoice_date, int(req.params["id"]), (req.json or {}).get("inv_date"))


@route("DELETE", r"/api/invoices/(?P<id>\d+)")
def delete_invoice(req):
    return _err(service.delete_invoice, int(req.params["id"]))


@route("GET", r"/api/invoices/(?P<id>\d+)/print")
def print_invoice(req):
    inv = _err(service.get_invoice, int(req.params["id"]))
    c = req.arg("copy") or "both"
    copies = ("original", "accounts") if c == "both" else (c,) if c in service.COPIES else ("original",)
    return _page(service.invoice_html(inv, copies, mode=_mode(req)))
