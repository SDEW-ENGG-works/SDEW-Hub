"""BOM lines SDEW asked to leave out of the hub (Dinesh, 18-Dec-2026).

BREATHER under main part 1812P03001: in the BOM Excel (BILL OF MATERIALS MASTER LIST (2026-2027).xlsx, sheet Masters)
it is row 311, child name BREATHER in C311 with no child part number, raw material or length, so the hub listed it
as "raw material not given". Only that line goes: the BOM reader names such a line "BREATHER for 1812P03001", so
other BREATHER lines (another main part, or ones with a part number or raw material, such as "ASSY BREATHER PIPE")
are not touched.

The line is dropped every time the BOM is saved (seed file or an upload on BOM & data), so a later BOM Excel that
still has row 311 does not bring it back; a line already in the database is deleted once at start.
"""
from . import files as F

# main part, child name as written; matched only when the line has no part number and no raw material
REMOVED = [
    ("1812P03001", "BREATHER"),
]


def _key(s):
    return " ".join(str(s or "").upper().split())


def _hit(main, code, name, rm_written):
    if rm_written and str(rm_written).strip():
        return False
    for m, n in REMOVED:
        if F.norm(main) == F.norm(m) and _key(name) == n and _key(code) in ("", f"{n} FOR {_key(m)}"):
            return True
    return False


def is_removed(ln):
    """For a BOM line as the reader gives it (main_part_no, code, name, rm_written)."""
    return _hit(ln.get("main_part_no"), ln.get("code"), ln.get("name"), ln.get("rm_written"))


def apply(con, log=None):
    """Deletes such lines already in st_bom. Returns how many went."""
    rows = [dict(r) for r in con.execute(
        "SELECT id, main, code, name, rm_written FROM st_bom WHERE main IN (%s)" % ",".join("?" * len(REMOVED)),
        tuple(m for m, _ in REMOVED)).fetchall()]
    gone = [r for r in rows if _hit(r["main"], r["code"], r["name"], r["rm_written"])]
    for r in gone:
        con.execute("DELETE FROM st_bom WHERE id=?", (r["id"],))
    if gone:
        if log:
            log("stores", "BOM line removed", "; ".join(f"{r['main']} / {r['name']} (no part number, no raw material)"
                                                         for r in gone), commit=False)
        con.commit()
    return len(gone)
