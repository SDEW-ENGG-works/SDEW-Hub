"""DC <-> Tally: the hub's DCs follow Tally both ways.

Before a new DC is saved, the browser reads the last month's Delivery Notes from Tally (the same pull as
DR -> Invoice > Admin > Pull DC), so the next number is Tally's real last DC + 1, even when someone typed a DC
in Tally a minute ago.
After a DC is saved, it is sent to Tally as a "Delivery Note" voucher with the same number: created the first
time, altered when it is changed, cancelled / deleted in Tally when it is cancelled / deleted in the hub.

The voucher is built like the office's own DCs: the first push reads the newest Delivery Note in Tally in full
(the template) and copies from it the voucher type, the view, the godown and the ledger its items go to.
Tally is reached by the browser - the Tally bridge on the website, the PC hub itself on localhost.
"""
import html
import json
import re
from collections import Counter
from datetime import date, timedelta

from ..db import get_db, get_setting, log, one, rows, set_setting

TEMPLATE_KEY = "dc_tally_template"
PULL_DAYS = 31
DEFAULT_TEMPLATE = dict(vtype="Delivery Note", objview="Invoice Voucher View", persisted="Invoice Voucher View",
                        mode="Item Invoice", party_entry=True, ledger="", godown="", godowns={}, learned_from="")


def _x(s):
    return (html.escape(str(s if s is not None else ""), quote=False)
            .replace("\t", "&#9;").replace("\r", "&#13;").replace("\n", "&#10;"))


def _t(v, tag):
    m = re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", v or "", re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def _company():
    from ..drinv import service
    return service.config().get("company", "")


def _qty(v):
    v = float(v or 0)
    return f"{v:.0f}" if v == int(v) else f"{v:g}"


# ------------------------------------------------------------------ 1. pull: the true last number
def pull_plan(days=PULL_DAYS):
    from ..drinv import dc
    d2 = date.today()
    return dc.plan(_company(), d2 - timedelta(days=days), d2)


def pull_save(text, d1, d2):
    from ..drinv import dc
    r = dc.save(text, d1, d2)
    try:
        from .masters import fill_descr
        fill_descr()
    except Exception:  # noqa: BLE001
        pass
    return r


# ------------------------------------------------------------------ 2. the template (one real DC from Tally)
LEDGER_FIX_KEY = "dc_tally_ledger_fix"


def _job_ledger():
    """The ledger the items of a DC are booked to when the learned format has none: the office's own
    'JOB WORK - OUTSIDE' (any Tally ledger named like it)."""
    try:
        r = one("SELECT name FROM gp_tally_ledgers WHERE UPPER(REPLACE(name,' ','')) LIKE 'JOBWORK%OUTSIDE%' "
                "ORDER BY LENGTH(name) LIMIT 1")
    except Exception:  # noqa: BLE001
        r = None
    return (r or {}).get("name") or "JOB WORK - OUTSIDE"


def template():
    t = dict(DEFAULT_TEMPLATE)
    saved = get_setting(TEMPLATE_KEY) or {}
    t.update(saved)
    if saved and not t.get("ledger"):
        # 18 Dec: DCs went to Tally without the item's ledger line (JOB WORK - OUTSIDE under the item), because the
        # format copied from Tally had none. Fill it in, and once mark the DCs already sent as changed so they
        # are sent again (Alter) with the ledger.
        t["ledger"] = _job_ledger()
        set_setting(TEMPLATE_KEY, dict(saved, ledger=t["ledger"]))
        if not get_setting(LEDGER_FIX_KEY):
            get_db().execute("UPDATE dc_notes SET tally_status='changed' WHERE tally_status='sent' AND status<>'cancelled'")
            get_db().commit()
            set_setting(LEDGER_FIX_KEY, dict(ledger=t["ledger"]))
            log("dc", "DC ledger fixed", f"items booked to {t['ledger']}; DCs already in Tally marked to send again")
    return t


TEMPLATE_DAYS = (3, 10, 30, 90)       # small first: a long period is too big to post to the website (4.5 MB)


def template_request(days=10):
    comp = f"<SVCURRENTCOMPANY>{_x(_company())}</SVCURRENTCOMPANY>" if _company() else ""
    d2 = date.today()
    d1 = d2 - timedelta(days=days)
    return f"""<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>
<ID>SDEWHubDCFull</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{comp}
<SVFROMDATE TYPE="Date">{d1.strftime('%d-%b-%Y')}</SVFROMDATE><SVTODATE TYPE="Date">{d2.strftime('%d-%b-%Y')}</SVTODATE>
</STATICVARIABLES><TDL><TDLMESSAGE><COLLECTION NAME="SDEWHubDCFull" ISMODIFY="No"><TYPE>Voucher</TYPE>
<NATIVEMETHOD>*</NATIVEMETHOD><FETCH>*, AllInventoryEntries.*, LedgerEntries.*, AllLedgerEntries.*, InvoiceOrderList.*</FETCH>
<FILTER>SDEWHubIsDCFull</FILTER></COLLECTION>
<SYSTEM TYPE="Formulae" NAME="SDEWHubIsDCFull">($VoucherTypeName = "Delivery Note" OR $$IsDelNote:$VoucherTypeName) AND NOT $IsCancelled</SYSTEM>
</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"""


def learn_template(text):
    """Tally's full Delivery Notes -> what the hub copies when it makes one. -> the template."""
    err = re.search(r"<LINEERROR>(.*?)</LINEERROR>", text or "", re.S)
    if err:
        raise ValueError("Tally: " + html.unescape(err.group(1)).strip())
    vs = []
    for m in re.finditer(r"<VOUCHER\b([^>]*)>(.*?)</VOUCHER>", text or "", re.S):
        attrs, v = m.group(1), m.group(2)
        if "<ALLINVENTORYENTRIES.LIST>" not in v:
            continue
        vs.append((_t(v, "DATE"), _t(v, "VOUCHERNUMBER"), attrs, v))
    if not vs:
        raise ValueError("Tally has no Delivery Note with items in the last 90 days to copy the format from")
    vs.sort(key=lambda x: (x[0], x[1]))
    ledgers, godowns, by_item = Counter(), Counter(), {}
    for _, _, _, v in vs:
        for b in re.findall(r"<ALLINVENTORYENTRIES\.LIST>(.*?)</ALLINVENTORYENTRIES\.LIST>", v, re.S):
            for led in re.findall(r"<ACCOUNTINGALLOCATIONS\.LIST\b[^>]*>.*?<LEDGERNAME>(.*?)</LEDGERNAME>", b, re.S):
                ledgers[html.unescape(led).strip()] += 1
            g = _t(b, "GODOWNNAME")
            if g:
                godowns[g] += 1
                by_item[_t(b, "STOCKITEMNAME")] = g
    vdate, vno, attrs, v = vs[-1]
    head = re.sub(r"<ALLINVENTORYENTRIES\.LIST>.*?</ALLINVENTORYENTRIES\.LIST>", "", v, flags=re.S)
    pname = _t(head, "PARTYLEDGERNAME")
    if not ledgers:
        # no item allocation in the sample: the voucher's own sales ledger (the non-party ledger entry) is the one
        for b in re.findall(r"<(?:ALL)?LEDGERENTRIES\.LIST\b[^>]*>(.*?)</(?:ALL)?LEDGERENTRIES\.LIST>", head, re.S):
            led = _t(b, "LEDGERNAME")
            if led and led != pname and "<ISPARTYLEDGER>Yes</ISPARTYLEDGER>" not in b:
                ledgers[led] += 1
    party_entry = any(_t(b, "LEDGERNAME") == pname or "<ISPARTYLEDGER>Yes</ISPARTYLEDGER>" in b for b in
                      re.findall(r"<(?:ALL)?LEDGERENTRIES\.LIST>(.*?)</(?:ALL)?LEDGERENTRIES\.LIST>", head, re.S))
    t = dict(vtype=_t(head, "VOUCHERTYPENAME") or "Delivery Note",
             objview=(re.search(r'OBJVIEW="([^"]+)"', attrs) or [None, "Invoice Voucher View"])[1],
             persisted=_t(head, "PERSISTEDVIEW") or "Invoice Voucher View",
             mode=_t(head, "VCHENTRYMODE") or "Item Invoice",
             party_entry=party_entry,
             ledger=ledgers.most_common(1)[0][0] if ledgers else "",
             godown=godowns.most_common(1)[0][0] if godowns else "",
             godowns=by_item, learned_from=f"DC {vno} of {vdate[:4]}-{vdate[4:6]}-{vdate[6:]}" if vdate else f"DC {vno}",
             vouchers=len(vs))
    set_setting(TEMPLATE_KEY, t)
    return t


# ------------------------------------------------------------------ 3. push: the hub's DC as a Tally Delivery Note
def _godown(item, t):
    r = one("SELECT godown FROM tally_dc_lines WHERE item=? AND godown<>'' ORDER BY rowid DESC LIMIT 1", (item,))
    return (r or {}).get("godown") or (t.get("godowns") or {}).get(item) or t.get("godown") or ""


def _udfs(d):
    from ..drinv.service import VOUCHER_UDF, _udf
    vals = dict(pieces=d.get("pieces"), packages=d.get("packages"), qty=d.get("total_nos"))
    return "".join(_udf(tag, desc, ix, vals[r]) for tag, desc, ix, r in VOUCHER_UDF
                   if r in vals and str(vals[r] or "").strip())


def voucher_xml(d, action="Create", t=None):
    t = t or template()
    vt, no, dt = t["vtype"], str(d["dc_no"]), d["dc_date"].replace("-", "")
    if action in ("Cancel", "Delete"):
        return (f'<VOUCHER DATE="{dt}" TAGNAME="Voucher Number" TAGVALUE="{_x(no)}" VCHTYPE="{_x(vt)}" '
                f'ACTION="{action}"><VOUCHERTYPENAME>{_x(vt)}</VOUCHERTYPENAME><VOUCHERNUMBER>{_x(no)}</VOUCHERNUMBER>'
                f'<DATE>{dt}</DATE>{"<NARRATION>" + _x(d.get("cancel_reason")) + "</NARRATION>" if action == "Cancel" and d.get("cancel_reason") else ""}'
                f'</VOUCHER>')
    lines = d["lines"]
    total = round(sum(float(ln.get("amount") or 0) for ln in lines), 2)
    party = d["party"]
    addr = [a.strip() for a in re.split(r"[\r\n]+", d.get("address") or "") if a.strip()]
    head = [("PARTYNAME", party), ("PARTYMAILINGNAME", party), ("BASICBASEPARTYNAME", party),
            ("STATENAME", d.get("state")), ("PLACEOFSUPPLY", d.get("state")), ("COUNTRYOFRESIDENCE", "India"),
            ("PARTYGSTIN", d.get("gstin")), ("CONSIGNEEGSTIN", d.get("gstin")), ("CONSIGNEEMAILINGNAME", party),
            ("CONSIGNEESTATENAME", d.get("state")), ("REFERENCE", d.get("reference")),
            ("BASICSHIPDOCUMENTNO", d.get("dispatch_doc")), ("BASICSHIPPEDBY", d.get("dispatched_through")),
            ("BASICFINALDESTINATION", d.get("destination")), ("BILLOFLADINGNO", d.get("lr_no")),
            ("BASICSHIPVESSELNO", d.get("vehicle_no")), ("BASICDUEDATEOFPYMT", d.get("mode_payment")),
            ("BASICORDERREF", d.get("other_ref")), ("NARRATION", d.get("note"))]
    out = [f"<{k}>{_x(v)}</{k}>" for k, v in head if str(v or "").strip()]
    if addr:
        out.append('<ADDRESS.LIST TYPE="String">' + "".join(f"<ADDRESS>{_x(a)}</ADDRESS>" for a in addr) + "</ADDRESS.LIST>")
        out.append('<BASICBUYERADDRESS.LIST TYPE="String">' +
                   "".join(f"<BASICBUYERADDRESS>{_x(a)}</BASICBUYERADDRESS>" for a in addr) + "</BASICBUYERADDRESS.LIST>")
    terms = [a.strip() for a in re.split(r"[\r\n]+", d.get("terms_delivery") or "") if a.strip()]
    if terms:
        out.append('<BASICORDERTERMS.LIST TYPE="String">' +
                   "".join(f"<BASICORDERTERMS>{_x(a)}</BASICORDERTERMS>" for a in terms) + "</BASICORDERTERMS.LIST>")
    order = ""
    if (d.get("buyer_order_no") or "").strip():
        od = (d.get("buyer_order_date") or "").replace("-", "")
        order = (f"<INVOICEORDERLIST.LIST>{f'<BASICORDERDATE>{od}</BASICORDERDATE>' if od else ''}"
                 f"<BASICPURCHASEORDERNO>{_x(d['buyer_order_no'])}</BASICPURCHASEORDERNO></INVOICEORDERLIST.LIST>")
    party_led = ""
    if t.get("party_entry"):
        party_led = (f"<LEDGERENTRIES.LIST><LEDGERNAME>{_x(party)}</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>"
                     f"<ISPARTYLEDGER>Yes</ISPARTYLEDGER><ISLASTDEEMEDPOSITIVE>Yes</ISLASTDEEMEDPOSITIVE>"
                     f"<AMOUNT>{-total:.2f}</AMOUNT></LEDGERENTRIES.LIST>\n")
    items = ""
    for ln in lines:
        unit = (ln.get("unit") or "").strip()
        q = f" {_qty(ln.get('qty'))} {unit}"
        rate = ln.get("rate")
        amt = float(ln.get("amount") or 0)
        rate_s = f"<RATE>{float(rate):.2f}/{_x(unit)}</RATE>" if rate not in (None, "") else ""
        gd = _godown(ln["item"], t)
        batch = (f"<BATCHALLOCATIONS.LIST>{f'<GODOWNNAME>{_x(gd)}</GODOWNNAME>' if gd else ''}"
                 f"<BATCHNAME>Primary Batch</BATCHNAME><AMOUNT>{amt:.2f}</AMOUNT>"
                 f"<ACTUALQTY>{q}</ACTUALQTY><BILLEDQTY>{q}</BILLEDQTY></BATCHALLOCATIONS.LIST>")
        acc = (f"<ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>{_x(t['ledger'])}</LEDGERNAME><ISDEEMEDPOSITIVE>No"
               f"</ISDEEMEDPOSITIVE><ISLASTDEEMEDPOSITIVE>No</ISLASTDEEMEDPOSITIVE><AMOUNT>{amt:.2f}</AMOUNT>"
               f"</ACCOUNTINGALLOCATIONS.LIST>") if t.get("ledger") else ""
        descr = (f'<BASICUSERDESCRIPTION.LIST TYPE="String"><BASICUSERDESCRIPTION>{_x(ln["descr"])}'
                 f"</BASICUSERDESCRIPTION></BASICUSERDESCRIPTION.LIST>") if (ln.get("descr") or "").strip() else ""
        items += (f"<ALLINVENTORYENTRIES.LIST>{descr}<STOCKITEMNAME>{_x(ln['item'])}</STOCKITEMNAME>"
                  f"<ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><ISLASTDEEMEDPOSITIVE>No</ISLASTDEEMEDPOSITIVE>"
                  f"{rate_s}<AMOUNT>{amt:.2f}</AMOUNT><ACTUALQTY>{q}</ACTUALQTY><BILLEDQTY>{q}</BILLEDQTY>\n"
                  f"{batch}{acc}</ALLINVENTORYENTRIES.LIST>\n")
    tag = f' DATE="{dt}" TAGNAME="Voucher Number" TAGVALUE="{_x(no)}"' if action == "Alter" else ""
    return f"""<VOUCHER VCHTYPE="{_x(vt)}" ACTION="{action}" OBJVIEW="{_x(t['objview'])}"{tag}>
<DATE>{dt}</DATE><EFFECTIVEDATE>{dt}</EFFECTIVEDATE>
<VOUCHERTYPENAME>{_x(vt)}</VOUCHERTYPENAME><VOUCHERNUMBER>{_x(no)}</VOUCHERNUMBER>
<PARTYLEDGERNAME>{_x(party)}</PARTYLEDGERNAME><BASICBUYERNAME>{_x(party)}</BASICBUYERNAME>
{''.join(out)}
<ISINVOICE>Yes</ISINVOICE><PERSISTEDVIEW>{_x(t['persisted'])}</PERSISTEDVIEW><VCHENTRYMODE>{_x(t['mode'])}</VCHENTRYMODE>
{order}{_udfs(d)}{party_led}{items}</VOUCHER>"""


def _envelope(body, report="Vouchers"):
    """Vouchers go in through Tally's "Vouchers" import report (as DR -> Invoice does); stock items through
    "All Masters". Sending a voucher through "All Masters" fails with "Report 'All Masters' could not be setup"."""
    comp = f"<SVCURRENTCOMPANY>{_x(_company())}</SVCURRENTCOMPANY>" if _company() else ""
    return (f"<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC>"
            f"<REPORTNAME>{report}</REPORTNAME><STATICVARIABLES>{comp}</STATICVARIABLES></REQUESTDESC><REQUESTDATA>"
            f'<TALLYMESSAGE xmlns:UDF="TallyUDF">\n{body}\n</TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>')


def _dc(dc_id):
    d = one("SELECT * FROM dc_notes WHERE id=?", (dc_id,))
    if not d:
        raise LookupError("DC not found")
    d["lines"] = json.loads(d.get("lines") or "[]")
    return d


def push_xml(dc_id, action=""):
    """-> dict(xml, action, template?) for the browser to post to Tally. need_template: read one real DC first."""
    d = _dc(dc_id)
    t = get_setting(TEMPLATE_KEY)
    if not t and not action == "Delete":
        return dict(need_template=True, requests=[dict(days=n, xml=template_request(n)) for n in TEMPLATE_DAYS])
    if not action:
        if d["status"] == "cancelled":
            action = "Cancel"
        else:
            action = "Alter" if d.get("tally_status") in ("sent", "changed") else "Create"
    if action in ("Create", "Alter"):
        missing = [ln["item"] for ln in d["lines"] if not ln.get("qty") or not ln.get("unit")]
        if missing:
            raise ValueError("Give the quantity and unit of " + ", ".join(missing))
    return dict(xml=_envelope(voucher_xml(d, action, template())), action=action, dc_no=d["dc_no"])


def items_xml(dc_id, names):
    """Stock items the DC uses that Tally doesn't have -> Tally masters to create (unit = the DC line's unit)."""
    d = _dc(dc_id)
    want = {n.strip() for n in names or [] if n and n.strip()}
    body = ""
    for ln in d["lines"]:
        if ln["item"] in want:
            want.discard(ln["item"])
            u = (ln.get("unit") or "NOS").strip()
            body += (f'<STOCKITEM NAME="{_x(ln["item"])}" ACTION="Create"><NAME.LIST><NAME>{_x(ln["item"])}</NAME>'
                     f"</NAME.LIST><BASEUNITS>{_x(u)}</BASEUNITS></STOCKITEM>\n")
    if not body:
        raise ValueError("None of these items is on the DC")
    return dict(xml=_envelope(body, "All Masters"))


def missing_items(msg):
    """Tally's 'Stock Item 'X' does not exist' -> [X]."""
    return list(dict.fromkeys(m.strip() for m in re.findall(r"Stock Item\s*'([^']+)'\s*does not exist", msg or "", re.I)))


def push_result(dc_id, action, text):
    """Tally's answer to a push -> the DC marked sent (or the error kept on it)."""
    def n(tag):
        m = re.search(rf"<{tag}>\s*(\d+)\s*</{tag}>", text or "")
        return int(m.group(1)) if m else 0
    d = _dc(dc_id)
    errs = [html.unescape(e).strip() for e in re.findall(r"<LINEERROR>(.*?)</LINEERROR>", text or "", re.S)]
    done = n("CREATED") + n("ALTERED") + n("DELETED") + n("CANCELLED") + n("COMBINED")
    con = get_db()
    from .service import _now, _user
    if done and not n("ERRORS") and not errs:
        status = {"Cancel": "cancelled", "Delete": "deleted"}.get(action, "sent")
        con.execute("UPDATE dc_notes SET tally_status=?, tally_msg=?, tally_at=?, tally_by=? WHERE id=?",
                    (status, "", _now(), _user(), dc_id))
        con.commit()
        log("dc", "DC sent to Tally", f"DC {d['dc_no']}: {action}")
        return dict(ok=True, status=status)
    msg = "; ".join(errs) or re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()[:300] or "Tally gave no answer"
    if action == "Alter" and re.search(r"does not exist|not found|could not find", msg, re.I):
        # altered in the hub but never reached Tally: send it as new
        con.execute("UPDATE dc_notes SET tally_status='', tally_msg=? WHERE id=?", (msg, dc_id))
        con.commit()
        return dict(ok=False, error=msg, retry="Create")
    con.execute("UPDATE dc_notes SET tally_status=CASE WHEN tally_status IN ('sent','changed') THEN tally_status "
                "ELSE 'error' END, tally_msg=? WHERE id=?", (msg, dc_id))
    con.commit()
    log("dc", "Tally refused DC", f"DC {d['dc_no']} ({action}): {msg}")
    return dict(ok=False, error=msg, missing_items=missing_items(msg))


def mark_changed(dc_id):
    """A DC already in Tally was changed in the hub: it must be sent again (Alter)."""
    get_db().execute("UPDATE dc_notes SET tally_status='changed' WHERE id=? AND tally_status='sent'", (dc_id,))
    get_db().commit()
