"""DC API.

  GET  /api/dc/meta             next DC number, parties, units
  GET  /api/dc/list?q=          the hub's DCs and the DCs pulled from Tally
  GET  /api/dc/party?name=      a party's address / GSTIN and the items last sent to it
  GET  /api/dc/items?q=         item names used on DCs
  POST /api/dc/notes            new DC (next number)
  GET  /api/dc/notes/<id>       one DC
  PUT  /api/dc/notes/<id>       change a DC
  POST /api/dc/notes/<id>/cancel
  GET  /api/dc/notes/<id>/print the Delivery Note page to print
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
    return dict(items=service.items(req.arg("q")))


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
    return Response(service.print_html(d).encode("utf-8"), content_type="text/html; charset=utf-8")
