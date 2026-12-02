"""DR Itemwise Report from TAFE Channel without a browser (the same way as GRIN Details, supp/services/grin_http).

The page (/TafeItemwiseReport) is a webMethods CAF form. Checked live on 30-11-2026:
    selects  ...:htmlInputText          Plant ('Sembium Plant - II-1041', 'Madurai Operations- K Patti Pl-1000',
                                               'Madurai Exports Opr-K Patti Pl-1010', 'Doddaballapur Plant-1030',
                                               'International Business Unit-1140' - DR List, 02-12-2026)
             ...:htmlInputText3         DR Status ('' = all)
             ...:htmlInputText11111     WH/NWH Tag ('Non Warehouse')
             ...:htmlInputText1121      DR Flow ('Vendor to Plant')
             ...:autocompleteTextInput  Date Option ('Issue Date')
    inputs   ...:htmlInputText211__date / ...:htmlInputText213__date   start / end, dd-mm-yyyy (31 days at most)
    buttons  __fc = <form>:Search, then <form>:htmlCommandButton1 (Export Report -> .xls)
"""
import html
import re
import urllib.parse

from ..supp.services.grin_http import PortalError, _debug, _forms, _net_msg, _text, login  # noqa: F401

PAGE = "/TafeItemwiseReport"
START, END = "htmlInputText211__date", "htmlInputText213__date"
SEL_PLANT, SEL_STATUS, SEL_WH, SEL_FLOW, SEL_DATEOPT = (
    "htmlInputText", "htmlInputText3", "htmlInputText11111", "htmlInputText1121", "autocompleteTextInput")
PLANTS = {"MDU": "1000", "DBR": "1030", "MEX": "1010", "SBM": "1041", "IBU": "1140"}   # our name -> TAFE plant code
                                                                                       # (end of the option text)


class NoPlant(PortalError):
    """TAFE Channel does not offer this plant to SDEW in the DR Itemwise Report."""


def _form(page):
    for f in _forms(page):
        if any(n.endswith(":" + START) for n, *_ in f["inputs"]):
            return f
    return None


def _tail(name):
    return name.rsplit(":", 1)[-1]


def _fields(form, plant_code, d1, d2, button):
    out = []
    for name, typ, value, checked in form["inputs"]:
        if typ in ("submit", "button", "image", "reset", "file") or name == "__fc" or name.endswith(":__fc"):
            continue
        if typ in ("checkbox", "radio") and not checked:
            continue
        t = _tail(name)
        if t == START:
            value = d1.strftime("%d-%m-%Y")
        elif t == END:
            value = d2.strftime("%d-%m-%Y")
        elif t in ("htmlInputText1", "htmlInputText1111", "htmlInputText112"):
            value = ""                                          # DR no / part no / part description: all
        out.append((name, value))
    for name, opts in form["selects"].items():
        t = _tail(name)
        pick = lambda pred, dflt="": next((o for o in opts if pred(o)), dflt)  # noqa: E731
        if t == SEL_PLANT:
            v = pick(lambda o: o.strip().endswith("-" + plant_code))
            if not v:
                raise NoPlant(f"TAFE Channel has no plant {plant_code} in the DR Itemwise Report")
        elif t == SEL_STATUS:
            v = ""
        elif t == SEL_WH:
            v = pick(lambda o: o.strip().lower() == "non warehouse", form["selected"].get(name, ""))
        elif t == SEL_FLOW:
            v = pick(lambda o: o.strip().lower() == "vendor to plant", form["selected"].get(name, ""))
        elif t == SEL_DATEOPT:
            v = pick(lambda o: o.strip().lower() == "issue date", form["selected"].get(name, ""))
        else:
            v = form["selected"].get(name, opts[0] if opts else "")
        out.append((name, v))
    out.append(("__fc", f"{form['id']}:{button}"))
    return out


def fetch(s, plant, d1, d2):
    """One plant, d1..d2 (31 days at most) -> (file name, xls bytes) or None when TAFE has no DR then."""
    code = PLANTS[plant]
    try:
        url, _, body = s.get(PAGE)
        form = _form(_text(body))
        if not form:
            raise PortalError(f"DR Itemwise Report page not found - saved as {_debug('dr_page', body)}")
        act = urllib.parse.urljoin(url, html.unescape(form["action"]) or url)
        url2, _, body2 = s.post(act, _fields(form, code, d1, d2, "Search"), referer=url)
        page2 = _text(body2)
        if re.search(r"Only\s+31\s+days", page2, re.I):
            raise PortalError("TAFE Channel allows 31 days per search")
        form2 = _form(page2)
        if not form2:
            raise PortalError(f"Search did not return the report page - saved as {_debug('dr_after_search', body2)}")
        if re.search(r"No\s+Records\s+found", page2, re.I):
            return None
        act2 = urllib.parse.urljoin(url2, html.unescape(form2["action"]) or url2)
        _, headers, data = s.post(act2, _fields(form2, code, d1, d2, "htmlCommandButton1"), referer=url2)
    except PortalError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PortalError(_net_msg(e))
    if data[:4] != b"\xd0\xcf\x11\xe0" and data[:2] != b"PK":
        raise PortalError(f"Export Report did not return a file ({headers.get('Content-Type', '?')}) - "
                          f"saved as {_debug('dr_after_export', data)}")
    return f"DR_{plant}_{d1:%Y%m%d}_{d2:%Y%m%d}.xls", data
