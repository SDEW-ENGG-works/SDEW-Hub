"""Cut lengths SDEW filled in for BOM lines the hub listed as "cut length needed" (the Excel sheet of missing cutting
lengths, filled and approved by Dinesh on 18-Dec-2026).

Each length is written once onto its BOM line, exactly as if it had been typed in Stores > Schedule report >
Needs input: the line is marked edited, so loading the BOM again keeps it, and a later change on the screen wins
(an entry is never applied twice). The BOM's own pipe size is left as it is: for the two spool-valve pipes the sheet
gives the OD as "15.88 or 16" (15.88 x 2 or 16 x 2 CDS), so the hub keeps whichever size the BOM names.
If the BOM is not loaded yet (or has no such line), the entry waits and is applied once it is.
"""
import json
from datetime import datetime

from . import files as F

# assembly, child part, name, cut length mm, note (OD x thickness as on the approved sheet)
APPROVED = [
    ("1826A03101", "1826C08601", "Pipe", 168.0, "tolerance +/-1 mm; 15 x 2 CDS"),
    ("3226A09401", "3226C18401", "Oil pipe", 464.0, "12 x 1.5 CDS"),
    ("1827A03201", "1827C05301", "Delivery pipe - spool valve", 1457.0, "15.88 x 2 or 16 x 2 CDS"),
    ("1886A01801", "1886C02801", "Pipe - spool valve return line", 748.0, "15.88 x 2 or 16 x 2 CDS"),
]
KEY = "stores.approved_cuts"          # settings: {child part: what was done} so nothing is applied twice


def apply(con, log=None):
    """Writes each approved length not applied yet onto its BOM line(s). Returns [(child, old, new, lines)]."""
    r = con.execute("SELECT value FROM settings WHERE key=?", (KEY,)).fetchone()
    try:
        done = json.loads(r[0]) if r and r[0] else {}
    except (TypeError, ValueError):
        done = {}
    todo = [a for a in APPROVED if a[1] not in done]
    if not todo:
        return []
    bom = [dict(x) for x in con.execute("SELECT id, main, code, cut_mm FROM st_bom WHERE code IS NOT NULL").fetchall()]
    out = []
    for main, code, name, cut, note in todo:
        hits = [b for b in bom if F.norm(b["main"]) == F.norm(main) and F.norm(b["code"]) == F.norm(code)]
        if not hits:
            continue                       # BOM not loaded yet / no such line: try again next time
        old = sorted({b["cut_mm"] for b in hits if b["cut_mm"]})
        for b in hits:
            con.execute("UPDATE st_bom SET cut_mm=?, edited=1 WHERE id=?", (cut, b["id"]))
        done[code] = dict(main=main, cut_mm=cut, old=old or None, lines=len(hits),
                          at=datetime.now().isoformat(timespec="seconds"))
        out.append((code, old, cut, len(hits)))
        if log:
            log("stores", "Approved cut length", f"{main} / {code} {name}: {cut:g} mm ({note})"
                + (f"; was {', '.join(f'{o:g}' for o in old)} mm" if old else ""), commit=False)
    if out:
        con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (KEY, json.dumps(done)))
        con.commit()
    return out
