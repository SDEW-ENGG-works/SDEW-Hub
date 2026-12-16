"""DR -> Invoice: drafts from Delivery Requests, checks, totals, and the Tally voucher XML."""
import html
import json
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from ..db import get_db, get_setting, one, rows, set_setting
from ..dqms.services import dr_pdf
from ..supp.services.po_parser import price_on

CFG_KEY = "drinv.config"
# Ledgers as used in Tally's GST SALES NEW vouchers for TAFE (read from the pulled Tally books)
DEFAULT = dict(
    vtype="GST SALES NEW", round_off="Round Off", cgst="Output CGST", sgst="Output SGST", igst="Output IGST",
    unit="QTY", godown="FINISHED GOODS", company="", last_learn="",
    plants=dict(
        MDU=dict(party="Tractors and Farm Equpment Ltd", inter=False,
                 sales={"5": "GST SALES @ 5%", "18": "GST Sales 18%"},
                 address=["No : 10/205, Kalladipatti P.O,", "Dindugal ( Dist )", "Madurai - 624201"],
                 state="Tamil Nadu", pincode="624201", gstin="33AAACT2761Q1Z1", place="MADURAI.",
                 cst="3414", tin="33111500330", durgaparty="TAFE/MDU"),
        DBR=dict(party="Tractors and Farm Equipment Ltd - B", inter=True,
                 sales={"5": "GST SALES INTERSTATE @ 5%", "18": "GST SALES INTERSTATE @ 18%"},
                 address=["Plot No : 1, Kiadb Industrial Area,", "Doddabalapur,", "Bangalore  - 561203"],
                 state="Karnataka", pincode="561203", gstin="29AAACT2761Q1ZQ", place="BANGALORE.",
                 cst="00750293", tin="29650081474", durgaparty="TAFE/DBR"),
    ),
    templates={},       # per plant: what a real invoice in Tally carries (UDF fields, party details) - learn()
)
# HSN 73181500 (banjo bolts) and 84099941 (breather) are 18 %; tractor parts 8708xxxx are 5 %
GST18 = {"0714224M02", "0714315M03", "1812P03001"}
EWAY_LIMIT = 50000
MANUAL = "MAN"                   # dr_no of a manual invoice (no DR): MAN + a running number, never shown as a DR
EDITABLE = ("inv_no", "inv_date", "qty", "pieces", "packages", "kgs", "rate", "remarks", "item_name", "gst_rate",
            "title", "price_date")
# Other parties: the invoices the office used to type in Tally by hand (templates from their Tally invoices,
# Dec 2026: OTHER PLANT INVOICE folder). Party / sales ledger names as they are in Tally's ledger list.
_TN = dict(state="Tamil Nadu", inter=False, sales={"5": "GST SALES @ 5%", "12": "GST Sales 12%", "18": "GST Sales 18%",
                                                   "28": "GST Sales 28%"})
_SERVICE = {"18": "GST SERVICE @ 18"}
PARTIES = dict(
    TI=dict(_TN, label="TI Clean Mobility", party="M/S, TI CLEAN MOBILITY PRIVATE LIMITED",
            address=["Survey No.780/1A1 and 782/2B", "GOLD PARKS PRIVATELIMITED kuthambakkam village,",
                     "Chembarambakkam,", "Chennai - 602103"], pincode="602103", gstin="33AAJCT1836F1ZH",
            place="Chennai", po_no="656PO005243", po_date="2026-07-29", title="MRP", gst=5),
    RND=dict(_TN, label="TAFE R&D", party="6 - TRACTORS AND FARM EQUIPMENT LTD - R&D",
             address=["RESEARCH & DEVELOPMENT", "R&D HUZU GARDEN, SEMBIAM", "CHENNAI - 600011"], pincode="600011",
             gstin="33AAACT2761Q1Z1", place="Chennai", po_no="2040224954", po_date="2026-11-17", title="", gst=5),
    SPARE=dict(_TN, label="TAFE Spare", party="TRACTORS AND FARM EQUIPMENT LTD  - SPARE",
               address=["SPARE PARTS DEPARTMENT", "PARTS HUZUR GARDEN", "SEMBIAM CHENNAI 600011"], pincode="600011",
               gstin="33AAACT2761Q1Z1", place="Chennai", po_no="1250002207", po_date="2017-07-04", title="MRP", gst=5),
    IBU=dict(_TN, label="TAFE IBU", party="TRACTORS AND FARM EQUIPMENT LTD - IBU",
             address=["INTERMATIONAL BUSINESS UNIT,", "HUZUR GARDENS SEMBIAM, CHENNAI", "600011"], pincode="600011",
             gstin="33AAACT2761Q1Z1", place="Chennai", po_no="1080002068", po_date="2019-04-27", title="MRP", gst=5),
    SAKTHI=dict(_TN, label="Sakthi Enterprises", party="SAKTHI ENTERPRISES",
                address=["338- WOMEN INDUSTRIAL PARK,", "SIDCO, KATTUR, THIRMULLAIVOYAL,", "CHENNAI - 600062"],
                pincode="600062", gstin="33AGIPR9572N1ZJ", place="Chennai", po_no="PO-00040", po_date="2026-09-12",
                title="", gst=18),
    JREHAB=dict(_TN, label="TAFE J Rehab", party="M/S, TRACTORS & FARM EQUIPMENT LIMITED - J REHAB",
                address=["J REHAB CENTER, MADURAI THENI ROAD,", "NAGAMALAI, PUDUKOTTAI P.O,", "ALAMPATTI, MADURAI - 625019"],
                pincode="625019", gstin="33AAACT2761Q1Z1", place="Madurai", po_no="JRC/EX-PO/00291/22-23",
                po_date="2026-04-02", title="", gst=18),
    SBM=dict(_TN, label="TAFE Sembium", party="Tractor and Farm Equpment Ltd - SEMBIUM",
             address=["Huzur Gardens Sembiam", "Chennai - 600011"], pincode="600011", gstin="33AAACT2761Q1Z1",
             place="Chennai", po_no="2100011063", po_date="2026-11-24", title="", gst=5),
    SIMPSON=dict(_TN, label="Simpson & Co", party="SIMPSON AND COMPANY LTD",
                 address=["NO 5/186", "MAHABALIPURAM ROAD", "OKKIAM THORAIPAKKAM", "CHENNAI"], pincode="600097",
                 gstin="33AAACS4909F1ZN", place="Chennai", po_no="5400000533", po_date="2026-11-17", title="MRP", gst=18),
    VIBGYOR=dict(_TN, label="Vibgyor Automotive (service)", party="VIBGYOR AUTOMOTIVE PRIVATE LIMITED", sales=_SERVICE,
                 address=["NO : S- 7, SIPCOT INDUSTRIAL PARK, PILLAIPAKKAM,", "SRIPERUMBUTHUR, CHENNAI - 602105"],
                 pincode="602105", gstin="33AABCV8719K1Z0", place="Chennai", po_no="VJ26734", po_date="2026-04-01",
                 title="", gst=18),
    REUTTER=dict(_TN, label="Reutter (service)", party="REUTTER INNOVATIVE CLOSURE TECHNOLOGIES P LTD", sales=_SERVICE,
                 address=["31, N.P, SIDCO INDUSTRIAL ESTATE AMBATTUR,", "CHENNAI - 600 098"], pincode="600098",
                 gstin="33AAFCR2687G1ZA", place="Chennai", po_no="20240925/1A", po_date="2024-09-25", title="", gst=18),
    VINAYAKA=dict(_TN, label="Sri Vinayaka Engg (service)", party="SRI VINAYAKA ENGINEERING", sales=_SERVICE,
                  address=["D.P. NO. T212B, SIDCO WOMENS INDUSTRIAL PARK,", "VELLANUR PANCHAYAT, KATTUR VILLAGE,",
                           "THIRUMULLAIVOYAL, CHENNAI - 600062"], pincode="600062", gstin="33AAWPE4376K1Z8",
                  place="Chennai", po_no="SVE/2526/0004", po_date="2025-09-29", title="", gst=18),
    TMTL=dict(label="TAFE Motors (TMTL, Bhopal)", party="TAFE MOTORS & TRACTORS LIMITED", inter=True,
              state="Madhya Pradesh", sales={"5": "GST SALES INTERSTATE @ 5%", "12": "GST SALES INTERSTATE @ 12%",
                                             "18": "GST SALES INTERSTATE @ 18%"},
              address=["PLOT NO : 1, MANDIDEEP- RAISEN,", "MANDIDEEP OPERATIONS, BHOPAL-", "462046"], pincode="462046",
              gstin="23AACCT2459B1ZS", place="Bhopal", po_no="5540005374", po_date="2021-05-29", title="MRP", gst=5),
    # added 4 Dec 2026 (OTHER PLANT INVOICE folder, parties 13-19)
    HIFI=dict(_TN, label="HIFI Tools Tec", party="HIFI TOOLS TEC",
              address=["CMDA Industrial Estate, Chithamanur Industrial Complex Area II,", "Plot No.13-B, Sidco Industrial Estate,",
                       "Maraimalai Nagar, Chennai - 603 209"], pincode="603209", gstin="33BINPD6094H2Z3",
              place="Chennai", po_no="63", po_date="2026-10-14", title="", gst=18),
    JM=dict(_TN, label="JM Frictech", party="JM FRICTECH INDIA PVT LTD",
            address=["G- 27 SIPCOT INDUSTRIAL PARK,", "IRUNGATTUKOTTAI,", "SRIPERUMBUDUR, 602105"], pincode="602105",
            gstin="33AACCJ0197Q1Z7", place="Sriperumbudur", po_no="REFER - E-MAIL", po_date="2026-10-17", title="", gst=18),
    KLN=dict(label="KLN Engineering (Bangalore, IGST)", party="KLN ENGINEERING PRODUCTS PVT LTD", inter=True,
             state="Karnataka", sales={"5": "GST SALES INTERSTATE @ 5%", "12": "GST SALES INTERSTATE @ 12%",
                                       "18": "GST SALES INTERSTATE @ 18%"},
             address=["NEAR TVS MOTORS, ESTATE ROAD, BALLUR VILLAGE,", "MAYASANDRA POST, ATTIBELE HOBLI,", "ANEKAL TALUK,",
                      "BANGALORE - 562107"], pincode="562107", gstin="29AAACK6967D1ZA", place="Bangalore",
             po_no="2425-00255-0", po_date="2024-08-27", title="", gst=18),
    TAG=dict(_TN, label="TAG Corporation (service)", party="TAG CORPORATION", sales=_SERVICE,
             address=["THIRUMUDIVAKKAM, CHENNAI - 600044"], pincode="600044", gstin="33AAAFT1842P1Z1", place="Chennai",
             po_no="JI25Y-01567", po_date="2026-03-23", title="", gst=18),
    ACETECH=dict(_TN, label="Acetech Machinery", party="THE ACETECH MACHINERY COMPONENTS INDIA PVT LTD",
                 address=["SF. NO.306, KADATHUR, KUNNATHUR VILLAGE,", "COIMBATORE - 641107"], pincode="641107",
                 gstin="33AACCT6770D1ZH", place="Coimbatore", po_no="8500018342", po_date="2026-06-23", title="", gst=18),
    PUDU=dict(_TN, label="TAFE Pudupakkam", party="TRACTORS AND FARM EQUIPMENT - PUDUPAKKAM",
              address=["GEARS DIVISION, VANDALORE, KELAMBAKKAM ROAD,", "PUDUPAKKAM, 603103"], pincode="603103",
              gstin="33AAACT2761Q1Z1", place="Pudupakkam", po_no="1010018606", po_date="2026-10-27", title="", gst=5),
    FED=dict(_TN, label="TAFE FED", party="Tractors and Farm Equipment  -FED",
             address=["Farm Equipment Division", "A1f6-A1f7, Cmda Industrial Estate,", "Chennai - 603209"], pincode="603209",
             gstin="33AAACT2761Q1Z1", place="Chennai", po_no="5030009257/0", po_date="2026-11-03", title="", gst=5),
)
for _k, _v in PARTIES.items():
    _v["other"] = True
TAFE_PLANTS = ("MDU", "DBR")


def plant_cfg(cfg, code):
    """A TAFE plant (MDU / DBR) or one of the other parties (manual invoices)."""
    return cfg["plants"].get(code or "") or (cfg.get("parties") or {}).get(code or "") or {}


DEFAULT_TITLE = "KANBAN"
VENDOR_CODE = "DS1615"           # SDEW's TAFE vendor code (TAFE Key ID: DS1615$PO$invoice$date)

# How SDEW's Tally keeps a TAFE invoice - read from real invoices 15621, 15622, 15554, 15495 (MDU),
# 15611, 15624, 15594 (DBR) with "Read Tally structure" on 25 Nov 2026.
# The TDL fields on the invoice (name in Tally, its number, what goes in):
VOUCHER_UDF = [   # (tag, DESC, INDEX, role)
    ("UDF:DURGAPARTY", "DurgaParty", 2986, "durgaparty"),     # Party Name: TAFE/MDU, TAFE/DBR
    ("UDF:DURGATITLE", "durgatitle", 8772, "title"),          # Title: KANBAN
    ("UDF:NOOFPICESDURGA", "noofpicesdurga", 8773, "pieces"),  # NO OF PICES
    ("UDF:NOOFPACKSDURGA", "noofpacksdurga", 8774, "packages"),  # NO OF PACKAGES
    ("UDF:TOTALNOSDURGA", "totalnosdurga", 8775, "qty"),       # TOTAL NOS
    # no UDF:APPUNIQUEID (TAFE Key ID): Tally makes it with the e-invoice; the hub's copy caused errors at TAFE (Dec 2026)
    ("UDF:TAFPONO", "TAFPONO", 25462, "po"),                   # PO NUMBER
]
ITEM_UDF = [
    ("UDF:NOOFRATE", "noofRate", 2984, "rate"),
    ("UDF:TAFEPARTNONEW", "TAFEPARTNONew", 25460, "part"),
]
# Order date on the invoice (Order Details): what the office types, not the PO's own date
PO_ORDER_DATE = {"1030000676": "20170701", "1210000691": "20170701"}


SNAP = ("id", "inv_no", "inv_date", "plant", "party", "dr_no", "po_no", "part", "descr", "item_name", "qty", "packages",
        "pieces", "title", "rate", "price_date", "gst_rate", "amount", "cgst", "sgst", "igst", "round_off", "total",
        "remarks", "status", "tally_msg", "file_name")


def snap(d):
    """What an invoice was at that moment (kept in the history)."""
    return {k: d.get(k) for k in SNAP if k in d}


def log_event(action, detail, invoices=None, data=None):
    """History: who uploaded / numbered / verified / sent what, when - with what the invoices were then (data)."""
    try:
        get_db().execute("INSERT INTO drinv_log(at, user, action, detail, invoices, data) VALUES(?,?,?,?,?,?)",
                         (_now(), _user(), action, detail, json.dumps(invoices or []),
                          json.dumps(data, default=str) if data else None))
        get_db().commit()
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ each user works in their own space
# A user sees and changes only the invoices they made (created_by) and only their own history. The administrator
# (or the PC app with no login) sees everyone's. owner=None means everyone; owner='ravi' means only Ravi's.
def own_ids(ids, owner):
    """The ids of these drafts that belong to owner (all of them for owner=None)."""
    ids = [int(i) for i in ids or []]
    if owner is None or not ids:
        return ids
    mine = {r["id"] for r in rows(f"SELECT id FROM drinv_drafts WHERE created_by=? AND id IN ({','.join('?' * len(ids))})",
                                  (owner,) + tuple(ids))}
    return [i for i in ids if i in mine]


def history_log(limit=200, owner=None):
    out = []
    w, a = ("WHERE user=? ", (owner,)) if owner is not None else ("", ())
    for r in rows(f"SELECT id, at, user, action, detail, invoices FROM drinv_log {w}ORDER BY id DESC LIMIT ?", a + (limit,)):
        r = dict(r)
        r["invoices"] = json.loads(r.get("invoices") or "[]")
        out.append(r)
    return out


GROUP_GAP_MIN = 15          # the same action by the same person within 15 minutes = one batch


def history_groups(limit=2000, action="", day="", owner=None):
    """The history as batches: e.g. 'Sent 15 invoices to Tally, 16356 to 16370, Rs 1,23,456' at 7:12-7:13 pm,
    each with every invoice as it was then (number, DR, PO, part, qty, packages, pieces, rate, GST, total ...)."""
    where, args = [], []
    if owner is not None:
        where.append("user=?")
        args.append(owner)
    if action:
        where.append("action=?")
        args.append(action)
    if day:
        where.append("substr(at,1,10)=?")
        args.append(day)
    q = "SELECT * FROM drinv_log" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
    logs = rows(q, tuple(args) + (limit,))
    groups = []
    for r in logs:
        g = groups[-1] if groups else None
        if g and g["action"] == r["action"] and g["user"] == (r["user"] or "") and \
                (datetime.fromisoformat(g["start"]) - datetime.fromisoformat(r["at"])).total_seconds() <= GROUP_GAP_MIN * 60:
            g["start"] = r["at"]
            g["events"].append(r)
        else:
            groups.append(dict(action=r["action"], user=r["user"] or "", start=r["at"], end=r["at"], events=[r]))
    # invoices as they are now, for history written before the snapshots were kept
    need = set()
    for g in groups:
        for e in g["events"]:
            if not e.get("data"):
                need |= {x for x in json.loads(e.get("invoices") or "[]") if x and "/" in str(x)}
    now = {}
    need = sorted(need)
    for i in range(0, len(need), 200):
        part = need[i:i + 200]
        for d in rows(f"SELECT * FROM drinv_drafts WHERE inv_no IN ({','.join('?' * len(part))})", tuple(part)):
            now[d["inv_no"]] = snap(d)
    out = []
    for g in groups:
        items, details = [], []
        for e in reversed(g["events"]):                 # oldest first inside a batch
            data = json.loads(e["data"]) if e.get("data") else None
            if isinstance(data, list):
                items += data
            elif isinstance(data, dict):
                items.append(data)
            else:
                for x in json.loads(e.get("invoices") or "[]"):
                    if x in now:
                        items.append(now[x])
            details.append(e["detail"])
        nos = [x.get("inv_no") for x in items if x.get("inv_no")]
        plants = {}
        for x in items:
            if x.get("plant"):
                plants[x["plant"]] = plants.get(x["plant"], 0) + 1
        out.append(dict(action=g["action"], user=g["user"], start=g["start"], end=g["end"], events=len(g["events"]),
                        items=items, details=details, count=len(items) or len(g["events"]),
                        first=min(nos) if nos else "", last=max(nos) if nos else "",
                        total=round(sum(float(x.get("total") or 0) for x in items), 2),
                        taxable=round(sum(float(x.get("amount") or 0) for x in items), 2), plants=plants))
    actions = [r["action"] for r in rows("SELECT action, COUNT(*) n FROM drinv_log "
                                         + ("WHERE user=? " if owner is not None else "")
                                         + "GROUP BY action ORDER BY n DESC", (owner,) if owner is not None else ())]
    return dict(groups=out, actions=actions)


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _user():
    try:
        from ..db import CURRENT_USER
        return CURRENT_USER.get() or ""
    except Exception:  # noqa: BLE001
        return ""


def D(v):
    return Decimal(str(v or 0))


def r2(v):
    return float(D(v).quantize(Decimal("0.01"), ROUND_HALF_UP))


def config():
    c = json.loads(json.dumps(DEFAULT))
    c["parties"] = json.loads(json.dumps(PARTIES))
    saved = get_setting(CFG_KEY) or {}
    for k, v in saved.items():
        if k == "plants":
            for p, pv in (v or {}).items():
                c["plants"].setdefault(p, {}).update(pv)
        else:
            c[k] = v
    if not c.get("company"):
        try:
            from ..grin.services.defaults import load_settings
            comps = load_settings().get("tally_companies") or []
            if comps:
                c["company"] = comps[0].get("name", "") if isinstance(comps[0], dict) else comps[0]
        except Exception:  # noqa: BLE001
            pass
    return c


def save_config(patch):
    saved = get_setting(CFG_KEY) or {}
    for k, v in (patch or {}).items():
        if k == "plants":
            for p, pv in (v or {}).items():
                saved.setdefault("plants", {}).setdefault(p, {}).update(pv)
        elif k in DEFAULT:
            saved[k] = v
    set_setting(CFG_KEY, saved)
    return config()


# ---------------------------------------------------------------- what Tally already knows about each part
def history(parts):
    """part -> dict(item_name, gst, last_rate, last_inv, crate, lid, carton) from the newest TAFE invoice in Tally."""
    parts = sorted({p for p in parts if p})
    out = {}
    if not parts:
        return out
    q = ",".join("?" * len(parts))
    hits = rows(
        f"SELECT l.part, l.item_name, l.rate, i.inv_no, i.inv_date FROM gp_tally_lines l "
        f"JOIN gp_tally_invoices i ON i.inv_key=l.inv_key WHERE l.part IN ({q}) AND i.cancelled=0 "
        f"ORDER BY i.inv_date DESC, i.inv_no DESC", tuple(parts))
    best = {}
    for h in hits:
        best.setdefault(h["part"], h)
    vnos = sorted({h["inv_no"] for h in best.values()})
    vmap = {}
    if vnos:
        q2 = ",".join("?" * len(vnos))
        for v in rows(f"SELECT vkey, vno, narration FROM gp_tally_vouchers WHERE vno IN ({q2}) AND vtype LIKE '%SALES%'",
                      tuple(vnos)):
            vmap[v["vno"]] = v
        keys = [v["vkey"] for v in vmap.values()]
        led = {}
        if keys:
            q3 = ",".join("?" * len(keys))
            for x in rows(f"SELECT vkey, ledger FROM gp_tally_vlines WHERE vkey IN ({q3})", tuple(keys)):
                led.setdefault(x["vkey"], []).append(x["ledger"])
        for v in vmap.values():
            v["ledgers"] = led.get(v["vkey"], [])
    for part, h in best.items():
        v = vmap.get(h["inv_no"]) or {}
        gst = None
        for lg in v.get("ledgers", []):
            m = re.search(r"SALES.*?(\d+)\s*%", lg, re.I)
            if m:
                gst = float(m.group(1))
        narr = v.get("narration") or ""
        m = re.search(r"CRATE\s*-\s*(\d+).*?LID\s*-\s*(\d+)", narr, re.I)
        out[part] = dict(item_name=h["item_name"], gst=gst, last_rate=h["rate"], last_inv=h["inv_no"],
                         last_date=h["inv_date"], crate=m.group(1) if m else "", lid=m.group(2) if m else "",
                         carton=bool(re.search(r"CARTON", narr, re.I)))
    return out


def dr_invoiced(dr_nos):
    """DR numbers already in a Tally sales invoice (its narration's DR, kept in the indexed dr_no column) ->
    {dr: inv_no}. One indexed lookup for all of them."""
    found = {}
    drs = sorted({str(d) for d in dr_nos if d})
    for i in range(0, len(drs), 200):
        part = drs[i:i + 200]
        for r in rows(f"SELECT dr_no, vno FROM gp_tally_vouchers WHERE dr_no IN ({','.join('?' * len(part))}) "
                      "AND vtype LIKE '%SALES%' AND cancelled=0 AND COALESCE(deleted,0)=0 ORDER BY vdate", tuple(part)):
            found[r["dr_no"]] = r["vno"]
    return found


def _used_numbers(exclude_ids=()):
    """Invoice numbers that are taken: in Tally (the hub's copy) and invoices already sent from the hub. Numbers on
    drafts not sent yet do not count - drafts are numbered from Tally's last number."""
    used = {r["vno"].strip() for r in rows("SELECT vno FROM gp_tally_vouchers WHERE vtype=? AND vdate>=? AND COALESCE(deleted,0)=0",
                                            (config()["vtype"], (date.today() - timedelta(days=400)).isoformat()))
            if r["vno"]}
    ex = set(exclude_ids)
    used |= {r["inv_no"].strip() for r in rows("SELECT id, inv_no FROM drinv_drafts WHERE inv_no<>'' AND status='sent'")
             if r["id"] not in ex}
    return used


def next_number():
    """The number after the last GST SALES NEW invoice in Tally (the hub's copy, kept up to date by the PC hub)
    or sent from the hub: '16297/26-27'. Drafts not yet sent do NOT count - they are numbered when sent."""
    best, suffix = 0, ""
    for r in rows("SELECT vno FROM gp_tally_vouchers WHERE vtype=? AND COALESCE(deleted,0)=0 ORDER BY vdate DESC LIMIT 400",
                  (config()["vtype"],)) + rows("SELECT inv_no vno FROM drinv_drafts WHERE inv_no<>'' AND status='sent'"):
        m = re.match(r"^(\d+)(/.*)?$", (r["vno"] or "").strip())
        if m and int(m.group(1)) > best:
            best, suffix = int(m.group(1)), m.group(2) or ""
    return f"{best + 1}{suffix}" if best else ""


# ---------------------------------------------------------------- figures
def crate_types():
    """CHEP crates and their lids, from CHEP Transfer's settings (pallet A399014402 -> crate 14402, lid 13054)."""
    try:
        from ..chep.services.defaults import load_settings as chep_settings
        types = chep_settings()["types"]
    except Exception:  # noqa: BLE001
        from ..chep.services.defaults import DEFAULT_SETTINGS
        types = DEFAULT_SETTINGS["types"]
    out = []
    for t in types:
        pal, lid = str(t.get("pallet") or "").strip(), str(t.get("lid") or "").strip()
        if pal:
            out.append(dict(crate=pal[-5:], lid=lid[-5:] if lid else ""))
    return out


def lid_for(crate):
    return next((t["lid"] for t in crate_types() if t["crate"] == str(crate)), "")


def is_manual(d):
    return str((d or {}).get("dr_no") or "").startswith(MANUAL)


def _dr_tail(dr_no):
    return "" if str(dr_no or "").startswith(MANUAL) else f" DR {dr_no}"


def build_remarks(kind, crate, nos, dr_no):
    """FOR CRATE - 14402 - 2 NOS LID - 13054 - 2 NOS DR 12085284 (lid = the crate's lid in CHEP, same count)
    or FOR CARTON BOX - 2 NOS DR 12085284."""
    n = int(float(nos or 0)) or 1
    if kind == "crate" and crate:
        lid = lid_for(crate)
        return (f"FOR CRATE - {crate} - {n} NOS LID - {lid} - {n} NOS{_dr_tail(dr_no)}" if lid
                else f"FOR CRATE - {crate} - {n} NOS{_dr_tail(dr_no)}")
    if kind == "carton":
        return f"FOR CARTON BOX - {n} NOS{_dr_tail(dr_no)}"
    return _dr_tail(dr_no).strip()


def parse_remarks(text):
    """Remarks -> dict(kind='crate'|'carton'|'text', crate, lid, nos)."""
    t = text or ""
    m = re.search(r"CRATE\s*-\s*(\d+)\s*-\s*(\d+)\s*NOS(?:.*?LID\s*-\s*(\d+))?", t, re.I)
    if m:
        return dict(kind="crate", crate=m.group(1), nos=int(m.group(2)), lid=m.group(3) or "")
    m = re.search(r"CARTON\s*BOX\s*-\s*(\d+)\s*NOS", t, re.I)
    if m:
        return dict(kind="carton", crate="", nos=int(m.group(1)), lid="")
    return dict(kind="text", crate="", nos=None, lid="")


def remarks_for(h, packages, dr_no, bin_type=""):
    if h and h.get("crate"):
        return build_remarks("crate", h["crate"], packages, dr_no)
    if (h and h.get("carton")) or "CARTON" in (bin_type or "").upper():
        return build_remarks("carton", "", packages, dr_no)
    return f"DR {dr_no}"


def extra_lines(d):
    """A manual invoice's 2nd, 3rd ... parts: [dict(part, item_name, descr, qty, rate)] (the 1st is the row itself)."""
    try:
        x = json.loads(d.get("extra") or "[]")
        return x if isinstance(x, list) else []
    except (TypeError, ValueError):
        return []


def all_lines(d):
    return [dict(part=d.get("part"), item_name=d.get("item_name"), descr=d.get("descr"), qty=d.get("qty"),
                 rate=d.get("rate"))] + extra_lines(d)


def total_qty(d):
    return sum(float(x.get("qty") or 0) for x in all_lines(d))


def item_for_part(part):
    """Tally's stock item for a part: from its newest invoice, else the stock item whose name starts with it."""
    part = (part or "").strip().upper()
    if not part:
        return "", ""
    h = history([part]).get(part) or {}
    if h.get("item_name"):
        return h["item_name"], ""
    try:
        r = one("SELECT item FROM gp_tally_stock WHERE item LIKE ? ORDER BY length(item) LIMIT 1", (part + " %",)) or \
            one("SELECT item FROM gp_tally_stock WHERE item LIKE ? ORDER BY length(item) LIMIT 1", (part + "%",))
    except Exception:  # noqa: BLE001
        r = None
    name = (r or {}).get("item") or ""
    descr = name.split("-", 1)[1].strip() if "-" in name else ""
    return name, descr


def compute(d, cfg=None):
    """Totals of one draft (MDU: CGST + SGST, DBR: IGST), rounded to the rupee like Tally."""
    cfg = cfg or config()
    pl = plant_cfg(cfg, d.get("plant"))
    amount = sum((D(x.get("qty")) * D(x.get("rate"))).quantize(Decimal("0.01"), ROUND_HALF_UP) for x in all_lines(d))
    amount = Decimal(amount).quantize(Decimal("0.01"), ROUND_HALF_UP)
    g = D(d.get("gst_rate"))
    cgst = sgst = igst = Decimal(0)
    if pl.get("inter"):
        igst = (amount * g / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    else:
        cgst = (amount * g / 200).quantize(Decimal("0.01"), ROUND_HALF_UP)
        sgst = cgst
    gross = amount + cgst + sgst + igst
    total = gross.quantize(Decimal("1"), ROUND_HALF_UP)
    d.update(amount=float(amount), cgst=float(cgst), sgst=float(sgst), igst=float(igst),
             round_off=float(total - gross), total=float(total), party=pl.get("party", ""))
    return d


def check(d, cfg=None, taken=None):
    """-> list of dict(level='error'|'warn'|'info', text). Errors block Verify and Send."""
    cfg = cfg or config()
    out = []
    add = lambda lv, t: out.append(dict(level=lv, text=t))  # noqa: E731
    if not plant_cfg(cfg, d.get("plant")):
        add("error", f"PO {d.get('po_no')} is not in the hub's PO data (no plant) - fetch it in Masters > PO master")
    if not d.get("rate") and not (is_manual(d) and not d.get("part")):
        add("error", f"No price for {d.get('part')} on PO {d.get('po_no')} on {d.get('inv_date')}"
                     + (" - type the rate" if is_manual(d) else ""))
    elif d.get("rate_po") is not None and abs((d.get("rate") or 0) - (d.get("rate_po") or 0)) >= 0.005:
        add("warn", f"Rate {d['rate']:.2f} differs from the PO price {d['rate_po']:.2f}")
    lr = d.get("last_rate")
    if d.get("rate") and lr and abs(lr - d["rate"]) >= 0.005:
        add("info", f"Last invoiced in Tally at {lr:.2f} ({d.get('last_inv')}); PO price on this date is "
                    f"{d.get('rate_po') or d['rate']:.2f}")
    if not d.get("item_name"):
        add("error", "Tally stock item not known for this part - type the item name as it is in Tally")
    if not d.get("gst_rate"):
        add("error", "GST % not set")
    if is_manual(d) and d.get("po_no"):
        for i, x in enumerate(all_lines(d), 1):
            pl = po_line(d.get("po_no"), (x.get("part") or "").strip().upper())
            if pl.get("gst") and d.get("gst_rate") and abs(float(pl["gst"]) - float(d["gst_rate"])) >= 0.01:
                add("error", f"{'Part ' + str(i) + ': ' if i > 1 else ''}PO {d['po_no']} gives HSN {pl.get('hsn') or '?'} "
                             f"at GST {float(pl['gst']):g}%, the invoice has {float(d['gst_rate']):g}%")
    no = (d.get("inv_no") or "").strip()
    if not no:
        add("info", "Invoice number: given automatically from Tally's last number when you send")
    else:
        if one("SELECT vno FROM gp_tally_vouchers WHERE vno=? AND vtype LIKE '%SALES%' AND COALESCE(deleted,0)=0", (no,)):
            add("error", f"Invoice {no} already exists in Tally")
        others = [o for o in (taken or {}).get(no, []) if o["id"] != d.get("id") and o["status"] == "sent"]
        if others:
            o = others[0]
            where = {"sent": "already sent to Tally", "verified": "verified", "draft": "a draft"}.get(o["status"], o["status"])
            add("error", f"Invoice {no} is also on {'a manual invoice' if is_manual(o) else 'DR ' + o['dr_no']} ({where}) "
                         "- give this one another number")
    q, dq = float(d.get("qty") or 0), float(d.get("dr_qty") or 0)
    if q <= 0:
        add("error", "Quantity is 0")
    elif dq and q > dq:
        add("error", f"Quantity {q:g} is more than the DR quantity {dq:g}")
    elif dq and q < dq:
        add("warn", f"Part supply: {q:g} of the DR's {dq:g}")
    pk, pc = float(d.get("packages") or 0), float(d.get("pieces") or 0)
    other = bool(PARTIES.get(d.get("plant") or ""))
    q = total_qty(d)
    if not pk:
        add("info" if other else "error", "No of packages not entered")
    if not pc:
        add("info" if other else "error", "No of pieces not entered")
    for i, x in enumerate(extra_lines(d), 2):
        miss = [w for w, k in (("part", "part"), ("Tally item", "item_name"), ("quantity", "qty"), ("rate", "rate"))
                if not x.get(k)]
        if miss:
            add("error", f"Part {i}: {', '.join(miss)} not entered")
    if pk and pc and abs(pk * pc - q) > 0.001 and not extra_lines(d):
        add("warn", f"Packages × pieces = {pk * pc:g}, not the total {q:g}")
    if is_manual(d):
        if not d.get("part"):
            add("error", "Part not entered")
        if not d.get("po_no"):
            add("error", "PO not entered")
    elif not re.search(rf"DR\s*{re.escape(d.get('dr_no') or '')}", d.get("remarks") or ""):
        add("warn", "Remarks do not carry the DR number")
    if (d.get("total") or 0) > EWAY_LIMIT:
        add("info", f"Over ₹{EWAY_LIMIT:,}: generate the e-way bill in Tally with the IRN")
    if d.get("_dr_done"):
        add("error", f"DR {d['dr_no']} is already invoiced in Tally ({d['_dr_done']})")
    return out


# ---------------------------------------------------------------- drafts
def _rate(po_no, part, inv_date):
    it = one("SELECT blocks, rate FROM po_items WHERE po_no=? AND part=?", (po_no, part))
    if not it:
        return None
    try:
        r = price_on(json.loads(it["blocks"] or "[]"), inv_date)
    except Exception:  # noqa: BLE001
        r = None
    return r


def po_line(po_no, part):
    """The PO's line for a part: description, HSN and GST % (HSN / GST are on capital-goods / development POs)."""
    if not part:
        return {}
    return one("SELECT descr, hsn, gst FROM po_items WHERE po_no=? AND part=?", (po_no or "", part)) or {}


def _plant(po_no):
    h = one("SELECT plant FROM po_headers WHERE po_no=?", (po_no,))
    p = (h or {}).get("plant") or ""
    if not p:
        p = "MDU" if po_no.startswith("103") else "DBR" if po_no.startswith("121") else ""
    return p


def _po_of(plant):
    """The plant's TAFE PO (the one its DR invoices are on)."""
    for po in PO_ORDER_DATE:
        if _plant(po) == plant:
            return po
    return ""


def _manual_fill(d, part_changed=True):
    """A manual invoice's part / PO -> description, Tally item, GST, PO price (as for a DR invoice)."""
    part = (d.get("part") or "").strip().upper()
    d["part"] = part
    if not part:
        return
    if part_changed:
        it = one("SELECT descr FROM po_items WHERE po_no=? AND part=?", (d.get("po_no") or "", part)) or \
            one("SELECT descr FROM po_items WHERE part=? LIMIT 1", (part,))
        h = history([part]).get(part) or {}
        name, dsc = item_for_part(part)
        d["descr"] = (it or {}).get("descr") or dsc or d.get("descr") or ""
        d["item_name"] = name or d.get("item_name") or ""
        other = PARTIES.get(d.get("plant") or "")
        d["gst_rate"] = float(other["gst"]) if other else (h.get("gst") or (18.0 if part in GST18 else 5.0))
        pl = po_line(d.get("po_no"), part)
        if pl.get("gst"):                     # the PO gives the HSN and its GST: that wins
            d["gst_rate"] = float(pl["gst"])
        d["last_rate"], d["last_inv"] = h.get("last_rate"), h.get("last_inv")
    r = _rate(d.get("po_no") or "", part, d.get("price_date") or d.get("inv_date"))
    d["rate_po"] = r
    if r is not None:
        d["rate"] = r


def _party_defaults(d, code):
    """Switch a manual invoice to a TAFE plant or another party: its PO, PO date, title and GST."""
    d["plant"] = code
    if code in TAFE_PLANTS:
        d["po_no"], d["po_date"], d["title"] = _po_of(code), None, DEFAULT_TITLE
    else:
        p = PARTIES[code]
        d["po_no"], d["po_date"], d["title"] = p["po_no"], p["po_date"], p["title"]
        d["gst_rate"] = float(p["gst"])
        d["party"] = p["party"]


def _line_patch(d, patch):
    """+ Add part / remove a part / change a part's part no, Tally item, quantity or rate (2nd, 3rd ... parts)."""
    ex = extra_lines(d)
    if patch.get("line_add"):
        ex.append(dict(part="", item_name="", descr="", qty=None, rate=None))
    if patch.get("line_del") is not None:
        i = int(patch["line_del"]) - 2
        if 0 <= i < len(ex):
            ex.pop(i)
    if patch.get("line") is not None and patch.get("field") in ("part", "item_name", "qty", "rate"):
        i = int(patch["line"]) - 2
        if 0 <= i < len(ex):
            x, f, v = ex[i], patch["field"], patch.get("value")
            if f in ("qty", "rate"):
                x[f] = float(v) if str(v).strip() not in ("", "None") else None
            elif f == "item_name":
                x[f] = tally_item(str(v or "").strip(), x.get("part"))
            else:
                x["part"] = str(v or "").strip().upper()
                name, dsc = item_for_part(x["part"])
                it = one("SELECT descr FROM po_items WHERE po_no=? AND part=?", (d.get("po_no") or "", x["part"]))
                x["item_name"] = name or x.get("item_name") or ""
                x["descr"] = (it or {}).get("descr") or dsc or ""
                pl = po_line(d.get("po_no"), x["part"])
                x["hsn"], x["gst"] = pl.get("hsn"), pl.get("gst")
                r = _rate(d.get("po_no") or "", x["part"], d.get("price_date") or d.get("inv_date"))
                if r is not None:
                    x["rate"] = r
    d["extra"] = json.dumps(ex) if ex else None


def _manual_patch(d, patch):
    if any(k in patch for k in ("line_add", "line_del", "line")):
        _line_patch(d, patch)
    code = patch.get("plant")
    if code and code != d.get("plant") and (code in TAFE_PLANTS or code in PARTIES):
        _party_defaults(d, code)
    if "po_no" in patch:
        d["po_no"] = str(patch["po_no"] or "").strip()
        if d["po_no"] and d.get("plant") in TAFE_PLANTS and _plant(d["po_no"]) in TAFE_PLANTS:
            d["plant"] = _plant(d["po_no"])
    if "po_date" in patch:
        d["po_date"] = (patch.get("po_date") or "").strip() or None
    if "descr" in patch:
        d["descr"] = str(patch["descr"] or "").strip()
    if "part" in patch or "po_no" in patch or "plant" in patch:
        if "part" in patch:
            d["part"] = str(patch["part"] or "").strip()
        _manual_fill(d, part_changed="part" in patch or "po_no" in patch)
    if "po_no" in patch and extra_lines(d):
        # a new PO: the 2nd, 3rd ... parts take its description, HSN / GST and price too
        ex = extra_lines(d)
        for x in ex:
            p_ = (x.get("part") or "").strip().upper()
            pl = po_line(d.get("po_no"), p_)
            if pl:
                x["descr"] = pl.get("descr") or x.get("descr") or ""
                x["hsn"], x["gst"] = pl.get("hsn"), pl.get("gst")
            r = _rate(d.get("po_no") or "", p_, d.get("price_date") or d.get("inv_date"))
            if r is not None:
                x["rate"] = r
        d["extra"] = json.dumps(ex)


def add_manual(plant="", inv_date=None, price_date=None):
    """+ Manual invoice: a blank invoice with no DR (office fills part, quantity, packing ...), numbered and sent
    to Tally like the others, so the invoice numbers stay one unbroken run."""
    plant = plant if plant in TAFE_PLANTS or plant in PARTIES else "MDU"
    inv_date = inv_date or date.today().isoformat()
    con = get_db()
    n = 1 + max([int(r["dr_no"][len(MANUAL):]) for r in rows("SELECT dr_no FROM drinv_drafts WHERE dr_no LIKE ?",
                                                                (MANUAL + "%",)) if r["dr_no"][len(MANUAL):].isdigit()] or [0])
    d = dict(dr_no=f"{MANUAL}{n}", part="", plant=plant, po_no=_po_of(plant), descr="", bin="", dr_req=None,
             dr_size=None, dr_qty=None, item_name="", gst_rate=5.0, inv_no="", inv_date=inv_date, qty=None, pieces=None,
             packages=None, kgs="", rate=None, rate_po=None, remarks="", status="draft", file_name="manual",
             created_by=_user(), created_at=_now(), title=DEFAULT_TITLE,
             price_date=price_date if price_date and price_date != inv_date else None)
    _party_defaults(d, plant)
    compute(d)
    d["issues"] = json.dumps(check(d))
    cols = list(d)
    con.execute(f"INSERT INTO drinv_drafts({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                tuple(d[c] for c in cols))
    con.commit()
    r = one("SELECT * FROM drinv_drafts WHERE dr_no=?", (d["dr_no"],))
    who = plant if plant in TAFE_PLANTS else PARTIES[plant]["party"]
    log_event("Manual invoice", f"New manual invoice (no DR) for {who}", [f"Manual {plant}"], [snap(r)])
    return _row(r)


def add_pdf(name, data, inv_date=None, price_date=None):
    """One DR PDF -> drafts (one per part). price_date: take the PO price valid on this day instead of the
    invoice date (e.g. the old price before a revision). -> message."""
    lines = dr_pdf.parse_pdf(data)
    if not lines:
        raise ValueError("Not a TAFE Delivery Request (no DR number / part lines found)")
    return add_lines(lines, name, inv_date, price_date)


def add_lines(lines, name, inv_date=None, price_date=None):
    """The lines of ONE DR (from its PDF, or picked from Pending DRs) -> drafts, one per part."""
    inv_date = inv_date or date.today().isoformat()
    hist = history([x["part"] for x in lines])
    done = dr_invoiced({x["dr_no"] for x in lines})
    con = get_db()
    made, skipped, others = 0, 0, set()
    new_ids, old_rows = [], []
    for x in lines:
        ex = one("SELECT * FROM drinv_drafts WHERE dr_no=? AND part=?", (x["dr_no"], x["part"]))
        if ex:
            skipped += 1
            old_rows.append(ex)
            if (ex.get("created_by") or "") != _user():
                others.add(ex.get("created_by") or "someone else")
            continue
        h = hist.get(x["part"]) or {}
        rate = _rate(x["order_no"], x["part"], price_date or inv_date)
        gst = h.get("gst") or (18.0 if x["part"] in GST18 else 5.0)
        d = dict(dr_no=x["dr_no"], part=x["part"], plant=_plant(x["order_no"]), po_no=x["order_no"],
                 descr=x["descr"], bin=x["bin"], dr_req=x["req"], dr_size=x["size"], dr_qty=x["qty"],
                 item_name=h.get("item_name") or "", gst_rate=gst, inv_no="", inv_date=inv_date, qty=x["qty"],
                 pieces=None, packages=None, kgs="", rate=rate, rate_po=rate,   # entered by the office (packing)
                 remarks=remarks_for(h, x["req"], x["dr_no"], x["bin"]), status="draft", file_name=name,
                 created_by=_user(), created_at=_now(), last_rate=h.get("last_rate"), last_inv=h.get("last_inv"),
                 title=DEFAULT_TITLE, price_date=price_date if price_date and price_date != inv_date else None)
        compute(d)
        d["_dr_done"] = done.get(x["dr_no"])
        d["issues"] = json.dumps(check(d))
        d.pop("_dr_done")
        cols = list(d)
        con.execute(f"INSERT INTO drinv_drafts({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                    tuple(d[c] for c in cols))
        made += 1
        new_ids.append((x["dr_no"], x["part"]))
    con.commit()
    dr = lines[0]["dr_no"]
    msg = f"DR {dr}: {made} invoice draft{'s' if made != 1 else ''}"
    if skipped:
        msg += f" ({skipped} already here" + (f", made by {', '.join(sorted(others))}" if others else "") + ")"
    if dr in done:
        msg += f" - already invoiced in Tally as {done[dr]}"
    from . import dqms_link
    dqms_link.push_drs(lines, name)                     # the same DR for DQMS Upload
    made_rows = [snap(r) for r in rows(f"SELECT * FROM drinv_drafts WHERE dr_no IN ({','.join('?' * len(lines))})",
                                       tuple(x["dr_no"] for x in lines)) if (r["dr_no"], r["part"]) in set(new_ids)]
    if made:
        log_event("Uploaded DR", f"{name}: {msg}", [f"DR {k[0]} {k[1]}" for k in new_ids], made_rows)
    if skipped:                                         # History > "DR already uploaded": what was there, by whom
        who = {(r.get("created_by") or "someone else") for r in old_rows}
        log_event("DR already uploaded",
                  f"{name}: DR {dr} - {skipped} line(s) already uploaded by {', '.join(sorted(who))}"
                  + (f" (already invoiced in Tally as {done[dr]})" if dr in done else ""),
                  [r.get("inv_no") or f"DR {r['dr_no']} {r['part']}" for r in old_rows],
                  [dict(snap(r), remarks=f"Uploaded earlier by {r.get('created_by') or '?'} on "
                                         f"{(r.get('created_at') or '')[:16].replace('T', ' ')} - {r.get('status')}")
                   for r in old_rows])
    return dict(message=msg, made=made, skipped=skipped, po_no=lines[0].get("order_no") or "")


def price_periods(blocks):
    """PO price blocks -> [dict(from='2026-08-01', to='9999-12-31', rate=154.62)], oldest first."""
    out = []
    for b in blocks or []:
        try:
            f = "-".join(reversed(b["frm"].split(".")))
            t = "-".join(reversed(b["to"].split(".")))
            out.append(dict(**{"from": f}, to=t, rate=round(sum(b["conds"].values()), 2)))
        except Exception:  # noqa: BLE001
            continue
    return sorted(out, key=lambda x: x["from"])


def _add_periods(ds):
    """Each draft gets its PO line's price periods, so the price date can be picked in the list."""
    keys = sorted({(d["po_no"], d["part"]) for d in ds if d.get("status") != "sent"})
    got = {}
    for i in range(0, len(keys), 100):
        part = keys[i:i + 100]
        q = " OR ".join("(po_no=? AND part=?)" for _ in part)
        for r in rows(f"SELECT po_no, part, blocks FROM po_items WHERE {q}", tuple(v for k in part for v in k)):
            try:
                got[(r["po_no"], r["part"])] = price_periods(json.loads(r["blocks"] or "[]"))
            except Exception:  # noqa: BLE001
                pass
    for d in ds:
        d["periods"] = got.get((d["po_no"], d["part"]), [])


def price_dates():
    """Every day a TAFE PO price starts (the PO's price blocks), newest first, with how many PO lines change
    price that day: [['2026-08-01', 412], ['2026-04-01', 980], ...]. Kept until the POs change."""
    from ..services.cache import cached

    def build():
        n = {}
        for r in rows("SELECT blocks FROM po_items WHERE blocks IS NOT NULL AND blocks != ''"):
            try:
                for p in price_periods(json.loads(r["blocks"] or "[]")):
                    if p["from"] and p["from"] < "9999":
                        n[p["from"]] = n.get(p["from"], 0) + 1
            except Exception:  # noqa: BLE001
                continue
        return sorted(([d, c] for d, c in n.items()), reverse=True)
    try:
        return cached("drinv.price_dates", ("po_items",), build)
    except Exception:  # noqa: BLE001
        return []


def po_dates(ds=()):
    """The date of each PO the invoices here are on - the date printed on the PO (1030000676 / 01.07.2017, the
    same date Tally's order date gets): [['1030000676', '2017-07-01'], ...]."""
    pos = sorted({d.get("po_no") for d in ds if d.get("po_no")} | set(PO_ORDER_DATE))
    out = []
    try:
        got = {r["po_no"]: r["po_date"] for r in rows(
            f"SELECT po_no, po_date FROM po_headers WHERE po_no IN ({','.join('?' * len(pos))})", tuple(pos))} if pos else {}
    except Exception:  # noqa: BLE001
        got = {}
    for po in pos:
        if PO_ORDER_DATE.get(po):
            d = PO_ORDER_DATE[po]
            out.append([po, f"{d[:4]}-{d[4:6]}-{d[6:]}"])
            continue
        m = re.match(r"(\d\d)\.(\d\d)\.(\d{4})", got.get(po) or "")
        if m:
            out.append([po, f"{m.group(3)}-{m.group(2)}-{m.group(1)}"])
    return out


def set_price_date(ids, price_date):
    """Price date for many invoices at once ('' = the invoice date again)."""
    n = 0
    for did in ids:
        try:
            update(int(did), {"price_date": price_date or ""})
            n += 1
        except ValueError:
            pass
    log_event("Price date", f"{n} invoice(s): PO price as on {price_date or 'the invoice date'}")
    return n


def _row(r):
    r = dict(r)
    r["issues"] = json.loads(r.get("issues") or "[]")
    return r


def recheck(ids=None):
    """Re-run the checks on open drafts (numbers taken, invoices pulled from Tally since)."""
    cfg = config()
    where = "WHERE status<>'sent'" + (f" AND id IN ({','.join('?' * len(ids))})" if ids else "")
    ds = rows(f"SELECT * FROM drinv_drafts {where}", tuple(ids or ()))
    taken = {}                                     # invoice no -> every draft that has it
    for r in rows("SELECT id, inv_no, dr_no, status FROM drinv_drafts WHERE inv_no<>''"):
        taken.setdefault(r["inv_no"].strip(), []).append(r)
    done = dr_invoiced({d["dr_no"] for d in ds})
    con = get_db()
    for d in ds:
        d["_dr_done"] = done.get(d["dr_no"])
        iss = check(d, cfg, taken)
        status = d["status"]
        if status == "verified" and any(i["level"] == "error" for i in iss):
            status = "draft"
        con.execute("UPDATE drinv_drafts SET issues=?, status=? WHERE id=?", (json.dumps(iss), status, d["id"]))
    con.commit()


def listing(status="", owner=None):
    where, args = [], []
    if status:
        where.append("status=?")
        args.append(status)
    if owner is not None:
        where.append("created_by=?")
        args.append(owner)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    q = "SELECT * FROM drinv_drafts" + w + " ORDER BY status='sent', inv_no='', inv_no, id"
    ds = [_row(r) for r in rows(q, tuple(args))]
    _add_periods(ds)
    for d in ds:
        d["pack"] = parse_remarks(d.get("remarks"))
        if is_manual(d) and d.get("po_no") and d.get("status") != "sent":
            pl = po_line(d["po_no"], (d.get("part") or "").strip().upper())
            d["po_hsn"], d["po_gst"] = pl.get("hsn"), pl.get("gst")
    ow = (" WHERE created_by=?", (owner,)) if owner is not None else ("", ())
    cnt = {r["status"]: r["n"] for r in rows(f"SELECT status, COUNT(*) n FROM drinv_drafts{ow[0]} GROUP BY status", ow[1])}
    return dict(drafts=ds, counts=cnt, next_no=next_number(), config=public_config(), history=history_log(owner=owner),
                everyone=owner is None,
                price_dates=price_dates(), po_dates=po_dates(ds))


def public_config():
    c = config()
    t = c.get("templates") or {}
    return dict(vtype=c["vtype"], company=c["company"], plants=c["plants"], parties=c.get("parties") or {},
                learned={p: dict(from_inv=v.get("from_inv"), at=v.get("at"), fields=[f["desc"] for f in v.get("udf", [])],
                                 address=bool(v.get("has_address")))
                         for p, v in t.items()},
                last_learn=c.get("last_learn") or "",
                builtin=[ds for _, ds, _, _ in VOUCHER_UDF + ITEM_UDF],
                crates=crate_types())


def update(did, patch):
    d = one("SELECT * FROM drinv_drafts WHERE id=?", (did,))
    if not d:
        raise ValueError("Draft not found")
    if d["status"] == "sent":
        raise ValueError("Already sent to Tally - change it in Tally")
    if is_manual(d):
        _manual_patch(d, patch)
    for k in EDITABLE:
        if k in patch and k not in ("pack_kind", "pack_crate", "pack_nos"):
            v = patch[k]
            if k in ("qty", "pieces", "packages", "rate", "gst_rate"):
                v = float(v) if str(v).strip() not in ("", "None") else None
            d[k] = v.strip() if isinstance(v, str) else v
    if patch.get("item_name"):                    # typed with other spaces / case: keep Tally's own spelling
        d["item_name"] = tally_item(d["item_name"], d.get("part"))
    if "price_date" in patch:
        d["price_date"] = (patch.get("price_date") or "").strip() or None
    on = d.get("price_date") or d["inv_date"]             # the day whose PO price is used
    if ("inv_date" in patch or "price_date" in patch) and "rate" not in patch:
        r = _rate(d["po_no"], d["part"], on)
        d["rate"] = d["rate_po"] = r
    elif "inv_date" in patch or "price_date" in patch:
        d["rate_po"] = _rate(d["po_no"], d["part"], on)
    q = float(d.get("qty") or 0)
    if "packages" in patch and "pieces" not in patch and d.get("packages") and q % float(d["packages"]) == 0:
        d["pieces"] = q / float(d["packages"])
    elif "pieces" in patch and "packages" not in patch and d.get("pieces") and q % float(d["pieces"]) == 0:
        d["packages"] = q / float(d["pieces"])
    elif "qty" in patch and "pieces" not in patch and "packages" not in patch and float(d.get("packages") or 0) == 1:
        d["pieces"] = q
    elif "qty" in patch and "pieces" not in patch and "packages" not in patch and d.get("pieces") \
            and q % float(d["pieces"]) == 0:
        d["packages"] = q / float(d["pieces"])
    if any(k in patch for k in ("pack_kind", "pack_crate", "pack_nos")) and "remarks" not in patch:
        cur = parse_remarks(d.get("remarks"))
        kind = patch.get("pack_kind") or cur["kind"]
        crate = patch.get("pack_crate") or (cur["crate"] if kind == "crate" else "")
        if kind == "crate" and not crate:
            crate = (crate_types() or [{}])[0].get("crate", "")
        nos = patch.get("pack_nos") or cur["nos"] or d.get("packages") or 1
        if kind in ("crate", "carton"):
            d["remarks"] = build_remarks(kind, crate, nos, d["dr_no"])
    elif ("packages" in patch or "pieces" in patch or "qty" in patch) and "remarks" not in patch:
        cur = parse_remarks(d.get("remarks"))
        if cur["kind"] in ("crate", "carton") and d.get("packages"):
            d["remarks"] = build_remarks(cur["kind"], cur["crate"], d["packages"], d["dr_no"])
    compute(d)
    d["status"] = "draft"
    cols = [c for c in d if c != "id"]
    get_db().execute(f"UPDATE drinv_drafts SET {','.join(c + '=?' for c in cols)} WHERE id=?",
                     tuple(d[c] for c in cols) + (did,))
    get_db().commit()
    recheck()
    return _row(one("SELECT * FROM drinv_drafts WHERE id=?", (did,)))


def number_from(start, ids):
    """Give the drafts (in the order given) invoice numbers start, start+1, ... ('16297/26-27'), skipping a
    number that Tally or another draft already has."""
    m = re.match(r"^(\d+)(/.*)?$", (start or "").strip())
    if not m:
        raise ValueError("Start number like 16297/26-27")
    n, suf = int(m.group(1)), m.group(2) or ""
    con = get_db()
    given = []
    for did in ids:
        con.execute("UPDATE drinv_drafts SET inv_no=?, status='draft' WHERE id=? AND status<>'sent'", (f"{n}{suf}", did))
        given.append(f"{n}{suf}")
        n += 1
    _clear_others(con, given, ids)
    con.commit()
    log_event("Numbered", f"{len(ids)} invoice(s): {given[0] if given else ''} to {given[-1] if given else ''}", given)
    recheck()


def verify(ids, on=True, force=False):
    """on: draft -> verified (blocked by errors). off: back to draft; force also takes back an invoice marked
    'sent' (after it was deleted in Tally, to send it again)."""
    recheck(ids)
    con = get_db()
    bad, done, snaps = [], [], []
    for d in rows(f"SELECT * FROM drinv_drafts WHERE id IN ({','.join('?' * len(ids))})", tuple(ids)):
        if d["status"] == "sent" and not (force and not on):
            continue
        if on and any(i["level"] == "error" for i in json.loads(d["issues"] or "[]")):
            bad.append(d["inv_no"] or f"DR {d['dr_no']}")
            continue
        con.execute("UPDATE drinv_drafts SET status=?, verified_by=?, verified_at=?, tally_msg=? WHERE id=?",
                    ("verified" if on else "draft", _user() if on else None, _now() if on else None,
                     None if d["status"] == "sent" else d.get("tally_msg"), d["id"]))
        done.append(d["inv_no"] or f"DR {d['dr_no']}")
        if d["status"] == "sent":
            from . import dqms_link
            dqms_link.remove_invoice(d["inv_no"])
        snaps.append(dict(snap(d), status="verified" if on else "draft"))
    con.commit()
    if done:
        log_event("Verified" if on else ("Back to draft (was in Tally)" if force else "Back to draft"),
                  f"{len(done)} invoice(s)", done, snaps)
    return bad


def remove(ids):
    gone_rows = rows(f"SELECT * FROM drinv_drafts WHERE status<>'sent' AND id IN ({','.join('?' * len(ids))})", tuple(ids))
    gone = [d["inv_no"] or f"DR {d['dr_no']}" for d in gone_rows]
    get_db().execute(f"DELETE FROM drinv_drafts WHERE status<>'sent' AND id IN ({','.join('?' * len(ids))})", tuple(ids))
    get_db().commit()
    if gone:
        log_event("Deleted drafts", f"{len(gone)} draft(s)", gone, [snap(d) for d in gone_rows])


# ---------------------------------------------------------------- Tally
def _x(s):
    # tabs / line breaks as character references: Tally reads a plain tab in the XML as a space, so a stock item
    # named '1887A01101 - <tab>ASSY   SUCTION PIPE' was not found ("Stock Item ... does not exist")
    return (html.escape(str(s if s is not None else ""), quote=False)
            .replace("\t", "&#9;").replace("\r", "&#13;").replace("\n", "&#10;"))


def _squash(name):
    """A name to compare with: no spaces or tabs at all, upper case ('1887A01101 - ASSY SUCTION PIPE' ==
    '1887A01101 -\tASSY   SUCTION PIPE')."""
    return re.sub(r"\s+", "", str(name or "")).upper()


def tally_item(name, part=""):
    """Tally's own spelling of a stock item: the name as it is in Tally (from its invoices and stock list),
    matched without spaces and case, so extra / missing spaces or tabs never make Tally refuse the invoice.
    The name as given when Tally has no such item."""
    key = _squash(name)
    if not key:
        return name
    pk = (part or str(name).split("-")[0]).strip().upper()
    cands = []
    try:
        if pk:
            cands += [r["item_name"] for r in rows(
                "SELECT item_name, MAX(inv_key) k FROM gp_tally_lines WHERE part=? GROUP BY item_name ORDER BY k DESC",
                (pk,))]
            cands += [r["item"] for r in rows("SELECT DISTINCT item FROM gp_tally_stock WHERE item LIKE ?",
                                              (pk + "%",))]
    except Exception:  # noqa: BLE001 - no Tally copy yet: send the name as it is
        return name
    for c in cands:
        if c and _squash(c) == key:
            return c
    return name


def _tdate(iso):
    return iso.replace("-", "")


def _num(v):
    v = float(v or 0)
    return f"{v:.0f}" if v == int(v) else f"{v:g}"


# what a real TAFE invoice carries about the buyer / consignee (copied from it when the format is learned)
PARTY_PREFIX = ("PARTY", "CONSIGNEE", "BASICBUYER", "BUYER", "BASICBASEPARTY")
PARTY_TAGS = ("STATENAME", "COUNTRYOFRESIDENCE", "PLACEOFSUPPLY", "GSTREGISTRATIONTYPE", "VCHGSTCLASS")
SKIP_TAGS = {"PARTYLEDGERNAME", "BASICBUYERNAME"}          # written by the hub itself


def _role(desc):
    k = re.sub(r"[^A-Z]", "", (desc or "").upper())
    if k.startswith("PO") and ("NUMBER" in k or k.endswith("NO")):
        return "po"
    if "PICES" in k or "PIECES" in k:
        return "pieces"
    if "PACKAGE" in k or "PACKEGE" in k:
        return "packages"
    if "TOTALNOS" in k or k == "NOS":
        return "qty"
    if "KG" in k:
        return "kgs"
    if "TITLE" in k:
        return "title"
    return "fixed"


def _norm(s):
    return re.sub(r"\s+", " ", html.unescape(s or "")).strip().lower()


def learn(text, company=""):
    """A Tally Day Book answer -> per plant, what its newest GST SALES NEW invoice to TAFE carries:
    the user-defined fields (PO NUMBER, Title, NO OF PICES, ...), buyer / consignee details and address,
    unit and godown. When nothing matches, the answer is described (what Tally sent) so it can be put right."""
    cfg = config()
    err = re.search(r"<LINEERROR>(.*?)</LINEERROR>", text or "", re.S)
    if err:
        msg = f"Tally said: {html.unescape(err.group(1)).strip()}"
        save_config(dict(last_learn=msg))
        return dict(ok=False, learned=[], message=msg)
    party_plant = {_norm(v["party"]): p for p, v in cfg["plants"].items()}
    vt_want = _norm(cfg["vtype"])
    learned, types, parties, n = {}, {}, {}, 0
    for m in re.finditer(r"<VOUCHER\b([^>]*)>(.*?)</VOUCHER>", text or "", re.S):
        n += 1
        attrs, v = m.group(1), m.group(2)
        vt = re.search(r"<VOUCHERTYPENAME>(.*?)</VOUCHERTYPENAME>", v)
        vt = _norm(vt.group(1)) if vt else _norm((re.search(r'VCHTYPE="([^"]*)"', attrs) or [None, ""])[1])
        types[vt] = types.get(vt, 0) + 1
        pl = None
        for tag in ("PARTYLEDGERNAME", "PARTYNAME", "BASICBUYERNAME"):
            mm = re.search(rf"<{tag}>(.*?)</{tag}>", v)
            if mm and _norm(mm.group(1)) in party_plant:
                pl = party_plant[_norm(mm.group(1))]
                break
            if mm and tag == "PARTYLEDGERNAME":
                parties[_norm(mm.group(1))] = 1
        if vt != vt_want or not pl or pl in learned:
            continue
        head = re.sub(r"<(ALLINVENTORYENTRIES|LEDGERENTRIES|ALLLEDGERENTRIES|INVENTORYENTRIES)\.LIST>.*?"
                      r"</\1\.LIST>", "", v, flags=re.S)
        udf = []
        for u in re.finditer(r"<(UDF:[A-Za-z0-9_]+)\.LIST([^>]*)>\s*<\1([^>]*)>(.*?)</\1>\s*</\1\.LIST>", head, re.S):
            desc = re.search(r'DESC="`?([^"`]*)`?"', u.group(2) + u.group(3))
            desc = desc.group(1) if desc else u.group(1)[4:]
            udf.append(dict(tag=u.group(1), list_attrs=u.group(2), attrs=u.group(3), desc=desc,
                            sample=html.unescape(u.group(4)), role=_role(desc)))
        tags = {}
        for t, val in re.findall(r"<([A-Z][A-Z0-9]*)>([^<]*)</\1>", head):
            if not val.strip() or t in SKIP_TAGS:
                continue
            if t.startswith(PARTY_PREFIX) or t in PARTY_TAGS:
                tags.setdefault(t, f"<{t}>{val}</{t}>")
        has_addr = False
        for mm in re.finditer(r"<([A-Z]*ADDRESS)\.LIST\b[^>]*>(.*?)</\1\.LIST>", head, re.S):
            if "EWAY" in mm.group(1) or not re.sub(r"<[^>]+>|\s", "", mm.group(2)):
                continue
            tags.setdefault(mm.group(1) + ".LIST", mm.group(0))
            has_addr = True
        unit = re.search(r"<BILLEDQTY>\s*[\d.]+\s*([A-Za-z.]+)\s*</BILLEDQTY>", v)
        god = re.search(r"<GODOWNNAME>(.*?)</GODOWNNAME>", v)
        od = re.search(r"<BASICORDERDATE>(\d{8})</BASICORDERDATE>", v)
        po = re.search(r"<BASICPURCHASEORDERNO>(.*?)</BASICPURCHASEORDERNO>", v)
        no = re.search(r"<VOUCHERNUMBER>(.*?)</VOUCHERNUMBER>", v)
        learned[pl] = dict(udf=udf, tags=tags, has_address=has_addr, unit=unit.group(1) if unit else cfg["unit"],
                           godown=html.unescape(god.group(1)) if god else "",
                           order_date=od.group(1) if od else "", order_po=po.group(1) if po else "",
                           order_list=bool(re.search(r"<INVOICEORDERLIST\.LIST>", v)),
                           from_inv=no.group(1) if no else "", at=_now())
    if not learned:
        top = ", ".join(f"{k or '?'} ({c})" for k, c in sorted(types.items(), key=lambda x: -x[1])[:6])
        msg = (f"No {cfg['vtype']} invoice to TAFE in Tally's answer{f' (company {company})' if company else ''}: "
               f"{n} voucher(s), {len(text or '') // 1024} KB" + (f"; types {top}" if n else "") +
               (f"; parties e.g. {', '.join(list(parties)[:4])}" if parties else "") +
               ("" if n else f"; Tally sent: {re.sub(r'<[^>]+>', ' ', (text or '')[:300]).strip()[:200] or 'nothing'}"))
        save_config(dict(last_learn=msg))
        return dict(ok=False, learned=[], message=msg)
    t = dict(cfg.get("templates") or {})
    t.update(learned)
    msg = "Learned from " + ", ".join(
        f"{p} invoice {v['from_inv']} (fields: {', '.join(u['desc'] for u in v['udf']) or 'none'}"
        f"{', address' if v['has_address'] else ''})" for p, v in sorted(learned.items()))
    save_config(dict(templates=t, last_learn=msg))
    log_event("Learned Tally format", msg)
    return dict(ok=True, learned=sorted(learned), message=msg)


def learn_request():
    """Day Book requests: per plant the last 3 days Tally had GST SALES NEW invoices to it (one request a day,
    small enough for the website), newest first. The browser stops once every plant is learned."""
    from ..grin.services.tally import daybook_request
    cfg = config()
    days = []
    for p in cfg["plants"].values():
        for r in rows("SELECT DISTINCT vdate d FROM gp_tally_vouchers WHERE vtype=? AND party=? AND cancelled=0 "
                      "ORDER BY vdate DESC LIMIT 3", (cfg["vtype"], p["party"])):
            if r["d"] and r["d"] not in days:
                days.append(r["d"])
    if not days:
        days = [date.today().isoformat()]
    days.sort(reverse=True)
    return [daybook_request(cfg["company"], date.fromisoformat(d), date.fromisoformat(d)) for d in days[:6]]


def _party_xml(pl, tp=None):
    """Buyer and consignee exactly as Tally fills them from the party ledger (copied from real invoices)."""
    name, state, pin, gstin = pl["party"], pl.get("state"), pl.get("pincode"), pl.get("gstin")
    vals = [("GSTREGISTRATIONTYPE", "Regular"), ("VATDEALERTYPE", "Regular"), ("STATENAME", state),
            ("COUNTRYOFRESIDENCE", "India"), ("PARTYGSTIN", gstin), ("PLACEOFSUPPLY", state), ("PARTYNAME", name),
            ("PARTYMAILINGNAME", name), ("PARTYPINCODE", pin), ("BILLTOPLACE", pl.get("place")),
            ("SHIPTOPLACE", pl.get("place")), ("CONSIGNEEGSTIN", gstin), ("CONSIGNEEMAILINGNAME", name),
            ("CONSIGNEEPINCODE", pin), ("CONSIGNEESTATENAME", state), ("CONSIGNEECOUNTRYNAME", "India"),
            ("BASICBASEPARTYNAME", name), ("CONSIGNEECSTNUMBER", pl.get("cst")), ("BUYERSCSTNUMBER", pl.get("cst")),
            ("TRADERCONSVATTINNO", pl.get("tin")), ("BASICBUYERSSALESTAXNO", pl.get("tin"))]
    out = [f"<{t}>{_x(v)}</{t}>" for t, v in vals if v]
    if pl.get("address"):
        out.append('<ADDRESS.LIST TYPE="String">' + "".join(f"<ADDRESS>{_x(a)}</ADDRESS>" for a in pl["address"])
                   + "</ADDRESS.LIST>")
        out.append('<BASICBUYERADDRESS.LIST TYPE="String">' +
                   "".join(f"<BASICBUYERADDRESS>{_x(a)}</BASICBUYERADDRESS>" for a in pl["address"]) +
                   "</BASICBUYERADDRESS.LIST>")
    return "\n".join(out)


def _ledger(name, amount, party=False):
    """Party / tax line. Tally: debit = negative amount + deemed positive Yes."""
    dp = "Yes" if amount < 0 else "No"
    extra = "<ISPARTYLEDGER>Yes</ISPARTYLEDGER>" if party else "<ISPARTYLEDGER>No</ISPARTYLEDGER>"
    rt = "" if party else "<ROUNDTYPE>Normal Rounding</ROUNDTYPE>"
    return (f"<LEDGERENTRIES.LIST>{rt}<LEDGERNAME>{_x(name)}</LEDGERNAME><ISDEEMEDPOSITIVE>{dp}</ISDEEMEDPOSITIVE>"
            f"{extra}<ISLASTDEEMEDPOSITIVE>{dp}</ISLASTDEEMEDPOSITIVE><AMOUNT>{amount:.2f}</AMOUNT>")


def _round_off(name, ro):
    """Round Off exactly like the office's invoices: always deemed positive No, the amount with its sign
    (-0.06 when the bill is rounded down, 0.42 when rounded up), Normal Rounding to 1 rupee. Sending it as a
    debit (Yes / -0.44) made Tally's invoice show +0.44 and a total 0.88 too high."""
    return (f"<LEDGERENTRIES.LIST><ROUNDTYPE>Normal Rounding</ROUNDTYPE><LEDGERNAME>{_x(name)}</LEDGERNAME>"
            f"<ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><ISPARTYLEDGER>No</ISPARTYLEDGER>"
            f"<ISLASTDEEMEDPOSITIVE>No</ISLASTDEEMEDPOSITIVE><ROUNDLIMIT> 1</ROUNDLIMIT>"
            f"<AMOUNT>{ro:.2f}</AMOUNT><VATEXPAMOUNT>{ro:.2f}</VATEXPAMOUNT></LEDGERENTRIES.LIST>\n")


def _udf(tag, desc, index, val):
    return (f'<{tag}.LIST DESC="`{desc}`" ISLIST="YES" TYPE="String" INDEX="{index}">'
            f'<{tag} DESC="`{desc}`">{_x(val)}</{tag}></{tag}.LIST>\n')


def voucher_xml(d, cfg=None):
    cfg = cfg or config()
    pl = plant_cfg(cfg, d["plant"])
    if not pl:
        raise ValueError(f"Unknown plant / party {d['plant']}")
    unit = cfg["unit"]
    godown = cfg.get("godown") or ""
    sales = pl["sales"].get(_num(d["gst_rate"])) or pl["sales"].get(str(int(d["gst_rate"])))
    if not sales:
        raise ValueError(f"No sales ledger for GST {d['gst_rate']}% ({d['plant']})")
    amt, total = d["amount"], d["total"]
    qty = f" {_num(d['qty'])} {unit}"
    vals = dict(po=d["po_no"], pieces=_num(d["pieces"]), packages=_num(d["packages"]), qty=_num(d["qty"]),
                title=(d.get("title") if d.get("title") is not None else DEFAULT_TITLE),
                durgaparty=pl.get("durgaparty") or "",
                rate=f"{d['rate']:.2f}", part=d["part"])
    udf = "".join(_udf(t, ds, ix, vals[r]) for t, ds, ix, r in VOUCHER_UDF if vals.get(r) not in (None, ""))
    vals["qty"] = _num(total_qty(d))
    lines = all_lines(d)
    od = (d.get("po_date") or "").replace("-", "") or PO_ORDER_DATE.get(d["po_no"]) or ""
    if not od:
        h = one("SELECT po_date FROM po_headers WHERE po_no=?", (d["po_no"],))
        mm = re.match(r"(\d\d)\.(\d\d)\.(\d{4})", (h or {}).get("po_date") or "")
        od = f"{mm.group(3)}{mm.group(2)}{mm.group(1)}" if mm else ""
    order = (f"<INVOICEORDERLIST.LIST>{f'<BASICORDERDATE>{od}</BASICORDERDATE>' if od else ''}"
             f"<BASICPURCHASEORDERNO>{_x(d['po_no'])}</BASICPURCHASEORDERNO></INVOICEORDERLIST.LIST>")
    # no <ORDERNO> on the item line: that links the item to a Tally SALES ORDER (see the 610.83 elbow, Nov 2026)
    items = ""
    for x in lines:              # one inventory line per part (a manual invoice may have several)
        xr = float(x.get("rate") or 0)
        xa = float((D(x.get("qty")) * D(xr)).quantize(Decimal("0.01"), ROUND_HALF_UP))
        xq = f" {_num(x.get('qty'))} {unit}"
        iv = dict(rate=f"{xr:.2f}", part=x.get("part") or "")
        item_udf = "".join(_udf(t, ds, ix, iv[r]) for t, ds, ix, r in ITEM_UDF if iv.get(r) not in (None, ""))
        batch = (f"<BATCHALLOCATIONS.LIST>{f'<GODOWNNAME>{_x(godown)}</GODOWNNAME>' if godown else ''}"
                 f"<BATCHNAME>Primary Batch</BATCHNAME>"
                 f"{f'<DESTINATIONGODOWNNAME>{_x(godown)}</DESTINATIONGODOWNNAME>' if godown else ''}"
                 f"<AMOUNT>{xa:.2f}</AMOUNT><ACTUALQTY>{xq}</ACTUALQTY><BILLEDQTY>{xq}</BILLEDQTY>"
                 f"<BATCHRATE>{xr:.2f}/{unit}</BATCHRATE></BATCHALLOCATIONS.LIST>")
        items += (f"<ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>{_x(tally_item(x.get('item_name'), x.get('part')))}"
                  f"</STOCKITEMNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>\n<ISLASTDEEMEDPOSITIVE>No</ISLASTDEEMEDPOSITIVE>\n"
                  f"<RATE>{xr:.2f}/{unit}</RATE><AMOUNT>{xa:.2f}</AMOUNT><ACTUALQTY>{xq}</ACTUALQTY><BILLEDQTY>{xq}</BILLEDQTY>\n"
                  f"{item_udf}{batch}\n<ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>{_x(sales)}</LEDGERNAME><ISDEEMEDPOSITIVE>No"
                  f"</ISDEEMEDPOSITIVE><ISLASTDEEMEDPOSITIVE>No</ISLASTDEEMEDPOSITIVE><AMOUNT>{xa:.2f}</AMOUNT>"
                  f"</ACCOUNTINGALLOCATIONS.LIST>\n</ALLINVENTORYENTRIES.LIST>\n")
    taxes = ""
    for led, v in ((cfg["cgst"], d["cgst"]), (cfg["sgst"], d["sgst"]), (cfg["igst"], d["igst"])):
        if v:
            taxes += _ledger(led, v) + f"<VATEXPAMOUNT>{v:.2f}</VATEXPAMOUNT></LEDGERENTRIES.LIST>\n"
    ro = d["round_off"] or 0
    if abs(ro) >= 0.005:
        taxes += _round_off(cfg["round_off"], ro)
    party_led = _ledger(pl["party"], -total, party=True)
    return f"""<VOUCHER VCHTYPE="{_x(cfg['vtype'])}" ACTION="Create" OBJVIEW="Invoice Voucher View">
<DATE>{_tdate(d['inv_date'])}</DATE><EFFECTIVEDATE>{_tdate(d['inv_date'])}</EFFECTIVEDATE>
<VOUCHERTYPENAME>{_x(cfg['vtype'])}</VOUCHERTYPENAME><VOUCHERNUMBER>{_x(d['inv_no'])}</VOUCHERNUMBER>
<PARTYLEDGERNAME>{_x(pl['party'])}</PARTYLEDGERNAME><BASICBUYERNAME>{_x(pl['party'])}</BASICBUYERNAME>
{_party_xml(pl)}
<NARRATION>{_x(d['remarks'])}</NARRATION><ISINVOICE>Yes</ISINVOICE>
<PERSISTEDVIEW>Invoice Voucher View</PERSISTEDVIEW><VCHENTRYMODE>Item Invoice</VCHENTRYMODE>
{order}
{udf}{party_led}
<BILLALLOCATIONS.LIST><NAME>{_x(d['inv_no'])}</NAME><BILLTYPE>New Ref</BILLTYPE><AMOUNT>{-total:.2f}</AMOUNT></BILLALLOCATIONS.LIST>
</LEDGERENTRIES.LIST>
{items}{taxes}</VOUCHER>"""


def import_xml(d, cfg=None):
    cfg = cfg or config()
    comp = f"<SVCURRENTCOMPANY>{_x(cfg['company'])}</SVCURRENTCOMPANY>" if cfg.get("company") else ""
    return (f"<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC>"
            f"<REPORTNAME>Vouchers</REPORTNAME><STATICVARIABLES>{comp}</STATICVARIABLES></REQUESTDESC><REQUESTDATA>"
            f'<TALLYMESSAGE xmlns:UDF="TallyUDF">\n{voucher_xml(d, cfg)}\n</TALLYMESSAGE></REQUESTDATA></IMPORTDATA>'
            f"</BODY></ENVELOPE>")


def send_plan(ids):
    """Verified drafts -> [dict(id, inv_no, xml)] to post to Tally one by one. no_fields: plants whose invoice
    format (NO OF PICES, NO OF PACKAGES, TOTAL NOS ... fields) is not learned - those would reach Tally empty."""
    cfg = config()
    recheck(ids)
    out, skipped, plants = [], [], set()
    for d in rows(f"SELECT * FROM drinv_drafts WHERE id IN ({','.join('?' * len(ids))}) ORDER BY inv_no", tuple(ids)):
        if d["status"] != "verified":
            skipped.append(d["inv_no"] or f"DR {d['dr_no']}")
            continue
        plants.add(d["plant"])
        out.append(dict(id=d["id"], inv_no=d["inv_no"], xml=import_xml(d, cfg)))
    # the invoice format (TDL fields, party details, Round Off) is built in from Tally's real invoices
    return dict(items=out, skipped=skipped, need_learn=[], no_fields=[])


def tally_result(did, text):
    """Tally's answer to one import -> sent (CREATED 1) or the error kept on the draft."""
    def n(tag):
        m = re.search(rf"<{tag}>\s*(\d+)\s*</{tag}>", text or "")
        return int(m.group(1)) if m else 0
    errs = re.findall(r"<LINEERROR>(.*?)</LINEERROR>", text or "", re.S)
    created, altered = n("CREATED"), n("ALTERED")
    con = get_db()
    d = one("SELECT * FROM drinv_drafts WHERE id=?", (did,)) or {}
    if (created or altered) and not n("ERRORS"):
        con.execute("UPDATE drinv_drafts SET status='sent', sent_by=?, sent_at=?, tally_msg=? WHERE id=?",
                    (_user(), _now(), "Created in Tally", did))
        con.commit()
        log_event("Sent to Tally", d.get("inv_no") or "", [d.get("inv_no")], dict(snap(d), status="sent"))
        from . import dqms_link
        dqms_link.push_invoice(dict(d, status="sent"), config())   # DQMS gets the invoice, no PDF needed
        return dict(ok=True)
    msg = "; ".join(html.unescape(e).strip() for e in errs) or (text or "").strip()[:300] or "Tally gave no answer"
    con.execute("UPDATE drinv_drafts SET tally_msg=? WHERE id=?", (msg, did))
    con.commit()
    log_event("Tally refused", f"{d.get('inv_no')}: {msg}", [d.get("inv_no")], dict(snap(d), tally_msg=msg))
    return dict(ok=False, error=msg)


# ---------------------------------------------------------------- "Read Tally structure"
# Reads from Tally, through the bridge, exactly how it keeps a TAFE invoice: chosen invoices in full (Day Book,
# every field incl. the TDL fields Title / NO OF PICES ..., buyer / consignee address, Round Off line) and the
# party, Round Off and sales ledgers. Kept raw in drinv_samples (and data/tally_samples on the PC hub) so the
# hub's invoices can be made to match Tally exactly.
SAMPLE_MAX = 400_000


def structure_defaults():
    """Suggested invoices: the newest invoice typed in Tally for MDU and for DBR, and the newest sent by the hub."""
    cfg = config()
    hub_nos = {r["inv_no"] for r in rows("SELECT inv_no FROM drinv_drafts WHERE status='sent'")}
    out = []
    for p in cfg["plants"].values():
        for r in rows("SELECT vno FROM gp_tally_vouchers WHERE vtype=? AND party=? AND cancelled=0 "
                      "ORDER BY vdate DESC, vno DESC LIMIT 30", (cfg["vtype"], p["party"])):
            if r["vno"] not in hub_nos:
                out.append(r["vno"])
                break
    r = one("SELECT inv_no FROM drinv_drafts WHERE status='sent' ORDER BY sent_at DESC LIMIT 1")
    if r:
        out.append(r["inv_no"])
    return out


def _ledger_request(company, name):
    comp = f"<SVCURRENTCOMPANY>{_x(company)}</SVCURRENTCOMPANY>" if company else ""
    q = name.replace('"', "")
    return f"""<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>
<ID>SDEWHubOneLedger</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{comp}
</STATICVARIABLES><TDL><TDLMESSAGE><COLLECTION NAME="SDEWHubOneLedger" ISMODIFY="No"><TYPE>Ledger</TYPE>
<NATIVEMETHOD>*</NATIVEMETHOD><FETCH>*, Address.*, LedMailingDetails.*, LedGSTRegDetails.*, LanguageName.*</FETCH>
<FILTER>SDEWHubThisLedger</FILTER></COLLECTION>
<SYSTEM TYPE="Formulae" NAME="SDEWHubThisLedger">$Name = "{_x(q)}"</SYSTEM></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"""


def _voucher_request(company, vno):
    comp = f"<SVCURRENTCOMPANY>{_x(company)}</SVCURRENTCOMPANY>" if company else ""
    q = vno.replace('"', "")
    return f"""<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>
<ID>SDEWHubOneVoucher</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{comp}
<SVFROMDATE TYPE="Date">01-Apr-2026</SVFROMDATE><SVTODATE TYPE="Date">31-Mar-2027</SVTODATE>
</STATICVARIABLES><TDL><TDLMESSAGE><COLLECTION NAME="SDEWHubOneVoucher" ISMODIFY="No"><TYPE>Voucher</TYPE>
<NATIVEMETHOD>*</NATIVEMETHOD><FETCH>*, AllInventoryEntries.*, LedgerEntries.*, AllLedgerEntries.*, InvoiceOrderList.*</FETCH>
<FILTER>SDEWHubThisVoucher</FILTER></COLLECTION>
<SYSTEM TYPE="Formulae" NAME="SDEWHubThisVoucher">$VoucherNumber = "{_x(q)}"</SYSTEM></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"""


def structure_plan(nos):
    """-> requests for the browser (or the PC hub) to send to Tally: Day Book of each invoice's date, the same
    invoice as a collection, and the ledgers. Unknown invoice numbers are reported."""
    from ..grin.services.tally import daybook_request
    cfg = config()
    nos = [n.strip() for n in nos if n and n.strip()]
    reqs, unknown, dates = [], [], {}
    for n in nos:
        r = one("SELECT vdate FROM gp_tally_vouchers WHERE vno=? ORDER BY vdate DESC LIMIT 1", (n,)) or \
            one("SELECT inv_date vdate FROM drinv_drafts WHERE inv_no=?", (n,))
        if not r or not r["vdate"]:
            unknown.append(n)
            continue
        dates.setdefault(r["vdate"], []).append(n)
        reqs.append(dict(kind="voucher", ref=n, want=[n], xml=_voucher_request(cfg["company"], n)))
    for d, want in sorted(dates.items()):
        dd = date.fromisoformat(d)
        reqs.append(dict(kind="daybook", ref=d, want=want, xml=daybook_request(cfg["company"], dd, dd)))
    names = [p["party"] for p in cfg["plants"].values()] + [cfg["round_off"]] + \
            sorted({v for p in cfg["plants"].values() for v in p["sales"].values()})
    for nm in names:
        reqs.append(dict(kind="ledger", ref=nm, want=[], xml=_ledger_request(cfg["company"], nm)))
    return dict(requests=reqs, unknown=unknown)


def _summary(v):
    """What matters in one voucher: TDL (UDF) fields, address / party tags, the ledger lines as Tally wrote them."""
    head = re.sub(r"<(ALLINVENTORYENTRIES|INVENTORYENTRIES)\.LIST>.*?</\1\.LIST>", "", v, flags=re.S)
    udf = sorted(set(re.findall(r"<(UDF:[A-Za-z0-9_]+)\.LIST([^>]*)>", head)))
    addr = [re.sub(r"\s+", " ", m.group(0))[:300] for m in re.finditer(r"<([A-Z]*ADDRESS)\.LIST\b[^>]*>(.*?)</\1\.LIST>", head, re.S)
            if re.sub(r"<[^>]+>|\s", "", m.group(2))]
    led = []
    for m in re.finditer(r"<(LEDGERENTRIES|ALLLEDGERENTRIES)\.LIST>(.*?)</\1\.LIST>", v, re.S):
        b = m.group(2)
        f = dict(re.findall(r"<(LEDGERNAME|ISDEEMEDPOSITIVE|ISLASTDEEMEDPOSITIVE|ISPARTYLEDGER|AMOUNT|ROUNDTYPE|"
                            r"METHODTYPE|ROUNDLIMIT|VATEXPAMOUNT)>([^<]*)<", b))
        led.append(f)
    return dict(udf=[dict(tag=t, attrs=a.strip()) for t, a in udf], address=addr, ledgers=led,
                tags=sorted(set(t for t, val in re.findall(r"<([A-Z][A-Z0-9]*)>([^<]+)</\1>", head)
                                if val.strip() and t.startswith(("PARTY", "CONSIGNEE", "BASICBUYER", "BUYER", "STATE",
                                                                  "PLACEOFSUPPLY", "GSTREG", "COUNTRY")))))


def structure_save(kind, ref, text, want=None):
    """One Tally answer -> drinv_samples rows (the wanted invoices only, for a Day Book). -> short report."""
    from .. import config as hubconfig
    want = set(want or [])
    err = re.search(r"<LINEERROR>(.*?)</LINEERROR>", text or "", re.S)
    saved = []
    con = get_db()

    def keep(k, r, body, summ):
        body = body[:SAMPLE_MAX]
        con.execute("INSERT INTO drinv_samples(at, user, kind, ref, summary, text) VALUES(?,?,?,?,?,?)",
                    (_now(), _user(), k, r, json.dumps(summ), body))
        saved.append(dict(kind=k, ref=r, size=len(body), summary=summ))
        if not hubconfig.ON_VERCEL:        # the PC hub: also as files, data/tally_samples/
            try:
                import os
                d = os.path.join(hubconfig.DATA_DIR, "tally_samples")
                os.makedirs(d, exist_ok=True)
                fn = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{datetime.now():%Y%m%d_%H%M%S}_{k}_{r}") + ".xml"
                with open(os.path.join(d, fn), "w", encoding="utf-8") as fh:
                    fh.write(body)
            except Exception:  # noqa: BLE001
                pass

    if err or "<ENVELOPE" not in (text or "").upper():
        keep(kind + "-error", ref, text or "", dict(error=(html.unescape(err.group(1)) if err else (text or "")[:300])))
    elif kind in ("voucher", "daybook"):
        found = 0
        for m in re.finditer(r"<VOUCHER\b[^>]*>.*?</VOUCHER>", text, re.S):
            v = m.group(0)
            no = re.search(r"<VOUCHERNUMBER>(.*?)</VOUCHERNUMBER>", v)
            no = html.unescape(no.group(1)).strip() if no else ""
            if want and no not in want:
                continue
            found += 1
            keep(kind, no or ref, v, _summary(v))
        if not found:
            keep(kind + "-empty", ref, text[:SAMPLE_MAX], dict(error=f"None of {', '.join(sorted(want))} in Tally's answer",
                                                            vouchers=len(re.findall(r"<VOUCHER\b", text))))
    else:
        keep(kind, ref, text, dict(size=len(text)))
    con.commit()
    out = dict(saved=[dict(kind=x["kind"], ref=x["ref"], size=x["size"], summary=x["summary"]) for x in saved])
    if kind == "daybook" and not err:
        hub_nos = {r["inv_no"] for r in rows("SELECT inv_no FROM drinv_drafts WHERE status='sent'")}
        office = [x for x in saved if x["kind"] == "daybook" and x["ref"] not in hub_nos]
        if office:                       # an invoice typed in Tally: learn the format from it too
            out["learn"] = learn(text, "")
    return out


def samples(limit=60):
    return [dict(r, summary=json.loads(r["summary"] or "{}")) for r in
            rows("SELECT id, at, user, kind, ref, summary, LENGTH(text) size FROM drinv_samples ORDER BY id DESC LIMIT ?",
                 (limit,))]


def samples_text(ids=None):
    q = "SELECT * FROM drinv_samples" + (f" WHERE id IN ({','.join('?' * len(ids))})" if ids else "") + " ORDER BY id"
    parts = []
    for r in rows(q, tuple(ids or ())):
        parts.append(f"<!-- ===== #{r['id']} {r['kind']} {r['ref']} read {r['at']} by {r['user']} ===== -->\n{r['text']}\n")
    return "".join(parts)



# ---------------------------------------------------------------- invoice numbers straight from Tally
# Right before sending, the hub asks Tally for the GST SALES NEW numbers it has (this financial year, from 45 days
# ago - invoices typed by hand a minute ago included) and numbers the invoices from the next one. A number
# typed by hand is kept unless Tally already has it or it is not above Tally's last number.
def numbers_request():
    cfg = config()
    comp = f"<SVCURRENTCOMPANY>{_x(cfg['company'])}</SVCURRENTCOMPANY>" if cfg.get("company") else ""
    t = date.today()
    fy_end = date(t.year + (1 if t.month >= 4 else 0), 3, 31)
    d1 = max(date(fy_end.year - 1, 4, 1), t - timedelta(days=45))
    f = lambda d: d.strftime("%d-%b-%Y")  # noqa: E731
    return f"""<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>
<ID>SDEWHubInvNos</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{comp}
<SVFROMDATE TYPE="Date">{f(d1)}</SVFROMDATE><SVTODATE TYPE="Date">{f(fy_end)}</SVTODATE></STATICVARIABLES>
<TDL><TDLMESSAGE><COLLECTION NAME="SDEWHubInvNos" ISMODIFY="No"><TYPE>Voucher</TYPE>
<FETCH>Date, VoucherNumber, VoucherTypeName, Narration, PartyLedgerName, IsCancelled</FETCH><FILTER>SDEWHubIsInvType</FILTER></COLLECTION>
<SYSTEM TYPE="Formulae" NAME="SDEWHubIsInvType">$VoucherTypeName = "{_x(cfg['vtype'])}"</SYSTEM>
</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"""


def _split_no(v):
    m = re.match(r"^\s*(\d+)\s*(/\S*)?\s*$", v or "")
    return (int(m.group(1)), m.group(2) or "") if m else (None, "")


def tally_last(text):
    """Tally's answer -> dict(last='16296/26-27', next='16297/26-27', numbers=set, source).
    Only GST SALES NEW vouchers count (each voucher's own type is checked, in case Tally ignored the filter) and
    only numbers like 16296/26-27. The hub's own copy of Tally (kept up to date by the PC hub every 2 minutes)
    is taken too: the higher of the two wins."""
    err = re.search(r"<LINEERROR>(.*?)</LINEERROR>", text or "", re.S)
    if err:
        raise ValueError("Tally said: " + html.unescape(err.group(1)).strip())
    if "<ENVELOPE" not in (text or "").upper():
        raise ValueError("Tally gave no answer for the invoice numbers: " + re.sub(r"\s+", " ", (text or "")[:150]))
    vt = _norm(config()["vtype"])
    nos, by_dr, info = set(), {}, {}
    for m in re.finditer(r"<VOUCHER\b([^>]*)>(.*?)</VOUCHER>", text, re.S):
        v = m.group(2)
        t = re.search(r"<VOUCHERTYPENAME[^>]*>(.*?)</VOUCHERTYPENAME>", v, re.S)
        t = _norm(t.group(1)) if t else _norm((re.search(r'VCHTYPE="([^"]*)"', m.group(1)) or [None, ""])[1])
        if t and t != vt:
            continue
        n = re.search(r"<VOUCHERNUMBER[^>]*>(.*?)</VOUCHERNUMBER>", v, re.S)
        if n:
            no = html.unescape(n.group(1)).strip()
            nos.add(no)
            dt = re.search(r"<DATE[^>]*>\s*(\d{8})\s*</DATE>", v)
            pty = re.search(r"<PARTYLEDGERNAME[^>]*>(.*?)</PARTYLEDGERNAME>", v, re.S)
            info[no] = dict(date=f"{dt.group(1)[:4]}-{dt.group(1)[4:6]}-{dt.group(1)[6:]}" if dt else "",
                            party=html.unescape(pty.group(1)).strip() if pty else "",
                            cancelled=bool(re.search(r"<ISCANCELLED[^>]*>\s*Yes", v)))
            nar = re.search(r"<NARRATION[^>]*>(.*?)</NARRATION>", v, re.S)
            canc = re.search(r"<ISCANCELLED[^>]*>\s*Yes", v)
            for dr in re.findall(r"DR\s*(\d{7,9})", html.unescape(nar.group(1)) if nar else ""):
                if not canc:
                    by_dr.setdefault(dr, no)
    sufs = {}
    for n in nos:
        k, sf = _split_no(n)
        if k is not None and sf:
            sufs[sf] = sufs.get(sf, 0) + 1
    main = max(sufs, key=sufs.get) if sufs else ""
    best, src = 0, "Tally"
    for n in nos:
        k, sf = _split_no(n)
        if k is not None and sf == main and k > best:
            best = k
    if not best:                            # Tally sent no number: the hub's copy of Tally instead
        hk, hs = _split_no(next_number())
        if hk:
            best, src, main = hk - 1, "the hub's copy of Tally", hs
    if not best:
        raise ValueError("No GST SALES NEW invoice found in Tally's answer or in the hub")
    return dict(last=f"{best}{main}", next=f"{best + 1}{main}", numbers=nos, best=best, suffix=main, source=src,
                count=len(nos), by_dr=by_dr, info=info)


def _dmy(iso):
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso and len(iso) >= 10 else "?"


def _clear_others(con, numbers, ids):
    """Other drafts (not sent) holding one of these numbers lose it: they are numbered again from Tally later."""
    numbers = [n for n in numbers if n]
    if not numbers:
        return
    ex = set(int(i) for i in ids)
    for r in rows(f"SELECT id FROM drinv_drafts WHERE status<>'sent' AND inv_no IN ({','.join('?' * len(numbers))})",
                  tuple(numbers)):
        if r["id"] not in ex:
            con.execute("UPDATE drinv_drafts SET inv_no='' WHERE id=?", (r["id"],))


def number_clash(t, ids):
    """Send to Tally (16 Dec 2026): the invoices already carry numbers, but Tally has one of them, or numbers past
    the first one -> a message saying which Tally invoices are in the way (number, date, party), else ''."""
    suf = t["suffix"]
    ds = rows(f"SELECT inv_no FROM drinv_drafts WHERE id IN ({','.join('?' * len(ids))}) AND status<>'sent' "
              "AND inv_no<>''", tuple(ids))
    mine = sorted(k for k, sf in (_split_no(d["inv_no"]) for d in ds) if k is not None and sf == suf)
    if not mine:
        return ""
    first = mine[0]
    if t["best"] < first:
        return ""
    sent = {(r["inv_no"] or "").strip() for r in rows(
        "SELECT inv_no FROM drinv_drafts WHERE status='sent' AND inv_no<>''")}
    foreign = sorted((_split_no(x)[0], x) for x in t["numbers"]
                     if _split_no(x)[1] == suf and (_split_no(x)[0] or 0) >= first and x not in sent)
    info = t.get("info") or {}
    lines = [f"{x} dated {_dmy(info.get(x, {}).get('date'))}"
             + (f", {info[x]['party']}" if info.get(x, {}).get("party") else "")
             + (" (cancelled)" if info.get(x, {}).get("cancelled") else "") for _, x in foreign]
    li = info.get(t["last"], {})
    msg = (f"Not sent: your invoices start at {first}{suf}, but Tally's last invoice is already {t['last']}"
           f" dated {_dmy(li.get('date'))}{', ' + li['party'] if li.get('party') else ''}.")
    if lines:
        msg += (f" Tally has {len(lines)} invoice(s) from {first}{suf} on that the hub did not make: "
                + "; ".join(lines[:25]) + ("; ..." if len(lines) > 25 else "") + ".")
    msg += " Check those in Tally. To go on anyway, press Give numbers to ticked (numbers from Tally's last + 1), then send."
    return msg


def assign_from_tally(ids, text, strict=False):
    """Number the invoices about to be sent from Tally's last number + 1, + 2, ... (in plant / DR order),
    skipping only a number Tally or an invoice already sent has. -> dict(last, next, changed=[...]).
    strict (Send to Tally): when the invoices already have numbers and Tally has one of them, stop (ValueError
    naming Tally's invoices) instead of moving them on."""
    t = tally_last(text)
    if strict:
        clash = number_clash(t, ids)
        if clash:
            log_event("Send stopped: number already in Tally", clash, [])
            raise ValueError(clash)
    best, suf = t["best"], t["suffix"]
    used = {_split_no(x)[0] for x in t["numbers"] if _split_no(x)[1] == suf}      # what Tally has NOW
    con = get_db()
    reopened = gone_from_tally(t)
    ds = rows(f"SELECT id, inv_no, plant, dr_no, status FROM drinv_drafts WHERE id IN ({','.join('?' * len(ids))}) "
              "AND status<>'sent'", tuple(ids))
    n, changed, given = best, [], []
    for d in sorted(ds, key=lambda x: (x["plant"] or "", x["dr_no"] or "", x["id"])):
        n += 1
        while n in used:
            n += 1
        new = f"{n}{suf}"
        used.add(n)
        given.append(new)
        if (d["inv_no"] or "").strip() != new:
            con.execute("UPDATE drinv_drafts SET inv_no=? WHERE id=?", (new, d["id"]))
            changed.append(dict(id=d["id"], old=d["inv_no"] or "", new=new))
    _clear_others(con, given, ids)
    con.commit()
    log_event("Numbered from Tally", f"Tally's last {t['last'] or '-'}: {given[0] if given else ''} to "
                                     f"{given[-1] if given else ''}", given)
    recheck()
    return dict(last=t["last"], next=t["next"], changed=changed, given=given, reopened=reopened, source=t["source"])


def gone_from_tally(t):
    """Invoices marked 'sent' whose number Tally no longer has (deleted there, e.g. 16297 / 16298 after a test):
    back to draft, so they stop holding the number and can be sent again. Only numbers inside the period
    Tally answered for (from 45 days ago) are judged."""
    if not t.get("numbers"):
        return []
    since = (date.today() - timedelta(days=44)).isoformat()
    con = get_db()
    out, renumbered, moved = [], [], []
    by_dr = t.get("by_dr") or {}
    for d in rows("SELECT id, inv_no, dr_no FROM drinv_drafts WHERE status='sent' AND inv_date>=? AND inv_no<>''", (since,)):
        real = by_dr.get(d["dr_no"])
        if real and real != d["inv_no"].strip():
            # Tally saved it under another number (its own automatic numbering): the hub follows Tally
            con.execute("UPDATE drinv_drafts SET inv_no=?, tally_msg=? WHERE id=?",
                        (real, f"In Tally as {real} (sent as {d['inv_no']})", d["id"]))
            renumbered.append(f"{d['inv_no']} → {real}")
            moved.append((d["id"], d["inv_no"]))
        elif not real and d["inv_no"].strip() not in t["numbers"]:
            con.execute("UPDATE drinv_drafts SET status='draft', inv_no='', tally_msg=? WHERE id=?",
                        (f"{d['inv_no']} is not in Tally any more (deleted there?) - send it again", d["id"]))
            out.append(d["inv_no"])
            moved.append((None, d["inv_no"]))
    # the hub's copy of Tally: invoices Tally no longer has are marked deleted (as the nightly check does), so
    # "already exists in Tally" and the next number follow Tally now. Only when Tally's answer looks complete.
    hub = rows("SELECT vkey, vno FROM gp_tally_vouchers WHERE vtype=? AND vdate>=? AND COALESCE(deleted,0)=0",
               (config()["vtype"], since))
    gone = [r for r in hub if (r["vno"] or "").strip() not in t["numbers"]]
    if hub and len(t["numbers"]) >= len(hub) * 0.5 and len(gone) <= 20:
        for r in gone:
            con.execute("UPDATE gp_tally_vouchers SET deleted=1, cancelled=1 WHERE vkey=?", (r["vkey"],))
        if gone:
            log_event("Not in Tally any more", "hub's copy of Tally: " + ", ".join(r["vno"] for r in gone) + " marked deleted")
    if out or gone or renumbered:
        con.commit()
    if moved:                                           # DQMS follows Tally's number / drops it
        from . import dqms_link
        cfg = config()
        for did, old_no in moved:
            dqms_link.remove_invoice(old_no)
            if did:
                nd = one("SELECT * FROM drinv_drafts WHERE id=?", (did,))
                if nd:
                    dqms_link.push_invoice(nd, cfg)
    if renumbered:
        log_event("Number in Tally", "Tally saved hub invoices under its own numbers: " + ", ".join(renumbered), renumbered)
    if out:
        log_event("Not in Tally any more", ", ".join(out) + " - back to draft", out)
    return out


def dqms_sync():
    """Every sent invoice and every DR of DR -> Invoice into DQMS Upload."""
    from . import dqms_link
    r = dqms_link.sync_all(rows("SELECT * FROM drinv_drafts"), config())
    if r["invoices"] or r["drs"]:
        log_event("Linked to DQMS", f"{r['invoices']} invoice(s), {r['drs']} DR line(s) copied to Process Upload")
    return r


# ------------------------------------------------------------------ DRs picked from Pending DRs (no PDF upload)
PICK_SOURCE = "Pending DRs (TAFE Channel)"


def pending_for_pick(owner=None):
    """Pending DRs of the TAFE plants (TAFE Channel > DR Itemwise Report, the Pending DRs page) to pick from,
    each marked when it already has an invoice draft here (by whom, its status) or a Tally invoice."""
    from ..drs import service as drs
    ph = ",".join("?" * len(drs.PENDING))
    tp = ",".join("?" * len(TAFE_PLANTS))
    ls = rows(f"SELECT dr_no, part, plant, issue_date, issue_time, order_no, part_name, bin, req_units, unit_size, qty, "
              f"status FROM tafe_drs WHERE status IN ({ph}) AND plant IN ({tp}) ORDER BY issue_date DESC, dr_no DESC, part",
              tuple(drs.PENDING) + TAFE_PLANTS)
    have = {}
    if ls:
        nos = sorted({r["dr_no"] for r in ls})
        for i in range(0, len(nos), 400):
            part = nos[i:i + 400]
            for d in rows(f"SELECT dr_no, part, created_by, status, inv_no FROM drinv_drafts WHERE dr_no IN "
                          f"({','.join('?' * len(part))})", tuple(part)):
                have[(d["dr_no"], d["part"])] = d
    tally = dr_invoiced({r["dr_no"] for r in ls}) if ls else {}
    today = date.today()
    out = []
    for r in ls:
        h = have.get((r["dr_no"], r["part"]))
        try:
            age = (today - date.fromisoformat(r["issue_date"])).days
        except (TypeError, ValueError):
            age = None
        out.append(dict(r, age=age, drafted=bool(h), drafted_by=(h or {}).get("created_by") or "",
                        draft_status=(h or {}).get("status") or "", draft_inv=(h or {}).get("inv_no") or "",
                        tally_inv=tally.get(r["dr_no"]) or ""))
    from ..db import get_setting
    return dict(lines=out, fetched=get_setting("drs.fetched"), plants=list(TAFE_PLANTS))


def add_from_pending(keys, inv_date=None, price_date=None):
    """Picked Pending DR lines [[dr_no, part], ...] -> invoice drafts, the same as uploading their PDFs."""
    want = {(str(k[0]), str(k[1]).upper()) for k in keys or [] if len(k) >= 2}
    if not want:
        raise ValueError("Pick at least one DR")
    nos = sorted({k[0] for k in want})
    got = rows(f"SELECT * FROM tafe_drs WHERE dr_no IN ({','.join('?' * len(nos))}) ORDER BY dr_no, part", tuple(nos))
    by_dr = {}
    for r in got:
        if (r["dr_no"], (r["part"] or "").upper()) not in want:
            continue
        by_dr.setdefault(r["dr_no"], []).append(dict(
            dr_no=r["dr_no"], part=(r["part"] or "").upper(), order_no=r["order_no"] or "", descr=r["part_name"] or "",
            bin=r["bin"] or "", req=int(r["req_units"] or 0) if r["req_units"] is not None else None,
            size=r["unit_size"], qty=r["qty"]))
    if not by_dr:
        raise ValueError("Those DRs are not in the Pending DRs list any more - fetch Pending DRs again")
    out, made, skipped = [], 0, 0
    for dr, lines in by_dr.items():
        r = add_lines(lines, PICK_SOURCE, inv_date, price_date)
        made += r["made"]
        skipped += r["skipped"]
        out.append(r["message"])
    return dict(made=made, skipped=skipped, drs=len(by_dr), messages=out,
                po_no=next(iter(by_dr.values()))[0]["order_no"])
