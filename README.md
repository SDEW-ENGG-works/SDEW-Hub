# SDEW Hub

One app for the TAFE order-to-payment work at Sri Durga Engg. Works:

**PO → DR → invoice → packing list / CHEP → DQMS → GRIN → supplementary bill**

It joins the three apps — **Supplementary Bill** (port 8020), **CHEP Transfer** (8030) and **DQMS Upload** (8040) —
into one program, one database and one address: **http://localhost:8050**.
(Attendance & Salary and ManufAI stay separate, as decided.)

## Start

1. Keep this folder where it is (`Downloads\SDEWHub\SDEWHub`). The old apps stay in `Downloads\SDEW`.
2. `pip install -r requirements.txt` (the same packages the old apps already use).
3. Double-click **start.bat**.
   On the **first** start it copies all the data of the three old apps into `data\sdew_hub.db`, checks it
   (see *Verified* below) and opens the hub. Every later start just opens it.

The old apps are only **read** — their folders and databases are never changed, and they keep working.
Close them before starting the hub only if you want the ports free; the hub uses 8050.

The first start also copies the TAFE / LEAP logins and APP_PASSWORD from the old `.env` files into the hub's `.env`.

## What is in the hub

| Page | What it does |
|---|---|
| **Today** (`/`) | The chain with counts, the supplementary bill total by plant, **Needs attention** (checks across all modules), follow-ups, recent activity |
| **Find & trace** | Type any invoice / part / PO / DR / GRIN number. An invoice opens its **whole trail**: Tally line → DR → packing list → CHEP file → DQMS file + portal status → GRIN → supplementary bill line |
| **Drop files** | One box for every file — the hub works out what each file is and hands it to the right module |
| **Follow-ups** | The open questions from the three apps, plus your own; tick off when done |
| **Masters** | Plants, CHEP sizes, DQMS reasons, fixed rates, part corrections, logins — side by side |
| **Supplementary Bill** (`/supp/`) | Bill, Uploads, POs, GRIN (Fetch GRIN), Review, Settings — same as the old app |
| **CHEP Transfer** (`/chep/`) | Create, History, Parts, LEAP, Settings — same as the old app |
| **DQMS Upload** (`/dqms/`) | Create, History, POs, Settings — same as the old app |
| **GRIN & Payments** (`/grin/`) | Every TAFE invoice: GRINed? paid? Not GRINed → reminder mail to the plant's buyer (see below) |

The search box in the dark bar at the top works on every page. Links like `/supp/#grin` open that tab.

### Shared data (the point of the hub)
* **POs are stored once.** A PO `.htm` or TAFE PO export dropped anywhere is used by the bill
  (Existing / Reversed Rate) **and** by DQMS (PO line item). No more "Import from Supplementary Bill app".
* One login (APP_PASSWORD) for everything, one `.env`, one database, one backup.

## Tools

| Command | What it does |
|---|---|
| `python tools\import_from_apps.py --check` | Compare the old apps with the hub, change nothing |
| `python tools\import_from_apps.py` | Copy the old apps' data in again (hub data is backed up to `data\backups\` first) |
| `python tools\verify_hub.py` | Prove the hub = the old apps (writes `data\verify_report.txt`) |
| `python tools\upload_to_cloud.py` | Copy the hub's data to a Turso cloud database (for the website) |

**Where the data comes from:** Supplementary Bill from `SupplementaryBill\data\supp_bill.db` (not hosted); CHEP from its Turso cloud database (the live data); DQMS from its Turso cloud database merged with `DQMSUpload\data\dqms.db` (same invoice → the one saved last, History files from both, batches from the newer DQMS report). The Turso keys are copied into the hub `.env` as `CHEP_TURSO_*` and `DQMS_TURSO_*`.
If Turso cannot be reached, the PC copy is used and the import says so — then double-click **import_data.bat** when online.

## Verified (19-Oct-2026, on a copy of the PC's data)
* Every row of every table of the three apps is in the hub, field for field (13,689 sales lines,
  13,349 GRIN lines, 13,410 GRN-sheet lines, 77 POs / 913 part lines, 40,557 bill lines, 13 packing lists,
  111 CHEP part sizes, 792 DQMS batches, all History files …).
* The supplementary bill calculated again in the hub is **identical line by line** to the old app's
  bill of 12-Oct: 12,684 lines, basic **₹62,37,479.71**, with GST **₹65,64,793.89**.
* Every CHEP History file rebuilt from its packing list gives the same rows.
* Every DQMS History CSV is the same, byte for byte.

## Layout
```
server.py                 run on the PC (port 8050)        vercel_app.py   run on Vercel
backend/hub/              config, db (one database), http router, auth, turso, local_server, wsgi
backend/hub/handlers/     /api/hub/...  Today, search, trails, drop box, follow-ups, masters
backend/hub/services/     insight.py (checks, trails), router.py (which module a file is for)
backend/hub/supp|chep|dqms/   the three apps' code (services + handlers), routes under /api/supp|chep|dqms/
frontend/                 hub page + login;  frontend/supp|chep|dqms/  the three apps' pages
tools/                    import_from_apps.py, verify_hub.py, upload_to_cloud.py
data/                     sdew_hub.db, uploads\supp|chep|dqms, grin_downloads, leap, dqms_downloads, backups
```
Tables keep their old names; only the three History tables were renamed (`bill_runs`, `chep_runs`, `dqms_runs`)
and settings keys carry the module name (`supp.app`, `chep.app`, `dqms.app`, `dqms.dqms_report`).

## Online (optional)
Same as the old apps: GitHub → Vercel (`pyproject.toml` points at `vercel_app.py`) with a **new** Turso database
(`TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `APP_PASSWORD` in Vercel's environment variables).
`python tools\upload_to_cloud.py` copies the PC's data up; `USE_CLOUD_DB=1` in `.env` makes the PC use it too,
and then the CHEP website → PC LEAP agent works through it as before.
Fetch GRIN, the DQMS report button and LEAP upload need Playwright and run on the PC only.


## GRIN & Payments (`/grin/`, added 21-Oct-2026)

**Tally invoice → TAFE GRIN → TAFE payment**, one status per invoice:
Not GRINed (older than 7 days, no GRIN → remind) · GRIN short / rejected · Payment overdue (GRINed > 21 days, unpaid) ·
Awaiting payment · GRIN pending (younger than 7 days) · Debit note only · Paid. Days are counted only up to the date the
GRIN / payment data covers, so an old download never makes an invoice look late.

**Get data** tab, in order:
1. **Pull from Tally** — TallyPrime's XML server (F1 Help › Settings › Connectivity › Client/Server: *Both*, port 9000).
   One request per company and month; Sales vouchers of the TAFE parties (Settings › Plants of the Supplementary Bill).
   Companies (one per location) on Settings. The last answer is kept in `data\tally\` to check by hand.
   Without Tally: the Sales Register upload (already in the hub) or a Day Book XML export works too.
2. **Fetch GRIN** — the same TAFE Channel fetch as the Supplementary Bill (one copy of the GRIN data).
3. **Drop** the TAFE `PaymentDetailsExport*.xls` and (optional) the invoice register
   (`INVOICE NO | INVOICE DATE | AMOUNT | plant | payment details | payment date`) for values and older payments.

**Reminders** tab: one mail per buyer (Buyers tab: plant → name / e-mail / CC; a PO line overrides its plant),
not again within 3 days, escalation CC after 2 reminders, *Send test mails to* for a dry run.
Sending needs SMTP in `.env`: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `MAIL_FROM` (Gmail: App Password).
Without SMTP: *Download .eml* → send from Outlook → *Mark sent*.
Invoice detail (click a row): parts, GRIN lines, payment lines, mails, a note and **Hold** (no reminders).
Today page: *Paid by TAFE* step, a GRIN & Payments card and two checks (not GRINed / payment overdue).

Code: `backend/hub/grin/` (services: tally, payments, status, mailer, ingest), `frontend/grin/`. Tables `gp_*`.

## One database for the PC and the website (21-Oct-2026)
`TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN` = the hub's **primary** database (Mumbai). Everything lives there:
Supplementary Bill, CHEP, DQMS, GRIN & Payments, follow-ups.

1. Create the Mumbai database, put its two keys in this PC's `.env` (keep the `CHEP_TURSO_*` / `DQMS_TURSO_*` lines).
2. `python tools\build_primary_db.py --check` then `python tools\build_primary_db.py` - merges this PC's hub data with
   the live CHEP and DQMS website databases (website rows win, PC-only rows added) and uploads it.
3. Add `USE_CLOUD_DB=1` to `.env`, restart `start.bat`. Same two keys in Vercel > Environment Variables, redeploy.

Without `TURSO_DATABASE_URL` the website falls back to reading the old CHEP / DQMS databases for those two pages.

**Pull from Tally / Fetch GRIN on the website** are done by the SDEW PC: the website puts a job in `pc_jobs`, the hub
on the PC (start.bat, `USE_CLOUD_DB=1`) picks it up within seconds, runs it and writes the log back
(`backend/hub/services/pc_jobs.py`). The Get data tab shows whether the SDEW PC is online. If the PC is offline,
Fetch GRIN on the website tries TAFE Channel directly (no browser, `supp/services/grin_http.py`).

## Pull from Tally on the website = the Tally of the computer you are using (21-Oct-2026)
The browser reads Tally through the **Tally bridge** (`tally_bridge.bat` / `tools\tally_bridge.py`, port 9001) running on
the same computer, and sends the answers to the website week by week (gzip, under Vercel's 4.5 MB limit).
On every computer that has Tally: download **SDEW-Tally-Bridge.exe** (link on the Get data tab, or the copy in this folder)
and double-click it once - it installs itself to `%LOCALAPPDATA%\SDEW`, runs hidden and starts with Windows
(`--uninstall` removes it; source in `tools\tally_bridge_go\`). `tally_bridge.bat` (Python) does the same job without installing.
Only the hub's pages (sdew-hub*.vercel.app, localhost:8050) may use the bridge. Chrome/Edge ask once to allow
"access to devices on your local network" - press Allow. The hub on a PC (localhost:8050) still pulls its own Tally directly.

## Payments (`/pay/`, added 22-Oct-2026)
The separate Payment Marking app moved into the hub (`backend/hub/pay/`, `frontend/pay/`, tables `pm_*` and `ps_*`).
- **Payment marking** – same as the old app: register + TAFE PaymentDetailsExport → voucher no / date marked in the
  register (credit = paid, credit + ZK debit note = marked as before, ZK alone / KG not). The payment export and the
  register (also the marked one) are passed on to GRIN & Payments too, so its "paid" status stays current.
- **Sales marking** – the TAFE SALES DETAILS file (`INVOICE NO … PART NO … QTY | GRN QTY | GRN NO | GRN DATE`):
  GRN NO, GRN DATE (dd/mm/yyyy) and GRN QTY = TAFE **accepted** qty from the hub's GRIN lines.
  Match per invoice: same part → part starting with the other → one line each side / same qty. Inspection not
  finished (accepted 0, rejected 0) → GRN QTY blank. A GRN NO / QTY already in the file is never changed unless ticked
  ("GRN no differs"). Parties without a TAFE GRIN plant code (Supp Bill › Settings › Plants) are skipped.
  **Fetch GRIN** on that tab = the Supp Bill's TAFE Channel fetch (on the website the SDEW PC does it); the check runs again after it.
- The marked file becomes the file for the next check (both tabs). Hub drop box: payment export, register and
  TAFE SALES DETAILS go to Payments.
- First run on 22-Oct (sales file up to 21-Oct, GRIN up to 20-Oct): 14,511 lines → 527 GRN filled, 13,143 GRN QTY added,
  28 short/rejected, 2 inspection open, 49 GRN no differs (typed GRN shifted by a row, mostly April), 409 GRIN pending,
  22 not in GRIN data, 331 not a GRIN party. Typed GRN NO agreed with TAFE on 13,170 of 13,219.
- The old app (`Downloads\SDEW\PaymentMarking`, repo SDEW-ENGG-works/Payment-marking) is retired.


## Logins and the Admin page (23-Oct-2026)
`ADMIN_USER` / `ADMIN_PASS` in the env = the administrator: every page + **Admin** (top right) at `/admin/`.
On the Admin page: create users (username, password, the pages they may open, note), change pages, set a new password,
switch a user off, delete. A user sees only their boxes, and the server refuses every other page and `/api/...`
(403). Users are in the `users` table (PBKDF2 password hashes). The old shared `APP_PASSWORD` still logs in
(leave the username empty) with every page but no Admin - remove it from the env when everyone has a login.
Code: `backend/hub/auth.py` (who may open what: `needs()`), `handlers/admin.py`, `frontend/admin/`.

## Security and data recovery (29-Oct-2026)

| What | How it works |
|---|---|
| **Nightly backup** | The hub on the SDEW PC copies **every table** of the database it uses (Turso or `data\sdew_hub.db`) into `data\backups\sdew_hub_<date>_<time>_nightly.zip` (inside: `sdew_hub.db` + `manifest.json`). After 22:00 (`BACKUP_HOUR`, after the 21:00 masters sync); a PC that was off at night does it as soon as the hub starts. Kept 30 days (`BACKUP_KEEP_DAYS`). |
| **Second copy** | `BACKUP_COPY_DIR` in `.env` (e.g. `G:\My Drive\SDEW Hub backups` with Google Drive for desktop) gets a copy of every backup, so a dead PC loses nothing. |
| **Website backups (no PC)** | With a **Vercel Blob** store connected (Vercel > project > Storage > Create > Blob, *Private*), the website makes and restores backups itself: Admin > Back up now / Restore work without the PC, and Vercel Cron calls `/api/cron/backup` every night at 22:00 IST (`vercel.json` `crons`, 16:30 UTC). Files: `backups/sdew_hub_<date>_<time>_<reason>.zip` in the private store, kept 30 days. Set `CRON_SECRET` in the Vercel env so only Vercel Cron can call it. Put `BLOB_READ_WRITE_TOKEN` in the PC's `.env` too and the PC's backups are also kept in Blob. |
| **Back up now / Restore** | Admin page > Backups. Restore asks you to type RESTORE, makes a "before-restore" backup first (so a restore can be undone), then refills every table. Logins, the backup list and the activity list are kept. On the website these run as jobs on the SDEW PC (it must be on). A backup file can be downloaded on the PC hub. |
| **Clear data = admin only** | The "Clear data" cards are hidden for other users and the server refuses them (403). DQMS "Start fresh" stays open (daily work). Every clear first copies the rows into `wipe_snapshots` / `wipe_rows`; Admin > Cleared data > **Put back** restores them. |
| **Who did what** | Every change (upload, file made, setting saved, delete, login, failed login, backup, restore) is in the activity list with the user's name (`activity.user`). |
| **Lockout** | 5 wrong passwords for one username → locked 15 minutes (works across the PC and the website: table `login_fails`). Admin > Locked logins > Unlock. |
| **Browser protections** | Every answer carries Content-Security-Policy (only this site + Google Fonts + the Tally Bridge on localhost:9001), X-Frame-Options DENY, nosniff, Referrer-Policy, Permissions-Policy, and HSTS on the website. A change sent from another website is refused. Uploads above `MAX_UPLOAD_MB` (50) are refused with 413. |

Code: `backend/hub/services/backup.py`, `services/safety.py`, `security.py`; Admin page `frontend/admin/`.
Tested 29-Oct on a copy of the data through a mock Turso server: backup = exact copy of every table; restore after
deleting half the GRIN lines brought every table back exactly; clear-data + put back; lockout; 413 / cross-site refusal;
website "Back up now" handed to the PC agent; all pages load with the new browser rules (no blocked content).

## Stores and Production: seed files on the website, purchases from Tally (17-Dec-2026)

**Seed files in the database.** The Stores and Production apps load SDEW's prepared data from five JSON seed files:
`bom.json`, `cutting.json`, `opening.json`, `master_extra.json` (`data\stores_seed\`) and `intercom_flow.json`
(`data\production_seed\`). Those folders are on the SDEW PC only (`data\` is never pushed), so every seed file is now
also kept in the table `st_seed_files` (gzip):
- On the PC, a seed file in the folder is copied into the database whenever it is new or changed (the folder wins there).
  With `USE_CLOUD_DB=1` the website then has it at once.
- Anywhere else: **Stores > BOM & data > Seed files > Upload and load** (all five), or **Production > Shop floor >
  Parts & flow** (`intercom_flow.json` only). The file is checked, kept and loaded at once.
- Loading works as before: once per new / changed file (MD5); kg, lengths, colours and master changes typed on the
  screen are kept. A changed `opening.json` replaces the opening stock (entries after it stay).
Code: `backend/hub/stores/seeds.py`.

**Stores > From Tally.** What came in, from Tally's **Purchase** and **Receipt Note (GRN)** vouchers, instead of typing it.
- **Pull from Tally** (From / To, company if there are several): half a month per request; the PC hub asks its own
  Tally, the website goes through the Tally bridge of the computer in use (as DC does). Lines kept in `st_tally_in`.
- Each Tally stock item is matched to the Stores master by part number (first word), else by name / shop names. A line
  that does not match can be given the right part (the choice is remembered, `st_tally_map`), or it becomes a new part.
- Tick and **Take into stores**: each line becomes a "Came in" entry (supplier = party, Bill / DC = voucher type and
  number, date = voucher date), linked to its Tally line so it is never taken twice. **Not for stores** puts a line
  aside (tools, consumables …).
- Not ticked by themselves: a Purchase line made against a Receipt Note ("received on GRN …": take the GRN), a line
  that looks typed by hand already (same part and quantity within 3 days), cancelled / optional vouchers.
- Pulling a period again follows Tally: lines of changed / deleted vouchers are updated / dropped; lines already taken
  stay and are marked when Tally no longer has them or has another quantity (change the entry in Register).
- Quantity: Tally's billed unit (Nos, Kgs or Mtrs); with an alternate unit ("10 Nos = 52 Kgs") the first one.
Code: `backend/hub/stores/tally.py`, `frontend/stores/js/tally.js`.

## Production page made simpler (17-Dec-2026)

The Production page now follows the month's order of work as numbered steps: **1 TAFE schedule → 2 SDEW schedule → 3 Parts to buy → 4 Shop floor → 5 Schedule vs supply**. A **Working on** bar at the top picks the plant and month once for every step (remembered on that computer) and shows each step as done (✓) or *next*. Each step has a one-line explanation, and the SDEW schedule step has a "what to do next" box (open the draft, start from TAFE's latest revision, or bring a released schedule up to date when TAFE sent a newer revision). Rare choices are under **More options**: a different firm month, picking a sheet, uploading many months at once, the allowance, and the supply sources. Nothing was removed; the data and the APIs are unchanged.

## Faster on the cloud database; no more hanging page (17-Dec-2026)

- Several reads that do not depend on each other now go to Turso in one round trip (`db.read_many`). "Start from TAFE's R1" opens the editor in about a quarter of the time; Save, Release, the Stores stock list and the Stores entry screen are 2–7 times quicker. The editor opens as soon as the draft is made; the lists refresh behind it.
- The PC's local copy of Turso (`HUB_LOCAL_REPLICA=1`) is now opened and synced in the background. Before, a slow or stuck sync held a lock every request needs, so the whole hub waited and even a page refresh kept loading. Now, while a sync runs, reads simply go to Turso.

## Approved pipe cut lengths (18-Dec-2026)

The four BOM pipe lines that showed "cut length needed" now have the lengths SDEW filled in and Dinesh approved (`backend/hub/stores/approved_cuts.py`): 1826C08601 Pipe 168 mm (±1), 3226C18401 Oil pipe 464 mm, 1827C05301 Delivery pipe – spool valve 1457 mm, 1886C02801 Pipe – spool valve return line 748 mm. Each is written once onto its BOM line, as if typed in Stores › Schedule report › Needs input (so a BOM reload keeps it and a later change on the screen wins). The BOM's own pipe size is kept; for the two spool-valve pipes the sheet allows 15.88 × 2 or 16 × 2 CDS. What was done (and any earlier length) is in the hub's activity list as "Approved cut length".

## BOM line removed: BREATHER under 1812P03001 (18-Dec-2026)

Dinesh asked to leave out the BREATHER line of main part 1812P03001 (BOM Excel, sheet Masters, row 311: child name only, no part number, raw material or length), which showed "raw material not given" in Production › Missing data (`backend/hub/stores/removed_lines.py`). It is dropped every time the BOM is saved (seed file or an upload on BOM & data), so a later BOM Excel that still has the row does not bring it back; a copy already in the database is deleted at start. It is matched whether BREATHER is written in the child part no column (shown as child part "BREATHER") or in the child name column. Other BREATHER lines (another main part, or ones with a part number or raw material, such as ASSY BREATHER PIPE) stay. The removal is in the hub's activity list as "BOM line removed".

## Stores › From Production: what the shop floor will collect (18-Dec-2026)

When the planner assigns a task on Production › Shop floor, Stores gets a request (`backend/hub/stores/requests.py`, tables `st_req`, `st_req_lines`). It lists the main part, how many, the due date, the child parts (the counts typed on the task) and the raw material for them from the BOM and cutting details. Raw material is asked in kg, with metres as a note; it's asked in metres only when the kg isn't known.

**Nothing is taken out of stores on its own.** When the person comes to collect, the stores manager opens Stores › From Production, types who it was given to, the date and time and how many on each line, and presses Save Given out. Each line saved is an ordinary Given out entry (it shows in the Register and can be changed or removed as before), linked to its request line by `st_moves.req_line`. Stock goes down only then, and the whole save is refused if stores does not hold enough.

A request shows:
- **Waiting**: nothing given yet.
- **Partly collected**: some given.
- **Collected**: every line given in full, or the stores manager pressed Mark collected (for example, child parts given instead of their raw material, or a substitute).
- **Cancelled**: Production removed the task. Entries already given stay.

Mark collected can be undone with Open again. Removing a linked entry in the Register puts its line back to what is still to give.

Where it shows:
- The From Production tab has a count of requests still to give.
- The hub's home screen shows a number on the Stores tile, and the Today page lists "To give out for Production".
- Production's shop-floor cards show "Stores: Waiting / Partly collected / Collected".

Pushing made-for-stock to production makes no new request (those child parts are already made).

## Parts to buy › Raw material to buy: one tile per kind (18-Dec-2026)

Above the list there is one tile per kind: **CDS, ERW, CDW, Pipes, Hex, Sheet, Round bar, MS**. Each tile shows the kg needed and the metres needed, how many sizes, and the kg to buy (after what is in stores). Clicking a tile shows only that kind in the list; clicking it again shows all. The Excel download has the kind on every row and a total per kind at the foot.

The rule (`files.rm_group`), from the raw material the BOM reader worked out:
- **Tubes** go by the spec written in their name: CDS, ERW or CDW. A tube with none of these (or HR) goes in **Pipes**.
- Hex bar → **Hex**, sheet / plate → **Sheet**, round bar → **Round bar**.
- Everything else goes in **MS**: square bar, flat / block, anything else.

Raw material with no kg (no cut length or kg per piece) is counted in its tile as "without kg".

## Safety stock (18-Dec-2026)

Stores always keeps a share of the month's requirement: the **safety stock %**. The default is 15%; the procurement manager talks of one third, so it can be changed. It is one setting for everyone (Stores › BOM & data, or Production › Parts to buy › More options › "Keep this % for everyone"). The Schedule report and Parts to buy can also try another % without saving it. An item's own **Min stock** in Master data wins where it is more.

- **Parts to buy / Schedule report:** to buy = needed + safety stock − in stores, never below 0, so the safety stock is still in stores after the month's schedule is made. This applies to raw material (kg; lengths and sheets too) and to bought-out child parts (Nos). Made child parts carry it in their raw material. New columns: Safety stock. The kind tiles show the safety kg. The page says which % is used. The Excel has the safety stock columns and a note.
- **Lengths to buy** for bars and tubes now also take off the lengths stores already holds (before, only the kg did).
- **Stores › Master data:** each raw material and bought-out part shows its safety stock for this month. The requirement comes from the SDEW schedules Production released for the month (all plants), or else the newest Stores schedule with the month. Items holding less are red, marked "below", and listed under the **Below safety stock** chip. The Excel has Safety stock now and Below safety stock columns. Sheets kept in Nos count at their sheet weight.
