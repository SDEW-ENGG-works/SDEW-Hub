import json

from ..db import one, rows
from ..http import ApiError, Response, route
from ..services import engine, export
from ..services.defaults import load_settings


@route("POST", r"/api/bill/run")
def run(req):
    if not one("SELECT 1 x FROM sales_lines LIMIT 1"):
        raise ApiError("Upload the Tally Sales Register first.")
    if not one("SELECT 1 x FROM po_items LIMIT 1"):
        raise ApiError("Upload at least one PO first.")
    r = engine.run()
    from ...db import log
    t = r["summary"]["total"]
    log("supp", "bill calculated", f"{t['bill_lines']} lines, basic Rs {t['bill_value']:,.2f}")
    return r


def _run_id(req):
    rid = req.arg("run") or engine.latest_run_id()
    if not rid:
        raise ApiError("No bill yet - press Calculate bill.", 404)
    return int(rid)


@route("GET", r"/api/bill/lines")
def lines(req):
    rid = _run_id(req)
    where, args = ["run_id=?"], [rid]
    if req.arg("plant"):
        where.append("plant=?")
        args.append(req.arg("plant"))
    cat = req.arg("cat", "Bill")
    if cat == "not-bill":
        where.append("cat<>'Bill'")
    elif cat:
        where.append("cat=?")
        args.append(cat)
    if req.arg("q"):
        q = f"%{req.arg('q').strip()}%"
        where.append("(voucher LIKE ? OR part LIKE ? OR descr LIKE ? OR grn_no LIKE ? OR po_no LIKE ? OR reason LIKE ?)")
        args += [q] * 6
    w = " AND ".join(where)
    total = one(f"SELECT COUNT(*) n, ROUND(SUM(value),2) v, SUM(qty) q FROM run_lines WHERE {w}", args)
    limit = min(int(req.arg("limit", "200") or 200), 1000)
    offset = int(req.arg("offset", "0") or 0)
    data = rows(f"SELECT * FROM run_lines WHERE {w} ORDER BY plant, part, inv_date, voucher LIMIT ? OFFSET ?",
                args + [limit, offset])
    reasons = rows(f"SELECT cat, reason, COUNT(*) n, ROUND(SUM(value),2) v FROM run_lines WHERE {w} "
                   "GROUP BY cat, reason ORDER BY n DESC LIMIT 300", args) if cat != "Bill" else []
    return dict(total=total["n"], value=total["v"] or 0, qty=total["q"] or 0, lines=data, reasons=reasons)


@route("GET", r"/api/bill/runs")
def runs(req):
    out = rows("SELECT id, created_at, summary FROM bill_runs ORDER BY id DESC LIMIT 20")
    for r in out:
        r["summary"] = json.loads(r["summary"])["total"]
    return out


@route("GET", r"/api/bill/export")
def export_xlsx(req):
    rid = _run_id(req)
    run = one("SELECT params, created_at FROM bill_runs WHERE id=?", (rid,))
    params = json.loads(run["params"])
    body = export.build(rid, params.get("diff_basis", "po"))
    name = f"SDEW_Supplementary_Bill_{run['created_at'][:10]}.xlsx"
    return Response(body, 200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    {"Content-Disposition": f'attachment; filename="{name}"'})


@route("GET", r"/api/bill/export-pending")
def export_pending_xlsx(req):
    rid = _run_id(req)
    run = one("SELECT created_at FROM bill_runs WHERE id=?", (rid,))
    body = export.build_pending(rid)
    name = f"SDEW_GRIN_Pending_List_{run['created_at'][:10]}.xlsx"
    return Response(body, 200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    {"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------------------------------------------------------- already billed / new register
def _user():
    try:
        from ...db import CURRENT_USER
        return CURRENT_USER.get() or ""
    except Exception:  # noqa: BLE001
        return ""


@route("POST", r"/api/bill/mark")
def mark_billed(req):
    """{ref, bill_date, plants?: [...]} -> the Bill lines of the latest calculation (or ?run=) are recorded as sent
    to TAFE; later calculations put them under "Already billed" and don't bill them again."""
    from datetime import datetime
    from ...db import get_db, log
    b = req.json or {}
    rid = _run_id(req)
    ref = str(b.get("ref") or "").strip()
    if not ref:
        raise ApiError("Give the bill number / reference")
    if one("SELECT 1 x FROM supp_billed WHERE ref=? LIMIT 1", (ref,)):
        raise ApiError(f"Bill {ref} is already marked - undo it first to mark it again")
    where, args = ["run_id=?", "cat='Bill'"], [rid]
    plants = [p for p in (b.get("plants") or []) if p]
    if plants:
        where.append(f"plant IN ({','.join('?' * len(plants))})")
        args += plants
    ls = rows(f"SELECT voucher, src_part, part, seq, plant, value FROM run_lines WHERE {' AND '.join(where)}", args)
    if not ls:
        raise ApiError("No bill lines to mark - calculate the bill first")
    if any(x["seq"] is None for x in ls):
        raise ApiError("This calculation is from before Mark as billed existed - press Calculate bill once, then mark")
    now = datetime.now().isoformat(timespec="seconds")
    con = get_db()
    con.executemany("INSERT OR REPLACE INTO supp_billed(voucher, part, seq, plant, ref, bill_date, run_id, value, "
                    "marked_by, marked_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    [(x["voucher"], x["src_part"] or x["part"], x["seq"], x["plant"], ref, b.get("bill_date") or now[:10],
                      rid, x["value"], _user(), now) for x in ls])
    con.commit()
    value = round(sum(x["value"] or 0 for x in ls), 2)
    log("supp", "bill marked as sent", f"{ref}: {len(ls)} lines, basic Rs {value:,.2f}")
    return dict(ref=ref, lines=len(ls), value=value)


@route("GET", r"/api/bill/marked")
def marked(req):
    return rows("SELECT ref, MIN(bill_date) bill_date, COUNT(*) lines, ROUND(SUM(value),2) value, "
                "GROUP_CONCAT(DISTINCT plant) plants, MIN(marked_at) marked_at, MIN(marked_by) marked_by "
                "FROM supp_billed GROUP BY ref ORDER BY marked_at DESC")


@route("POST", r"/api/bill/unmark")
def unmark(req):
    from ...db import get_db, log
    ref = str((req.json or {}).get("ref") or "").strip()
    con = get_db()
    n = con.execute("DELETE FROM supp_billed WHERE ref=?", (ref,)).rowcount
    con.commit()
    log("supp", "bill unmarked", f"{ref}: {n} lines")
    return dict(ref=ref, lines=n)


@route("POST", r"/api/bill/new-register")
def new_register(req):
    """Start a new bill: the old Sales Register (and GRN sheet) is cleared so the new one can be uploaded, and the
    PO master (TAFE Channel PO Details, refreshed 8 am / 9 pm) is published into the POs the bill reads.
    Already-billed lines, POs, GRINs and Settings are kept."""
    from ...db import get_db, log
    from ...masters import po_master
    con = get_db()
    n_sales = one("SELECT COUNT(*) n FROM sales_lines")["n"]
    con.execute("DELETE FROM sales_lines")
    con.execute("DELETE FROM grn_sheet")
    con.commit()
    try:
        pub = po_master.publish()
    except Exception as e:  # noqa: BLE001
        pub = dict(error=str(e))
    m = one("SELECT COUNT(*) n, MAX(fetched_at) at FROM m_po") or {}
    log("supp", "new register", f"{n_sales} old sales lines cleared; PO master published {pub}")
    return dict(cleared=n_sales, published=pub, master_pos=m.get("n") or 0, master_fetched=m.get("at"))
