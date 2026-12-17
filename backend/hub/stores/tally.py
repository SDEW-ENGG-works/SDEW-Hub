"""Stores <- Tally: what came in, from the Purchase and Receipt Note (GRN) vouchers in Tally, instead of typing it.

Pull from Tally (Stores > From Tally) reads every Purchase and Receipt Note voucher with stock items between two dates,
half a month per request - from the SDEW PC hub itself, or on the website through the Tally bridge of the computer
in use (as DC and DR -> Invoice do). Each item line is kept in st_tally_in. The stores person then ticks the lines
and presses "Take into stores": each becomes a "Came in" entry (supplier = the party, Bill / DC = voucher type and
number, date = the voucher date), linked to its Tally line so it is never taken twice.

  - Tally's stock item is matched to the Stores master by its part number (first word), else by its name / shop
    names; a line that does not match can be given the right part, and that choice is remembered (st_tally_map).
  - A Purchase line made against a Receipt Note (Tally's tracking number) is marked "received on GRN ...": the goods
    came in on the GRN, so only one of them is taken (the GRN is ticked, the purchase is not, unless chosen).
  - A line that looks typed by hand already (same part, same quantity, came in within 3 days) is marked.
  - A period pulled again follows Tally: lines of vouchers changed or deleted there are updated / dropped, unless
    already taken into stores - those stay (marked when Tally no longer has them, or has another quantity).
Own tables (st_tally_in, st_tally_map); nothing else in the hub changes.
"""
import html
import re
from datetime import date, datetime, timedelta

from ..db import get_setting, log, set_setting
from . import files as F
from . import service as S

CHUNK_DAYS = 15
PULL_KEY = "stores.tally_pull"
TYPES = ("Purchase", "Receipt Note")

_TABLES = [
    """CREATE TABLE IF NOT EXISTS st_tally_in(
        vkey TEXT, seq INTEGER, company TEXT, guid TEXT, vtype TEXT, vno TEXT, vdate TEXT, party TEXT, reference TEXT,
        item TEXT, nos REAL, kgs REAL, mtrs REAL, qty_text TEXT, rate REAL, amount REAL, godown TEXT, tracking TEXT,
        order_no TEXT, cancelled INTEGER DEFAULT 0, gone INTEGER DEFAULT 0, status TEXT DEFAULT 'new', move_id INTEGER,
        taken_by TEXT, taken_at TEXT, pulled_at TEXT, PRIMARY KEY(vkey, seq))""",
    "CREATE INDEX IF NOT EXISTS ix_st_tally_in_date ON st_tally_in(vdate)",
    "CREATE INDEX IF NOT EXISTS ix_st_tally_in_status ON st_tally_in(status)",
    """CREATE TABLE IF NOT EXISTS st_tally_map(
        tally_item TEXT PRIMARY KEY, item TEXT, item_key TEXT, updated_by TEXT, updated_at TEXT)""",
]
_ready = False


def _db():
    global _ready
    con = S._db()
    if not _ready:
        for sql in _TABLES:
            con.execute(sql)
        con.commit()
        _ready = True
    return con


def _q(sql, args=()):
    _db()
    return S._q(sql, args)


def _x(s):
    return html.escape(str(s or ""), quote=False)


def _t(v, tag):
    m = re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", v or "", re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def _num(s):
    m = re.search(r"-?[\d,]*\.?\d+", s or "")
    try:
        return float(m.group(0).replace(",", "")) if m else 0.0
    except ValueError:
        return 0.0


def _date(s):
    s = (s or "").strip()
    return f"{s[:4]}-{s[4:6]}-{s[6:]}" if re.fullmatch(r"\d{8}", s) else ""


def _day(v, label):
    try:
        return date.fromisoformat((v or "").strip()[:10])
    except ValueError:
        raise ValueError(f"{label} must be yyyy-mm-dd")


# ------------------------------------------------------------------ Tally requests
def companies():
    try:
        from ..grin.services.defaults import load_settings
        out = []
        for c in load_settings().get("tally_companies") or []:
            n = c.get("name", "") if isinstance(c, dict) else str(c)
            if n:
                out.append(n)
        return out
    except Exception:  # noqa: BLE001
        return []


def request(company, d1, d2, plain=False):
    """Purchase and Receipt Note vouchers d1..d2 with their stock lines. plain: by the voucher type names only, for
    a Tally that does not know the $$IsPurchase / $$IsRcptNote functions."""
    comp = f"<SVCURRENTCOMPANY>{_x(company)}</SVCURRENTCOMPANY>" if company else ""
    if plain:
        types = " OR ".join(f'$VoucherTypeName = "{t}"' for t in TYPES)
    else:
        types = "$$IsPurchase:$VoucherTypeName OR $$IsRcptNote:$VoucherTypeName"
    return f"""<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>
<ID>SDEWHubStoresIn</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{comp}
<SVFROMDATE TYPE="Date">{d1.strftime("%d-%b-%Y")}</SVFROMDATE><SVTODATE TYPE="Date">{d2.strftime("%d-%b-%Y")}</SVTODATE></STATICVARIABLES>
<TDL><TDLMESSAGE><COLLECTION NAME="SDEWHubStoresIn" ISMODIFY="No"><TYPE>Voucher</TYPE>
<FETCH>Date, VoucherNumber, VoucherTypeName, PartyLedgerName, Reference, Narration, IsCancelled, IsOptional, GUID, AlterID</FETCH>
<FETCH>AllInventoryEntries.*</FETCH>
<FILTER>SDEWHubIsStoresIn</FILTER></COLLECTION>
<SYSTEM TYPE="Formulae" NAME="SDEWHubIsStoresIn">{types}</SYSTEM></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"""


def plan(d1, d2, company=None):
    """The requests for d1..d2, half a month each (a week's answer stays well under the website's 4.5 MB)."""
    a, b = _day(d1, "From"), _day(d2, "To")
    if b < a:
        raise ValueError("To is before From")
    if (b - a).days > 400:
        raise ValueError("Pull at most a year at a time")
    comps = companies()
    company = company if company is not None else (comps[0] if comps else "")
    out, d = [], a
    while d <= b:
        e = min(b, d + timedelta(days=CHUNK_DAYS - 1))
        out.append({"from": d.isoformat(), "to": e.isoformat(), "xml": request(company, d, e),
                    "xml_plain": request(company, d, e, plain=True)})
        d = e + timedelta(days=1)
    return dict(company=company, chunks=out)


# ------------------------------------------------------------------ Tally's answer
_UNIT = [(re.compile(r"^(kg|kgs|kilo|kilos|kilogram|kilograms)\.?$", re.I), "kgs"),
         (re.compile(r"^(m|mt|mtr|mtrs|meter|meters|metre|metres|rmt)\.?$", re.I), "mtrs")]


def _unit(u):
    for rx, k in _UNIT:
        if rx.match(u or ""):
            return k
    return "nos"


def quantity(text):
    """'100 Nos' -> {nos: 100}; '25.5 Kgs' -> {kgs: 25.5}. '10 Nos = 52 Kgs' (Tally's alternate unit) -> the billed
    unit only, {nos: 10}: stores keeps one unit per entry (the whole text stays in qty_text)."""
    m = re.search(r"(-?[\d,]*\.?\d+)\s*([A-Za-z.]*)", (text or "").split("=")[0])
    return {_unit(m.group(2)): abs(_num(m.group(1)))} if m else {}


def parse(text):
    """Tally's answer -> vouchers with their stock lines."""
    out = []
    for m in re.finditer(r"<VOUCHER\b([^>]*)>(.*?)</VOUCHER>", text or "", re.S):
        attrs, v = m.group(1), m.group(2)
        inv = re.findall(r"<ALLINVENTORYENTRIES\.LIST>(.*?)</ALLINVENTORYENTRIES\.LIST>", v, re.S) or \
            re.findall(r"<INVENTORYENTRIES\.LIST>(.*?)</INVENTORYENTRIES\.LIST>", v, re.S)
        head = re.sub(r"<(ALL)?INVENTORYENTRIES\.LIST>.*?</(ALL)?INVENTORYENTRIES\.LIST>", "", v, flags=re.S)
        guid = _t(head, "GUID") or (re.search(r'REMOTEID="([^"]+)"', attrs) or [None, ""])[1]
        d = dict(guid=guid, vtype=_t(head, "VOUCHERTYPENAME") or (re.search(r'VCHTYPE="([^"]+)"', attrs) or [None, ""])[1],
                 vno=_t(head, "VOUCHERNUMBER"), vdate=_date(_t(head, "DATE")), party=_t(head, "PARTYLEDGERNAME"),
                 reference=_t(head, "REFERENCE"),
                 cancelled=1 if "yes" in (_t(head, "ISCANCELLED").lower(), _t(head, "ISOPTIONAL").lower()) else 0)
        lines = []
        for i, b in enumerate(inv):
            item = _t(b, "STOCKITEMNAME")
            if not item:
                continue
            qt = _t(b, "BILLEDQTY") or _t(b, "ACTUALQTY")
            track = [html.unescape(x).strip() for x in re.findall(r"<TRACKINGNUMBER>(.*?)</TRACKINGNUMBER>", b, re.S)]
            track = [x for x in track if x and "applicable" not in x.lower()]
            order = [html.unescape(x).strip() for x in re.findall(r"<ORDERNO>(.*?)</ORDERNO>", b, re.S)]
            order = [x for x in order if x and "applicable" not in x.lower()]
            q = quantity(qt)
            lines.append(dict(seq=i, item=item, nos=q.get("nos"), kgs=q.get("kgs"), mtrs=q.get("mtrs"), qty_text=qt,
                              rate=_num((_t(b, "RATE") or "").split("/")[0]), amount=abs(_num(_t(b, "AMOUNT"))),
                              godown=_t(b, "GODOWNNAME"), tracking=", ".join(dict.fromkeys(track)),
                              order_no=", ".join(dict.fromkeys(order))))
        d["lines"] = lines
        if (d["vno"] or d["guid"]) and lines:
            out.append(d)
    return out


def save(text, d1, d2, company=""):
    """One period of Tally's answer -> st_tally_in. -> report (ok=False with Tally's error)."""
    err = re.search(r"<LINEERROR>(.*?)</LINEERROR>", text or "", re.S)
    if err:
        return dict(ok=False, error=html.unescape(err.group(1)).strip())
    if "<ENVELOPE" not in (text or "").upper():
        return dict(ok=False, error=(text or "Tally sent nothing")[:300])
    a, b = _day(d1, "From").isoformat(), _day(d2, "To").isoformat()
    company = company or ""
    vs = [x for x in parse(text) if not x["vdate"] or a <= x["vdate"] <= b]
    con = _db()
    old = {(r["vkey"], r["seq"]): r for r in S._q(
        "SELECT vkey, seq, status FROM st_tally_in WHERE company=? AND vdate BETWEEN ? AND ?", (company, a, b))}
    if not vs and old:
        return dict(ok=True, vouchers=0, lines=0, kept=len(old),
                    note=f"Tally sent no purchase / GRN for {a} to {b}; the {len(old)} lines kept here stay")
    now = datetime.now().isoformat(timespec="seconds")
    seen, new = set(), 0
    for v in vs:
        vkey = f"{company}|{v['guid']}" if v["guid"] else f"{company}|{v['vtype']}|{v['vno']}|{v['vdate']}"
        for ln in v["lines"]:
            k = (vkey, ln["seq"])
            seen.add(k)
            new += k not in old
            con.execute(
                "INSERT INTO st_tally_in(vkey, seq, company, guid, vtype, vno, vdate, party, reference, item, nos, kgs, mtrs, "
                "qty_text, rate, amount, godown, tracking, order_no, cancelled, gone, pulled_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?) ON CONFLICT(vkey, seq) DO UPDATE SET "
                "vtype=excluded.vtype, vno=excluded.vno, vdate=excluded.vdate, party=excluded.party, "
                "reference=excluded.reference, item=excluded.item, nos=excluded.nos, kgs=excluded.kgs, mtrs=excluded.mtrs, "
                "qty_text=excluded.qty_text, rate=excluded.rate, amount=excluded.amount, godown=excluded.godown, "
                "tracking=excluded.tracking, order_no=excluded.order_no, cancelled=excluded.cancelled, gone=0, "
                "pulled_at=excluded.pulled_at",
                (vkey, ln["seq"], company, v["guid"], v["vtype"], v["vno"], v["vdate"], v["party"], v["reference"],
                 ln["item"], ln["nos"], ln["kgs"], ln["mtrs"], ln["qty_text"], ln["rate"], ln["amount"], ln["godown"],
                 ln["tracking"], ln["order_no"], v["cancelled"], now))
    dropped = gone = 0
    for k, r in old.items():
        if k in seen:
            continue
        if r["status"] == "taken":
            con.execute("UPDATE st_tally_in SET gone=1 WHERE vkey=? AND seq=?", k)
            gone += 1
        else:
            con.execute("DELETE FROM st_tally_in WHERE vkey=? AND seq=?", k)
            dropped += 1
    con.commit()
    return dict(ok=True, vouchers=len(vs), lines=len(seen), new=new, dropped=dropped, gone=gone)


def finish(company, d1, d2, totals):
    """The whole pull is in: remember it (shown on the page) and log it once."""
    set_setting(PULL_KEY, dict(company=company or "", at=S._now(), last_from=d1, last_to=d2))
    log("stores", "Pulled from Tally", f"Purchase / GRN {d1} to {d2}{' (' + company + ')' if company else ''}: "
        f"{totals.get('lines', 0)} lines, {totals.get('new', 0)} new")
    return dict(ok=True)


# ------------------------------------------------------------------ matching Tally's items to the Stores master
def _matcher():
    items = S._q("SELECT item_key, part_no, name, other_names FROM st_items")
    keys = {r["item_key"]: r for r in items}
    by_name = {}
    for r in items:
        for n in [r["name"]] + (r["other_names"] or "").split(","):
            nk = F.norm(n)
            if len(nk) >= 4:
                by_name.setdefault(nk, r["item_key"])
    maps = {r["tally_item"]: r for r in S._q("SELECT * FROM st_tally_map")}

    def label(k):
        r = keys.get(k)
        return f"{r['part_no'] or k} {r['name'] or ''}".strip() if r else k

    def match(tally_item):
        mp = maps.get(tally_item)
        if mp:
            return mp["item_key"], mp["item"], "chosen"
        k = F.item_key(tally_item)
        if k in keys:
            return k, label(k), "part no"
        best = None
        for mk in keys:
            a, b = (mk, k) if len(mk) <= len(k) else (k, mk)
            if len(a) >= 8 and b.startswith(a) and len(b) - len(a) <= 2 and (best is None or len(mk) > len(best)):
                best = mk
        if best:
            return best, label(best), "part no"
        nk = F.norm(tally_item)
        if nk in by_name:
            return by_name[nk], label(by_name[nk]), "name"
        return None, None, None
    return match


def lines(status="new", q="", d1="", d2="", limit=1000):
    """Tally lines with the master part they go to and what to look out for. status: new | taken | skipped | all."""
    _db()
    where, args = ["1=1"], []
    if status in ("new", "taken", "skipped"):
        where.append("t.status=?")
        args.append(status)
    if d1:
        where.append("t.vdate>=?")
        args.append(d1)
    if d2:
        where.append("t.vdate<=?")
        args.append(d2)
    if q:
        where.append("(t.item LIKE ? OR t.party LIKE ? OR t.vno LIKE ?)")
        args += [f"%{q}%"] * 3
    data = S._q(f"SELECT t.*, m.removed move_removed, m.nos m_nos, m.kgs m_kgs, m.mtrs m_mtrs, m.item m_item "
                f"FROM st_tally_in t LEFT JOIN st_moves m ON m.id=t.move_id WHERE {' AND '.join(where)} "
                f"ORDER BY t.vdate DESC, t.vno DESC, t.seq LIMIT {int(limit)}", tuple(args))
    match = _matcher()
    # receipt notes kept here, by number: a purchase line tracked to one of them came in on that GRN
    grns = {r["vno"] for r in S._q("SELECT DISTINCT vno FROM st_tally_in WHERE vtype LIKE '%Receipt%' OR vtype LIKE '%GRN%'")}
    # hand-typed 'came in' entries near the dates shown (not made from Tally), to warn about doubles
    typed = []
    if data:
        lo = (date.fromisoformat(min(r["vdate"] for r in data)) - timedelta(days=3)).isoformat()
        hi = (date.fromisoformat(max(r["vdate"] for r in data)) + timedelta(days=3)).isoformat()
        typed = S._q("SELECT id, item_key, mdate, nos, kgs, mtrs, ref FROM st_moves WHERE kind='IN' AND removed=0 AND mdate BETWEEN ? AND ? "
                     "AND id NOT IN (SELECT move_id FROM st_tally_in WHERE move_id IS NOT NULL)", (lo, hi))
    out = []
    for r in data:
        key, item, how = match(r["item"])
        r["match_key"], r["match_item"], r["match_how"] = key, item, how
        r["via_grn"] = r["tracking"] if r["tracking"] and not re.search(r"receipt|grn", r["vtype"] or "", re.I) else None
        r["grn_here"] = bool(r["via_grn"] and any(t in grns for t in re.split(r",\s*", r["via_grn"])))
        r["maybe_typed"] = None
        if r["status"] == "new" and key:
            d0 = date.fromisoformat(r["vdate"])
            for t in typed:
                same = [u for u in ("nos", "kgs", "mtrs") if r[u]]
                if t["item_key"] == key and abs((date.fromisoformat(t["mdate"]) - d0).days) <= 3 and same and all(
                        round(t[u] or 0, 3) == round(r[u] or 0, 3) for u in same):
                    r["maybe_typed"] = dict(id=t["id"], mdate=t["mdate"], ref=t["ref"])
                    break
        r["changed"] = bool(r["status"] == "taken" and r["move_id"] and not r["move_removed"] and any(
            round(r[u] or 0, 3) != round(r["m_" + u] or 0, 3) for u in ("nos", "kgs", "mtrs")))
        r["offer"] = r["status"] == "new" and not r["cancelled"] and not r["via_grn"] and not r["maybe_typed"]
        out.append(r)
    return dict(lines=out, count=len(out), counts=counts(), pulled=get_setting(PULL_KEY) or {}, companies=companies())


def counts():
    _db()
    c = {r["status"]: r["n"] for r in S._q("SELECT status, COUNT(*) n FROM st_tally_in WHERE cancelled=0 GROUP BY status")}
    return dict(new=c.get("new", 0), taken=c.get("taken", 0), skipped=c.get("skipped", 0))


def _line(vkey, seq):
    r = S._one("SELECT * FROM st_tally_in WHERE vkey=? AND seq=?", (vkey, int(seq)))
    if not r:
        raise LookupError("Tally line not found: pull again")
    return r


def _ids(b):
    ids = b.get("lines") or []
    if not ids:
        raise ValueError("Tick the lines first")
    return [(x.get("vkey"), x.get("seq"), F.txt(x.get("item"))) for x in ids]


def take(b):
    """Ticked Tally lines -> 'Came in' entries. Each line: {vkey, seq, item (optional: the part it goes to)}."""
    con = _db()
    match = _matcher()
    who, now = S._user(), S._now()
    made, skipped = [], []
    for vkey, seq, chosen in _ids(b):
        r = _line(vkey, seq)
        if r["status"] == "taken":
            skipped.append(f"{r['vno']} {r['item']}: already taken")
            continue
        if r["cancelled"]:
            skipped.append(f"{r['vno']} {r['item']}: cancelled in Tally")
            continue
        if not any(r[u] for u in S.UNITS):
            skipped.append(f"{r['vno']} {r['item']}: no quantity")
            continue
        if chosen:
            item = chosen
            key = F.item_key(chosen)
            con.execute("INSERT INTO st_tally_map(tally_item, item, item_key, updated_by, updated_at) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(tally_item) DO UPDATE SET item=excluded.item, item_key=excluded.item_key, "
                        "updated_by=excluded.updated_by, updated_at=excluded.updated_at", (r["item"], item, key, who, now))
        else:
            key, item, _ = match(r["item"])
            if not key:
                item, key = r["item"], F.item_key(r["item"])
        ref = f"{r['vtype']} {r['vno']}"[:100]
        cur = con.execute("INSERT INTO st_moves(kind, mdate, mtime, item, item_key, nos, kgs, mtrs, party, dept, ref, note, "
                          "created_by, created_at) VALUES('IN',?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (r["vdate"], "", item[:300], key, r["nos"], r["kgs"], r["mtrs"], (r["party"] or "Tally")[:200], None,
                           ref, f"from Tally: {r['item']}"[:500], who, now))
        S._master_add(con, item, key, "From Tally", supplier=r["party"])
        con.execute("UPDATE st_tally_in SET status='taken', move_id=?, taken_by=?, taken_at=? WHERE vkey=? AND seq=?",
                    (cur.lastrowid, who, now, vkey, int(seq)))
        made.append(cur.lastrowid)
    con.commit()
    if made:
        log("stores", "Came in from Tally", f"{len(made)} lines taken into stores")
    return dict(taken=len(made), skipped=skipped, counts=counts())


def skip(b):
    """Not for stores (tools, consumables, a GRN already typed ...) - or, with undo, back to 'to take'."""
    con = _db()
    undo = bool(b.get("undo"))
    n = 0
    for vkey, seq, _ in _ids(b):
        r = _line(vkey, seq)
        if r["status"] == "taken":
            continue
        con.execute("UPDATE st_tally_in SET status=? WHERE vkey=? AND seq=?", ("new" if undo else "skipped", vkey, int(seq)))
        n += 1
    con.commit()
    return dict(changed=n, counts=counts())


def proxy(xml):
    """The PC hub posts a request to its own Tally (the website goes through the Tally bridge instead)."""
    from .. import config
    if config.ON_VERCEL:
        raise ValueError("On the website Tally is reached through the Tally bridge of your computer")
    from ..grin.services import tally as gt
    from ..grin.services.defaults import load_settings
    try:
        return gt.post(load_settings()["tally_url"], xml or "", timeout=120)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Tally is not answering: {e}")

