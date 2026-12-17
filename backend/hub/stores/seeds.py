"""Seed files of the Stores and Production apps, kept in the hub's database so the website has them too.

The seed files are SDEW's data prepared as JSON:
  bom.json, cutting.json, opening.json, master_extra.json   (Stores; data\\stores_seed\\)
  intercom_flow.json                                       (Production; data\\production_seed\\)
They used to be read only from those folders, which exist on the SDEW PC alone (data\\ is never pushed to GitHub),
so the website started without them. Now every seed file is also kept in the table st_seed_files (gzip, base64):
  - on the PC, a file in the folder is copied into the table whenever it is new or changed (the folder wins);
  - on the website (or any computer), the files can be uploaded on Stores > BOM & data (Production: Shop floor).
The apps read a seed file from the folder when it is there, else from the table. Loading what a seed file holds
into the apps' own tables works as before: once per new / changed file (by its MD5), edits made on the screen kept.
"""
import base64
import gzip
import hashlib
import json
import os
from datetime import datetime

from .. import config

FILES = {
    "bom.json": dict(app="stores", folder="stores_seed", what="BOM 2026-27 + child-parts sheet", key="lines"),
    "cutting.json": dict(app="stores", folder="stores_seed", what="Cutting details", key="rows"),
    "opening.json": dict(app="stores", folder="stores_seed", what="Opening stock", key="lines"),
    "master_extra.json": dict(app="stores", folder="stores_seed", what="Master extras (sheet parts, shop names)", key=None),
    "intercom_flow.json": dict(app="production", folder="production_seed", what="Intercom flow colours", key="mains"),
}

_TABLE = """CREATE TABLE IF NOT EXISTS st_seed_files(
    name TEXT PRIMARY KEY, hash TEXT, size INTEGER, content TEXT, source TEXT, uploaded_by TEXT, uploaded_at TEXT)"""
_ready = False


def _table(con):
    global _ready
    if not _ready:
        con.execute(_TABLE)
        con.commit()
        _ready = True


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _user():
    try:
        from ..db import CURRENT_USER
        return CURRENT_USER.get() or ""
    except Exception:  # noqa: BLE001
        return ""


def folder_path(name):
    return os.path.join(config.DATA_DIR, FILES[name]["folder"], name)


def check(name, raw):
    """The file's JSON -> dict, or ValueError with what is wrong."""
    if name not in FILES:
        raise ValueError(f"{name} is not a seed file (expected one of {', '.join(FILES)})")
    try:
        d = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        raise ValueError(f"{name} is not valid JSON ({e})")
    if not isinstance(d, dict):
        raise ValueError(f"{name}: expected a JSON object")
    key = FILES[name]["key"]
    if key and not isinstance(d.get(key), list):
        raise ValueError(f"{name}: no '{key}' list in it")
    if name == "opening.json" and not d.get("date"):
        raise ValueError("opening.json: no 'date' (the day the stock was counted)")
    if name == "master_extra.json" and not any(isinstance(d.get(k), list) for k in ("sheet_parts", "nicknames")):
        raise ValueError("master_extra.json: no 'sheet_parts' or 'nicknames' list in it")
    return d


def _store(con, name, raw, h, source):
    content = base64.b64encode(gzip.compress(raw)).decode("ascii")
    con.execute("INSERT INTO st_seed_files(name, hash, size, content, source, uploaded_by, uploaded_at) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET hash=excluded.hash, size=excluded.size, content=excluded.content, "
                "source=excluded.source, uploaded_by=excluded.uploaded_by, uploaded_at=excluded.uploaded_at",
                (name, h, len(raw), content, source, _user() or ("PC" if source == "PC folder" else ""), _now()))
    con.commit()


def current_hash(con, name, known=None):
    """The MD5 of the seed file in use, or None. A folder file that is new or changed is copied into the table.
    known: {name: hash} already read from st_seed_files (saves a trip to the cloud database per file)."""
    _table(con)
    p = folder_path(name)
    if known is not None:
        r = (known[name],) if known.get(name) else None
    else:
        r = con.execute("SELECT hash FROM st_seed_files WHERE name=?", (name,)).fetchone()
    if os.path.isfile(p):
        with open(p, "rb") as fh:
            raw = fh.read()
        h = hashlib.md5(raw).hexdigest()
        if not r or r[0] != h:
            try:
                check(name, raw)
                _store(con, name, raw, h, "PC folder")
            except Exception as e:  # noqa: BLE001 - the folder file is still used on this PC
                print(f"[Seed] {name} not copied to the database: {e}")
        return h
    return r[0] if r else None


def load(con, name):
    """(dict, hash) of the seed file in use (folder first, then the table), or (None, None)."""
    _table(con)
    p = folder_path(name)
    if os.path.isfile(p):
        with open(p, "rb") as fh:
            raw = fh.read()
        return json.loads(raw.decode("utf-8-sig")), hashlib.md5(raw).hexdigest()
    r = con.execute("SELECT hash, content FROM st_seed_files WHERE name=?", (name,)).fetchone()
    if not r or not r[1]:
        return None, None
    raw = gzip.decompress(base64.b64decode(r[1]))
    return json.loads(raw.decode("utf-8-sig")), r[0]


def put(con, name, data, gz=False):
    """An uploaded seed file (base64, optionally gzip). -> what it holds. Raises ValueError when it is not right."""
    _table(con)
    try:
        raw = base64.b64decode((data or "").split(",")[-1])
        if gz:
            raw = gzip.decompress(raw)
    except Exception:  # noqa: BLE001
        raise ValueError(f"{name}: the file could not be read")
    d = check(name, raw)
    h = hashlib.md5(raw).hexdigest()
    _store(con, name, raw, h, "Uploaded")
    key = FILES[name]["key"]
    return dict(name=name, size=len(raw), rows=len(d[key]) if key else sum(len(d.get(k) or []) for k in ("sheet_parts", "nicknames")),
                hash=h, folder_wins=os.path.isfile(folder_path(name)))


def status(con, app=None):
    """Every seed file: in the database? from where, when, by whom; in use from the PC folder; loaded into the app."""
    _table(con)
    have = {r[0]: r for r in con.execute("SELECT name, hash, size, source, uploaded_by, uploaded_at FROM st_seed_files").fetchall()}
    seeded = {}
    for r in con.execute("SELECT key, value FROM settings WHERE key LIKE 'stores.seeded.%' OR key='production.seeded.intercom'").fetchall():
        try:
            seeded[r[0]] = json.loads(r[1]) or {}
        except (TypeError, ValueError):
            seeded[r[0]] = {}
    state_key = {"bom.json": "stores.seeded.bom", "cutting.json": "stores.seeded.cutting", "opening.json": "stores.seeded.opening",
                 "master_extra.json": "stores.seeded.master", "intercom_flow.json": "production.seeded.intercom"}
    out = []
    for name, f in FILES.items():
        if app and f["app"] != app:
            continue
        r = have.get(name)
        in_use = current_hash(con, name) if os.path.isfile(folder_path(name)) else (r[1] if r else None)
        s = seeded.get(state_key[name]) or {}
        out.append(dict(name=name, app=f["app"], what=f["what"], in_db=bool(r), size=r[2] if r else None,
                        source=r[3] if r else None, by=r[4] if r else None, at=r[5] if r else None,
                        on_pc_folder=os.path.isfile(folder_path(name)), loaded=bool(in_use) and s.get("hash") == in_use,
                        loaded_at=s.get("at")))
    return out
