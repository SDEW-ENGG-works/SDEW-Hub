"""One database for every module: data/sdew_hub.db on the PC, or the Turso cloud database
(USE_CLOUD_DB=1 on the PC, or on Vercel). Nothing to install.

Shared tables (used by more than one module):
  settings      key/value; each module's keys start with its name ("supp.app", "chep.app", ...)
  po_headers    TAFE purchase orders - Supplementary Bill prices AND DQMS line items read the same rows
  po_items      one row per PO + part: line item, description, rate, date-wise price blocks
Module tables keep the names they had in the old apps, except the three "runs" tables
(bill_runs / chep_runs / dqms_runs).
"""
import json
import sqlite3
import threading

from . import config


class DatabaseUnavailable(Exception):
    pass


_local = threading.local()
_init_lock = threading.Lock()
_ready = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);

-- ---------- shared: TAFE purchase orders ----------
CREATE TABLE IF NOT EXISTS po_headers(
    po_no TEXT PRIMARY KEY, plant TEXT, po_date TEXT, valid_till TEXT, bill_to TEXT,
    items INTEGER, file_id INTEGER, uploaded_at TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS po_items(
    po_no TEXT, part TEXT, item INTEGER, descr TEXT, uom TEXT, rate REAL, blocks TEXT,
    PRIMARY KEY(po_no, part));
CREATE INDEX IF NOT EXISTS ix_po_items_part ON po_items(part);

-- ---------- Supplementary Bill ----------
CREATE TABLE IF NOT EXISTS files(
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, name TEXT, stored TEXT,
    uploaded_at TEXT, rows INTEGER, info TEXT);
CREATE TABLE IF NOT EXISTS grin_lines(
    grin_no TEXT, line_no TEXT, grin_date TEXT, invoice_no TEXT, invoice_date TEXT,
    plant TEXT, po_no TEXT, po_date TEXT, part_no TEXT, part_desc TEXT,
    grin_qty REAL, accepted_qty REAL, rejected_qty REAL, part_rate REAL, freight REAL,
    source TEXT, source_file TEXT, updated_at TEXT,
    PRIMARY KEY(grin_no, line_no));
CREATE TABLE IF NOT EXISTS sales_lines(
    voucher TEXT, part TEXT, seq INTEGER, inv_date TEXT, party TEXT, order_no TEXT,
    order_due TEXT, item_name TEXT, descr TEXT, hsn TEXT, gst REAL, qty REAL, rate REAL,
    file_id INTEGER, PRIMARY KEY(voucher, part, seq));
CREATE TABLE IF NOT EXISTS grn_sheet(
    voucher TEXT, part TEXT, seq INTEGER, grn_no TEXT, grn_date TEXT, qty REAL, file_id INTEGER,
    PRIMARY KEY(voucher, part, seq));
CREATE TABLE IF NOT EXISTS bill_runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, params TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS run_lines(
    run_id INTEGER, plant TEXT, cat TEXT, reason TEXT, voucher TEXT, inv_date TEXT, party TEXT,
    order_no TEXT, po_no TEXT, order_due TEXT, part TEXT, descr TEXT, hsn TEXT, gst REAL, qty REAL,
    rate REAL, old_rate REAL, new_rate REAL, diff REAL, value REAL, grn_no TEXT, grn_date TEXT,
    status TEXT, notes TEXT, old_src TEXT);
CREATE INDEX IF NOT EXISTS ix_run_lines ON run_lines(run_id, plant, cat);
-- sales lines already claimed on a supplementary bill sent to TAFE ("Mark as billed"): later runs skip them
CREATE TABLE IF NOT EXISTS supp_billed(
    voucher TEXT, part TEXT, seq INTEGER, plant TEXT, ref TEXT, bill_date TEXT, run_id INTEGER, value REAL,
    marked_by TEXT, marked_at TEXT, PRIMARY KEY(voucher, part, seq));
CREATE INDEX IF NOT EXISTS ix_run_lines_voucher ON run_lines(voucher);
CREATE INDEX IF NOT EXISTS ix_grin_inv ON grin_lines(invoice_no);
CREATE INDEX IF NOT EXISTS ix_sales_part ON sales_lines(part);

-- ---------- CHEP Transfer ----------
CREATE TABLE IF NOT EXISTS batches(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, stored TEXT, uploaded_at TEXT, parsed TEXT, data BLOB);
CREATE TABLE IF NOT EXISTS chep_runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER, created_at TEXT, file_name TEXT,
    doc_date TEXT, summary TEXT, rows TEXT, xlsx BLOB, leap_status TEXT, leap_result TEXT, leap_at TEXT);
CREATE TABLE IF NOT EXISTS part_types(
    part TEXT PRIMARY KEY, type TEXT, part_name TEXT, source TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS templates(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, uploaded_at TEXT, data BLOB);
CREATE TABLE IF NOT EXISTS leap_jobs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, mode TEXT, headed INTEGER, status TEXT,
    state TEXT, decision TEXT, created_at TEXT, updated_ts REAL);
CREATE TABLE IF NOT EXISTS leap_shots(job_id INTEGER PRIMARY KEY, ts REAL, jpg BLOB);

-- ---------- DQMS Upload ----------
CREATE TABLE IF NOT EXISTS invoices(
    inv_no TEXT PRIMARY KEY, inv_date TEXT, order_no TEXT, total REAL, cgst REAL, sgst REAL, igst REAL,
    packages INTEGER, drs TEXT, items TEXT, consignee TEXT, warnings TEXT, edits TEXT,
    file_name TEXT, uploaded_at TEXT, run_id INTEGER, eway TEXT);
CREATE TABLE IF NOT EXISTS dqms_batches(
    batch_no TEXT PRIMARY KEY, part TEXT, descr TEXT, total REAL, consumed REAL, balance REAL, created TEXT);
CREATE TABLE IF NOT EXISTS line_overrides(
    po_no TEXT, part TEXT, item INTEGER, updated_at TEXT, PRIMARY KEY(po_no, part));
CREATE TABLE IF NOT EXISTS portal_status(
    inv_no TEXT, seq INTEGER, record TEXT, part TEXT, batch_no TEXT, status TEXT, message TEXT,
    file_name TEXT, uploaded_at TEXT, PRIMARY KEY(inv_no, seq));
CREATE TABLE IF NOT EXISTS dqms_runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, file_name TEXT, summary TEXT, rows TEXT,
    invoices TEXT, csv BLOB);
CREATE TABLE IF NOT EXISTS delivery_requests(
    dr_no TEXT, part TEXT, order_no TEXT, descr TEXT, bin TEXT, req INTEGER, size REAL, qty REAL,
    file_name TEXT, uploaded_at TEXT, PRIMARY KEY(dr_no, part));

-- ---------- GRIN & Payments ----------
CREATE TABLE IF NOT EXISTS gp_tally_invoices(
    inv_key TEXT PRIMARY KEY, inv_no TEXT, inv_date TEXT, party TEXT, company TEXT, amount REAL, order_no TEXT,
    cancelled INTEGER DEFAULT 0, source TEXT, pulled_at TEXT);
CREATE TABLE IF NOT EXISTS gp_tally_lines(
    inv_key TEXT, seq INTEGER, part TEXT, item_name TEXT, qty REAL, rate REAL, amount REAL, order_no TEXT,
    PRIMARY KEY(inv_key, seq));
-- Every Tally voucher with its ledger lines (all voucher types), for Ore's books and the compare with Tally.
-- Amounts are kept as the exact text from Tally, debit positive (Tally itself writes debit negative).
CREATE TABLE IF NOT EXISTS gp_tally_vouchers(
    vkey TEXT PRIMARY KEY, company TEXT, guid TEXT, vtype TEXT, vno TEXT, vdate TEXT, party TEXT, reference TEXT,
    narration TEXT, cancelled INTEGER DEFAULT 0, optional INTEGER DEFAULT 0, total TEXT, pulled_at TEXT);
CREATE INDEX IF NOT EXISTS ix_gp_tally_vouchers_date ON gp_tally_vouchers(company, vdate);
CREATE TABLE IF NOT EXISTS gp_tally_vlines(
    vkey TEXT, seq INTEGER, ledger TEXT, amount TEXT, PRIMARY KEY(vkey, seq));
-- Tally's groups, ledgers, ledger balances and stock summary (grin/services/tally_masters.py), so Ore can work out
-- the Profit and loss, Trial balance and Balance sheet. Amounts are exact text, debit positive; raw is Tally's text.
CREATE TABLE IF NOT EXISTS gp_tally_groups(
    company TEXT, name TEXT, parent TEXT, is_revenue INTEGER, affects_gp INTEGER, deemed_positive INTEGER,
    pulled_at TEXT, PRIMARY KEY(company, name));
CREATE TABLE IF NOT EXISTS gp_tally_ledgers(
    company TEXT, name TEXT, parent TEXT, gstin TEXT, bill_wise INTEGER, opening TEXT, opening_raw TEXT,
    pulled_at TEXT, PRIMARY KEY(company, name));
CREATE TABLE IF NOT EXISTS gp_tally_balances(
    company TEXT, as_on TEXT, ledger TEXT, balance TEXT, raw TEXT, pulled_at TEXT, PRIMARY KEY(company, as_on, ledger));
CREATE TABLE IF NOT EXISTS gp_tally_stock(
    company TEXT, as_on TEXT, item TEXT, parent TEXT, unit TEXT, qty TEXT, value TEXT, raw TEXT, pulled_at TEXT,
    PRIMARY KEY(company, as_on, item));
CREATE TABLE IF NOT EXISTS gp_register(
    inv_key TEXT PRIMARY KEY, inv_no TEXT, inv_date TEXT, amount REAL, party TEXT, pv TEXT, pv_date TEXT,
    cancelled INTEGER DEFAULT 0, file TEXT, loaded_at TEXT);
CREATE TABLE IF NOT EXISTS gp_pay_lines(
    pv TEXT, pv_date TEXT, ref_doc TEXT, doc_type TEXT, inv_raw TEXT, inv_key TEXT, inv_date TEXT,
    debit REAL, credit REAL, file TEXT, loaded_at TEXT, PRIMARY KEY(pv, ref_doc, inv_key));
CREATE INDEX IF NOT EXISTS ix_gp_pay_inv ON gp_pay_lines(inv_key);
CREATE TABLE IF NOT EXISTS gp_pay_files(
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, name TEXT, stored TEXT, period_from TEXT, period_to TEXT,
    rows INTEGER, loaded_at TEXT);
CREATE TABLE IF NOT EXISTS gp_buyers(
    id INTEGER PRIMARY KEY AUTOINCREMENT, plant TEXT, po_no TEXT, name TEXT, email TEXT, cc TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS gp_mails(
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, sent_at TEXT, buyer_id INTEGER, buyer TEXT,
    to_addr TEXT, cc TEXT, subject TEXT, body TEXT, invoices TEXT, status TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS gp_mail_invoices(
    mail_id INTEGER, inv_key TEXT, sent_at TEXT, PRIMARY KEY(mail_id, inv_key));
CREATE INDEX IF NOT EXISTS ix_gp_mail_inv ON gp_mail_invoices(inv_key);
-- ---- masters (one copy each, kept fresh from TAFE Channel at 8 am and 9 pm, see hub/masters) ----
-- PO master from TAFE Channel > PO Details. Lines by PO + line number, every rate seen is kept (m_po_rates).
-- The Supplementary Bill and DQMS keep reading po_headers / po_items: the PO master is published into them.
CREATE TABLE IF NOT EXISTS m_po(
    po_no TEXT PRIMARY KEY, plant TEXT, po_date TEXT, valid_till TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS m_po_lines(
    po_no TEXT, line_no INTEGER, part TEXT, descr TEXT, issue_no TEXT, currency TEXT, rate REAL, uom TEXT,
    total_qty REAL, value REAL, delivered_qty REAL, price_from TEXT, price_confirmed TEXT, fetched_at TEXT,
    PRIMARY KEY(po_no, line_no));
CREATE INDEX IF NOT EXISTS ix_m_po_lines_part ON m_po_lines(part);
CREATE TABLE IF NOT EXISTS m_po_rates(
    po_no TEXT, line_no INTEGER, part TEXT, rate REAL, price_from TEXT, first_seen TEXT,
    PRIMARY KEY(po_no, line_no, rate, price_from));
-- po_items price blocks as they were (from the PO .htm / export) before the PO master first changed them
CREATE TABLE IF NOT EXISTS m_po_prev(
    po_no TEXT, part TEXT, blocks TEXT, source TEXT, saved_at TEXT, PRIMARY KEY(po_no, part));
-- PO Price Check uploads (parsed): TAFE price-change Excel, new PO .htm, old PO .htm
CREATE TABLE IF NOT EXISTS pc_files(
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, name TEXT, po_no TEXT, uploaded_at TEXT, data TEXT);
-- DR -> Invoice: one draft invoice per TAFE Delivery Request line; checked, verified, then sent to Tally
CREATE TABLE IF NOT EXISTS drinv_drafts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, dr_no TEXT, part TEXT, plant TEXT, party TEXT, po_no TEXT, descr TEXT,
    bin TEXT, dr_req INTEGER, dr_size REAL, dr_qty REAL, item_name TEXT, gst_rate REAL, inv_no TEXT, inv_date TEXT,
    qty REAL, pieces REAL, packages REAL, kgs TEXT, rate REAL, rate_po REAL, amount REAL, cgst REAL, sgst REAL,
    igst REAL, round_off REAL, total REAL, remarks TEXT, status TEXT, issues TEXT, file_name TEXT,
    created_by TEXT, created_at TEXT, verified_by TEXT, verified_at TEXT, sent_by TEXT, sent_at TEXT,
    tally_msg TEXT, last_rate REAL, last_inv TEXT, title TEXT, price_date TEXT, UNIQUE(dr_no, part));
-- DR -> Invoice > Stickers: boxes / qty per box changed on the Stickers tab and when each invoice's stickers were printed
CREATE TABLE IF NOT EXISTS drinv_stickers(
    draft_id INTEGER, line INTEGER, boxes REAL, per_box REAL, name TEXT, printed_at TEXT, printed_by TEXT,
    prints INTEGER DEFAULT 0, updated_at TEXT, PRIMARY KEY(draft_id, line));
-- "Read Tally structure": raw XML Tally gave for chosen invoices and ledgers, to match Tally's own format
-- DR -> Invoice > Admin > Remove TAFE Key ID: each invoice's voucher as Tally had it (gzip, for Restore) and the result
CREATE TABLE IF NOT EXISTS drinv_keyid(
    inv_no TEXT PRIMARY KEY, inv_date TEXT, guid TEXT, key_was TEXT, irn TEXT, original TEXT, status TEXT, msg TEXT,
    at TEXT, by TEXT);
CREATE TABLE IF NOT EXISTS drinv_samples(
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, user TEXT, kind TEXT, ref TEXT, summary TEXT, text TEXT);
-- Delivery challans (Tally "Delivery Note" vouchers) pulled from Tally on DR -> Invoice > Admin > Pull DC
CREATE TABLE IF NOT EXISTS tally_dc(
    vkey TEXT PRIMARY KEY, guid TEXT, vtype TEXT, vno TEXT, vdate TEXT, party TEXT, reference TEXT, order_no TEXT,
    narration TEXT, cancelled INTEGER DEFAULT 0, pieces TEXT, packages TEXT, total_nos TEXT, title TEXT, party_name TEXT,
    po_no TEXT, qty REAL, amount REAL, alter_id INTEGER, pulled_at TEXT);
CREATE INDEX IF NOT EXISTS ix_tally_dc_date ON tally_dc(vdate);
CREATE TABLE IF NOT EXISTS tally_dc_lines(
    vkey TEXT, seq INTEGER, item TEXT, part TEXT, qty REAL, unit TEXT, rate REAL, amount REAL, godown TEXT,
    order_no TEXT, PRIMARY KEY(vkey, seq));
CREATE INDEX IF NOT EXISTS ix_tally_dc_lines_part ON tally_dc_lines(part);
-- DCs made in the hub (DC page), numbered after the last Tally DC
CREATE TABLE IF NOT EXISTS dc_notes(
    id INTEGER PRIMARY KEY AUTOINCREMENT, dc_no INTEGER UNIQUE, dc_date TEXT, party TEXT, address TEXT, gstin TEXT,
    state TEXT, buyer_order_no TEXT, buyer_order_date TEXT, vehicle_no TEXT, terms_delivery TEXT, mode_payment TEXT,
    reference TEXT, other_ref TEXT, dispatch_doc TEXT, dispatched_through TEXT, destination TEXT, lr_no TEXT,
    pieces TEXT, packages TEXT, total_nos TEXT, total_kgs TEXT, job_label TEXT, eway_no TEXT, note TEXT,
    lines TEXT, qty REAL, amount REAL, status TEXT DEFAULT 'saved', cancel_reason TEXT,
    created_by TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT);
CREATE INDEX IF NOT EXISTS ix_dc_notes_date ON dc_notes(dc_date);
CREATE TABLE IF NOT EXISTS dc_parties(
    name TEXT PRIMARY KEY, address TEXT, gstin TEXT, state TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS dc_items(
    id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT UNIQUE, party TEXT, unit TEXT, rate REAL, hsn TEXT, descr TEXT,
    source TEXT, updated_by TEXT, updated_at TEXT);
-- Fixtures (fixtures/): TAFE fixture POs - advance, TAFE approval, MD approval, balance. TAFE Channel / Tally
-- data is read live; these keep only what the hub is told (made / trial, MD decision, proformas, documents ...)
CREATE TABLE IF NOT EXISTS fx_orders(
    po_no TEXT PRIMARY KEY, title TEXT, adv_pct REAL, gst_pct REAL, basic_override REAL, made_on TEXT, made_note TEXT,
    tafe_ok_at TEXT, tafe_ok_by TEXT, md_status TEXT, md_by TEXT, md_at TEXT, md_remark TEXT, adv_bill_no TEXT,
    adv_bill_date TEXT, note TEXT, hidden INTEGER DEFAULT 0, settled_at TEXT, settled_by TEXT, settled_note TEXT, source TEXT, created_by TEXT, created_at TEXT,
    updated_by TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS fx_bills(
    id INTEGER PRIMARY KEY AUTOINCREMENT, po_no TEXT, kind TEXT, fy TEXT, seq INTEGER, doc_no TEXT, doc_date TEXT,
    pct REAL, basic REAL, less_advance REAL, gst REAL, total REAL, tally_inv TEXT, note TEXT, status TEXT,
    created_by TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS fx_receipts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, po_no TEXT, rdate TEXT, amount REAL, ref TEXT, note TEXT,
    created_by TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS fx_files(
    id INTEGER PRIMARY KEY AUTOINCREMENT, po_no TEXT, kind TEXT, name TEXT, mime TEXT, size INTEGER, data TEXT,
    note TEXT, uploaded_by TEXT, uploaded_at TEXT);
-- Shirdi Sai Engineering Works (ssew/): its DCs to SDEW and the tax invoice every 10 days; numbers per financial year
CREATE TABLE IF NOT EXISTS ss_dcs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, dc_no INTEGER, fy TEXT, dc_date TEXT, vehicle_no TEXT, note TEXT,
    lines TEXT, qty REAL, value REAL, invoice_id INTEGER, status TEXT DEFAULT 'saved', cancel_reason TEXT,
    created_by TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT, UNIQUE(fy, dc_no));
CREATE INDEX IF NOT EXISTS ix_ss_dcs_date ON ss_dcs(dc_date);
CREATE TABLE IF NOT EXISTS ss_invoices(
    id INTEGER PRIMARY KEY AUTOINCREMENT, inv_no INTEGER, fy TEXT, inv_date TEXT, period_from TEXT, period_to TEXT,
    qty REAL, bill REAL, cgst REAL, sgst REAL, igst REAL, round_off REAL, total REAL, status TEXT DEFAULT 'saved',
    created_by TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT, UNIQUE(fy, inv_no));
CREATE TABLE IF NOT EXISTS ss_parts(
    part TEXT PRIMARY KEY, descr TEXT, hsn TEXT, rate REAL, last TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS drinv_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, user TEXT, action TEXT, detail TEXT, invoices TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS m_plants(
    code TEXT PRIMARY KEY, name TEXT, seen_at TEXT);
-- every master refresh: the 8 am / 9 pm runs (slot 'yyyy-mm-dd HH:MM') and Refresh now (slot 'manual ...')
CREATE TABLE IF NOT EXISTS sync_runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT, master TEXT, try_no INTEGER, trigger TEXT, token TEXT,
    host TEXT, status TEXT, started TEXT, finished TEXT, updated_ts REAL, rows INTEGER, message TEXT,
    error TEXT, detail TEXT, UNIQUE(slot, master, try_no));
CREATE INDEX IF NOT EXISTS ix_sync_runs_master ON sync_runs(master, id);
CREATE TABLE IF NOT EXISTS gp_bal_runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, fetched_at TEXT, fetch_date TEXT, source TEXT, owed REAL, credit REAL,
    debit REAL, general REAL, net REAL, balances TEXT, lines INTEGER);
CREATE TABLE IF NOT EXISTS gp_bal_lines(
    run_id INTEGER, seq INTEGER, doc_no TEXT, line TEXT, doc_date TEXT, doc_type TEXT, grin_date TEXT, ref TEXT,
    inv_key TEXT, debit REAL, credit REAL, narration TEXT, PRIMARY KEY(run_id, seq));
CREATE TABLE IF NOT EXISTS gp_dc_docs(
    doc_no TEXT, doc_type TEXT, doc_date TEXT, grin_date TEXT, label TEXT, debit REAL, credit REAL, plant TEXT,
    reason TEXT, rid TEXT, detail_status TEXT, error TEXT, note_total REAL, note_reason TEXT, note_text TEXT,
    lines INTEGER, listed_at TEXT, read_at TEXT, PRIMARY KEY(doc_no, doc_type));
CREATE INDEX IF NOT EXISTS ix_gp_dc_date ON gp_dc_docs(doc_date);
CREATE TABLE IF NOT EXISTS gp_dc_lines(
    doc_no TEXT, doc_type TEXT, seq INTEGER, inv_key TEXT, kind TEXT, plant TEXT, inv_raw TEXT, inv_date TEXT,
    grn_no TEXT, grn_date TEXT, part TEXT, part_desc TEXT, qty REAL, po_no TEXT, bill_rate REAL, po_rate REAL,
    diff_rate REAL, basic REAL, gst REAL, net REAL, days INTEGER, ref_no TEXT, rej_doc TEXT, reason TEXT,
    PRIMARY KEY(doc_no, doc_type, seq));
CREATE INDEX IF NOT EXISTS ix_gp_dc_inv ON gp_dc_lines(inv_key);
CREATE TABLE IF NOT EXISTS gp_notes(
    inv_key TEXT PRIMARY KEY, note TEXT, hold INTEGER DEFAULT 0, updated_at TEXT);

-- ---------- Payments: Payment marking + Sales marking (was the separate Payment Marking app) ----------
CREATE TABLE IF NOT EXISTS pm_files(
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, name TEXT, stored TEXT,
    uploaded_at TEXT, rows INTEGER, info TEXT, data BLOB);
CREATE TABLE IF NOT EXISTS pm_pay_lines(
    pv TEXT, pv_date TEXT, ref_doc TEXT, doc_type TEXT, inv_raw TEXT, inv_key TEXT, inv_date TEXT,
    debit REAL, credit REAL, file_id INTEGER, loaded_at TEXT,
    PRIMARY KEY(pv, ref_doc, doc_type, inv_raw));
CREATE INDEX IF NOT EXISTS ix_pm_pay_inv ON pm_pay_lines(inv_key);
CREATE TABLE IF NOT EXISTS pm_vouchers(
    pv TEXT PRIMARY KEY, pv_date TEXT, amount REAL, vendor TEXT, file_id INTEGER);
CREATE TABLE IF NOT EXISTS pm_runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, register_file INTEGER, summary TEXT,
    exported_at TEXT, exported_file INTEGER);
CREATE TABLE IF NOT EXISTS pm_run_lines(
    run_id INTEGER, seq INTEGER, cat TEXT, action TEXT, inv TEXT, inv_key TEXT, reg_row INTEGER,
    reg_date TEXT, reg_amount REAL, reg_party TEXT, reg_mark TEXT, reg_mark_date TEXT,
    pv TEXT, pv_date TEXT, credit REAL, debit REAL, doc_types TEXT, note TEXT,
    PRIMARY KEY(run_id, seq));
CREATE INDEX IF NOT EXISTS ix_pm_run_lines ON pm_run_lines(run_id, cat);
CREATE TABLE IF NOT EXISTS ps_runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, sales_file INTEGER, summary TEXT,
    exported_at TEXT, exported_file INTEGER, lines BLOB);
-- ticks the user changed on a sales check: seq = one line, seq -1 = the whole group (cat)
CREATE TABLE IF NOT EXISTS ps_actions(run_id INTEGER, seq INTEGER, cat TEXT, action TEXT);
CREATE INDEX IF NOT EXISTS ix_ps_actions ON ps_actions(run_id);
CREATE TABLE IF NOT EXISTS ps_lines(
    run_id INTEGER, seq INTEGER, cat TEXT, action TEXT, row INTEGER, inv TEXT, inv_key TEXT, inv_date TEXT,
    party TEXT, part TEXT, qty REAL, sheet_gno TEXT, sheet_gdate TEXT, sheet_gqty REAL,
    grin_no TEXT, grin_date TEXT, grin_qty REAL, acc_qty REAL, rej_qty REAL, grin_part TEXT, note TEXT,
    PRIMARY KEY(run_id, seq));
CREATE INDEX IF NOT EXISTS ix_ps_lines ON ps_lines(run_id, cat);

-- ---------- Jobs the website hands to the SDEW PC (Tally pull, Fetch GRIN) ----------
CREATE TABLE IF NOT EXISTS pc_jobs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, params TEXT, status TEXT, log TEXT, error TEXT,
    result TEXT, created_at TEXT, started_at TEXT, finished_at TEXT, host TEXT, updated_ts REAL);

-- ---------- Phase 2: only work again when something changed ----------
-- table_ver: a counter per table, raised automatically on every write to it (see Tracked below)
-- hub_cache: ready-made results (e.g. the GRIN Status list), kept with the counters they were made from
CREATE TABLE IF NOT EXISTS table_ver(t TEXT PRIMARY KEY, ver INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS hub_cache(name TEXT PRIMARY KEY, sig TEXT, data BLOB, at TEXT);

-- ---------- Indexes for the lookups the hub (and Ore) make all day (Turso bills every row a query looks at:
-- without these, a lookup by invoice number or job status read the whole table every time) ----------
CREATE INDEX IF NOT EXISTS ix_pc_jobs_status ON pc_jobs(status, id);
CREATE INDEX IF NOT EXISTS ix_pc_jobs_kind ON pc_jobs(kind, id);
CREATE INDEX IF NOT EXISTS ix_gp_tally_vouchers_vno ON gp_tally_vouchers(vno);
CREATE INDEX IF NOT EXISTS ix_gp_tally_vouchers_type ON gp_tally_vouchers(vtype, vdate);
CREATE INDEX IF NOT EXISTS ix_gp_tally_vouchers_pulled ON gp_tally_vouchers(company, pulled_at);
CREATE INDEX IF NOT EXISTS ix_gp_tally_invoices_date ON gp_tally_invoices(company, inv_date);
CREATE INDEX IF NOT EXISTS ix_gp_tally_invoices_pulled ON gp_tally_invoices(company, pulled_at);
CREATE INDEX IF NOT EXISTS ix_gp_tally_invoices_no ON gp_tally_invoices(inv_no);
CREATE INDEX IF NOT EXISTS ix_gp_tally_lines_part ON gp_tally_lines(part);
CREATE INDEX IF NOT EXISTS ix_gp_tally_stock_co ON gp_tally_stock(company, as_on);
CREATE INDEX IF NOT EXISTS ix_drinv_drafts_status ON drinv_drafts(status);
CREATE INDEX IF NOT EXISTS ix_drinv_drafts_dr ON drinv_drafts(dr_no, part);
CREATE INDEX IF NOT EXISTS ix_drinv_drafts_inv ON drinv_drafts(inv_no);
CREATE INDEX IF NOT EXISTS ix_drinv_log_at ON drinv_log(at);
CREATE INDEX IF NOT EXISTS ix_grin_lines_date ON grin_lines(grin_date);
CREATE INDEX IF NOT EXISTS ix_gp_pay_lines_date ON gp_pay_lines(pv_date);
-- Pending DRs: TAFE Channel's DR Itemwise Report, the last 90 days, all TAFE plants (drs/)
CREATE TABLE IF NOT EXISTS tafe_drs(
    dr_no TEXT, part TEXT, plant TEXT, issue_date TEXT, issue_time TEXT, order_no TEXT, po_line TEXT, part_name TEXT,
    bin TEXT, req_units REAL, unit_size REAL, qty REAL, inv_qty REAL, bal_qty REAL, gap_reason TEXT, status TEXT,
    delivery_type TEXT, departure TEXT, arrival TEXT, closed_on TEXT, fetched_at TEXT, PRIMARY KEY(dr_no, part));
CREATE INDEX IF NOT EXISTS ix_tafe_drs_plant_date ON tafe_drs(plant, issue_date);
-- every Pending DRs Excel (PEN sheet) downloaded, kept with its time (History tab)
CREATE TABLE IF NOT EXISTS drs_downloads(
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, name TEXT, plant TEXT, user TEXT, drs INTEGER, qty REAL,
    since TEXT, upto TEXT, fetched TEXT, size INTEGER, data BLOB);
CREATE INDEX IF NOT EXISTS ix_drs_downloads_at ON drs_downloads(at);

-- ---------- Logins (Admin page) ----------
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, pass_hash TEXT, access TEXT, active INTEGER DEFAULT 1,
    version INTEGER DEFAULT 1, note TEXT, created_at TEXT, updated_at TEXT, last_login TEXT);

-- ---------- Hub ----------
CREATE TABLE IF NOT EXISTS open_items(
    id INTEGER PRIMARY KEY AUTOINCREMENT, module TEXT, title TEXT, detail TEXT,
    status TEXT DEFAULT 'open', created_at TEXT, done_at TEXT);
CREATE TABLE IF NOT EXISTS activity(
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, module TEXT, action TEXT, detail TEXT, user TEXT);

-- ---------- Safety: login lockout, backups, data cleared with "clear data" (can be put back) ----------
CREATE TABLE IF NOT EXISTS login_fails(
    key TEXT PRIMARY KEY, n INTEGER, first_at REAL, locked_until REAL, last_at TEXT);
CREATE TABLE IF NOT EXISTS backups(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, at TEXT, reason TEXT, user TEXT, host TEXT,
    size INTEGER, tables TEXT, copy TEXT, note TEXT, gone INTEGER DEFAULT 0, cloud TEXT);
CREATE TABLE IF NOT EXISTS wipe_snapshots(
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, user TEXT, module TEXT, what TEXT, tables TEXT,
    rows INTEGER, restored_at TEXT, restored_by TEXT);
CREATE TABLE IF NOT EXISTS wipe_rows(
    snap_id INTEGER, tbl TEXT, seq INTEGER, data TEXT, PRIMARY KEY(snap_id, tbl, seq));
"""

# columns added after the first version: (table, column, type)
MIGRATIONS = [
    ("po_items", "hsn", "TEXT"), ("po_items", "gst", "REAL"),
    ("gp_tally_ledgers", "address", "TEXT"),
    ("run_lines", "seq", "INTEGER"), ("run_lines", "src_part", "TEXT"),
    ("dc_notes", "currency", "TEXT"),
    ("dc_notes", "tally_status", "TEXT"), ("dc_notes", "tally_msg", "TEXT"), ("dc_notes", "tally_at", "TEXT"),
    ("dc_notes", "tally_by", "TEXT"),
    ("po_headers", "source", "TEXT"),
    ("gp_tally_vouchers", "dr_no", "TEXT"),
    ("drinv_drafts", "title", "TEXT"), ("drinv_drafts", "price_date", "TEXT"), ("drinv_drafts", "po_date", "TEXT"), ("drinv_drafts", "extra", "TEXT"), ("drinv_log", "data", "TEXT"),
    ("run_lines", "old_src", "TEXT"),
    ("batches", "data", "BLOB"),
    ("chep_runs", "leap_status", "TEXT"), ("chep_runs", "leap_result", "TEXT"), ("chep_runs", "leap_at", "TEXT"),
    ("invoices", "eway", "TEXT"), ("invoices", "unit_size", "REAL"),
    ("ps_runs", "lines", "BLOB"),
    ("activity", "user", "TEXT"),
    ("backups", "cloud", "TEXT"),
    ("m_po_lines", "basic", "REAL"), ("m_po_lines", "freight", "REAL"), ("m_po_lines", "packing", "REAL"),
    # Tally live (grin/services/tally_live.py): Tally's change number of each voucher, and vouchers gone from Tally
    ("gp_tally_vouchers", "alter_id", "INTEGER"), ("gp_tally_vouchers", "deleted", "INTEGER DEFAULT 0"),
]


NOT_SET_ON_VERCEL = ("This website has no database set: add TURSO_DATABASE_URL and TURSO_AUTH_TOKEN in "
                     "Vercel > Settings > Environment Variables and redeploy.")


class Tracked:
    """The hub's connection, noting which tables are written. Before the next read and at commit, each written
    table's counter in table_ver goes up - so a cached result knows exactly when its data changed, without
    anyone having to remember to say so."""
    import re as _re
    _W = _re.compile(r"^\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM)\s+"
                     r"[\"`\[]?([A-Za-z_]\w*)", _re.I)
    QUIET = {"table_ver", "hub_cache", "pc_jobs", "pc_shots", "activity", "sync_runs", "logins", "sessions"}

    def __init__(self, con):
        self.con = con
        self._dirty = set()

    def _note(self, sql):
        m = self._W.match(sql or "")
        if m:
            t = m.group(1).lower()
            if t not in self.QUIET:
                self._dirty.add(t)
            return True
        return False

    def _bump(self):
        if not self._dirty:
            return
        dirty, self._dirty = sorted(self._dirty), set()
        from datetime import datetime as _dt
        now = _dt.now().isoformat(timespec="seconds")
        for t in dirty:
            self.con.execute("INSERT INTO table_ver(t, ver, at) VALUES(?, 1, ?) "
                             "ON CONFLICT(t) DO UPDATE SET ver=table_ver.ver+1, at=excluded.at", (t, now))

    def execute(self, sql, args=()):
        if not self._note(sql) and self._dirty:
            self._bump()                       # a read after writes: counters first, so they go together
        return self.con.execute(sql, args)

    def executemany(self, sql, seq):
        self._note(sql)
        return self.con.executemany(sql, seq)

    def executescript(self, script):
        return self.con.executescript(script)

    def read_many(self, stmts):
        """Several independent SELECTs -> a list of row lists. On Turso they travel in one round trip."""
        if self._dirty:
            self._bump()
        if hasattr(self.con, "read_many"):
            return self.con.read_many(stmts)
        return [self.con.execute(sql, args or ()).fetchall() for sql, args in stmts]

    def commit(self):
        self._bump()
        return self.con.commit()

    def __getattr__(self, name):
        return getattr(self.con, name)


def _connect():
    cloud = config.cloud_db()
    if config.ON_VERCEL and not cloud:
        # never fall back to an empty /tmp database on Vercel - it looks like all data is gone
        raise DatabaseUnavailable(NOT_SET_ON_VERCEL)
    if cloud:
        from .turso import Connection
        from .replica import wrap
        return wrap(Connection(*cloud), *cloud)     # PC with HUB_LOCAL_REPLICA=1: reads from a local copy
    con = sqlite3.connect(config.DB_FILE, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    return con


# ---------------------------------------------------------------- per-module databases (CHEP / DQMS)
# In cloud mode the CHEP and DQMS pages read their old websites' Turso databases directly (see
# config.module_cloud_db). Those databases have the old table names: runs (not chep_runs / dqms_runs).
MODULE_RENAMES = {"chep": {"chep_runs": "runs"}, "dqms": {"dqms_runs": "runs"}}
# columns the old apps added over time (same list as their own db.py)
MODULE_MIGRATIONS = {"chep": [("batches", "data", "BLOB"), ("runs", "leap_status", "TEXT"),
                              ("runs", "leap_result", "TEXT"), ("runs", "leap_at", "TEXT")],
                     "dqms": [("invoices", "eway", "TEXT"), ("invoices", "unit_size", "REAL")]}
_mod_ready = set()


class ModuleConnection:
    """A module's own database, with the hub's table names turned back into the old app's names."""

    def __init__(self, con, renames):
        import re
        self.con = con
        self._subs = [(re.compile(rf"\b{a}\b"), b) for a, b in renames.items()]

    def _sql(self, sql):
        for rx, b in self._subs:
            sql = rx.sub(b, sql)
        return sql

    def execute(self, sql, args=()):
        return self.con.execute(self._sql(sql), args)

    def executemany(self, sql, seq):
        return self.con.executemany(self._sql(sql), seq)

    def executescript(self, script):
        return self.con.executescript(self._sql(script))

    def commit(self):
        return self.con.commit()

    def close(self):
        return self.con.close()


def module_db(module):
    """The database a module's code works on: its own Turso database in cloud mode, else the hub's."""
    cloud = config.module_cloud_db(module)
    if not cloud:
        return get_db()
    key = f"mod_{module}"
    con = getattr(_local, key, None)
    if con is None:
        try:
            from .turso import Connection
            con = ModuleConnection(Connection(*cloud), MODULE_RENAMES.get(module, {}))
        except Exception as e:  # noqa: BLE001
            raise DatabaseUnavailable(str(e))
        setattr(_local, key, con)
    if module not in _mod_ready:
        with _init_lock:
            if module not in _mod_ready:
                try:
                    for table, col, typ in MODULE_MIGRATIONS.get(module, []):
                        cols = [r[1] for r in con.con.execute(f"PRAGMA table_info({table})").fetchall()]
                        if cols and col not in cols:
                            try:
                                con.con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
                                con.commit()
                            except Exception as e:  # noqa: BLE001
                                if "duplicate column" not in str(e).lower():
                                    raise
                except Exception as e:  # noqa: BLE001
                    raise DatabaseUnavailable(str(e))
                _mod_ready.add(module)
    return con


def commit_all():
    """Send queued Turso writes of the hub and module databases (called after every request)."""
    for key in ("con", "mod_chep", "mod_dqms"):
        con = getattr(_local, key, None)
        if con is not None:
            try:
                con.commit()
            except Exception:  # noqa: BLE001
                pass


def migrate(con):
    con.executescript(SCHEMA)
    for table, col, typ in MIGRATIONS:
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})").fetchall()]
        if col not in cols:
            try:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
                con.commit()
            except Exception as e:  # noqa: BLE001 - the website and the PC may add it at the same moment
                if "duplicate column" not in str(e).lower():
                    raise
    con.commit()
    try:
        con.execute("CREATE INDEX IF NOT EXISTS ix_gp_tally_vouchers_dr ON gp_tally_vouchers(dr_no)")
        con.commit()
    except Exception as e:  # noqa: BLE001
        print("dr_no index:", e)
    _blank_companies(con)
    _fill_dr_numbers(con)
    from .seed import seed_open_items
    seed_open_items(con)


def _fill_dr_numbers(con):
    """Once: the DR number written in each Tally invoice's narration ('... DR 12085284') into its own indexed
    column, so 'is this DR already invoiced?' is one index lookup, not a text search through every voucher."""
    import re as _re
    try:
        if con.execute("SELECT value FROM settings WHERE key='perf.dr_no_v1'").fetchone():
            return
        rows_ = con.execute("SELECT vkey, narration FROM gp_tally_vouchers WHERE narration LIKE '%DR%'").fetchall()
        for r in rows_:
            m = _re.search(r"DR\W{0,3}(\d{7,9})", r[1] or "")
            if m:
                con.execute("UPDATE gp_tally_vouchers SET dr_no=? WHERE vkey=?", (m.group(1), r[0]))
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('perf.dr_no_v1', '1')")
        con.commit()
    except Exception as e:  # noqa: BLE001
        print("DR number fill skipped:", e)


def _blank_companies(con):
    """Once: Tally company NULL -> '' in the Tally tables, so 'company = ?' can use the indexes (Ore used
    COALESCE(company,'') = ?, which reads every row)."""
    try:
        if con.execute("SELECT value FROM settings WHERE key='perf.company_blank_v1'").fetchone():
            return
        for t in ("gp_tally_invoices", "gp_tally_vouchers", "gp_tally_groups", "gp_tally_ledgers",
                  "gp_tally_balances", "gp_tally_stock"):
            con.execute(f"UPDATE {t} SET company='' WHERE company IS NULL")
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('perf.company_blank_v1', '1')")
        con.commit()
    except Exception as e:  # noqa: BLE001
        print("company blank fix skipped:", e)


def get_db():
    global _ready
    con = getattr(_local, "con", None)
    if con is None:
        try:
            con = Tracked(_connect())
        except Exception as e:  # noqa: BLE001
            raise DatabaseUnavailable(str(e))
        _local.con = con
    if not _ready:
        with _init_lock:
            if not _ready:
                try:
                    migrate(con)
                except Exception as e:  # noqa: BLE001
                    raise DatabaseUnavailable(str(e))
                _ready = True
    return con


def rows(sql, args=()):
    return [dict(r) for r in get_db().execute(sql, args).fetchall()]


def read_many(stmts):
    """[(sql, args), ...] -> [[dict row, ...], ...]: SELECTs that do not depend on each other, in one trip to Turso."""
    return [[dict(r) for r in rs] for rs in get_db().read_many(stmts)]


def one(sql, args=()):
    r = get_db().execute(sql, args).fetchone()
    return dict(r) if r else None


def get_setting(key, default=None):
    r = one("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r["value"]) if r else default


def set_setting(key, value):
    con = get_db()
    con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)))
    con.commit()


# who is doing the current request (set by http.dispatch; the PC's background jobs leave it empty)
import contextvars  # noqa: E402

CURRENT_USER = contextvars.ContextVar("hub_user", default="")
LOGGED = contextvars.ContextVar("hub_logged", default=False)


def log(module, action, detail="", user=None, commit=True):
    """One line in the hub's activity list (Today / Follow-ups pages), with the person who did it.
    commit=False: the line waits for the caller's own commit, so on Turso it travels with the change it describes."""
    from datetime import datetime
    try:
        con = get_db()
        con.execute("INSERT INTO activity(at, module, action, detail, user) VALUES(?,?,?,?,?)",
                    (datetime.now().isoformat(timespec="seconds"), module, action, str(detail)[:500],
                     (CURRENT_USER.get() if user is None else user) or ""))
        if commit:
            con.commit()
        LOGGED.set(True)
    except Exception:  # noqa: BLE001 - never let the log break real work
        pass
