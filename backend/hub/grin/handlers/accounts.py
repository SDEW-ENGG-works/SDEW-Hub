"""Reminders > Accounts: the TAFE OUTSTANDING sheet + mail to TAFE's accounts team."""
import urllib.parse

from .. import Response, route
from ...http import ApiError
from ..services import accounts


def _as_of(req, body=None):
    return ((body or {}).get("as_of") or req.arg("as_of") or "").strip() or None


@route("GET", r"/api/accounts")
def get(req):
    return accounts.preview(_as_of(req))


@route("PUT", r"/api/accounts")
def put(req):
    try:
        accounts.save(req.json or {})
    except ValueError as e:
        raise ApiError(str(e))
    return accounts.preview()


@route("GET", r"/api/accounts/xlsx")
def xlsx(req):
    sheets = [x for x in (req.arg("sheets") or "").split(",") if x] or None
    data, _ = accounts.workbook(_as_of(req), sheets)
    name = accounts.file_name()
    return Response(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{urllib.parse.quote(name)}"})


@route("POST", r"/api/accounts/send")
def send(req):
    b = req.json or {}
    if any(k in b for k in ("to", "cc", "subject", "body", "signature", "sheets")):
        try:
            accounts.save(b)
        except ValueError as e:
            raise ApiError(str(e))
    try:
        return accounts.send(_as_of(req, b))
    except RuntimeError as e:
        raise ApiError(str(e))
