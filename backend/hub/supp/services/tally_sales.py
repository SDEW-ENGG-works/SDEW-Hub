"""TAFE invoices pulled from Tally -> sales_lines, so the Sales Register no longer has to be uploaded by hand.

sales_lines was filled only by the Tally 'Sales Register' Excel upload (Supplementary Bill > Uploads), so it
stopped at the last upload (08/10/2026 on 16 Dec 2026) while Tally was pulled up to the day before. Now every
Tally pull (GRIN > Sources, PC or website bridge) also writes its TAFE invoices here, marked file_id = -1:
  - an invoice already there from an uploaded Sales Register is left as it is (the upload has HSN, GST, due date);
  - Tally's own rows are replaced on every pull, so an altered or cancelled invoice is corrected;
  - HSN and GST % come from the latest uploaded line of the same part (Tally's invoice lines do not carry them).
"""
from .norm import part_key

FROM_TALLY = -1


def _descr(item):
    item = (item or "").strip()
    for sep in (" - ", "- ", "-"):
        if sep in item:
            return item.split(sep, 1)[1].strip()
    return item


def sync(invoices, parties=None):
    """invoices: the TAFE invoices just stored (inv_no, inv_date, party, cancelled, lines). -> lines written."""
    from ..db import get_db, rows
    invs = [i for i in invoices if i.get("inv_no") and (not parties or i.get("party") in parties)]
    if not invs:
        return 0
    con = get_db()
    nos = sorted({i["inv_no"] for i in invs})
    uploaded = set()
    for k in range(0, len(nos), 300):
        part = tuple(nos[k:k + 300])
        q = ",".join("?" * len(part))
        uploaded |= {r["voucher"] for r in rows(f"SELECT DISTINCT voucher FROM sales_lines WHERE voucher IN ({q}) "
                                                 f"AND COALESCE(file_id,0)<>{FROM_TALLY}", part)}
        con.execute(f"DELETE FROM sales_lines WHERE file_id={FROM_TALLY} AND voucher IN ({q})", part)
    todo = [i for i in invs if i["inv_no"] not in uploaded and not i.get("cancelled")]
    parts = sorted({part_key(l.get("part") or (l.get("item_name") or "").split("-", 1)[0]) for i in todo
                    for l in i.get("lines") or []} - {""})
    tax = {}
    for k in range(0, len(parts), 300):
        part = tuple(parts[k:k + 300])
        for r in rows(f"SELECT part, hsn, gst, inv_date FROM sales_lines WHERE part IN ({','.join('?' * len(part))}) "
                      f"AND COALESCE(file_id,0)<>{FROM_TALLY} AND COALESCE(hsn,'')<>'' ORDER BY inv_date", part):
            tax[r["part"]] = (r["hsn"], r["gst"])          # the latest one wins
    n = 0
    for i in todo:
        seqs = {}
        for l in i.get("lines") or []:
            p = part_key(l.get("part") or (l.get("item_name") or "").split("-", 1)[0])
            seqs[p] = seqs.get(p, -1) + 1
            hsn, gst = tax.get(p, ("", None))
            con.execute("INSERT OR REPLACE INTO sales_lines VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (i["inv_no"], p, seqs[p], i.get("inv_date"), i.get("party") or "",
                         l.get("order_no") or i.get("order_no") or "", None, l.get("item_name") or "",
                         _descr(l.get("item_name")), hsn, gst, l.get("qty") or 0, l.get("rate") or 0, FROM_TALLY))
            n += 1
    con.commit()
    return n


def backfill(parties):
    """Every TAFE invoice already pulled from Tally (gp_tally_invoices) dated after the last uploaded Sales
    Register line -> sales_lines. For data pulled before this existed (16 Dec 2026); later pulls do it themselves."""
    from ..db import rows
    last = (rows(f"SELECT MAX(inv_date) d FROM sales_lines WHERE COALESCE(file_id,0)<>{FROM_TALLY}") or [{}])[0].get("d") or ""
    ps = sorted(parties or ())
    if not ps:
        return dict(lines=0, since=last)
    invs = {r["inv_key"]: dict(r, lines=[]) for r in rows(
        f"SELECT inv_key, inv_no, inv_date, party, order_no, cancelled FROM gp_tally_invoices WHERE inv_date>? "
        f"AND party IN ({','.join('?' * len(ps))})", (last,) + tuple(ps))}
    from ...grin.services.tally import sales_order_keys
    for k in sales_order_keys():           # Sales Orders stored as invoices by older pulls: not sales
        invs.pop(k, None)
    keys = list(invs)
    for k in range(0, len(keys), 300):
        part = tuple(keys[k:k + 300])
        for r in rows(f"SELECT inv_key, seq, part, item_name, qty, rate, order_no FROM gp_tally_lines "
                      f"WHERE inv_key IN ({','.join('?' * len(part))}) ORDER BY inv_key, seq", part):
            invs[r["inv_key"]]["lines"].append(r)
    return dict(lines=sync(list(invs.values()), set(ps)), invoices=len(invs), since=last)
