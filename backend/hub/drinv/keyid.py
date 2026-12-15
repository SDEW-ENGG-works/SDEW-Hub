"""DR -> Invoice > Admin > "Remove TAFE Key ID from Tally".

From 25 Nov to 12 Dec 2026 the hub wrote its own TAFE Key ID (TDL field UDF:APPUNIQUEID) into the invoices it
sent to Tally, and TAFE's system did not take those invoices into its automation. This clears that field on
invoices already in Tally, for a date range:

  1. listing(from, to)   the sales invoices of the period (Tally's copy in the hub + the hub's own invoices);
                          by default only the ones the hub made
  2. plan(nos)           one Day Book request per date, for the browser (bridge) or the PC hub to send to Tally
  3. prepare(...)        Tally's Day Book answer -> for each chosen invoice that has a key: the original voucher is
                          kept in drinv_keyid (first time only, for Restore) and the same voucher, complete, with an
                          empty AppUniqueID and ACTION="Alter", is given back to post to Tally. Tally matches it on
                          its own REMOTEID (GUID), so every other field (items, ledgers, IRN / e-invoice, e-way bill)
                          goes back exactly as Tally sent it.
  4. result(inv, text)   Tally's answer to the Alter
  5. verify(...)         the Day Book read again: key gone, voucher still there, IRN unchanged -> 'removed'
  restore_plan(nos)      the kept original voucher, as an Alter, to put an invoice back as it was.
"""
import base64
import gzip
import html
import re
from datetime import date, datetime

from ..db import get_db, one, rows
from . import service

UDF_LIST = re.compile(r"<UDF:APPUNIQUEID\.LIST\b[^>]*>.*?</UDF:APPUNIQUEID\.LIST>", re.S)
UDF_VAL = re.compile(r"<UDF:APPUNIQUEID\b[^>.]*>(.*?)</UDF:APPUNIQUEID>", re.S)
EMPTY = ('<UDF:APPUNIQUEID.LIST DESC="`AppUniqueID`" ISLIST="YES" TYPE="String" INDEX="25452">'
         '<UDF:APPUNIQUEID DESC="`AppUniqueID`"></UDF:APPUNIQUEID></UDF:APPUNIQUEID.LIST>')
# How the key is taken out, tried in this order until Tally's copy has no key (15 Dec 2026: an empty value was
# accepted by Tally but the key was still there when read back):
#   omit  - the field left out of the voucher altogether
#   space - the field set to one space (a TDL that fills the key only when the field is empty leaves it alone)
#   empty - the field sent with an empty value
METHODS = ("omit", "space", "empty")
REPLACE = {"omit": "", "space": EMPTY.replace("></UDF:APPUNIQUEID>", "> </UDF:APPUNIQUEID>"), "empty": EMPTY}
VOUCHER = re.compile(r"<VOUCHER\b([^>]*)>(.*?)</VOUCHER>", re.S)


_VTOK = re.compile(r"<VOUCHER(\s[^>]*)?>|</VOUCHER>")


def _iter_vouchers(text):
    """(attrs, body) of each top-level <VOUCHER> in Tally's answer; a voucher nested in another one, or a
    self-closed <VOUCHER .../>, does not end the outer one early (a plain regex can swallow the next voucher)."""
    depth, start, attrs = 0, None, ""
    for m in _VTOK.finditer(text or ""):
        if m.group(0).startswith("</"):
            if depth:
                depth -= 1
                if depth == 0:
                    yield attrs, text[start:m.start()]
            continue
        if m.group(0).endswith("/>"):
            continue
        if depth == 0:
            attrs, start = m.group(1) or "", m.end()
        depth += 1


def _gz(text):
    return base64.b64encode(gzip.compress(text.encode("utf-8"), 6)).decode("ascii")


def _ungz(b):
    return gzip.decompress(base64.b64decode(b)).decode("utf-8")


def _tag(body, tag):
    m = re.search(rf"<{tag}(?:\s[^>]*)?>([^<]*)</{tag}>", body)
    return html.unescape(m.group(1)).strip() if m else ""


def _key(body):
    m = UDF_VAL.search(body)
    return html.unescape(m.group(1)).strip().strip('"') if m else ""


def _envelope(vouchers, cfg):
    comp = f"<SVCURRENTCOMPANY>{service._x(cfg['company'])}</SVCURRENTCOMPANY>" if cfg.get("company") else ""
    return (f"<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC>"
            f"<REPORTNAME>Vouchers</REPORTNAME><STATICVARIABLES>{comp}</STATICVARIABLES></REQUESTDESC><REQUESTDATA>"
            f'<TALLYMESSAGE xmlns:UDF="TallyUDF">\n{vouchers}\n</TALLYMESSAGE></REQUESTDATA></IMPORTDATA>'
            f"</BODY></ENVELOPE>")


def _as_alter(attrs, body):
    attrs = re.sub(r'\s+ACTION="[^"]*"', "", attrs)
    return f'<VOUCHER{attrs} ACTION="Alter">{body}</VOUCHER>'


# ---------------------------------------------------------------- 1. the invoices of a period
def listing(d1, d2, only_hub=True):
    cfg = service.config()
    hub = {r["inv_no"]: r for r in rows("SELECT inv_no, inv_date, plant, party, sent_at FROM drinv_drafts "
                                         "WHERE status='sent' AND inv_no<>'' AND inv_date>=? AND inv_date<=?", (d1, d2))}
    out = {}
    for r in rows("SELECT vno, vdate, party FROM gp_tally_vouchers WHERE vtype=? AND vdate>=? AND vdate<=? "
                  "AND COALESCE(cancelled,0)=0 AND COALESCE(deleted,0)=0", (cfg["vtype"], d1, d2)):
        out[r["vno"]] = dict(inv_no=r["vno"], inv_date=r["vdate"], party=r["party"], hub=r["vno"] in hub)
    for n, h in hub.items():          # sent by the hub, not pulled from Tally yet
        out.setdefault(n, dict(inv_no=n, inv_date=h["inv_date"], party=h["party"] or h["plant"], hub=True))
    done = {r["inv_no"]: r for r in rows("SELECT inv_no, key_was, status, msg, at, by FROM drinv_keyid")}
    items = []
    for x in out.values():
        if only_hub and not x["hub"]:
            continue
        k = done.get(x["inv_no"]) or {}
        x.update(key_was=k.get("key_was") or "", state=k.get("status") or "", msg=k.get("msg") or "",
                 at=k.get("at") or "", by=k.get("by") or "", can_restore=bool(k))
        items.append(x)
    items.sort(key=lambda x: (x["inv_date"] or "", x["inv_no"]))
    return dict(items=items, vtype=cfg["vtype"],
                counts=dict(total=len(items), removed=sum(1 for x in items if x["state"] == "removed")))


# ---------------------------------------------------------------- 2. what to read from Tally
def plan(nos):
    from ..grin.services.tally import daybook_request
    cfg = service.config()
    nos = [n.strip() for n in nos if n and n.strip()]
    by_date, unknown = {}, []
    for n in nos:
        r = one("SELECT vdate FROM gp_tally_vouchers WHERE vno=? AND vtype=? ORDER BY vdate DESC LIMIT 1",
                (n, cfg["vtype"])) or one("SELECT inv_date vdate FROM drinv_drafts WHERE inv_no=?", (n,))
        if not r or not r["vdate"]:
            unknown.append(n)
            continue
        by_date.setdefault(r["vdate"], []).append(n)
    reqs = [dict(date=d, want=w, xml=daybook_request(cfg["company"], date.fromisoformat(d), date.fromisoformat(d)))
            for d, w in sorted(by_date.items())]
    return dict(requests=reqs, unknown=unknown)


def _norm(no):
    return re.sub(r"\s+", "", no or "").upper()


def _base(no):
    return _norm(no).split("/")[0]


def _sales(vt):
    return "SALE" in (vt or "").upper()      # only another sales voucher type is taken, never a receipt / journal


def locate_request(nos):
    """One Tally request that finds the wanted invoices by NUMBER over the whole financial year, with the date
    Tally has for each (the hub's own date for an invoice can be wrong, 15 Dec 2026: 16297 not on 22-28 Nov)."""
    from ..grin.services.tally import _company_var
    cfg = service.config()
    t = date.today()
    fy = t.year if t.month >= 4 else t.year - 1
    names = set()
    for n in nos:
        n = (n or "").strip()
        if n:
            names.update({n, n.split("/")[0]})
    cond = " OR ".join(f'$VoucherNumber = "{html.escape(n)}"' for n in sorted(names)) or '$VoucherNumber = ""'
    return f"""<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>
<ID>SDEWHubKeyIdFind</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{_company_var(cfg.get("company"))}
<SVFROMDATE TYPE="Date">01-Apr-{fy}</SVFROMDATE><SVTODATE TYPE="Date">31-Mar-{fy + 1}</SVTODATE></STATICVARIABLES>
<TDL><TDLMESSAGE><COLLECTION NAME="SDEWHubKeyIdFind" ISMODIFY="No"><TYPE>Voucher</TYPE>
<FETCH>Date, VoucherNumber, VoucherTypeName, IsCancelled, IsOptional, IsPostDated, IsDeleted, GUID, MasterID, AlterID</FETCH><FILTER>SDEWHubKeyIdNos</FILTER></COLLECTION>
<SYSTEM TYPE="Formulae" NAME="SDEWHubKeyIdNos">{cond}</SYSTEM>
</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"""


def locate(nos, text):
    """Tally's answer to locate_request -> the Day Book requests on the dates Tally really has, and the invoices
    Tally does not have at all this year."""
    from ..grin.services.tally import daybook_request
    cfg = service.config()
    err = re.search(r"<LINEERROR>(.*?)</LINEERROR>", text or "", re.S)
    if err:
        raise ValueError("Tally said: " + html.unescape(err.group(1)).strip())
    seen = []
    for attrs, body in _iter_vouchers(text):
        no = _tag(body, "VOUCHERNUMBER")
        vt = _tag(body, "VOUCHERTYPENAME") or html.unescape((re.search(r'VCHTYPE="([^"]*)"', attrs) or [None, ""])[1])
        d = re.sub(r"\D", "", _tag(body, "DATE"))
        if len(d) == 8:
            seen.append(dict(no=no, vt=vt, date=f"{d[:4]}-{d[4:6]}-{d[6:]}",
                             cancelled=_tag(body, "ISCANCELLED").lower() == "yes",
                             optional=_tag(body, "ISOPTIONAL").lower() == "yes",
                             postdated=_tag(body, "ISPOSTDATED").lower() == "yes",
                             guid=_tag(body, "GUID") or (re.search(r'REMOTEID="([^"]*)"', attrs) or [None, ""])[1],
                             mid=_tag(body, "MASTERID"), alt=_tag(body, "ALTERID")))
    by_date, absent, notes, con, where, guids = {}, [], {}, get_db(), {}, {}
    for n in nos:
        hits = [x for x in seen if _norm(x["no"]) == _norm(n) and (x["vt"] == cfg["vtype"] or not x["vt"])]
        hits = hits or [x for x in seen if _norm(x["no"]) == _norm(n) and _sales(x["vt"])]
        hits = hits or [x for x in seen if _base(x["no"]) == _base(n) and (x["vt"] == cfg["vtype"] or _sales(x["vt"]))]
        if not hits:
            absent.append(n)
            continue
        if len(hits) > 1:
            notes[n] = "Tally has it " + str(len(hits)) + " times: " + ", ".join(
                f"{x['no']} {x['vt']} on {x['date']}" for x in hits) + " - not changed, check in Tally"
            continue
        x = hits[0]
        where[n] = (f"in Tally: {x['no']}, {x['vt']}, dated {x['date']}" + (f", Tally id {x['mid']}" if x["mid"] else "")
                    + (", OPTIONAL" if x["optional"] else "") + (", POST-DATED" if x["postdated"] else ""))
        if x["guid"]:
            guids[n] = x["guid"]
        if x["cancelled"]:
            notes[n] = "cancelled in Tally - left alone"
            continue
        extra = []
        if x["no"] != n:
            extra.append(f"number in Tally {x['no']}")
        if x["vt"] and x["vt"] != cfg["vtype"]:
            extra.append(f"type {x['vt']}")
        hub = one("SELECT vdate FROM gp_tally_vouchers WHERE vno=? AND vtype=? ORDER BY vdate DESC LIMIT 1",
                  (n, cfg["vtype"])) or one("SELECT inv_date vdate FROM drinv_drafts WHERE inv_no=?", (n,))
        if hub and hub["vdate"] and hub["vdate"] != x["date"]:
            extra.append(f"dated {x['date']} in Tally, {hub['vdate']} in the hub")
        if extra:
            notes[n] = "; ".join(extra)
        by_date.setdefault(x["date"], []).append(n)
        con.execute("UPDATE drinv_keyid SET inv_date=? WHERE inv_no=?", (x["date"], n))
    con.commit()
    reqs = [dict(date=d, want=w, xml=daybook_request(cfg["company"], date.fromisoformat(d), date.fromisoformat(d)))
            for d, w in sorted(by_date.items())]
    return dict(requests=reqs, absent=absent, notes=notes, where=where, guids=guids, read=len(seen))


def _vouchers(text, want, vtype, info=None, guids=None):
    """{invoice no: (attrs, body)} for the wanted invoices in a Day Book answer.

    Numbers are matched without spaces / case. A wanted invoice found only under another voucher type, or only by
    its number without the "/26-27" part (one voucher alone on that day), is still taken; `info` (a dict) then gets
    a note, plus what the answer held, so a "not found" can say why."""
    want = list(dict.fromkeys(want))
    by_norm = {_norm(w): w for w in want}
    by_guid = {g: w for w, g in (guids or {}).items() if g and w in want}
    found, other, by_base, types, same_type = {}, {}, {}, {}, []
    count = 0
    for attrs, body in _iter_vouchers(text):
        count += 1
        no = _tag(body, "VOUCHERNUMBER")
        vt = _tag(body, "VOUCHERTYPENAME") or html.unescape(re.search(r'VCHTYPE="([^"]*)"', attrs).group(1)
                                                          if 'VCHTYPE="' in attrs else "")
        types[vt or "?"] = types.get(vt or "?", 0) + 1
        if vt == vtype:
            same_type.append(no)
        rid = (re.search(r'REMOTEID="([^"]*)"', attrs) or [None, ""])[1] or _tag(body, "GUID")
        if rid and rid in by_guid and by_guid[rid] not in found:
            found[by_guid[rid]] = (attrs, body)          # Tally's own id: the surest match
            continue
        w = by_norm.get(_norm(no))
        if w:
            if not vt or vt == vtype:
                found[w] = (attrs, body)
            else:
                other.setdefault(w, []).append((vt, attrs, body))
        by_base.setdefault(_base(no), []).append((no, vt, attrs, body))
    notes = {}
    for w in want:
        if w in found:
            continue
        if len(other.get(w, [])) == 1 and _sales(other[w][0][0]):
            vt, attrs, body = other[w][0]
            found[w] = (attrs, body)
            notes[w] = f"found as voucher type {vt}"
            continue
        cand = [c for c in by_base.get(_base(w), []) if not c[1] or c[1] == vtype or _sales(c[1])]
        if len(cand) == 1:
            no, vt, attrs, body = cand[0]
            found[w] = (attrs, body)
            notes[w] = f"found in Tally as {no}" + (f" ({vt})" if vt and vt != vtype else "")
    if info is not None:
        info.update(notes=notes, count=count, types=types)
        missing = [w for w in want if w not in found]
        if missing:
            def num(x):
                d = re.match(r"\d+", _base(x))
                return int(d.group(0)) if d else None
            near = {}
            for w in missing:
                n = num(w)
                if n is None:
                    continue
                near[w] = sorted((x for x in same_type if num(x) is not None), key=lambda x: abs(num(x) - n))[:4]
            info["near"] = near
    return found


# ---------------------------------------------------------------- 3. the Alter for each invoice
def prepare(day, want, text, user="", method="omit", guids=None):
    cfg = service.config()
    info = {}
    found = _vouchers(text, want, cfg["vtype"], info, guids)
    con = get_db()
    now = datetime.now().isoformat(timespec="seconds")
    items, no_key, missing = [], [], [n for n in want if n not in found]
    for no, (attrs, body) in found.items():
        key = _key(body)
        if not key:
            no_key.append(no)
            if one("SELECT 1 FROM drinv_keyid WHERE inv_no=?", (no,)):
                con.execute("UPDATE drinv_keyid SET status='removed', msg='No key in Tally', at=? WHERE inv_no=? "
                            "AND status<>'restored'", (now, no))
            continue
        if not one("SELECT 1 FROM drinv_keyid WHERE inv_no=?", (no,)):   # the original is kept once, never overwritten
            guid = (re.search(r'REMOTEID="([^"]*)"', attrs) or [None, ""])[1]
            con.execute("INSERT INTO drinv_keyid(inv_no, inv_date, guid, key_was, irn, original, status, msg, at, by) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (no, day, guid, key, _tag(body, "IRN"), _gz(f"<VOUCHER{attrs}>{body}</VOUCHER>"),
                         "read", "", now, user))
        else:
            con.execute("UPDATE drinv_keyid SET status='read', msg='', at=?, by=? WHERE inv_no=?", (now, user, no))
        new_body = UDF_LIST.sub(REPLACE.get(method, ""), body, count=1)
        items.append(dict(inv_no=no, key=key, method=method, xml=_envelope(_as_alter(attrs, new_body), cfg)))
    con.commit()
    items.sort(key=lambda x: x["inv_no"])
    return dict(items=items, no_key=sorted(no_key), missing=missing, notes=info.get("notes", {}),
                day=dict(vouchers=info.get("count", 0), types=info.get("types", {}), near=info.get("near", {})))


def register_request(day):
    """Tally's Voucher Register of the sales voucher type for one date: the same full vouchers as the Day Book,
    asked for another way (read when the Day Book leaves an invoice out)."""
    from ..grin.services.tally import _company_var, _tdate
    cfg = service.config()
    d = _tdate(date.fromisoformat(day))
    return f"""<ENVELOPE>
 <HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Data</TYPE><ID>Voucher Register</ID></HEADER>
 <BODY><DESC><STATICVARIABLES>
   <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{_company_var(cfg.get("company"))}
   <SVFROMDATE TYPE="Date">{d}</SVFROMDATE><SVTODATE TYPE="Date">{d}</SVTODATE>
   <VOUCHERTYPENAME>{html.escape(cfg["vtype"])}</VOUCHERTYPENAME>
   <EXPLODEFLAG>Yes</EXPLODEFLAG>
 </STATICVARIABLES></DESC></BODY>
</ENVELOPE>"""


def daybook(day, kind="daybook"):
    """The Day Book (or Voucher Register) request for one date."""
    from ..grin.services.tally import daybook_request
    cfg = service.config()
    d = date.fromisoformat(day)
    xml = register_request(day) if kind == "register" else daybook_request(cfg["company"], d, d)
    return dict(date=day, kind=kind, xml=xml)


def find(want, text, guids=None):
    """Which of the wanted invoices this Day Book answer holds."""
    cfg = service.config()
    info = {}
    found = _vouchers(text, want, cfg["vtype"], info, guids)
    return dict(found=sorted(found), notes=info.get("notes", {}), vouchers=info.get("count", 0))


# ---------------------------------------------------------------- 4. Tally's answer
def _answer(text):
    def n(tag):
        m = re.search(rf"<{tag}>\s*(-?\d+)\s*</{tag}>", text or "")
        return int(m.group(1)) if m else 0
    errs = re.findall(r"<LINEERROR>(.*?)</LINEERROR>", text or "", re.S)
    ok = (n("ALTERED") or n("CREATED") or n("COMBINED")) and not n("ERRORS") and not errs
    msg = "; ".join(html.unescape(e).strip() for e in errs) or ("" if ok else ((text or "").strip()[:300]
                                                                                or "Tally gave no answer"))
    return bool(ok), msg


def result(no, text, restore=False, method=""):
    ok, msg = _answer(text)
    now = datetime.now().isoformat(timespec="seconds")
    st = ("restored" if restore else "altered") if ok else "error"
    con = get_db()
    con.execute("UPDATE drinv_keyid SET status=?, msg=?, at=? WHERE inv_no=?",
                (st, msg or ("Put back as it was" if restore else f"Altered in Tally ({method or 'key'}), checking…"), now, no))
    con.commit()
    service.log_event("TAFE Key ID " + ("restored" if restore else "removed") if ok else "TAFE Key ID: Tally refused",
                      f"{no}{': ' + msg if msg else ''}", [no])
    return dict(ok=ok, error=msg)


# ---------------------------------------------------------------- 5. read back
def verify(day, want, text, guids=None):
    cfg = service.config()
    found = _vouchers(text, want, cfg["vtype"], None, guids)
    con = get_db()
    now = datetime.now().isoformat(timespec="seconds")
    out = []
    for no in want:
        k = one("SELECT status, irn FROM drinv_keyid WHERE inv_no=?", (no,))
        if not k or k["status"] not in ("altered", "removed"):
            continue
        if no not in found:
            st, msg = "error", "NOT FOUND in Tally's Day Book after the change - check Tally, use Restore"
        else:
            body = found[no][1]
            key, irn = _key(body), _tag(body, "IRN")
            if key:
                st, msg = "kept", f"Tally still has the key ({key})"
            elif (k["irn"] or "") and irn != k["irn"]:
                st, msg = "error", "The e-invoice IRN changed or is gone after the change - use Restore"
            else:
                st, msg = "removed", "Key removed; voucher and IRN unchanged"
        con.execute("UPDATE drinv_keyid SET status=?, msg=?, at=? WHERE inv_no=?", (st, msg, now, no))
        out.append(dict(inv_no=no, status=st, msg=msg))
    con.commit()
    return dict(checked=out)


# ---------------------------------------------------------------- put an invoice back as it was
def restore_plan(nos):
    cfg = service.config()
    items = []
    for no in nos:
        k = one("SELECT original FROM drinv_keyid WHERE inv_no=?", (no,))
        if not k or not k["original"]:
            continue
        m = VOUCHER.search(_ungz(k["original"]))
        items.append(dict(inv_no=no, xml=_envelope(_as_alter(m.group(1), m.group(2)), cfg)))
    return dict(items=items)
