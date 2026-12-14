"""Fixtures API.

  GET  /api/fixtures/list?q=               every fixture PO with its stage and money (new POs come in from the PO master)
  POST /api/fixtures/orders                {po_no} add a PO by hand
  GET  /api/fixtures/orders/<po>           one PO in full: lines, Tally invoices, payments, proformas, documents
  PUT  /api/fixtures/orders/<po>           advance %, GST %, made on / note, title, hide ...
  POST /api/fixtures/orders/<po>/tafe-ok   {on} TAFE approved (by mail) before TAFE Channel shows it
  POST /api/fixtures/orders/<po>/settle    {note, on} closed by hand (billed / paid outside the hub's records)
  POST /api/fixtures/orders/<po>/receipts  {amount, rdate, ref, note} money received outside TAFE Channel
  DELETE /api/fixtures/receipts/<id>
  POST /api/fixtures/orders/<po>/files     {name, mime, kind, data: base64, note}
  GET  /api/fixtures/files/<id>            the document;  DELETE /api/fixtures/files/<id>
  POST /api/fixtures/orders/<po>/bills     {kind: advance|balance, doc_date, note} a proforma
  GET  /api/fixtures/bills/<id>/print      the proforma page
  POST /api/fixtures/bills/<id>/tally      {inv_no} the Tally invoice made for it
  POST /api/fixtures/bills/<id>/cancel
  GET  /api/fixtures/md                    MD approval: waiting and decided (needs the MD approval access)
  POST /api/fixtures/md/<po>               {decision: approved|rejected|'', remark}
"""
import urllib.parse

from . import Response, route, service
from ..http import ApiError


def _err(fn, *a):
    try:
        return fn(*a)
    except ValueError as e:
        raise ApiError(str(e))
    except LookupError as e:
        raise ApiError(str(e), 404)


@route("GET", r"/api/list")
def listing(req):
    return service.listing(req.arg("q") or "")


@route("POST", r"/api/orders")
def add(req):
    return _err(service.add, (req.json or {}).get("po_no") or "")


@route("GET", r"/api/orders/(?P<po>\d+)")
def get(req):
    return _err(service.order, req.params["po"])


@route("PUT", r"/api/orders/(?P<po>\d+)")
def update(req):
    return _err(service.update, req.params["po"], req.json or {})


@route("POST", r"/api/orders/(?P<po>\d+)/tafe-ok")
def tafe_ok(req):
    return _err(service.tafe_ok, req.params["po"], bool((req.json or {}).get("on", True)))


@route("POST", r"/api/orders/(?P<po>\d+)/settle")
def settle(req):
    b = req.json or {}
    return _err(service.settle, req.params["po"], b.get("note") or "", bool(b.get("on", True)))


@route("POST", r"/api/orders/(?P<po>\d+)/receipts")
def receipt(req):
    return _err(service.add_receipt, req.params["po"], req.json or {})


@route("DELETE", r"/api/receipts/(?P<id>\d+)")
def receipt_del(req):
    return _err(service.del_receipt, int(req.params["id"]))


@route("POST", r"/api/orders/(?P<po>\d+)/files")
def file_add(req):
    return _err(service.add_file, req.params["po"], req.json or {})


@route("GET", r"/api/files/(?P<id>\d+)")
def file_get(req):
    name, mime, data = _err(service.get_file, int(req.params["id"]))
    disp = "attachment" if req.flag("download") else "inline"
    return Response(data, content_type=mime, headers={
        "Content-Disposition": f"{disp}; filename*=UTF-8''{urllib.parse.quote(name)}"})


@route("DELETE", r"/api/files/(?P<id>\d+)")
def file_del(req):
    return _err(service.del_file, int(req.params["id"]))


@route("POST", r"/api/orders/(?P<po>\d+)/bills")
def bill_make(req):
    b = req.json or {}
    return _err(service.make_bill, req.params["po"], b.get("kind") or "", b)


@route("GET", r"/api/bills/(?P<id>\d+)/print")
def bill_print(req):
    return Response(_err(service.bill_html, int(req.params["id"])).encode("utf-8"),
                    content_type="text/html; charset=utf-8")


@route("POST", r"/api/bills/(?P<id>\d+)/tally")
def bill_tally(req):
    return _err(service.bill_tally, int(req.params["id"]), (req.json or {}).get("inv_no") or "")


@route("POST", r"/api/bills/(?P<id>\d+)/cancel")
def bill_cancel(req):
    return _err(service.cancel_bill, int(req.params["id"]))


@route("GET", r"/api/md")
def md_list(req):
    return service.md_list()


@route("POST", r"/api/md/(?P<po>\d+)")
def md_decide(req):
    b = req.json or {}
    return _err(service.md_decide, req.params["po"], b.get("decision") or "", b.get("remark") or "")
