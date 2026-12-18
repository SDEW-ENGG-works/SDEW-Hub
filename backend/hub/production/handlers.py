"""Production API.

  GET    /api/production/meta                          months with revisions / schedules, reasons
  GET    /api/production/tafe?month=                   TAFE revisions kept
  POST   /api/production/tafe                          {name, data(base64), sheet, month, label, received_on, note, save}
  DELETE /api/production/tafe/<id>
  GET    /api/production/tafe/compare?month=           every revision of the month side by side
  GET    /api/production/schedules?month=              SDEW schedules (all versions)
  POST   /api/production/schedules                     {month, start: tafe|copy|blank, rev_id, from_id, note} new draft
  GET    /api/production/schedules/<id>                lines with TAFE qty beside
  PUT    /api/production/schedules/<id>                {lines: [{part, descr, qty, reason, customer, note}], note}  (draft)
  DELETE /api/production/schedules/<id>                (draft)
  POST   /api/production/schedules/<id>/release        to the Stores app
  POST   /api/production/schedules/<id>/new-version    draft copy of a released version
  GET    /api/production/schedules/<id>.xlsx
  GET    /api/production/schedules/<id>/procure?allowance=&safety=     parts / raw material to procure (Stores report)
  GET    /api/production/schedules/<id>/procure.xlsx?allowance=
  POST   /api/production/tafe/sheets                   {name, data, plant, save} a file with one sheet per month
  GET    /api/production/supply?plant=&from=&to=&part=&which=latest|first   schedule vs DR vs supplied, by month / part
  GET    /api/production/supply.xlsx?...               the same as Excel (with a chart)
  GET    /api/production/supply/sources?plant=         how fresh the Tally invoices / DRs / schedules are
  GET    /api/production/seed                      the flow colours seed file: in the database? loaded?
  POST   /api/production/seed                      {files: [{name: intercom_flow.json, data, gz}]} keep it and load it
  Shop floor (the Intercom, intercom.py):
  GET    /api/production/ic/parts?q=                   main parts (BOM + added) with flow colour and child parts
  POST   /api/production/ic/parts                      {part, name, color, children: [{part, name, qty}]}
  PUT    /api/production/ic/parts/<key>                {color, name}
  GET    /api/production/ic/tasks?stage=&date=&plant=&from=&to=   production | painting | dispatch | stock | done
  POST   /api/production/ic/tasks                      assign {main, assigned_date, plant, dues, children, mode}
  POST   /api/production/ic/tasks/<id>/tick            {action: production|painting|dispatch|child_production|child_painting, item_id}
  POST   /api/production/ic/tasks/<id>/undo            {stage}
  POST   /api/production/ic/tasks/<id>/push            {count, target}  made-for-stock -> production
  DELETE /api/production/ic/tasks/<id>                 removed (kept)
  POST   /api/production/ic/suggest                    {child_parts: [{key, count}]}
  GET    /api/production/ic/calendar?month=&plant=     tasks per day
  GET    /api/production/ic/plan?plant=&month=         schedule, assigned, done, balance per main part
"""
import re
import urllib.parse

from . import Response, route, service
from ..http import ApiError

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _err(fn, *a):
    try:
        return fn(*a)
    except ValueError as e:
        raise ApiError(str(e))
    except LookupError as e:
        raise ApiError(str(e), 404)


def _file(data, name):
    safe = re.sub(r"[^A-Za-z0-9 ._-]", "", name)
    return Response(data, 200, XLSX, {"Content-Disposition": f'attachment; filename="{safe}"; filename*=UTF-8\'\'{urllib.parse.quote(name)}'})


@route("GET", r"/api/meta")
def meta(req):
    return service.months()


@route("GET", r"/api/tafe")
def tafe(req):
    return _err(service.tafe_revs, req.arg("month") or None, req.arg("plant") or None)


@route("POST", r"/api/tafe")
def upload_tafe(req):
    return _err(service.upload_tafe, req.json or {})


@route("GET", r"/api/tafe/compare")
def compare(req):
    return _err(service.tafe_compare, req.arg("month"), req.arg("plant") or None)


@route("DELETE", r"/api/tafe/(?P<id>\d+)")
def delete_tafe(req):
    return _err(service.delete_tafe, int(req.params["id"]))


@route("GET", r"/api/schedules")
def schedules(req):
    return _err(service.schedules, req.arg("month") or None, req.arg("plant") or None)


@route("POST", r"/api/schedules")
def create(req):
    return _err(service.create_schedule, req.json or {})


@route("GET", r"/api/schedules/(?P<id>\d+)\.xlsx")
def sched_xlsx(req):
    return _file(*_err(service.schedule_xlsx, int(req.params["id"])))


@route("GET", r"/api/schedules/(?P<id>\d+)/procure\.xlsx")
def procure_xlsx(req):
    return _file(*_err(service.procure_xlsx, int(req.params["id"]), req.arg("allowance") or None, req.arg("safety") or None))


@route("GET", r"/api/schedules/(?P<id>\d+)/procure")
def procure(req):
    return _err(service.procure, int(req.params["id"]), req.arg("allowance") or None, req.arg("safety") or None)


@route("GET", r"/api/schedules/(?P<id>\d+)")
def get(req):
    return _err(service.get_schedule, int(req.params["id"]))


@route("PUT", r"/api/schedules/(?P<id>\d+)")
def save(req):
    return _err(service.save_schedule, int(req.params["id"]), req.json or {})


@route("DELETE", r"/api/schedules/(?P<id>\d+)")
def delete(req):
    return _err(service.delete_schedule, int(req.params["id"]))


@route("POST", r"/api/schedules/(?P<id>\d+)/release")
def release(req):
    return _err(service.release, int(req.params["id"]))


@route("POST", r"/api/schedules/(?P<id>\d+)/new-version")
def new_version(req):
    return _err(service.new_version, int(req.params["id"]))


# ------------------------------------------------------------------ schedule vs supply (supply.py)
from . import supply  # noqa: E402


@route("GET", r"/api/supply")
def supply_compare(req):
    return _err(supply.compare, req.arg("plant") or None, req.arg("from") or None, req.arg("to") or None,
                req.arg("part") or None, req.arg("which") or "latest")


@route("GET", r"/api/supply\.xlsx")
def supply_xlsx(req):
    return _file(*_err(supply.compare_xlsx, req.arg("plant") or None, req.arg("from") or None, req.arg("to") or None,
                       req.arg("part") or None, req.arg("which") or "latest"))


@route("GET", r"/api/supply/sources")
def supply_sources(req):
    return _err(supply.sources, req.arg("plant") or None)


@route("POST", r"/api/tafe/sheets")
def import_sheets(req):
    return _err(supply.import_sheets, req.json or {})


# ------------------------------------------------------------------ shop floor: the Intercom (intercom.py)
from . import intercom as IC  # noqa: E402


@route("GET", r"/api/ic/parts")
def ic_parts(req):
    return IC.parts(req.arg("q") or None)


@route("POST", r"/api/ic/parts")
def ic_add_part(req):
    return _err(IC.add_part, req.json or {})


@route("PUT", r"/api/ic/parts/(?P<key>[^/]+)")
def ic_set_part(req):
    return _err(IC.set_part, urllib.parse.unquote(req.params["key"]), req.json or {})


@route("GET", r"/api/ic/tasks")
def ic_tasks(req):
    return _err(IC.tasks, req.arg("stage") or None, req.arg("date") or None, req.arg("plant") or None,
                req.arg("from") or None, req.arg("to") or None)


@route("POST", r"/api/ic/tasks")
def ic_assign(req):
    return _err(IC.assign, req.json or {})


@route("POST", r"/api/ic/tasks/(?P<id>[\w\-]+)/tick")
def ic_tick(req):
    return _err(IC.tick, req.params["id"], req.json or {})


@route("POST", r"/api/ic/tasks/(?P<id>[\w\-]+)/undo")
def ic_undo(req):
    return _err(IC.undo, req.params["id"], req.json or {})


@route("POST", r"/api/ic/tasks/(?P<id>[\w\-]+)/push")
def ic_push(req):
    return _err(IC.push, req.params["id"], req.json or {})


@route("DELETE", r"/api/ic/tasks/(?P<id>[\w\-]+)")
def ic_remove(req):
    return _err(IC.remove, req.params["id"])


@route("POST", r"/api/ic/suggest")
def ic_suggest(req):
    return _err(IC.suggest, req.json or {})


@route("GET", r"/api/ic/calendar")
def ic_calendar(req):
    return _err(IC.calendar, req.arg("month"), req.arg("plant") or None)


@route("GET", r"/api/ic/plan")
def ic_plan(req):
    return _err(IC.plan, req.arg("plant") or None, req.arg("month") or None)


@route("GET", r"/api/seed")
def seed_status(req):
    from ..stores import seeds
    return dict(files=seeds.status(service._db(), "production"))


@route("POST", r"/api/seed")
def seed_upload(req):
    from ..stores import service as stores
    fl = (req.json or {}).get("files") or []
    if any((f.get("name") or "").lower().rsplit("/", 1)[-1].rsplit("\\", 1)[-1] != "intercom_flow.json" for f in fl):
        raise ApiError("Here only intercom_flow.json can be uploaded; the Stores seed files go on Stores > BOM & data")
    r = _err(stores.upload_seeds, dict(files=fl))
    r["files"] = [f for f in r["files"] if f["app"] == "production"]
    return r
