"""Fixtures: TAFE fixture / tooling orders, from PO to the last rupee received.

How SDEW is paid for a fixture (confirmed by Abhinav, Dec 2026):
  1 PO received                  TAFE's capital / development PO (PO master, 2010... series)
  2 Advance bill raised          50 % of the PO value (+ GST): proforma from here, tax invoice from Tally
  3 Advance received             TAFE Channel payments (Payment details), or typed here
  4 Fixture made / trial done    note, photos, trial report
  5 TAFE approved                TAFE Channel: the fixture GRINed on the PO / the invoice in the GRIN register / paid
  6 MD approved                  the MD approves (or rejects) on the MD approval page
  7 Balance bill raised          only after the MD approves; the advance is adjusted
  8 Balance received             the order is closed

The hub keeps only what TAFE Channel and Tally can't tell it (made / trial, MD approval, proformas, documents,
money received outside TAFE Channel). Everything else is read live: PO lines and GRINed quantity (m_po_lines),
Tally invoices for the PO's fixtures (gp_tally_invoices / gp_tally_lines), GRIN register (gp_register) and
TAFE payments (gp_pay_lines).
"""
import base64
import html
import json
import re
from datetime import date, datetime

from ..db import get_db, log, one, rows

ADV_PCT = 50.0
GST_PCT = 18.0
TOL = 0.99                       # received >= 99 % counts as received (TAFE deducts TDS 0.1 %, rounding)
SERIES = ("2010",)
BOOKS_FROM = "2026-04-01"        # Tally invoices / TAFE payments in the hub start here               # TAFE PO numbers for capital goods / tooling / development charges
MAX_FILE = 4 * 1024 * 1024
STEPS = ["PO received", "Advance bill raised", "Advance received", "Fixture made / trial done", "TAFE approved",
         "MD approved", "Balance bill raised", "Balance received"]
FILE_KINDS = {"trial": "Trial report / photos", "tafe": "TAFE approval", "po": "PO / drawing", "other": "Other"}


def _user():
    try:
        from ..db import CURRENT_USER
        return CURRENT_USER.get() or ""
    except Exception:  # noqa: BLE001
        return ""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _f(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _fy(d):
    y, m = int(d[:4]), int(d[5:7])
    s = y if m >= 4 else y - 1
    return f"{s % 100:02d}-{(s + 1) % 100:02d}"


# ------------------------------------------------------------------ the register
def sync():
    """New fixture POs from the PO master come in by themselves. -> how many were added."""
    have = {r["po_no"] for r in rows("SELECT po_no FROM fx_orders")}
    added = 0
    q = " OR ".join("po_no LIKE ?" for _ in SERIES)
    for p in rows(f"SELECT po_no, plant, po_date FROM m_po WHERE {q}", tuple(s + "%" for s in SERIES)):
        if p["po_no"] in have:
            continue
        get_db().execute("INSERT INTO fx_orders(po_no, adv_pct, gst_pct, source, created_at) VALUES(?,?,?,?,?)",
                         (p["po_no"], ADV_PCT, GST_PCT, "PO master", _now()))
        added += 1
    if added:
        get_db().commit()
    return added


def add(po_no):
    po_no = re.sub(r"\D", "", po_no or "")
    if not po_no:
        raise ValueError("Give the PO number")
    if one("SELECT po_no FROM fx_orders WHERE po_no=?", (po_no,)):
        get_db().execute("UPDATE fx_orders SET hidden=0 WHERE po_no=?", (po_no,))
    else:
        if not one("SELECT po_no FROM m_po WHERE po_no=?", (po_no,)):
            raise ValueError(f"PO {po_no} is not in the PO master (Masters > Refresh brings new POs from TAFE Channel)")
        get_db().execute("INSERT INTO fx_orders(po_no, adv_pct, gst_pct, source, created_at, created_by) "
                         "VALUES(?,?,?,?,?,?)", (po_no, ADV_PCT, GST_PCT, "added", _now(), _user()))
    get_db().commit()
    log("fixtures", "Fixture PO added", po_no)
    return order(po_no)


def _lines(po_no):
    return rows("SELECT line_no, part, descr, uom, rate, total_qty, value, delivered_qty, currency "
                "FROM m_po_lines WHERE po_no=? ORDER BY line_no", (po_no,))


def _invoices(po_no, parts):
    """Tally tax invoices for this PO: by the order number on the invoice, or by the PO's fixture codes."""
    found = {}
    for r in rows("SELECT * FROM gp_tally_invoices WHERE order_no=? AND cancelled=0", (po_no,)):
        found[r["inv_key"]] = r
    parts = [p for p in parts if p]
    for i in range(0, len(parts), 200):
        part = parts[i:i + 200]
        for r in rows(f"SELECT DISTINCT i.* FROM gp_tally_lines l JOIN gp_tally_invoices i ON i.inv_key=l.inv_key "
                      f"WHERE i.cancelled=0 AND l.part IN ({','.join('?' * len(part))})", tuple(part)):
            found.setdefault(r["inv_key"], r)
    out = []
    for k, r in found.items():
        ls = rows("SELECT part, item_name, qty, rate, amount FROM gp_tally_lines WHERE inv_key=? ORDER BY seq", (k,))
        mine = [x for x in ls if x["part"] in parts] if r["order_no"] != po_no else ls
        basic = sum(x["amount"] or 0 for x in ls) or 0
        share = (sum(x["amount"] or 0 for x in mine) / basic) if basic else 1.0
        pay = rows("SELECT pv, pv_date, doc_type, debit, credit FROM gp_pay_lines WHERE inv_key=?", (k,))
        reg = one("SELECT pv, pv_date FROM gp_register WHERE inv_key=?", (k,))
        paid = sum((p["credit"] or 0) - (p["debit"] or 0) for p in pay)
        pv = next((p["pv"] for p in pay if p["pv"]), "") or (reg or {}).get("pv") or ""
        pv_date = next((p["pv_date"] for p in pay if p["pv_date"]), "") or (reg or {}).get("pv_date") or ""
        if not paid and pv:
            paid = r["amount"] or 0            # paid as per the GRIN register (no line in Payment details)
        out.append(dict(inv_key=k, inv_no=r["inv_no"], inv_date=r["inv_date"], party=r["party"],
                        amount=round((r["amount"] or 0) * share, 2), basic=round(basic * share, 2),
                        full_amount=r["amount"], share=round(share, 4), lines=mine,
                        grin=bool(reg), pv=pv, pv_date=pv_date, paid=round(paid * share, 2)))
    return sorted(out, key=lambda x: (x["inv_date"] or "", x["inv_no"]))


def _money(o, lines, invs):
    basic = round(sum(ln["value"] or 0 for ln in lines), 2) or (o.get("basic_override") or 0)
    if o.get("basic_override"):
        basic = o["basic_override"]
    gst = round(basic * (o["gst_pct"] or 0) / 100, 2)
    total = round(basic + gst, 2)
    adv = round(total * (o["adv_pct"] or 0) / 100, 2)
    hand = rows("SELECT * FROM fx_receipts WHERE po_no=? ORDER BY rdate", (o["po_no"],))
    billed = round(sum(i["amount"] for i in invs), 2)
    recd_tafe = round(sum(i["paid"] for i in invs), 2)
    recd_hand = round(sum(r["amount"] or 0 for r in hand), 2)
    recd = round(recd_tafe + recd_hand, 2)
    return dict(basic=basic, gst=gst, total=total, advance=adv, balance=round(total - adv, 2), billed=billed,
                received=recd, received_tafe=recd_tafe, received_hand=recd_hand,
                to_bill=round(max(total - billed, 0), 2), outstanding=round(max(billed - recd, 0), 2),
                to_receive=round(max(total - recd, 0), 2)), hand


def _steps(o, m, lines, invs, pfs, files):
    """-> [dict(name, done, when, how)] for the 8 steps."""
    total, adv = m["total"], m["advance"]
    grn = bool(lines) and all((ln["delivered_qty"] or 0) >= (ln["total_qty"] or 0) > 0 for ln in lines)
    some_grn = any((ln["delivered_qty"] or 0) > 0 for ln in lines)
    first_inv = invs[0] if invs else None
    adv_pf = next((p for p in pfs if p["kind"] == "advance" and p["status"] != "cancelled"), None)
    bal_pf = next((p for p in pfs if p["kind"] == "balance" and p["status"] != "cancelled"), None)
    closed = total > 0 and m["received"] >= total * TOL
    s = []
    s.append(dict(done=True, when=(one("SELECT po_date FROM m_po WHERE po_no=?", (o["po_no"],)) or {}).get("po_date"),
                  how="PO master"))
    s.append(dict(done=bool(first_inv or adv_pf or o.get("adv_bill_no")),
                  when=(first_inv or {}).get("inv_date") or (adv_pf or {}).get("doc_date") or o.get("adv_bill_date"),
                  how=(f"Tally invoice {first_inv['inv_no']}" if first_inv else
                       f"Proforma {adv_pf['doc_no']}" if adv_pf else
                       f"Bill {o['adv_bill_no']}" if o.get("adv_bill_no") else "")))
    adv_paid = m["received"] >= min(adv, m["billed"] or adv) * TOL and m["received"] > 0
    pay_when = next((i["pv_date"] for i in invs if i["pv_date"]), "")
    s.append(dict(done=adv_paid, when=pay_when or "", how="TAFE Channel payment" if m["received_tafe"] else
                  ("entered here" if m["received_hand"] else "")))
    trial = [f for f in files if f["kind"] == "trial"]
    tafe_ok = grn or any(i["grin"] or i["pv"] for i in invs) or bool(o.get("tafe_ok_at"))
    made = bool(o.get("made_on")) or bool(trial) or tafe_ok
    s.append(dict(done=made, when=o.get("made_on") or (trial[0]["uploaded_at"][:10] if trial else ""),
                  how=o.get("made_note") or (f"{len(trial)} trial file(s)" if trial else
                                              "TAFE approved" if tafe_ok else "")))
    how = ("all fixtures GRINed on the PO" if grn else
           "invoice GRINed by TAFE" if any(i["grin"] for i in invs) else
           "invoice paid by TAFE" if any(i["pv"] for i in invs) else
           f"marked by {o.get('tafe_ok_by')}" if o.get("tafe_ok_at") else
           "part GRINed on the PO" if some_grn else "")
    s.append(dict(done=tafe_ok, when=o.get("tafe_ok_at", "") or "", how=how, partly=some_grn and not tafe_ok))
    md = o.get("md_status") or ""
    s.append(dict(done=md == "approved" or (closed and not md), when=o.get("md_at") or "",
                  how=(f"{md} by {o.get('md_by') or '-'}" + (f": {o['md_remark']}" if o.get("md_remark") else "")) if md
                  else ("closed before the hub tracked it" if closed else ""), rejected=md == "rejected"))
    bal_billed = total > 0 and m["billed"] >= total * TOL
    s.append(dict(done=bal_billed or bool(bal_pf and bal_pf.get("tally_inv")),
                  when=(invs[-1]["inv_date"] if bal_billed and invs else (bal_pf or {}).get("doc_date") or ""),
                  how=(f"Tally invoice {invs[-1]['inv_no']}" if bal_billed and invs else
                       f"Proforma {bal_pf['doc_no']}" if bal_pf else "")))
    s.append(dict(done=closed, when=pay_when if closed else "", how="fully received" if closed else ""))
    if o.get("settled_at"):                       # settled by hand (e.g. billed / paid before the hub's records)
        for x in s:
            if not x["done"]:
                x.update(done=True, how=f"settled by {o.get('settled_by') or '-'}: {o.get('settled_note') or ''}".strip(": "))
    for i, x in enumerate(s):
        x["name"] = STEPS[i]
        x["no"] = i + 1
    return s


def _stage(steps):
    for x in steps:
        if not x["done"]:
            return x["no"]
    return 9


STAGE_LABEL = {1: "New", 2: "Advance to bill", 3: "Advance to receive", 4: "Fixture in making",
               5: "Awaiting TAFE approval", 6: "Awaiting MD approval", 7: "Balance to bill", 8: "Balance to receive",
               9: "Closed"}


def _build(o, full=False):
    po = o["po_no"]
    lines = _lines(po)
    invs = _invoices(po, [ln["part"] for ln in lines])
    m, hand = _money(o, lines, invs)
    pfs = rows("SELECT * FROM fx_bills WHERE po_no=? ORDER BY id", (po,))
    files = rows("SELECT id, kind, name, mime, size, uploaded_by, uploaded_at, note FROM fx_files WHERE po_no=? "
                 "ORDER BY id", (po,))
    steps = _steps(o, m, lines, invs, pfs, files)
    stage = _stage(steps)
    old_po = (not invs and lines and all((ln["delivered_qty"] or 0) >= (ln["total_qty"] or 0) > 0 for ln in lines)
              and (one("SELECT po_date FROM m_po WHERE po_no=?", (po,)) or {}).get("po_date", "9") < BOOKS_FROM)
    if (o.get("md_status") or "") == "rejected" and stage == 6:
        label = "MD rejected"
    elif old_po and stage < 9:
        label = "Check: billed before Apr 2026?"
    else:
        label = STAGE_LABEL[stage]
    head = one("SELECT plant, po_date, valid_till FROM m_po WHERE po_no=?", (po,)) or {}
    pl = one("SELECT name FROM m_plants WHERE code=?", (head.get("plant") or "",)) or {}
    title = o.get("title") or (lines[0]["descr"] if lines else "")
    if len(lines) > 1 and not o.get("title"):
        title += f" + {len(lines) - 1} more"
    r = dict(o, plant=head.get("plant") or "", plant_name=pl.get("name") or "", po_date=head.get("po_date") or "",
             title=title, title_set=o.get("title") or "", fixtures=len(lines), money=m, steps=steps, stage=stage, stage_label=label,
             can_balance=(o.get("md_status") == "approved"), old_po=bool(old_po),
             since=next((x["when"] for x in reversed(steps) if x["done"] and x.get("when")), "") or "")
    if full:
        r.update(lines=lines, invoices=invs, receipts=hand, proformas=pfs, files=files, kinds=FILE_KINDS)
    return r


def listing(q=""):
    sync()
    out = []
    like = (q or "").strip().lower()
    for o in rows("SELECT * FROM fx_orders WHERE COALESCE(hidden,0)=0 ORDER BY po_no DESC"):
        r = _build(o)
        if like and like not in f"{r['po_no']} {r['title']} {r['plant_name']}".lower():
            continue
        out.append(r)
    tot = lambda k: round(sum(x["money"][k] for x in out), 2)  # noqa: E731
    counts = {}
    for x in out:
        counts[x["stage_label"]] = counts.get(x["stage_label"], 0) + 1
    hidden = (one("SELECT COUNT(*) n FROM fx_orders WHERE hidden=1") or {}).get("n") or 0
    return dict(orders=out, counts=counts, hidden=hidden,
                summary=dict(orders=len(out), value=tot("total"), billed=tot("billed"), received=tot("received"),
                             outstanding=tot("outstanding"), to_bill=tot("to_bill"),
                             md_waiting=sum(1 for x in out if x["stage"] == 6)))


def order(po_no):
    o = one("SELECT * FROM fx_orders WHERE po_no=?", (po_no,))
    if not o:
        raise LookupError(f"PO {po_no} is not in Fixtures")
    return _build(o, full=True)


# ------------------------------------------------------------------ changes
EDITABLE = ("title", "adv_pct", "gst_pct", "made_on", "made_note", "note", "basic_override", "hidden",
            "adv_bill_no", "adv_bill_date")


def update(po_no, b):
    order(po_no)
    sets, vals = [], []
    for k in EDITABLE:
        if k in b:
            v = b[k]
            if k in ("adv_pct", "gst_pct", "basic_override"):
                v = _f(v)
                if k == "adv_pct" and v is not None and not 0 <= v <= 100:
                    raise ValueError("Advance % must be 0 to 100")
            elif k == "hidden":
                v = 1 if v else 0
            else:
                v = str(v or "").strip()
            sets.append(f"{k}=?")
            vals.append(v)
    if not sets:
        return order(po_no)
    get_db().execute(f"UPDATE fx_orders SET {', '.join(sets)}, updated_by=?, updated_at=? WHERE po_no=?",
                     vals + [_user(), _now(), po_no])
    get_db().commit()
    log("fixtures", "Fixture PO changed", f"{po_no}: {', '.join(k for k in EDITABLE if k in b)}")
    return order(po_no)


def settle(po_no, note="", on=True):
    """Close an order by hand: billed and paid outside what the hub can see (before Apr 2026, other route ...)."""
    order(po_no)
    if on and not (note or "").strip():
        raise ValueError("Give a note: how it was billed / paid")
    get_db().execute("UPDATE fx_orders SET settled_at=?, settled_by=?, settled_note=? WHERE po_no=?",
                     (_now() if on else None, _user() if on else None, (note or "").strip() if on else None, po_no))
    get_db().commit()
    log("fixtures", "Fixture PO settled" if on else "Settled mark removed", f"{po_no}" + (f": {note}" if note else ""))
    return order(po_no)


def tafe_ok(po_no, on=True):
    """TAFE approved by mail / phone before it shows on TAFE Channel."""
    order(po_no)
    get_db().execute("UPDATE fx_orders SET tafe_ok_at=?, tafe_ok_by=? WHERE po_no=?",
                     (date.today().isoformat() if on else None, _user() if on else None, po_no))
    get_db().commit()
    log("fixtures", "TAFE approval marked" if on else "TAFE approval mark removed", po_no)
    return order(po_no)


def md_decide(po_no, decision, remark=""):
    if decision not in ("approved", "rejected", ""):
        raise ValueError("Approve or reject")
    o = order(po_no)
    if decision == "rejected" and not (remark or "").strip():
        raise ValueError("Give a remark: why it is rejected")
    if decision == "approved" and not o["steps"][4]["done"]:
        raise ValueError("TAFE has not approved this fixture yet")
    get_db().execute("UPDATE fx_orders SET md_status=?, md_by=?, md_at=?, md_remark=? WHERE po_no=?",
                     (decision or None, _user() if decision else None, _now() if decision else None,
                      (remark or "").strip() or None, po_no))
    get_db().commit()
    log("fixtures", f"MD {decision or 'decision undone'}", f"{po_no}" + (f": {remark}" if remark else ""))
    return order(po_no)


def md_list():
    """What waits for the MD: TAFE approved, not yet approved by the MD (rejected ones stay to be looked at again)."""
    sync()
    out = [_build(o, full=True) for o in rows("SELECT * FROM fx_orders WHERE COALESCE(hidden,0)=0 ORDER BY po_no")]
    waiting = [x for x in out if x["stage"] == 6]
    done = sorted([x for x in out if x.get("md_at")], key=lambda x: x["md_at"], reverse=True)[:30]
    for x in waiting + done:
        for k in ("invoices",):
            x[k] = [dict(i, lines=None) for i in x[k]]
    return dict(waiting=waiting, decided=done)


def add_receipt(po_no, b):
    order(po_no)
    amt = _f(b.get("amount"))
    if not amt:
        raise ValueError("Give the amount received")
    d = (b.get("rdate") or date.today().isoformat())[:10]
    get_db().execute("INSERT INTO fx_receipts(po_no, rdate, amount, ref, note, created_by, created_at) "
                     "VALUES(?,?,?,?,?,?,?)", (po_no, d, amt, (b.get("ref") or "").strip(), (b.get("note") or "").strip(),
                                               _user(), _now()))
    get_db().commit()
    log("fixtures", "Money received entered", f"{po_no}: Rs {amt:,.2f}")
    return order(po_no)


def del_receipt(rid):
    r = one("SELECT * FROM fx_receipts WHERE id=?", (rid,))
    if not r:
        raise LookupError("Not found")
    get_db().execute("DELETE FROM fx_receipts WHERE id=?", (rid,))
    get_db().commit()
    log("fixtures", "Money received removed", f"{r['po_no']}: Rs {r['amount']:,.2f}")
    return order(r["po_no"])


# ------------------------------------------------------------------ documents
def add_file(po_no, b):
    order(po_no)
    name = (b.get("name") or "file").strip()[:200]
    data = b.get("data") or ""
    if "," in data[:100] and data.startswith("data:"):
        data = data.split(",", 1)[1]
    raw = base64.b64decode(data or "")
    if not raw:
        raise ValueError("Empty file")
    if len(raw) > MAX_FILE:
        raise ValueError(f"File is over {MAX_FILE // (1024 * 1024)} MB: make it smaller (photos: send a smaller size)")
    kind = b.get("kind") if b.get("kind") in FILE_KINDS else "other"
    get_db().execute("INSERT INTO fx_files(po_no, kind, name, mime, size, data, note, uploaded_by, uploaded_at) "
                     "VALUES(?,?,?,?,?,?,?,?,?)", (po_no, kind, name, (b.get("mime") or "")[:100], len(raw),
                                                   base64.b64encode(raw).decode(), (b.get("note") or "").strip(),
                                                   _user(), _now()))
    get_db().commit()
    log("fixtures", "Document added", f"{po_no}: {FILE_KINDS[kind]} {name}")
    return order(po_no)


def get_file(fid):
    r = one("SELECT * FROM fx_files WHERE id=?", (fid,))
    if not r:
        raise LookupError("Not found")
    return r["name"], r["mime"] or "application/octet-stream", base64.b64decode(r["data"] or "")


def del_file(fid):
    r = one("SELECT po_no, name FROM fx_files WHERE id=?", (fid,))
    if not r:
        raise LookupError("Not found")
    get_db().execute("DELETE FROM fx_files WHERE id=?", (fid,))
    get_db().commit()
    log("fixtures", "Document removed", f"{r['po_no']}: {r['name']}")
    return order(r["po_no"])


# ------------------------------------------------------------------ proforma bills (advance / balance)
def _next_doc(d):
    fy = _fy(d)
    n = (one("SELECT MAX(seq) n FROM fx_bills WHERE fy=?", (fy,)) or {}).get("n") or 0
    return fy, n + 1, f"FX/PI/{fy}/{n + 1:03d}"


def make_bill(po_no, kind, b):
    """A proforma for the advance (adv % of the PO) or the balance (PO total less the advance). -> the order."""
    o = order(po_no)
    if kind not in ("advance", "balance"):
        raise ValueError("Advance or balance")
    live = [p for p in o["proformas"] if p["status"] != "cancelled"]
    if any(p["kind"] == kind for p in live):
        raise ValueError(f"There is already a {kind} proforma for PO {po_no}: cancel it first to make a new one")
    m = o["money"]
    if kind == "balance" and not o["can_balance"]:
        raise ValueError("The balance can be billed only after the MD approves")
    pct = o["adv_pct"] or 0
    if kind == "advance":
        basic = round(m["basic"] * pct / 100, 2)
        less = 0.0
    else:
        basic = round(m["basic"] - m["basic"] * pct / 100, 2) if not m["billed"] else round(
            m["basic"] - m["billed"] / (1 + (o["gst_pct"] or 0) / 100), 2)
        less = round(m["basic"] - basic, 2)
    gst = round(basic * (o["gst_pct"] or 0) / 100, 2)
    total = round(basic + gst)
    d = (b.get("doc_date") or date.today().isoformat())[:10]
    fy, seq, no = _next_doc(d)
    get_db().execute("INSERT INTO fx_bills(po_no, kind, fy, seq, doc_no, doc_date, pct, basic, less_advance, gst, "
                     "total, note, status, created_by, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'live',?,?)",
                     (po_no, kind, fy, seq, no, d, pct, basic, less, gst, total, (b.get("note") or "").strip(),
                      _user(), _now()))
    get_db().commit()
    log("fixtures", f"{kind.title()} proforma made", f"{no} for PO {po_no}: Rs {total:,.2f}")
    return order(po_no)


def bill_tally(bid, inv_no):
    """The Tally tax invoice made for this proforma."""
    p = one("SELECT * FROM fx_bills WHERE id=?", (bid,))
    if not p:
        raise LookupError("Not found")
    get_db().execute("UPDATE fx_bills SET tally_inv=? WHERE id=?", ((inv_no or "").strip() or None, bid))
    get_db().commit()
    return order(p["po_no"])


def cancel_bill(bid):
    p = one("SELECT * FROM fx_bills WHERE id=?", (bid,))
    if not p:
        raise LookupError("Not found")
    get_db().execute("UPDATE fx_bills SET status='cancelled' WHERE id=?", (bid,))
    get_db().commit()
    log("fixtures", "Proforma cancelled", f"{p['doc_no']} (PO {p['po_no']})")
    return order(p["po_no"])


def bill_html(bid):
    from ..dc.service import words
    p = one("SELECT * FROM fx_bills WHERE id=?", (bid,))
    if not p:
        raise LookupError("Not found")
    o = order(p["po_no"])
    e = lambda s: html.escape(str(s or ""))  # noqa: E731
    mny = lambda v: f"{(v or 0):,.2f}"  # noqa: E731
    dd = lambda iso: f"{iso[8:10]}-{iso[5:7]}-{iso[:4]}" if iso and len(iso) >= 10 else (iso or "")  # noqa: E731
    pct = p["pct"] or 0
    rows_html = "".join(
        f"<tr><td class='c'>{i}</td><td><b>{e(ln['part'])}</b><div class='ds'>{e(ln['descr'])}</div></td>"
        f"<td class='r'>{ln['total_qty'] or 0:g} {e(ln['uom'] or '')}</td><td class='r'>{mny(ln['rate'])}</td>"
        f"<td class='r'>{mny(ln['value'])}</td></tr>" for i, ln in enumerate(o["lines"], 1))
    m = o["money"]
    if p["kind"] == "advance":
        calc = (f"<tr><td colspan='4' class='r'>PO value (basic)</td><td class='r'>{mny(m['basic'])}</td></tr>"
                f"<tr><td colspan='4' class='r'><b>Advance {pct:g} % of PO value</b></td><td class='r'><b>{mny(p['basic'])}</b></td></tr>")
        title = f"ADVANCE {pct:g} % AGAINST PO {e(o['po_no'])}"
    else:
        calc = (f"<tr><td colspan='4' class='r'>PO value (basic)</td><td class='r'>{mny(m['basic'])}</td></tr>"
                f"<tr><td colspan='4' class='r'>Less: advance already billed</td><td class='r'>- {mny(p['less_advance'])}</td></tr>"
                f"<tr><td colspan='4' class='r'><b>Balance</b></td><td class='r'><b>{mny(p['basic'])}</b></td></tr>")
        title = f"BALANCE AGAINST PO {e(o['po_no'])} (ADVANCE ADJUSTED)"
    half = round(p["gst"] / 2, 2)
    gst_rows = (f"<tr><td colspan='4' class='r'>CGST {o['gst_pct'] / 2:g} %</td><td class='r'>{mny(half)}</td></tr>"
                f"<tr><td colspan='4' class='r'>SGST {o['gst_pct'] / 2:g} %</td><td class='r'>{mny(p['gst'] - half)}</td></tr>")
    ro = round(p["total"] - (p["basic"] + p["gst"]), 2)
    ro_row = f"<tr><td colspan='4' class='r'>Round off</td><td class='r'>{mny(ro)}</td></tr>" if abs(ro) >= 0.005 else ""
    cx = "<div class='cx'>CANCELLED</div>" if p["status"] == "cancelled" else ""
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(p['doc_no'])} - PO {e(o['po_no'])}</title>
<style>@page {{ size: A4; margin: 12mm; }} body {{ font-family: Arial, sans-serif; font-size: 11px; color: #000; margin: 0; background: #e5e7eb; }}
.page {{ width: 186mm; min-height: 260mm; margin: 12px auto; background: #fff; padding: 8mm; position: relative; }}
h1 {{ text-align: center; font-size: 15px; margin: 0 0 6px; }} table {{ border-collapse: collapse; width: 100%; }}
td, th {{ border: 1px solid #000; padding: 3px 5px; vertical-align: top; }} th {{ background: #f1f5f9; }}
.r {{ text-align: right; }} .c {{ text-align: center; }} .ds {{ font-size: 10px; }} .co {{ display: flex; gap: 10px; }}
.co img {{ height: 46px; }} .note {{ margin-top: 8px; font-size: 10px; }} .bar {{ text-align: center; padding: 8px; }}
.cx {{ position: absolute; top: 40%; left: 20%; font-size: 60px; color: rgba(220,38,38,.25); transform: rotate(-20deg); font-weight: bold; }}
@media print {{ body {{ background: #fff; }} .page {{ margin: 0; width: auto; min-height: 0; }} .bar {{ display: none; }} }}</style></head><body>
<div class="bar"><button onclick="window.print()">Print</button></div><div class="page">{cx}
<h1>PROFORMA INVOICE</h1>
<table><tr><td style="width:55%" rowspan="2"><div class="co"><img src="/dc/assets/dc-logo.png" alt="">
<div><b>SRI DURGA ENGINEERING WORKS</b><br>NO : 156, 6TH STREET, SIDCO INDUSTRIAL ESTATE<br>NORTH PHASE, PATTRAVAKKAM, AMBATTUR,<br>
Chennai, Tamil Nadu, 600098<br>GSTIN/UIN: 33AMCPP7725P1ZJ<br>E-Mail : vm_sde@yahoo.com</div></div></td>
<td>Proforma No.<br><b>{e(p['doc_no'])}</b></td><td>Dated<br><b>{dd(p['doc_date'])}</b></td></tr>
<tr><td>Buyer's PO No.<br><b>{e(o['po_no'])}</b></td><td>PO Date<br><b>{dd(o['po_date'])}</b></td></tr>
<tr><td colspan="3">Buyer<br><b>TRACTORS AND FARM EQUIPMENT LIMITED</b><br>{e(o['plant_name'])} (plant {e(o['plant'])})</td></tr></table>
<p style="margin:8px 0 4px"><b>{title}</b></p>
<table><tr><th style="width:5%">Sl</th><th>Fixture</th><th style="width:12%">Qty</th><th style="width:14%">Rate</th><th style="width:16%">PO value</th></tr>
{rows_html}{calc}{gst_rows}{ro_row}
<tr><td colspan="4" class="r"><b>Total</b></td><td class="r"><b>Rs {mny(p['total'])}</b></td></tr></table>
<p><b>Amount (in words):</b> {e(words(p['total']))}</p>
{f"<p>{e(p['note'])}</p>" if p.get('note') else ''}
<p class="note">This is a proforma invoice, not a tax invoice. The tax invoice follows from our accounts on payment / as agreed.</p>
<table style="margin-top:30px;border:none"><tr><td style="border:none"></td><td style="border:none;text-align:right">
for SRI DURGA ENGINEERING WORKS<br><br><br>Authorised Signatory</td></tr></table></div></body></html>"""
