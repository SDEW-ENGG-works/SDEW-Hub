import base64
import gzip
import urllib.parse

from . import Response, route
from .. import config as hubconfig
from ..http import ApiError
from . import keyid, service


def _owner(req):
    """Whose invoices this person works on: None = everyone's (administrator, or no login), else their own."""
    from .. import auth
    w = auth.current(req.cookie) or {}
    return None if w.get("admin") else (w.get("user") or "")


def _ids(req):
    ids = (req.json or {}).get("ids") or []
    if not ids:
        raise ApiError("Pick at least one invoice")
    mine = service.own_ids(ids, _owner(req))
    if not mine:
        raise ApiError("Those invoices were made by another user")
    return mine


def _mine(req, did):
    if not service.own_ids([did], _owner(req)):
        raise ApiError("That invoice was made by another user")
    return did


@route("GET", r"/api/drafts")
def drafts(req):
    if req.flag("recheck"):
        service.recheck()
    return service.listing(req.arg("status"), owner=_owner(req))


@route("POST", r"/api/upload")
def upload(req):
    name = urllib.parse.unquote(req.arg("name") or "dr.pdf")
    data = req._body_bytes
    if not data:
        raise ApiError("Empty file")
    try:
        return service.add_pdf(name, data, req.arg("date") or None, req.arg("price_date") or None)
    except ValueError as e:
        service.log_event("Upload failed", f"{name}: {e}", [name])
        raise ApiError(str(e))
    except Exception as e:  # noqa: BLE001
        service.log_event("Upload failed", f"{name}: could not read it - {e}", [name])
        raise ApiError(f"Could not read {name}: {e}")


@route("GET", r"/api/pending-drs")
def pending_drs(req):
    """Pending DRs (MDU / DBR) to pick instead of uploading their PDFs."""
    return service.pending_for_pick()


@route("POST", r"/api/from-pending")
def from_pending(req):
    b = req.json or {}
    try:
        return service.add_from_pending(b.get("keys"), b.get("date") or None, b.get("price_date") or None)
    except ValueError as e:
        service.log_event("Upload failed", f"Picked from Pending DRs: {e}")
        raise ApiError(str(e))


@route("POST", r"/api/drafts/(?P<id>\d+)")
def edit(req):
    try:
        return service.update(_mine(req, int(req.params["id"])), req.json or {})
    except ValueError as e:
        raise ApiError(str(e))


@route("POST", r"/api/manual")
def manual(req):
    """+ Manual invoice: a new invoice row with no DR."""
    b = req.json or {}
    return service.add_manual(b.get("plant") or "", b.get("date") or None, b.get("price_date") or None)


@route("POST", r"/api/number")
def number(req):
    try:
        service.number_from((req.json or {}).get("start"), _ids(req))
    except ValueError as e:
        raise ApiError(str(e))
    return service.listing(owner=_owner(req))


@route("POST", r"/api/verify")
def verify(req):
    b = req.json or {}
    bad = service.verify(_ids(req), on=b.get("on", True) is not False, force=bool(b.get("force")))
    out = service.listing(owner=_owner(req))
    out["not_verified"] = bad
    return out


@route("POST", r"/api/price-date")
def price_date(req):
    b = req.json or {}
    service.set_price_date(_ids(req), (b.get("price_date") or "").strip())
    return service.listing(owner=_owner(req))


@route("POST", r"/api/delete")
def delete(req):
    service.remove(_ids(req))
    return service.listing(owner=_owner(req))


@route("GET", r"/api/history")
def history(req):
    return service.history_groups(action=req.arg("action") or "", day=req.arg("day") or "", owner=_owner(req))


@route("POST", r"/api/config")
def save_config(req):
    service.save_config(req.json or {})
    return service.public_config()


# ---------------------------------------------------------------- Tally (browser -> Tally bridge, or this PC's server)
@route("GET", r"/api/learn-request")
def learn_request(req):
    return dict(requests=service.learn_request())


@route("POST", r"/api/learn")
def learn(req):
    b = req.json or {}
    text = b.get("text") or ""
    if b.get("gz"):
        text = gzip.decompress(base64.b64decode(b["gz"])).decode("utf-8", errors="replace")
    return service.learn(text, service.config().get("company", ""))


@route("POST", r"/api/learn-file")
def learn_file(req):
    """A voucher exported from Tally by hand (Alt+E > Export > XML) -> the invoice format, like Learn from Tally."""
    raw = req._body_bytes or b""
    if not raw:
        raise ApiError("Empty file")
    from ..grin.services.tally import decode
    return service.learn(decode(raw), "file " + urllib.parse.unquote(req.arg("name") or ""))


@route("POST", r"/api/send-plan")
def send_plan(req):
    try:
        return service.send_plan(_ids(req))
    except ValueError as e:
        raise ApiError(str(e))


@route("POST", r"/api/tally-result")
def tally_result(req):
    b = req.json or {}
    return service.tally_result(_mine(req, int(b.get("id"))), b.get("text") or "")


@route("POST", r"/api/tally")
def tally_proxy(req):
    """The PC hub (localhost:8050) talks to Tally itself; the website goes through the Tally bridge."""
    if hubconfig.ON_VERCEL:
        raise ApiError("On the website Tally is reached through the Tally bridge of your computer")
    from ..grin.services import tally
    from ..grin.services.defaults import load_settings
    try:
        return dict(text=tally.post(load_settings()["tally_url"], (req.json or {}).get("xml") or "", timeout=120))
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"Tally is not answering: {e}")


# ---------------------------------------------------------------- Read Tally structure
@route("POST", r"/api/structure-plan")
def structure_plan(req):
    nos = (req.json or {}).get("nos")
    if not nos:
        nos = service.structure_defaults()
    return dict(service.structure_plan(nos), nos=nos)


@route("POST", r"/api/structure-save")
def structure_save(req):
    b = req.json or {}
    text = b.get("text") or ""
    if b.get("gz"):
        text = gzip.decompress(base64.b64decode(b["gz"])).decode("utf-8", errors="replace")
    return service.structure_save(b.get("kind") or "", b.get("ref") or "", text, b.get("want") or [])


@route("GET", r"/api/structure")
def structure_list(req):
    return dict(samples=service.samples(), defaults=service.structure_defaults())


@route("GET", r"/api/structure-download")
def structure_download(req):
    ids = [int(x) for x in (req.arg("ids") or "").split(",") if x.strip().isdigit()]
    body = service.samples_text(ids or None).encode("utf-8")
    return Response(body, content_type="text/xml; charset=utf-8", headers={
        "Content-Disposition": 'attachment; filename="tally_structure.xml"'})


# ---------------------------------------------------------------- Remove TAFE Key ID from Tally (Admin)
def _admin(req):
    if _owner(req) is not None:
        raise ApiError("Only an administrator can change invoices already in Tally")


def _body_text(b):
    if b.get("gz"):
        return gzip.decompress(base64.b64decode(b["gz"])).decode("utf-8", errors="replace")
    return b.get("text") or ""


@route("GET", r"/api/keyid")
def keyid_list(req):
    d1, d2 = req.arg("from") or "", req.arg("to") or ""
    if not d1 or not d2:
        raise ApiError("Pick the From and To dates")
    return keyid.listing(d1, d2, (req.arg("all") or "") != "1")


@route("POST", r"/api/keyid/plan")
def keyid_plan(req):
    _admin(req)
    nos = (req.json or {}).get("nos") or []
    if not nos:
        raise ApiError("Pick at least one invoice")
    return keyid.plan(nos)


@route("POST", r"/api/keyid/prepare")
def keyid_prepare(req):
    _admin(req)
    from .. import auth
    b = req.json or {}
    who = (auth.current(req.cookie) or {}).get("user") or ""
    return keyid.prepare(b.get("date") or "", b.get("want") or [], _body_text(b), who, b.get("method") or "omit", b.get("guids") or {})


@route("POST", r"/api/keyid/result")
def keyid_result(req):
    _admin(req)
    b = req.json or {}
    return keyid.result(b.get("inv_no") or "", b.get("text") or "", bool(b.get("restore")), b.get("method") or "")


@route("POST", r"/api/keyid/verify")
def keyid_verify(req):
    _admin(req)
    b = req.json or {}
    return keyid.verify(b.get("date") or "", b.get("want") or [], _body_text(b), b.get("guids") or {})


@route("POST", r"/api/keyid/locate-request")
def keyid_locate_request(req):
    _admin(req)
    nos = (req.json or {}).get("nos") or []
    if not nos:
        raise ApiError("Pick at least one invoice")
    return dict(xml=keyid.locate_request(nos))


@route("POST", r"/api/keyid/locate")
def keyid_locate(req):
    _admin(req)
    b = req.json or {}
    try:
        return keyid.locate(b.get("nos") or [], _body_text(b))
    except ValueError as e:
        raise ApiError(str(e))


@route("POST", r"/api/keyid/daybook")
def keyid_daybook(req):
    _admin(req)
    b = req.json or {}
    return keyid.daybook(b.get("date") or "", b.get("kind") or "daybook")


@route("POST", r"/api/keyid/find")
def keyid_find(req):
    _admin(req)
    b = req.json or {}
    return keyid.find(b.get("want") or [], _body_text(b), b.get("guids") or {})


@route("POST", r"/api/keyid/restore-plan")
def keyid_restore_plan(req):
    _admin(req)
    return keyid.restore_plan((req.json or {}).get("nos") or [])


# ---------------------------------------------------------------- Delivery challans from Tally (Admin)
@route("POST", r"/api/dc/plan")
def dc_plan(req):
    from datetime import date
    from . import dc
    b = req.json or {}
    try:
        d2 = date.fromisoformat(b.get("to") or date.today().isoformat())
        d1 = date.fromisoformat(b.get("from") or "2026-04-01")
    except ValueError:
        raise ApiError("Dates must be yyyy-mm-dd")
    if d1 > d2:
        raise ApiError("From date is after To date")
    return dict(chunks=dc.plan(service.config().get("company", ""), d1, d2))


@route("POST", r"/api/dc/save")
def dc_save(req):
    from . import dc
    b = req.json or {}
    text = b.get("text") or ""
    if b.get("gz"):
        text = gzip.decompress(base64.b64decode(b["gz"])).decode("utf-8", errors="replace")
    r = dc.save(text, b.get("from") or "", b.get("to") or "")
    if r.get("ok"):
        try:
            from ..dc.masters import fill_descr
            fill_descr()
        except Exception:  # noqa: BLE001
            pass
        service.log_event("Pulled DC from Tally", f"{b.get('from')} to {b.get('to')}: {r.get('dcs', 0)} DC(s)")
    return r


@route("GET", r"/api/dc")
def dc_list(req):
    from . import dc
    return dc.listing(req.arg("q") or "", int(req.arg("limit") or 300))


# ---------------------------------------------------------------- invoice numbers from Tally
@route("GET", r"/api/numbers-request")
def numbers_request(req):
    return dict(xml=service.numbers_request())


def _text(b):
    text = b.get("text") or ""
    if b.get("gz"):
        text = gzip.decompress(base64.b64decode(b["gz"])).decode("utf-8", errors="replace")
    return text


@route("POST", r"/api/tally-next")
def tally_next(req):
    """Tally's answer -> its last invoice number and the next one (for the 'Number from' box)."""
    try:
        t = service.tally_last(_text(req.json or {}))
    except ValueError as e:
        raise ApiError(str(e))
    reopened = service.gone_from_tally(t)
    service.recheck()
    service.dqms_sync()
    return dict(last=t["last"], next=t["next"], source=t["source"], count=t["count"], reopened=reopened)


@route("POST", r"/api/assign-numbers")
def assign_numbers(req):
    b = req.json or {}
    try:
        r = service.assign_from_tally(service.own_ids(b.get("ids") or [], _owner(req)), _text(b),
                                      strict=bool(b.get("strict")))
    except ValueError as e:
        raise ApiError(str(e))
    return r


@route("POST", r"/api/dqms-sync")
def dqms_sync(req):
    return service.dqms_sync()


# ---------------------------------------------------------------- packing tag stickers (Stickers tab)
from . import stickers as _stk  # noqa: E402


def _stk_err(fn, *a):
    try:
        return fn(*a)
    except ValueError as e:
        raise ApiError(str(e))
    except LookupError as e:
        raise ApiError(str(e), 404)


@route("GET", r"/api/stickers")
def stickers(req):
    return _stk.listing(req.arg("since") or "", req.arg("until") or "", req.arg("plant") or "")


@route("POST", r"/api/stickers/change")
def sticker_change(req):
    b = req.json or {}
    return _stk_err(_stk.change, b.get("key") or "", b)


@route("POST", r"/api/stickers/printed")
def sticker_printed(req):
    b = req.json or {}
    if b.get("undo"):
        return _stk.unmark(b.get("keys") or [])
    return _stk_err(_stk.mark_printed, b.get("keys") or [])


@route("POST", r"/api/stickers/settings")
def sticker_settings(req):
    return _stk_err(_stk.save_settings, req.json or {})


@route("GET", r"/api/stickers/print")
def sticker_print(req):
    keys = [k for k in (req.arg("keys") or "").split(",") if k]
    html = _stk_err(_stk.print_html, keys, req.arg("mode") or "print")
    return Response(html.encode("utf-8"), content_type="text/html; charset=utf-8")


# ---------------------------------------------------------------- DR copies (TAFE's Delivery Request page, DR copies tab)
from . import drcopy as _drc  # noqa: E402


@route("GET", r"/api/drcopies")
def drcopies(req):
    return _drc.listing(req.arg("since") or "", req.arg("until") or "")


@route("POST", r"/api/drcopies/printed")
def drcopies_printed(req):
    b = req.json or {}
    if b.get("undo"):
        return _drc.unmark(b.get("nos") or [])
    return _stk_err(_drc.mark_printed, b.get("nos") or [])


@route("GET", r"/api/drcopies/print")
def drcopies_print(req):
    nos = [k for k in (req.arg("nos") or "").split(",") if k]
    html = _stk_err(_drc.print_html, nos, req.arg("mode") or "print")
    return Response(html.encode("utf-8"), content_type="text/html; charset=utf-8")
