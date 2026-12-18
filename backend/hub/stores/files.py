"""Reading SDEW's files for the Stores app: BOM 2026-27, the DBR child-parts sheet, CUTTING_DETAILS and the
TAFE schedule. Each child part's raw material (size, cut length, kg per piece) is read from the grade and finish
length columns; steel at 7.85 g/cc: tube kg/m = 0.02466 x t x (OD - t), round 0.0061654 x d2, hex 0.0068 x A/F2,
square / flat 0.00785 x a x b. (Same rules as Ore's TAFE schedule requirement.)
"""
import io
import re
from collections import defaultdict
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

from openpyxl import load_workbook

DEFAULT_LENGTH_MM = {"tube": 6000.0, "round": 3100.0, "hex": 3100.0, "square": 3100.0, "flat": 3100.0}


# SDEW's standard sheet: 1250 mm x 2500 mm, weight of one sheet by thickness (SDEW's table, 16 Dec 2026)
SHEET_SIZE = "1250 x 2500 mm"
SHEET_KG = {1.5: 37, 2: 49, 3: 74, 4: 98, 5: 123, 6: 147, 8: 197, 10: 245, 12: 295, 16: 392.5}


def sheet_kg(thickness) -> Optional[float]:
    """Weight of one 1250 x 2500 sheet: SDEW's table, else worked out at 7.85 g/cc."""
    if not thickness:
        return None
    t = float(thickness)
    return SHEET_KG.get(t) or round(1.25 * 2.5 * t * 7.85, 1)


def sheet_thickness(name) -> Optional[float]:
    m = re.search(r"(\d+(?:\.\d+)?)\s*mm", name or "")
    return float(m.group(1)) if m else None


LONG_STOCK = ("tube", "round", "hex", "square", "flat")


KIND_LABEL = {"tube": "Tube / pipe", "round": "Round bar", "hex": "Hex bar", "square": "Square bar",
              "flat": "Flat / block", "plate": "Sheet / plate"}


# Production > Parts to buy > Raw material to buy: one tile per group (Dinesh, 18-Dec-2026)
RM_GROUPS = ("CDS", "ERW", "CDW", "Pipes", "Hex", "Sheet", "Round bar", "MS")


def rm_group(kind, *names) -> str:
    """The tile a raw material goes in. Tubes by the spec in their name (CDS / ERW / CDW; a tube with none of them,
    or HR, is Pipes); hex bars Hex; sheets / plates Sheet; round bars Round bar; everything else (square bar,
    flat / block, anything not recognised) MS."""
    words = set(re.findall(r"[A-Z]+", " ".join(n or "" for n in names).upper()))
    if kind == "tube":
        for g in ("CDS", "ERW", "CDW"):
            if g in words:
                return g
        return "Pipes"
    return {"hex": "Hex", "plate": "Sheet", "round": "Round bar"}.get(kind, "MS")


ALIASES = {"3427A01402": ["3247A01402"]}


def norm(t) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(t if t is not None else "").upper())


def txt(t) -> str:
    if isinstance(t, float) and t.is_integer():
        t = int(t)
    return re.sub(r"\s+", " ", str(t if t is not None else "")).strip()


def _num(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip() if v is not None else ""
    if re.fullmatch(r"-?\d{1,3}(,\d{2,3})+(\.\d+)?", t):   # 1,200 or 1,20,000 typed as text
        t = t.replace(",", "")
    try:
        return float(t)
    except (TypeError, ValueError):
        return None


def cut_length(v) -> Optional[float]:
    """mm per piece: 310, 'Length 310 mm', '17+5' (22), '478+3', 'L=28.5 (32)' (32), '319-+3'."""
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) if v > 0 else None
    s = txt(v).upper()
    if not s or "BOUGHT" in s or re.search(r"\bOFF\b|\d\s*OFF", s):   # '2 off' in the length column is a count
        return None
    m = re.search(r"\((\d+(?:\.\d+)?)\)", s)
    if m:
        return float(m.group(1))
    s = s.replace("LENGTH", "").replace("MM", "").replace("L=", "").replace("-+", "+")
    parts = re.findall(r"\d+(?:\.\d+)?", s)
    if not parts:
        return None
    total = sum(float(p) for p in parts[:2]) if "+" in s else float(parts[0])
    return total if total > 0 else None


def multiplier(*texts) -> int:
    """'2 OFF', '5 OFF' in the name or grade: that many per main part."""
    for t in texts:
        u = re.sub(r"(\d)\s+0FF\b", r"\1 OFF", txt(t).upper())     # 'BOSS - 2 0ff' (zero for O)
        m = re.search(r"(\d+)\s*-?\s*OFF", u)
        if m and int(m.group(1)) > 0:
            return int(m.group(1))
    return 1


def material(grade) -> Tuple[str, Optional[str], Optional[float]]:
    """(kind, name, kg per metre) of the raw material the grade column describes. Steel at 7.85 g/cc."""
    g = txt(grade).upper().replace("Ø", " DIA ").replace("∅", " DIA ")
    g = re.sub(r"(?<=\d)\s*[X×]\s*(?=\d)", " X ", g)
    g = re.sub(r"\s+", " ", g).strip()
    if not g:
        return ("unknown", None, None)
    if "BOUGHT" in g or re.fullmatch(r"\d+\s*OFF", g):
        return ("bought", None, None)
    if re.fullmatch(r"\d{4}[A-Z]\d{5}", norm(g)):
        return ("part", "Made from part " + g, None)
    m = re.search(r"(\d+(?:\.\d+)?)\s*X\s*(\d+(?:\.\d+)?)\s*SQUARE", g)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        return ("square", f"Square bar {a:g} x {b:g}", 0.00785 * a * b)
    spec = " ".join(w for w in ["CDW", "CDS", "ERW", "HR", "EN1A", "EN3A", "EN3B", "EN8D", "IS2062", "E250",
                                "EN 1A", "EN 3A", "EN 3B", "EN 8D"] if w in g)
    for a, b in (("EN 1A", "EN1A"), ("EN 3A", "EN3A"), ("EN 3B", "EN3B"), ("EN 8D", "EN8D")):
        spec = spec.replace(a, b)
    spec = " ".join(dict.fromkeys(spec.split()))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:MM)?\s*(?:OD)?\s*X\s*(\d+(?:\.\d+)?)", g)
    if m and (not re.search(r"\d+\s*X\s*\d+\s*X", g[:m.end() + 6]) or "OD" in g):
        d, t = float(m.group(1)), float(m.group(2))
        if t < d / 2:
            kind = next((w for w in ("CDW", "CDS", "ERW", "HR") if w in g), "")
            return ("tube", f"Tube {d:g} x {t:g} {kind}".strip(), 0.02466 * t * (d - t))
    m = re.search(r"(?:A/F|HEX)\s*-?\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*HEX", g)
    if m:
        af = float(m.group(1) or m.group(2))
        return ("hex", f"Hex A/F {af:g} {spec}".strip(), 0.0068 * af * af)
    m = re.search(r"DIA\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*MM\s*ROUND|^(\d+(?:\.\d+)?)\s*MM\s*EN|"
                  r"EN\s*\d[A-Z]?\s*(\d+(?:\.\d+)?)\s*MM", g)
    if m:
        d = float(next(x for x in m.groups() if x))
        return ("round", f"Round bar Ø{d:g} {spec}".strip(), 0.0061654 * d * d)
    if re.match(r"IS\s*2062", g):
        m = re.search(r"(\d+(?:\.\d+)?)\s*MM", g)
        if m:
            return ("plate", f"Sheet/plate {float(m.group(1)):g} mm IS2062", None)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*X\s*(\d+(?:\.\d+)?)", g)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        return ("flat", f"Flat/block {a:g} x {b:g}", 0.00785 * a * b)
    m = re.search(r"^(\d+(?:\.\d+)?)\s*(?:MM)?", g)
    if m and ("IS2062" in g or "IS 2062" in g or "MM" in g or g.replace(".", "").isdigit() or "THICK" in g):
        t = float(m.group(1))
        return ("plate", f"Sheet/plate {t:g} mm {'IS2062' if ('IS2062' in g or 'IS 2062' in g) else ''}".strip(), None)
    return ("unknown", None, None)


_HEADS = {
    "main": ("ASSYPARTNO", "ASSEMBLYPARTNO", "MAINPARTNO", "PARTNO"),
    "main_name": ("ASSYPARTNAME", "ASSEMBLYPARTNAME", "MAINPARTNAME"),
    "child": ("CHILDPARTNO",),
    "child_name": ("CHILDPARTNAME",),
    "supplier": ("SUPPLYERNAME", "SUPPLIERNAME", "SUPPLIER", "SUPPLYER"),
    "grade": ("GRADE", "RAWMATERIAL", "MATERIAL"),
    "length": ("FINISHLENGTHINMM", "FINISHLENGTH", "CUTLENGTH", "LENGTH"),
    "kg": ("NORMSINPUTWEIGHT", "KGPC", "KGPERPIECE", "KGPERPC", "INPUTWEIGHT"),
}


def _table(content: bytes, filename: str) -> Tuple[str, List[Dict]]:
    """The sheet of the file that lists main part / child part / grade, as rows of fields. Kind: BOM or SHEET."""
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise ValueError(f"{filename}: could not read the file (Excel or CSV)") from None
    best = None
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        for i, r in enumerate(rows[:8]):
            heads = [norm(c) for c in r]
            cols = {}
            for f, names in _HEADS.items():
                for n in names:
                    if n in heads:
                        cols[f] = heads.index(n)
                        break
            if "main" not in cols or "grade" not in cols or not ({"child", "child_name"} & set(cols)):
                continue
            if "kg" not in cols and "length" in cols:   # the child-parts sheet: kg per piece, unnamed, after the length
                j = cols["length"] + 1
                if j < len(heads) and not heads[j] and any(_num(x[j]) for x in rows[i + 1:i + 30] if j < len(x)):
                    cols["kg"] = j
            data = rows[i + 1:]
            if best is None or len(data) > len(best[1]):
                best = (cols, data, "BOM" if "NORMSINPUTWEIGHT" in heads else "SHEET")
            break
    wb.close()
    if best is None:
        raise ValueError(f"{filename}: no sheet with ASSY PART NO, CHILD PART NO and Grade columns")
    cols, data, kind = best
    out = []
    for r in data:
        row = {f: (r[c] if c < len(r) else None) for f, c in cols.items()}
        if not txt(row.get("main")):
            continue
        out.append(row)
    return kind, out


def _mains(code) -> List[str]:
    """A main part cell: '4243996M93\\n4243997M93' is two main parts; aliases map to the schedule's number."""
    out = []
    for c in re.split(r"[\s,/]+", str(code if code is not None else "").strip()):
        n = norm(txt(c))
        if not n or len(n) < 6 or not any(ch.isdigit() for ch in n):   # 'ASSY', 'PIPE' are words, not part numbers
            continue
        out.extend(ALIASES.get(n, [n]))
    return out


def _line(main: str, main_name: str, r: Dict, kg_norm: Optional[float], source: str) -> Optional[Dict]:
    child, cname, grade, length = txt(r.get("child")), txt(r.get("child_name")), r.get("grade"), r.get("length")
    if not (child or cname or txt(grade) or txt(length)):
        return None
    kind, rm_name, kgm = material(grade)
    cut = cut_length(length)
    if kind == "plate" and cut is not None and rm_name:
        thick = re.findall(r"\d+(?:\.\d+)?", rm_name)
        if thick and abs(cut - float(thick[0])) < 0.01:   # the length column repeats the thickness
            cut = None
    kg = _num(r.get("kg"))
    kg = kg if kg and kg > 0 else None
    kg_from = "SHEET" if kg and source == "SHEET" else ("BOM" if kg else None)
    if kg is None and kg_norm:
        kg, kg_from = kg_norm, "BOM"
    per = multiplier(cname, grade, child, length)
    if kind == "bought":
        line_kind, code = "BOUGHT", (norm(child) if child else None) or cname or "Bought item"
        rm_name = None
    elif child and re.search(r"\d{3,}", child):
        line_kind, code = "CHILD", norm(child)
    elif child:                                   # '5/8" BREATHER PIPE NUT' written in the child part no column
        line_kind, code = "CHILD", child.upper()
    elif cname and not re.fullmatch(r"(PIPE|TUBE|BAR|ROD|ROUND|HEX)S?", cname.upper()):
        line_kind, code = "CHILD", f"{cname.upper()} for {main}"
    else:
        line_kind, code = "OWN", None
    return {"main_part_no": main, "main_name": main_name or None, "kind": line_kind, "code": code,
            "name": cname or None, "per_main": float(per), "rm_written": txt(grade)[:500] or None,
            "rm_kind": kind if kind != "bought" else None, "rm_name": rm_name, "_kgm": kgm,
            "length_written": txt(length)[:128] or None, "cut_mm": cut, "kg_per_piece": kg, "kg_from": kg_from,
            "supplier": txt(r.get("supplier"))[:255] or None, "source": source}


def _merge_tube_kinds(lines: List[Dict]) -> None:
    """'Tube 12.7 x 2.44' and 'Tube 12.7 x 2.44 CDW' are one size when only one kind is ever written for it."""
    kinds = defaultdict(set)
    for ln in lines:
        if ln["rm_kind"] == "tube" and ln["rm_name"]:
            m = re.match(r"Tube (\S+ x \S+)\s*(\S*)", ln["rm_name"])
            kinds[m.group(1)].add(m.group(2))
    for ln in lines:
        if ln["rm_kind"] == "tube" and ln["rm_name"]:
            m = re.match(r"Tube (\S+ x \S+)\s*(\S*)", ln["rm_name"])
            named = sorted(k for k in kinds[m.group(1)] if k)
            if not m.group(2) and len(named) == 1:
                ln["rm_name"] = f"Tube {m.group(1)} {named[0]}"


CUT_SHEETS = (("BLACK", "BLACK BAR", "Black"), ("BRIGHT", "BRIGHT BAR", "Bright"), ("FORG", "FORGING", "Bright"),
              ("PIPE", "PIPES", None))


def _grade(text) -> str:
    g = txt(text).upper()
    g = re.sub(r"EN\s*(\d+[A-Z]?)", r"EN\1", g)
    g = re.sub(r"\s*(?:\bOR\b|&)\s*", "/", g)
    return re.sub(r"\s+", " ", g).strip(" /")


def _stock(sheet: str, written: str, grade: str) -> Tuple[Optional[str], Optional[str], Optional[float]]:
    """(kind, name, kg per metre) of the bar or tube a cutting-details row is cut from."""
    w = txt(written).upper()
    if sheet == "PIPES":
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:MM)?\s*X\s*(\d+(?:\.\d+)?)", w)
        if not m:
            return None, None, None
        d, t = float(m.group(1)), float(m.group(2))
        return "tube", f"Tube {d:g} x {t:g} {grade}".strip(), 0.02466 * t * (d - t)
    m = re.search(r"(?:DIA|Ø)\s*(\d+(?:\.\d+)?)", w)
    if not m:
        return None, None, None
    d = float(m.group(1))
    finish = dict((a, c) for a, _, c in CUT_SHEETS).get(next((a for a, b, _ in CUT_SHEETS if b == sheet), ""), None)
    if "BLACK" in w:
        finish = "Black"
    elif "BRIGHT" in w:
        finish = "Bright"
    return "round", f"Round bar Ø{d:g} {grade} {finish or ''} bar".replace("  ", " ").strip(), 0.0061654 * d * d


def item_key(text) -> str:
    """The key an item is kept under: a part number ('0390734X01 WASHER M10' -> 0390734X01), else the whole text."""
    t = txt(text).upper()
    if not t:
        return ""
    first = t.split(" ")[0]
    f = norm(first)
    if len(f) >= 6 and re.search(r"\d", f) and re.search(r"[A-Z]", f) or (len(f) >= 8 and f.isdigit()):
        return f
    return norm(t)


def read_bom(files: List[Tuple[bytes, str]]) -> Tuple[List[Dict], Dict]:
    """BOM 2026-27 and/or the child-parts sheet -> make lines. The child-parts sheet wins for the main parts it
    lists (own pipe rows, supplier, kg per piece); the BOM's Norms Input Weight fills kg gaps; BOM for the rest."""
    bom_rows, sheet_rows = [], []
    for content, filename in files:
        kind, rows = _table(content, filename)
        (bom_rows if kind == "BOM" else sheet_rows).extend(rows)
    bom_kg = {}
    for r in bom_rows:
        kg = _num(r.get("kg"))
        if kg and kg > 0:
            for m in _mains(r.get("main")):
                bom_kg[(m, norm(r.get("child")) or norm(r.get("child_name")))] = kg
    lines, in_sheet = [], set()
    for r in sheet_rows:
        for m in _mains(r.get("main")):
            ln = _line(m, txt(r.get("main_name")), r, bom_kg.get((m, norm(r.get("child")) or norm(r.get("child_name")))),
                       "SHEET")
            if ln:
                lines.append(ln)
                in_sheet.add(m)

    def sheet_has(m):
        return m in in_sheet or any(len(x) >= 8 and m.startswith(x) and len(m) - len(x) <= 2 for x in in_sheet)

    for r in bom_rows:
        for m in _mains(r.get("main")):
            if not sheet_has(m):
                ln = _line(m, txt(r.get("main_name")), r, None, "BOM")
                if ln:
                    lines.append(ln)
    if not lines:
        raise ValueError("No main part / child part rows found in the file(s)")
    _merge_tube_kinds(lines)
    names, count = {}, {}
    for ln in lines:
        if ln["main_name"]:
            names.setdefault(ln["main_part_no"], ln["main_name"])
    for ln in lines:
        ln["main_name"] = ln["main_name"] or names.get(ln["main_part_no"])
        count[ln["main_part_no"]] = count.get(ln["main_part_no"], 0) + 1
        ln["line_no"] = count[ln["main_part_no"]]
    summary = dict(main_parts=len(count), lines=len(lines), from_sheet=len(in_sheet),
                   child_lines=sum(1 for x in lines if x["kind"] == "CHILD"),
                   own_lines=sum(1 for x in lines if x["kind"] == "OWN"),
                   bought_lines=sum(1 for x in lines if x["kind"] == "BOUGHT"),
                   needs_input=sum(1 for x in lines if missing(x)))
    return lines, summary


def missing(ln) -> Optional[str]:
    if ln.get("kind") == "BOUGHT":
        return None
    rk = ln.get("rm_kind")
    if rk == "part":
        return f"{(ln.get('rm_name') or 'made from another part').replace('Made from part', 'made from part')}: its raw material is not counted"
    if rk == "unknown" or not rk:
        return "raw material not given"
    # sheet parts: SDEW gives whole sheets to the supplier, who cuts several parts from one sheet, so a kg per
    # piece is not asked for; the report counts the pieces and the sheets by thickness (SHEET_KG) instead
    if rk in LONG_STOCK and not ln.get("cut_mm") and not ln.get("kg_per_piece"):
        return "cut length needed"
    return None


def read_cutting(content: bytes, filename: str) -> List[Dict]:
    """CUTTING_DETAILS.xlsx: BLACK BAR, BRIGHT BAR, FORGING (bar size only) and PIPES sheets."""
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception:
        raise ValueError(f"{filename}: could not read the file") from None
    out = []
    for ws in wb.worksheets:
        title = ws.title.strip().upper()
        sheet = next((b for a, b, _ in CUT_SHEETS if a in title), None)
        if sheet is None:
            continue
        data = list(ws.iter_rows(values_only=True))
        hi = next((i for i, r in enumerate(data[:6]) if any(norm(c) == "PARTNO" for c in r)), None)
        if hi is None:
            continue
        heads = [norm(c) for c in data[hi]]
        col = {f: next((heads.index(n) for n in names if n in heads), None) for f, names in {
            "stock": ("MATERIAL", "DIA", "SIZE"), "code": ("PARTNO",), "name": ("PARTNAME",),
            "grade": ("MATERIALGRADE", "GRADE"), "cut": ("CUTTINGLENGTH", "CUTLENGTH")}.items()}
        stock = None
        for i, r in enumerate(data[hi + 1:], start=hi + 2):
            get = lambda f: r[col[f]] if col[f] is not None and col[f] < len(r) else None  # noqa: E731
            if txt(get("stock")):
                stock = txt(get("stock"))
            raw = txt(get("code"))
            if not raw:
                continue
            grade = _grade(get("grade"))
            kind, rm_name, kgm = _stock(sheet, stock, grade)
            cut = _num(get("cut"))
            for c in [x for x in re.split(r"\s*(?:,|&|/|\bAND\b)\s*|\s{2,}", raw.upper()) if x.strip()]:
                out.append(dict(code=norm(c), name=txt(get("name")) or None, sheet=sheet, stock_written=stock,
                                grade=grade or None, rm_kind=kind, rm_name=rm_name, kg_per_m=kgm,
                                cut_mm=cut if cut and cut > 0 else None, source_row=i))
    wb.close()
    if not out:
        raise ValueError(f"{filename}: no BLACK BAR, BRIGHT BAR, FORGING or PIPES sheet with PART NO rows")
    return out


def read_counts(content: bytes, filename: str) -> List[Dict]:
    """An opening stock / count list: Part no (or Item), Name, and a count column ('New count', 'Count', 'Qty',
    'Nos'); optional Kgs / Mtrs columns."""
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception:
        raise ValueError(f"{filename}: could not read the file") from None
    for ws in wb.worksheets:
        data = list(ws.iter_rows(values_only=True))
        for hi, r in enumerate(data[:8]):
            heads = [norm(c) for c in r]
            code = next((heads.index(h) for h in ("PARTNO", "ITEM", "ITEMNO", "PARTNUMBER", "MATERIAL") if h in heads), None)
            nos = next((heads.index(h) for h in ("NEWCOUNT", "COUNT", "NOS", "QTY", "QUANTITY", "STOCK") if h in heads), None)
            kgs = next((heads.index(h) for h in ("KGS", "KG") if h in heads), None)
            mtrs = next((heads.index(h) for h in ("MTRS", "METRES", "METERS", "MTR") if h in heads), None)
            if code is None or (nos is None and kgs is None and mtrs is None):
                continue
            name = next((heads.index(h) for h in ("NAME", "PARTNAME", "DESCRIPTION", "DETAILSOFITEMS") if h in heads), None)
            out = []
            for i, row in enumerate(data[hi + 1:], start=hi + 2):
                g = lambda c: row[c] if c is not None and c < len(row) else None  # noqa: E731
                item = txt(g(code))
                if not item:
                    continue
                n, k, m = _num(g(nos)), _num(g(kgs)), _num(g(mtrs))
                if n is None and k is None and m is None:
                    continue
                out.append(dict(item=item, name=txt(g(name)) or None, nos=n, kgs=k, mtrs=m, row=i))
            wb.close()
            if not out:
                raise ValueError(f"{filename}: the count list has no rows with a count")
            return out
    wb.close()
    raise ValueError(f"{filename}: no sheet with a Part no column and a count column (New count / Count / Qty / Nos)")


# ---------------------------------------------------------------- TAFE schedule
_MON = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def month_of(v) -> Optional[str]:
    """Dec'26, Dec-26, DEC 2026, 2026-12, a date -> '2026-12'."""
    if isinstance(v, (datetime, date)):
        return f"{v.year:04d}-{v.month:02d}"
    t = txt(v).upper().replace("'", " ").replace("-", " ").replace("/", " ").replace(".", " ")
    m = re.fullmatch(r"(\d{4})\s+(\d{1,2})(?:\s+\d{1,2})?", t)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    m = re.fullmatch(r"([A-Z]{3})[A-Z]*\s*(\d{2}|\d{4})", t)
    if m and m.group(1) in _MON:
        y = int(m.group(2))
        y = y + 2000 if y < 100 else y
        return f"{y:04d}-{_MON[m.group(1)]:02d}"
    return None


def read_schedule(content: bytes, filename: str, sheet: Optional[str] = None) -> Dict:
    """TAFE's schedule: Part no, Description and a column per month (a row above may say Firm / Tentative).
    Reads the named sheet, else the last sheet that has a Part no column."""
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception:
        raise ValueError(f"{filename}: could not read the file (Excel)") from None
    names = [ws.title for ws in wb.worksheets]
    sheets = [wb[sheet]] if sheet and sheet in names else list(reversed(wb.worksheets))
    for ws in sheets:
        data = list(ws.iter_rows(values_only=True))
        for hi, r in enumerate(data[:12]):
            heads = [norm(c) for c in r]
            pc = next((i for i, h in enumerate(heads) if h in ("PARTNO", "PARTNUMBER", "ITEMCODE", "PARTNOS")), None)
            if pc is None:
                continue
            months = [(i, month_of(c)) for i, c in enumerate(r) if i != pc and month_of(c)]
            if not months:
                continue
            dc = next((i for i, h in enumerate(heads) if h in ("DESCRIPTION", "PARTNAME", "DESC", "NAME", "MATDESC", "MATERIALDESC", "MATERIALDESCRIPTION")), None)
            firm = None
            for up in data[max(0, hi - 3):hi]:
                for i, mo in months:
                    if i < len(up) and "FIRM" in txt(up[i]).upper():
                        firm = firm or mo
            lines = {}
            for row in data[hi + 1:]:
                part = txt(row[pc]) if pc < len(row) else ""
                if not part or part.upper().startswith("TOTAL"):
                    continue
                key = norm(part)
                for i, mo in months:
                    q = _num(row[i]) if i < len(row) else None
                    if q:
                        d = lines.setdefault((key, mo), dict(part=part, key=key, descr=txt(row[dc]) if dc is not None and dc < len(row) else "",
                                                           month=mo, qty=0.0))
                        d["qty"] += q
            mos = sorted({mo for _, mo in months})
            wb.close()
            return dict(sheet=ws.title, sheets=names, months=mos, firm_month=firm or (mos[0] if mos else None),
                        lines=list(lines.values()))
    wb.close()
    raise ValueError(f"{filename}: no sheet with a Part no column and month columns (Dec'26, Jan'27 ...)")
