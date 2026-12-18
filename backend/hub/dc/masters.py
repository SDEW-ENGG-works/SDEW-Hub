"""DC item master: the items (parts / job items) a DC can carry, kept in the hub so DCs don't depend on Tally.

Each item has the party it usually goes to (blank = any party), its unit, rate, HSN and a description. While the
master is empty the DC item search falls back to the items on past DCs (Tally and hub). "Fill from past DCs" copies
those in once; after that the master is the list - add, change, delete or import (Excel / CSV) here.
A DC saved with an item that isn't in the master adds it, so a new part typed on a DC is kept.
"""
import base64
import csv
import io
import json
import re
from datetime import datetime

from ..db import get_db, get_setting, log, one, rows, set_setting

COLS = ("item", "party", "unit", "rate", "hsn", "descr")
# header words in an imported sheet -> our column
HEAD_WORDS = {
    "item": ("item", "part", "stock item", "description of goods", "name", "material"),
    "party": ("party", "job worker", "supplier", "vendor", "customer"),
    "unit": ("unit", "uom", "units"),
    "rate": ("rate", "price"),
    "hsn": ("hsn", "sac", "hsn/sac"),
    "descr": ("descr", "description", "remarks", "note"),
}


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _user():
    try:
        from ..db import CURRENT_USER
        return CURRENT_USER.get() or ""
    except Exception:  # noqa: BLE001
        return ""


def _num(v):
    if v is None or str(v).strip() == "":
        return None
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def count():
    r = one("SELECT COUNT(*) AS n FROM dc_items")
    return (r or {}).get("n") or 0


AUTOFILL_KEY = "dc_items_autofilled"


def listing():
    # first open of an empty master: copy in the items already used on past DCs (Tally + hub) by itself, once
    # (the flag stops a master the office emptied on purpose from refilling)
    if not count() and not get_setting(AUTOFILL_KEY):
        try:
            r = from_history()
            set_setting(AUTOFILL_KEY, dict(at=_now(), added=r["added"]))
        except Exception:  # noqa: BLE001
            pass
    used = {}
    for r in rows("SELECT l.item, MAX(d.vdate) AS last, COUNT(*) AS n FROM tally_dc_lines l "
                  "JOIN tally_dc d ON d.vkey=l.vkey GROUP BY l.item"):
        used[r["item"]] = dict(last=r["last"] or "", n=r["n"])
    for d in rows("SELECT dc_date, lines FROM dc_notes WHERE status<>'cancelled'"):
        for ln in json.loads(d["lines"] or "[]"):
            u = used.setdefault(ln.get("item") or "", dict(last="", n=0))
            u["n"] += 1
            u["last"] = max(u["last"], d["dc_date"] or "")
    out = []
    for r in rows("SELECT * FROM dc_items ORDER BY item"):
        u = used.get(r["item"], {})
        out.append(dict(r, last=u.get("last", ""), uses=u.get("n", 0)))
    return dict(items=out, parties=[r["name"] for r in rows(
        "SELECT DISTINCT party AS name FROM tally_dc WHERE party<>'' UNION SELECT name FROM dc_parties ORDER BY 1")])


def _clean(b):
    d = {k: str(b.get(k) or "").strip() for k in COLS}
    d["item"] = re.sub(r"[\r\n\t]+", " ", d["item"]).strip()     # spaces kept: Tally's stock item names have them
    d["unit"] = d["unit"].upper()
    d["rate"] = _num(b.get("rate"))
    if not d["item"]:
        raise ValueError("Give the item name")
    return d


def save(b, item_id=None):
    d = _clean(b)
    con = get_db()
    dup = one("SELECT id FROM dc_items WHERE UPPER(item)=UPPER(?)", (d["item"],))
    if dup and dup["id"] != item_id:
        raise ValueError(f"'{d['item']}' is already in the master")
    if item_id:
        old = one("SELECT * FROM dc_items WHERE id=?", (item_id,))
        if not old:
            raise LookupError("Item not found")
        con.execute("UPDATE dc_items SET item=?, party=?, unit=?, rate=?, hsn=?, descr=?, updated_by=?, updated_at=? "
                    "WHERE id=?", [d[k] for k in COLS] + [_user(), _now(), item_id])
        what = "changed"
    else:
        item_id = con.execute("INSERT INTO dc_items(item, party, unit, rate, hsn, descr, source, updated_by, updated_at) "
                              "VALUES(?,?,?,?,?,?,'hub',?,?)", [d[k] for k in COLS] + [_user(), _now()]).lastrowid
        what = "added"
    con.commit()
    log("dc", f"Item {what}", d["item"])
    return one("SELECT * FROM dc_items WHERE id=?", (item_id,))


def delete(ids):
    ids = [int(i) for i in (ids if isinstance(ids, list) else [ids])]
    if not ids:
        return dict(deleted=0)
    con = get_db()
    names = [r["item"] for r in rows(f"SELECT item FROM dc_items WHERE id IN ({','.join('?' * len(ids))})", ids)]
    con.execute(f"DELETE FROM dc_items WHERE id IN ({','.join('?' * len(ids))})", ids)
    con.commit()
    log("dc", "Items deleted", ", ".join(names)[:500])
    return dict(deleted=len(names))


def _upsert(con, d, source, overwrite=True):
    """-> 'added' / 'updated' / 'same'. Blank cells in an import don't wipe what the master has."""
    old = one("SELECT * FROM dc_items WHERE UPPER(item)=UPPER(?)", (d["item"],))
    if not old:
        con.execute("INSERT INTO dc_items(item, party, unit, rate, hsn, descr, source, updated_by, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)", [d.get(k) for k in COLS] + [source, _user(), _now()])
        return "added"
    if not overwrite:
        if d.get("descr") and not old["descr"]:      # a description read from Tally later: fill the empty one
            con.execute("UPDATE dc_items SET descr=? WHERE id=?", (d["descr"], old["id"]))
            return "updated"
        return "same"
    new = {k: (d.get(k) if d.get(k) not in (None, "") else old[k]) for k in COLS if k != "item"}
    if all(new[k] == old[k] for k in new):
        return "same"
    con.execute("UPDATE dc_items SET party=?, unit=?, rate=?, hsn=?, descr=?, updated_by=?, updated_at=? WHERE id=?",
                [new["party"], new["unit"], new["rate"], new["hsn"], new["descr"], _user(), _now(), old["id"]])
    return "updated"


def from_history():
    """Copy every item used on a past DC (Tally or hub) that the master doesn't have, with its last party, unit
    and rate. Items already in the master are left as they are."""
    last = {}
    for r in rows("SELECT l.item, l.unit, l.rate, l.descr, d.vdate AS at, d.party FROM tally_dc_lines l "
                  "JOIN tally_dc d ON d.vkey=l.vkey WHERE COALESCE(d.cancelled,0)=0 ORDER BY d.vdate"):
        if r["item"]:
            last[r["item"]] = dict(item=r["item"], party=r["party"] or "", unit=(r["unit"] or "").upper(),
                                   rate=r["rate"], hsn="", descr=r.get("descr") or "")
    for d in rows("SELECT dc_date, party, lines FROM dc_notes WHERE status<>'cancelled' ORDER BY dc_date"):
        for ln in json.loads(d["lines"] or "[]"):
            if ln.get("item"):
                last[ln["item"]] = dict(item=ln["item"], party=d["party"] or "", unit=ln.get("unit") or "",
                                                rate=ln.get("rate"), hsn=ln.get("hsn") or "", descr=ln.get("descr") or "")
    con = get_db()
    n = sum(1 for d in last.values() if _upsert(con, d, "history", overwrite=False) == "added")
    con.commit()
    log("dc", "Items filled from past DCs", f"{n} added")
    return dict(added=n, seen=len(last))


def fill_descr():
    """Master items with no description get the one they last had on a Tally DC (the 2nd line under the item)."""
    con = get_db()
    con.execute("UPDATE dc_items SET descr=(SELECT l.descr FROM tally_dc_lines l JOIN tally_dc d ON d.vkey=l.vkey "
                "WHERE l.item=dc_items.item AND COALESCE(l.descr,'')<>'' ORDER BY d.vdate DESC LIMIT 1) "
                "WHERE COALESCE(descr,'')='' AND EXISTS(SELECT 1 FROM tally_dc_lines l WHERE l.item=dc_items.item "
                "AND COALESCE(l.descr,'')<>'')")
    con.commit()


def _table(name, data):
    low = name.lower()
    if low.endswith(".csv") or low.endswith(".txt"):
        text = data.decode("utf-8-sig", errors="replace")
        return list(csv.reader(io.StringIO(text)))
    if low.endswith(".xls"):
        import xlrd
        sh = xlrd.open_workbook(file_contents=data).sheet_by_index(0)
        return [sh.row_values(i) for i in range(sh.nrows)]
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
    return [list(r) for r in ws.iter_rows(values_only=True)]


def _header(row):
    cols = {}
    for j, c in enumerate(row):
        t = re.sub(r"[^a-z/ ]", "", str(c or "").strip().lower()).strip()
        for k, words in HEAD_WORDS.items():
            if k not in cols and any(t == w or t.startswith(w) for w in words):
                cols[k] = j
                break
    return cols if "item" in cols else None


def import_file(name, b64):
    """An Excel / CSV sheet with a header row naming at least the item column (Item / Part / Stock item ...);
    Party, Unit, Rate, HSN, Description are optional. Items are matched by name: new ones added, known ones
    updated where the sheet has a value."""
    data = base64.b64decode(b64 or "")
    if not data:
        raise ValueError("The file is empty")
    try:
        tab = _table(name or "", data)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Could not read {name}: {e}")
    cols, start = None, 0
    for i, r in enumerate(tab[:30]):
        cols = _header(r)
        if cols:
            start = i + 1
            break
    if not cols:
        raise ValueError("No header row with an Item / Part column in the first 30 rows")
    con = get_db()
    res = dict(added=0, updated=0, same=0, skipped=0)
    for r in tab[start:]:
        g = lambda k: (r[cols[k]] if k in cols and cols[k] < len(r) else "")  # noqa: E731
        item = str(g("item") or "").strip()
        if not item:
            res["skipped"] += 1
            continue
        hsn = g("hsn")
        if isinstance(hsn, float) and hsn.is_integer():
            hsn = int(hsn)
        d = dict(item=re.sub(r"\s+", " ", item), party=str(g("party") or "").strip(),
                 unit=str(g("unit") or "").strip().upper(), rate=_num(g("rate")), hsn=str(hsn or "").strip(),
                 descr=str(g("descr") or "").strip())
        res[_upsert(con, d, "import")] += 1
    con.commit()
    log("dc", "Items imported", f"{name}: {res}")
    return res


def export_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Item", "Party", "Unit", "Rate", "HSN", "Description"])
    for r in rows("SELECT * FROM dc_items ORDER BY item"):
        w.writerow([r["item"], r["party"] or "", r["unit"] or "", "" if r["rate"] is None else r["rate"],
                    r["hsn"] or "", r["descr"] or ""])
    return out.getvalue()


def search(words, party_name, limit):
    cond = " AND ".join(["UPPER(item) LIKE ?"] * len(words))
    found = []
    for r in rows(f"SELECT * FROM dc_items WHERE {cond}", tuple(f"%{w}%" for w in words)):
        mine = bool(party_name) and (r["party"] or "") == party_name
        found.append(dict(item=r["item"], unit=r["unit"] or "", rate=r["rate"], descr=r["descr"] or "",
                          hsn=r["hsn"] or "", n=0, mine=mine, last=""))
    found.sort(key=lambda x: (not x["mine"], x["item"]))
    found = found[:limit]
    need = [x["item"] for x in found if not x["descr"]]
    if need:   # no description in the master: the one the item last had on a Tally DC (e.g. "Each pipe 6 mtrs")
        try:
            got = {}
            for r in rows(f"SELECT l.item, l.descr FROM tally_dc_lines l JOIN tally_dc d ON d.vkey=l.vkey WHERE l.item IN "
                          f"({','.join('?' * len(need))}) AND COALESCE(l.descr,'')<>'' ORDER BY d.vdate", tuple(need)):
                got[r["item"]] = r["descr"]
            for x in found:
                x["descr"] = x["descr"] or got.get(x["item"], "")
        except Exception:  # noqa: BLE001
            pass
    return found


def remember(lines, party_name):
    """Items on a saved DC that the master doesn't have yet are added (only once the master is in use)."""
    if not count():
        return
    con = get_db()
    for ln in lines:
        if ln.get("item"):
            _upsert(con, dict(item=ln["item"], party=party_name or "", unit=ln.get("unit") or "", rate=ln.get("rate"),
                              hsn=ln.get("hsn") or "", descr=ln.get("descr") or ""), "dc", overwrite=False)
