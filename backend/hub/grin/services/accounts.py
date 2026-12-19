"""Accounts mail: the 'TAFE OUTSTANDING' Excel + mail that Accounts sends to TAFE's bill-passing team.

Same layout as the sheet Accounts made by hand (TAFE OUTSTANDING dd.mm.yyyy.xlsx):
  sheet OUTSTANDING  every TAFE invoice not paid yet (GRINed or not)
  sheet GRN DONE     the same, only the ones TAFE has GRINed - what TAFE has to pass for payment
  columns  INVOICE NO | INVOICE DATE | AMOUNT | plant (Tally party) | PART NO | DESCRIPTION | QTY | GRN NO |
           GRN DATE | TAFE KEY IDS (DS1615$<PO>$<invoice no digits+year>$<ddmmyyyy>)   + NET AMOUNT at the end
The mail (To, CC, subject, body, signature) is kept on the Reminders > Accounts tab; Send mails it with the
Excel attached, using the same SMTP (Gmail app password) as the GRIN reminders.
"""
import html
import io
import json
import re
from datetime import date, datetime

from ..db import get_db, get_setting, log, set_setting
from . import status as st
from .defaults import load_settings
from . import mailer

SUPPLIER = "DS1615"
SETTING = "accounts_mail"
DEFAULTS = {
    "to": "veeralakshmi@tafe.com, harveya@tafe.com",
    "cc": "devi.priya@tafe.com, senthilvelan.k@tafe.com, mihirp.mehta@tafe.com, arun.k1@tafe.com, barath.c@tafe.com, vm_sde@yahoo.com",
    "subject": "TAFE OUTSTANDING",
    "body": "Dear Sir,\n\nPlease find the attached our Outstanding details for your reference. Please do needful for bill passing",
    "signature": "Thanks&Regards\n\nS. Munuswamy\nAccounts\n\nSri Durga Engineering Works\nNo.156, 6th Cross street,\n"
                 "Pattravakkam, Chennai-600098.\nGST No :33AMCPP7725P1ZJ\nhttps://sdew.in/",
    "sheets": ["all", "grn"],          # all = OUTSTANDING, grn = GRN DONE
}
SHEET_NAMES = {"all": "OUTSTANDING", "grn": "GRN DONE"}
HEAD = ["INVOICE NO", "INVOICE DATE", "AMOUNT", "plant", "PART NO", "DESCRIPTION", "QTY", "GRN NO", "GRN DATE", "TAFE KEY IDS"]


def settings():
    s = dict(DEFAULTS)
    s.update({k: v for k, v in (get_setting(SETTING, {}) or {}).items() if k in DEFAULTS})
    return s


def save(b):
    s = settings()
    for k in ("to", "cc", "subject", "body", "signature"):
        if k in b:
            s[k] = str(b[k] or "").strip()
    if "sheets" in b:
        s["sheets"] = [x for x in ("all", "grn") if x in (b["sheets"] or [])] or ["grn"]
    for k in ("to", "cc"):
        bad = [a for a in re.split(r"[;,\s]+", s[k]) if a and "@" not in a]
        if bad:
            raise ValueError(f"{k.upper()}: '{bad[0]}' is not an e-mail address")
    if not mailer._addrs(s["to"]):
        raise ValueError("Give at least one To address")
    set_setting(SETTING, s)
    return s


def _grin_pos():
    """invoice -> the PO TAFE GRINed it against (grin_lines, from TAFE Channel)."""
    from ..db import rows
    from .norm import inv_key
    out = {}
    for g in rows("SELECT invoice_no, po_no FROM grin_lines WHERE po_no IS NOT NULL AND po_no<>'' ORDER BY grin_date"):
        out.setdefault(inv_key(g["invoice_no"]), g["po_no"])
    return out


def _key_id(r, po=None):
    """DS1615$<PO>$<invoice no digits><year digits>$<ddmmyyyy> - e.g. 14104/25-26 of 17-10-2025 on PO 1010015297
    -> DS1615$1010015297$141042526$17102025 (the key TAFE Channel shows for the invoice).
    PO: the one TAFE GRINed the invoice against when it is GRINed (TAFE's own record - it also mends Tally PO
    typos like 12100000691), else the PO on the Tally invoice."""
    no = re.sub(r"\D", "", r["inv_no"] or "")
    d = r["inv_date"] or ""
    dd = f"{d[8:10]}{d[5:7]}{d[0:4]}" if len(d) >= 10 else ""
    return f"{SUPPLIER}${po or r['order_no'] or ''}${no}${dd}"


def _item(p):
    """'4312A01401 - ASSY PIPE- DIPSTICK' -> 'ASSY PIPE- DIPSTICK' (the sheet shows the name without the part no)."""
    name = (p.get("item") or "").strip()
    part = (p.get("part") or "").strip()
    if part and name.upper().startswith(part.upper()):
        name = name[len(part):].lstrip(" -:")
    return name


def lines(as_of=None):
    """Unpaid TAFE invoices, one line per invoice, in the sheet's layout (first part of the invoice and its qty,
    as in the hand-made sheet)."""
    data = st.build(as_of)
    gpo = _grin_pos()
    out = []
    for r in data["rows"]:
        if r["status"] == st.PAID:
            continue
        parts = [p for p in r["parts"] if p.get("part")]
        grn = (r["grin_nos"] or "").split(",")[0].strip()
        gd = r["grin_date"] or ""
        out.append(dict(inv_key=r["inv_key"], inv_no=r["inv_no"], inv_date=r["inv_date"], amount=r["amount"],
                        party=r["party"], plant=r["plant"], status=r["status"],
                        part=parts[0]["part"] if parts else "", item=_item(parts[0]) if parts else "",
                        qty=parts[0]["qty"] if parts else r["qty"], n_parts=len(parts), inv_qty=r["qty"],
                        grn_no=grn, grn_date=f"{gd[8:10]}/{gd[5:7]}/{gd[0:4]}" if len(gd) >= 10 else "",
                        key_id=_key_id(r, gpo.get(r["inv_key"]) if grn else None), grn=bool(grn)))
    out.sort(key=lambda x: (x["party"], x["inv_date"], x["inv_no"]))
    return dict(as_of=data["as_of"], dates=data["dates"], lines=out)


def summary(as_of=None):
    L = lines(as_of)["lines"]
    g = [x for x in L if x["grn"]]
    return dict(all=dict(n=len(L), value=round(sum(x["amount"] or 0 for x in L), 2)),
                grn=dict(n=len(g), value=round(sum(x["amount"] or 0 for x in g), 2)))


def file_name(day=None):
    return f"TAFE OUTSTANDING {(day or date.today()):%d.%m.%Y}.xlsx"


def workbook(as_of=None, sheets=None):
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    data = lines(as_of)
    sheets = sheets or settings()["sheets"]
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="BFBFBF")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    widths = [14, 13, 12, 42, 16, 34, 8, 13, 12, 38]
    counts = {}
    for sk in ("all", "grn"):
        if sk not in sheets:
            continue
        L = [x for x in data["lines"] if sk == "all" or x["grn"]]
        counts[sk] = len(L)
        ws = wb.create_sheet(SHEET_NAMES[sk])
        ws.append(HEAD)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="FFF2CC")
            c.border = box
            c.alignment = Alignment(horizontal="center", vertical="center")
        for x in L:
            try:
                idate = datetime.strptime(x["inv_date"][:10], "%Y-%m-%d")
            except (TypeError, ValueError):
                idate = x["inv_date"]
            grn_no = int(x["grn_no"]) if x["grn_no"].isdigit() else (x["grn_no"] or 0)
            ws.append([x["inv_no"], idate, x["amount"], x["party"], x["part"], x["item"], x["qty"],
                       grn_no, x["grn_date"] or 0, x["key_id"]])
            row = ws.max_row
            ws.cell(row, 2).number_format = "dd-mm-yyyy"
            ws.cell(row, 3).number_format = "#,##0.00"
            for c in ws[row]:
                c.border = box
        last = ws.max_row
        ws.append([])
        # the total itself, not =SUM(): a downloaded file opens in Protected View, where Excel does not
        # calculate formulas and the cell looked empty
        ws.append([None, "NET AMOUNT", round(sum(x["amount"] or 0 for x in L), 2)])
        t = ws.max_row
        ws.cell(t, 2).font = Font(bold=True)
        ws.cell(t, 3).font = Font(bold=True)
        ws.cell(t, 3).number_format = "#,##0.00"
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:J{last}"
    if not wb.sheetnames:
        wb.create_sheet("OUTSTANDING")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), counts


def _html(s):
    body = html.escape(s["body"]).replace("\n", "<br>")
    sig = []
    lines_ = s["signature"].split("\n")
    company = next((i for i, l in enumerate(lines_) if "engineering works" in l.lower() or "engg" in l.lower()), None)
    for i, l in enumerate(lines_):
        t = html.escape(l)
        if re.match(r"https?://", l.strip()):
            sig.append(f'<a href="{t.strip()}" style="color:#6a1b9a">{t}</a>')
        elif company is not None and i == company:
            sig.append(f'<b style="color:#7030a0">{t}</b>')
        elif company is None or i < company:
            sig.append(f"<b>{t}</b>" if t else "")
        else:
            sig.append(t)
    return (f'<div style="font-family:Verdana,Arial,sans-serif;font-size:13px;color:#000">{body}</div><br>'
            f'<div style="font-family:\'Times New Roman\',serif;font-size:14px;color:#000">{"<br>".join(sig)}</div>')


def preview(as_of=None):
    s = settings()
    return dict(settings=s, defaults=DEFAULTS, html=_html(s), file=file_name(), summary=summary(as_of),
                smtp=mailer._public_smtp(), test_to=load_settings()["test_to"], history=history())


def send(as_of=None):
    s = settings()
    app = load_settings()
    m = mailer.smtp_settings()
    if not m["ready"]:
        raise RuntimeError("Mail is not set up: put SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS and MAIL_FROM in the "
                           "hub's settings (Gmail: smtp.gmail.com, 587, an App Password).")
    to, cc = (app["test_to"], "") if app["test_to"] else (s["to"], s["cc"])
    if not mailer._addrs(to):
        raise RuntimeError("No To address")
    xlsx, counts = workbook(as_of, s["sheets"])
    name = file_name()
    d = dict(subject=s["subject"], text=f"{s['body']}\n\n{s['signature']}\n", html=_html(s))
    msg = mailer._message(d, m["sender"], to, cc)
    msg.add_attachment(xlsx, maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=name)
    summ = summary(as_of)
    status_ = "Test" if app["test_to"] else "Sent"
    err = ""
    server = None
    try:
        server = mailer._connect(m, mailer._ehlo_names(m)[0])
        server.send_message(msg, from_addr=m["sender"], to_addrs=mailer._addrs(to) + mailer._addrs(cc))
    except Exception as e:  # noqa: BLE001
        status_, err = "Failed", str(e)
    finally:
        if server:
            try:
                server.quit()
            except Exception:  # noqa: BLE001
                pass
    # kept in the same mail list, but not tied to invoices: it must not count as a GRIN reminder
    con = get_db()
    now = datetime.now().isoformat(timespec="seconds")
    con.execute("INSERT INTO gp_mails(created_at, sent_at, buyer_id, buyer, to_addr, cc, subject, body, invoices, "
                "status, error) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (now, now if status_ != "Failed" else "", None, "Accounts - TAFE outstanding", to, cc, s["subject"],
                 d["html"], json.dumps([f"{name}: {summ['all']['n']} outstanding, {summ['grn']['n']} GRN done"]),
                 status_, err))
    con.commit()
    log("grin", "Accounts outstanding mail", f"{status_} to {to}: {name}")
    if status_ == "Failed":
        raise RuntimeError(f"Not sent: {err}")
    return dict(ok=True, test=status_ == "Test", to=to, cc=cc, file=name, counts=counts)


def history(limit=20):
    from ..db import rows
    out = rows("SELECT id, created_at, sent_at, to_addr, cc, subject, invoices, status, error FROM gp_mails "
               "WHERE buyer='Accounts - TAFE outstanding' ORDER BY id DESC LIMIT ?", (limit,))
    for r in out:
        r["note"] = (json.loads(r.pop("invoices") or "[]") or [""])[0]
    return out
