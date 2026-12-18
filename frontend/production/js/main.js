// Production page: schedule preparation (SDEW's own month schedule), TAFE revisions, parts to procure.
const $ = id => document.getElementById(id);
const VIEWS = ['prep', 'floor', 'tafe', 'supply', 'procure'];
const PR = { meta: null, list: [], cur: null, lines: [], dirty: false };
const TF = { check: null, cmp: null };
const PC = { rep: null, tab: 'short', rmGroup: '' };
const n0 = v => (v === null || v === undefined || v === '') ? '' : (Math.round(v * 1000) / 1000).toLocaleString('en-IN');
const r0 = v => (v === null || v === undefined || v === '') ? '' : Math.round(v).toLocaleString('en-IN');
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
const monLabel = m => { if (!m) return ''; const [y, mo] = m.split('-'); return ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][+mo - 1] + "'" + y.slice(2); };
const thisMonth = () => today().slice(0, 7);
const pill = s => `<span class="pr-s ${s}" title="${s === 'DRAFT' ? 'Can still be changed; not sent to Stores yet' : s === 'RELEASED' ? 'The plan Stores works from' : 'A newer version was released after this one'}">${s === 'DRAFT' ? 'Draft' : s === 'RELEASED' ? 'Released to Stores' : 'Replaced by a newer version'}</span>`;
const norm = t => String(t || '').toUpperCase().replace(/[^A-Z0-9]/g, '');

function switchView(v) {
    if (v !== 'prep' && PR.dirty && !window.confirm('The schedule has changes not saved. Leave anyway?')) return;
    document.querySelectorAll('.view-section').forEach(s => s.classList.toggle('active', s.id === v + '-view'));
    VIEWS.forEach(k => $('nav-' + k + '-btn').classList.toggle('active', k === v));
    WK.view = v;
    if (history.replaceState) history.replaceState(null, '', '#' + v);
    drawSteps();
    if (v === 'prep') loadList();
    if (v === 'tafe') loadTafe();
    if (v === 'procure') loadProcureList();
    if (v === 'supply') loadSupply(true);
    if (v === 'floor') openFloor();
}

window.addEventListener('beforeunload', e => { if (PR.dirty) { e.preventDefault(); e.returnValue = ''; } });

// ---------------------------------------------------------------- working on: one plant and month for every step
const WK = { plant: 'DBR', month: null, view: 'prep', st: null };
const STEPS = [['tafe', 'TAFE schedule'], ['prep', 'SDEW schedule'], ['procure', 'Parts to buy'], ['floor', 'Shop floor'], ['supply', 'Schedule vs supply']];

function loadWork() {
    try { Object.assign(WK, JSON.parse(localStorage.getItem('production.work') || '{}')); } catch (e) { /* defaults */ }
    if (!WK.month) WK.month = thisMonth();
}

function fillWork() {
    const months = new Set(PR.meta.months.map(m => m.month));
    for (let i = -6; i <= 3; i++) months.add(ymAdd(thisMonth(), i));
    months.add(WK.month);
    $('wk-month').innerHTML = [...months].sort().reverse().map(m => `<option value="${m}">${monLabel(m)}${m === thisMonth() ? ' (this month)' : ''}</option>`).join('');
    $('wk-plant').innerHTML = PR.meta.plants.map(p => `<option value="${esc(p.code)}">${esc(p.code)}</option>`).join('');
    if (!PR.meta.plants.some(p => p.code === WK.plant)) WK.plant = (PR.meta.plants[0] || {}).code || 'DBR';
    $('wk-plant').value = WK.plant; $('wk-month').value = WK.month;
    syncWork();
}

// every tab's own plant / month boxes follow the bar (the 'show every …' boxes widen the lists)
function syncWork() {
    const all = $('list-all').checked, tfAll = $('tf-all').checked;
    $('list-plant').value = all ? '' : WK.plant;
    setOpt($('list-month'), all ? '' : WK.month);
    $('tf-plant').value = WK.plant;
    $('tf-list-plant').value = tfAll ? '' : WK.plant;
    setOpt($('tf-list-month'), tfAll ? '' : WK.month);
    $('sv-plant').value = WK.plant;
    $('fl-plant').value = WK.plant;
    const lbl = `${WK.plant} ${monLabel(WK.month)}`;
    $('tf-title').textContent = `Upload TAFE's schedule for ${lbl}`;
    $('tf-list-title').textContent = tfAll ? `Revisions kept for ${WK.plant}, every month` : `Revisions kept for ${lbl}`;
    $('list-title').textContent = all ? 'SDEW schedules, every plant and month' : `SDEW schedule versions for ${lbl}`;
}

function setOpt(sel, v) {           // a month box may not list the month yet
    if (v && ![...sel.options].some(o => o.value === v)) sel.insertAdjacentHTML('beforeend', `<option value="${v}">${monLabel(v)}</option>`);
    sel.value = v;
}

async function setWork() {
    if (PR.dirty && !window.confirm('The schedule open has changes not saved. Leave them?')) { $('wk-plant').value = WK.plant; $('wk-month').value = WK.month; return; }
    WK.plant = $('wk-plant').value; WK.month = $('wk-month').value;
    localStorage.setItem('production.work', JSON.stringify({ plant: WK.plant, month: WK.month }));
    PR.dirty = false; PR.cur = null; $('ed').style.display = 'none';
    TF.cmp = null; $('cmp-card').style.display = 'none'; $('tf-check').innerHTML = '';
    if (typeof FL !== 'undefined') { FL.plan = null; FL.calMonth = WK.month; if (FL.day && FL.day.slice(0, 7) !== WK.month) FL.day = WK.month === thisMonth() ? today() : WK.month + '-01'; }
    $('sv-from').value = ''; $('sv-to').value = ''; SV.month = null;
    syncWork();
    await loadSteps();
    switchView(WK.view);
}

// where the month stands: TAFE revisions, SDEW schedule, released?, shop floor tasks
async function loadSteps() {
    const q = `month=${WK.month}&plant=${encodeURIComponent(WK.plant)}`;
    try {
        const [t, s, c] = await Promise.all([api('/api/production/tafe?' + q), api('/api/production/schedules?' + q),
            api('/api/production/ic/calendar?' + q).catch(() => ({ days: {} }))]);
        const revs = t.revisions, sch = s.schedules;
        WK.st = { revs, latest: revs[0] || null, draft: sch.find(x => x.status === 'DRAFT') || null,
            released: sch.find(x => x.status === 'RELEASED') || null, all: sch,
            tasks: Object.values(c.days || {}).reduce((a, d) => a + (d.tasks || 0), 0) };
    } catch (e) { WK.st = null; }
    drawSteps();
}

function drawSteps() {
    const st = WK.st;
    if (!st) { $('wk-steps').innerHTML = ''; return; }
    const lbl = monLabel(WK.month);
    const newer = st.latest && st.released && st.released.released_at && st.latest.created_at > st.released.released_at;
    const info = {
        tafe: st.latest ? [true, `${st.revs.length} revision(s) kept; latest R${st.latest.rev_no}, received ${shortDate(st.latest.received_on)}`] : [false, `Upload TAFE's ${lbl} schedule`],
        prep: st.released && !st.draft && newer ? [false, `V${st.released.version} released, but TAFE sent R${st.latest.rev_no} after it: Make changes`]
            : st.released ? [true, `V${st.released.version} released to Stores${st.draft ? `; draft V${st.draft.version} open` : ''}`]
            : st.draft ? [false, `Draft V${st.draft.version}: finish it and release it to Stores`] : [false, st.latest ? `Start it from TAFE's R${st.latest.rev_no}` : 'After step 1'],
        procure: st.released ? [true, `Ready for V${st.released.version}`] : [false, 'After the SDEW schedule is released'],
        floor: [st.tasks > 0, st.tasks ? `${st.tasks} task(s) given this month` : 'Give parts to production day by day'],
        supply: [null, 'Check supply against the schedule'],
    };
    const next = ['tafe', 'prep', 'procure'].find(k => !info[k][0]) || 'floor';
    WK.next = next;
    $('wk-steps').innerHTML = STEPS.map(([k, l], i) => {
        const [done, txt] = info[k];
        return `<button class="pr-stepcard ${k === WK.view ? 'on' : ''} ${done ? 'done' : ''} ${k === next ? 'next' : ''}" onclick="switchView('${k}')">
            <span class="pr-step">${done ? '✓' : i + 1}</span><span><b>${l}</b>${k === next ? ' <em>next</em>' : ''}<small>${esc(txt)}</small></span></button>`;
    }).join('');
}

async function loadMeta() {
    PR.meta = await api('/api/production/meta');
    const ms = PR.meta.months;
    const opts = (all) => (all ? '<option value="">All months</option>' : '') + ms.map(m => `<option value="${m.month}">${esc(m.label)}</option>`).join('');
    const keep = id => $(id).value;
    [['list-month', true], ['tf-list-month', true]].forEach(([id, all]) => { const v = keep(id); $(id).innerHTML = opts(all); $(id).value = v || ''; });
    const v = $('tf-month').value;
    const near = [];
    for (let i = -1; i < 4; i++) { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() + i); near.push(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`); }
    $('tf-month').innerHTML = '<option value="">No, the month chosen at the top</option>' + near.map(m => `<option value="${m}">${monLabel(m)}</option>`).join('');
    $('tf-month').value = v;
    $('dl-parts').innerHTML = PR.meta.parts.map(p => `<option value="${esc(p.part)}">${esc(p.name || '')}</option>`).join('');
    $('ps-reason').innerHTML = PR.meta.reasons.map(r => `<option>${esc(r)}</option>`).join('');
    document.querySelectorAll('.pl-sel').forEach(el => {
        const v = el.value;
        el.innerHTML = (el.dataset.all ? '<option value="">All plants</option>' : '') + PR.meta.plants.map(p => `<option value="${esc(p.code)}">${esc(p.code)}</option>`).join('');
        el.value = v || (el.dataset.all ? '' : 'DBR');
    });
    fillWork();
}

// ---------------------------------------------------------------- list of SDEW schedules
async function loadList() {
    let d;
    try { d = await api(`/api/production/schedules?month=${encodeURIComponent($('list-month').value)}&plant=${encodeURIComponent($('list-plant').value)}`); } catch (e) { return showToast(esc(e.message), 'danger'); }
    PR.list = d.schedules;
    drawNext();
    $('list-table').innerHTML = '<thead><tr><th>Plant</th><th>Month</th><th>Version</th><th>Status</th><th>Started from</th><th class="num">Lines</th><th class="num">Total qty</th><th>Last change</th><th>Released</th><th></th></tr></thead><tbody>'
        + (d.schedules.map(s => `<tr><td>${esc(s.plant)}</td><td><b>${esc(s.month_label)}</b></td><td>V${s.version}</td><td>${pill(s.status)}</td><td>${esc(s.based_on || '')}</td>
            <td class="num">${s.lines}</td><td class="num">${r0(s.total)}</td><td class="hint no-margin">${when(s.updated_at)} ${esc(s.updated_by || '')}</td>
            <td class="hint no-margin">${s.released_at ? when(s.released_at) + ' ' + esc(s.released_by || '') : ''}</td>
            <td><button class="btn btn-primary btn-sm" onclick="openSched(${s.id})">${s.status === 'DRAFT' ? 'Edit' : 'Open'}</button></td></tr>`).join('')
            || `<tr><td colspan="10" class="muted-cell">No SDEW schedule yet${$('list-all').checked ? '' : ' for ' + esc(WK.plant) + ' ' + monLabel(WK.month)}: start it in the box above.</td></tr>`) + '</tbody>';
}

// the one thing to do next for the month chosen at the top
async function drawNext() {
    const lbl = `${esc(WK.plant)} ${monLabel(WK.month)}`;
    let sch = PR.list.filter(x => x.plant === WK.plant && x.month === WK.month);
    if ($('list-all').checked) { try { sch = (await api(`/api/production/schedules?month=${WK.month}&plant=${encodeURIComponent(WK.plant)}`)).schedules; } catch (e) { /* as listed */ } }
    const draft = sch.find(x => x.status === 'DRAFT'), rel = sch.find(x => x.status === 'RELEASED');
    const latest = WK.st && WK.st.latest;
    const other = `<button class="btn btn-outline" onclick="openNew()">Other ways to start…</button>`;
    let h;
    if (draft) h = `<div><b>A draft of the ${lbl} schedule is open for changes (V${draft.version}).</b>
            <p class="hint no-margin">Change quantities, add lines, press Save. When it is final, press Release to Stores.</p></div>
        <button class="btn btn-primary" onclick="openSched(${draft.id})">Open the draft</button>`;
    else if (rel) h = `<div><b>The ${lbl} schedule is released to Stores (V${rel.version}).</b>
            <p class="hint no-margin">${latest && rel.released_at && latest.created_at > rel.released_at ? `TAFE sent R${latest.rev_no} after it was released: open it and press Make changes to bring it up to date. ` : ''}Step 3 shows the parts to buy for it.</p></div>
        <button class="btn btn-outline" onclick="openSched(${rel.id})">Open it</button><button class="btn btn-primary" onclick="gotoProcure(${rel.id})">Step 3: parts to buy →</button>`;
    else if (latest) h = `<div><b>No SDEW schedule for ${lbl} yet.</b>
            <p class="hint no-margin">Start it from TAFE's latest schedule (R${latest.rev_no}, received ${shortDate(latest.received_on)}, ${latest.parts} parts, ${r0(latest.total)} nos). You can change it before you release it.</p></div>
        <button class="btn btn-primary" id="pp-start" onclick="startFromTafe(${latest.id})">Start from TAFE's R${latest.rev_no}</button>${other}`;
    else h = `<div><b>TAFE's ${lbl} schedule is not uploaded yet.</b>
            <p class="hint no-margin">Upload it in step 1 first, so the SDEW schedule can start from it. Or start blank, or copy another SDEW schedule.</p></div>
        <button class="btn btn-primary" onclick="switchView('tafe')">Step 1: upload TAFE's schedule</button>${other}`;
    $('pp-next').innerHTML = h;
}

async function startFromTafe(revId) {
    setBusy($('pp-start'), true, 'Starting…');
    let d;
    try { d = await apiJson('/api/production/schedules', 'POST', { month: WK.month, plant: WK.plant, start: 'tafe', rev_id: revId }); }
    catch (e) { setBusy($('pp-start'), false); return showToast(esc(e.message), 'danger', 7000); }
    showToast(`Draft ${esc(d.plant)} ${esc(d.month_label)} V${d.version} started from TAFE's schedule`, 'success');
    show(d);                     // open it at once; the lists catch up behind it (each reload is trips to the database)
    afterCreate(d);
}

function afterCreate(d) {
    loadSteps(); loadList();
    if (!PR.meta.months.some(m => m.month === d.month)) loadMeta();    // a month new to the lists
}

// ---------------------------------------------------------------- new schedule
async function openNew() {
    if (PR.dirty && !window.confirm('The schedule open has changes not saved. Continue?')) return;
    $('nw-month').value = WK.month;
    $('nw-plant').value = WK.plant;
    $('nw-note').value = '';
    openModal('new-modal');
    await fillStarts();
}

async function fillStarts() {
    const m = $('nw-month').value, pl = $('nw-plant').value;
    const start = document.querySelector('input[name=nw-start]:checked').value;
    $('nw-rev').disabled = start !== 'tafe';
    $('nw-from').disabled = start !== 'copy';
    try {
        const [t, s] = await Promise.all([api(`/api/production/tafe?month=${m}&plant=${encodeURIComponent(pl)}`), api('/api/production/schedules')]);
        $('nw-rev').innerHTML = t.revisions.map(r => `<option value="${r.id}">R${r.rev_no}${r.label ? ' · ' + esc(r.label) : ''} · received ${shortDate(r.received_on)} · ${r.parts} parts, ${r0(r.total)} nos</option>`).join('')
            || `<option value="">No TAFE revision kept for ${esc(pl)} ${monLabel(m)}</option>`;
        $('nw-from').innerHTML = s.schedules.map(x => `<option value="${x.id}">${esc(x.plant)} ${esc(x.month_label)} V${x.version} (${x.status.toLowerCase()}) · ${x.lines} lines</option>`).join('')
            || '<option value="">No SDEW schedule yet</option>';
    } catch (e) { showToast(esc(e.message), 'danger'); }
}

async function createSched() {
    const start = document.querySelector('input[name=nw-start]:checked').value;
    const b = { month: $('nw-month').value, plant: $('nw-plant').value, start, rev_id: $('nw-rev').value, from_id: $('nw-from').value, note: $('nw-note').value };
    let d;
    try { d = await apiJson('/api/production/schedules', 'POST', b); } catch (e) { return showToast(esc(e.message), 'danger', 6000); }
    closeModal('new-modal');
    showToast(`Draft ${esc(d.plant)} ${esc(d.month_label)} V${d.version} made`, 'success');
    show(d);
    afterCreate(d);
}

// ---------------------------------------------------------------- editor
async function openSched(id) {
    if (PR.dirty && !window.confirm('The schedule open has changes not saved. Leave them?')) return;
    let d;
    try { d = await api('/api/production/schedules/' + id); } catch (e) { return showToast(esc(e.message), 'danger'); }
    show(d);
}

function show(d) {
    PR.cur = d;
    PR.lines = d.lines.map(x => ({ part: x.part, descr: x.descr || '', qty: x.qty, reason: x.reason || 'Other', customer: x.customer || '', note: x.note || '', in_bom: x.in_bom }));
    PR.dirty = false;
    const draft = d.status === 'DRAFT';
    $('ed').style.display = '';
    $('ed-title').textContent = `SDEW schedule ${d.plant} ${d.month_label} · V${d.version}`;
    $('ed-status').innerHTML = pill(d.status) + (d.status !== 'DRAFT' && d.stores_sched_id ? (d.in_stores === false ? ' <span class="st-red">deleted in Stores</span>' : ' <span class="hint no-margin">sent to Stores</span>') : '');
    $('ed-based').textContent = 'Started from ' + (d.based_on || '') + (d.released_at ? ` · released ${when(d.released_at)} ${d.released_by || ''}` : '');
    $('ed-help').innerHTML = draft
        ? 'Draft: change the quantities, add lines (<b>+ Add line</b>, <b>Paste from Excel</b>, or <b>Add</b> on a part TAFE asked for below), then <b>Save</b>. When it is final, press <b>Release to Stores</b>.'
        : d.status === 'RELEASED' ? 'Released: this is the plan Stores works from, so it is not changed. To change it, press <b>Make changes (new version)</b>: you get a draft copy, and releasing it replaces this one.'
            : 'Replaced: a newer version of this month was released after this one. It is kept only to look back.';
    document.querySelectorAll('.pr-draft').forEach(e => { e.style.display = draft ? '' : 'none'; });
    document.querySelectorAll('.pr-rel').forEach(e => { e.style.display = draft ? 'none' : ''; });
    $('ed-note').value = d.note || '';
    $('ed-note').disabled = !draft;
    renderLines();
    $('ed').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function closeEditor() {
    if (PR.dirty && !window.confirm('Close without saving the changes?')) return;
    PR.dirty = false; PR.cur = null;
    $('ed').style.display = 'none';
}

function dirty() { PR.dirty = true; $('ed-dirty').textContent = 'Changes not saved'; renderStats(); }

// TAFE's quantity for a line, matched as the server does (same number, or up to 2 more / less at the end)
function tafeQty(part) {
    const k = norm(part), t = PR.cur.tafe_map;
    if (!k) return null;
    if (k in t) return t[k].qty;
    let best = null;
    for (const m in t) if (matchKey(m, k) && (!best || m.length > best.length)) best = m;
    return best ? t[best].qty : null;
}

function buildTafeMap() {
    // the TAFE quantities come with the lines from the server; rebuild a part -> qty map, also for TAFE-only parts
    const t = {};
    PR.cur.lines.forEach(x => { if (x.tafe_qty !== null && x.tafe_qty !== undefined) t[norm(x.part)] = { part: x.part, descr: x.descr, qty: x.tafe_qty }; });
    PR.cur.tafe_only.forEach(x => { t[norm(x.part)] = { part: x.part, descr: x.descr, qty: x.qty }; });
    PR.cur.tafe_map = t;
}

function partTotals() {
    const tot = {};
    PR.lines.forEach(x => { const k = norm(x.part); if (k) tot[k] = (tot[k] || 0) + (parseFloat(x.qty) || 0); });
    return tot;
}

function renderStats() {
    const d = PR.cur, tot = partTotals();
    const sdew = Object.values(tot).reduce((a, b) => a + b, 0);
    const byR = {};
    PR.lines.forEach(x => { byR[x.reason] = (byR[x.reason] || 0) + (parseFloat(x.qty) || 0); });
    const tr = d.tafe_rev;
    const stats = [['Parts', Object.keys(tot).length], ['SDEW total qty', r0(sdew)],
        [tr ? `TAFE total (R${tr.rev_no})` : 'TAFE schedule', tr ? r0(d.totals.tafe) : 'not uploaded for this month'],
        ...Object.entries(byR).filter(([, v]) => v).map(([k, v]) => [k, r0(v)])];
    $('ed-stats').innerHTML = stats.map(([l, v]) => `<div class="st-stat"><small>${esc(l)}</small><b>${v}</b></div>`).join('');
}

function renderLines() {
    const d = PR.cur;
    if (!d) return;
    if (!d.tafe_map) buildTafeMap();
    const draft = d.status === 'DRAFT', q = norm($('ed-q').value);
    const tot = partTotals(), shown = new Set();
    const tr = d.tafe_rev;
    const reasons = PR.meta.reasons;
    let h = `<thead><tr><th>#</th><th>Part no</th><th>Description</th><th class="num">SDEW qty</th><th class="num" title="TAFE's quantity in its latest revision">TAFE asks${tr ? ' (R' + tr.rev_no + ')' : ''}</th>
        <th class="num" title="SDEW qty minus TAFE's">More / less than TAFE</th><th>Why (reason)</th><th>Customer</th><th>Note</th>${draft ? '<th></th>' : ''}</tr></thead><tbody>`;
    PR.lines.forEach((x, i) => {
        const k = norm(x.part);
        if (q && !k.includes(q) && !norm(x.descr).includes(q)) return;
        const t = tafeQty(x.part);
        const first = k && !shown.has(k);
        if (k) shown.add(k);
        const diff = t === null ? null : (tot[k] || 0) - t;
        const dcell = !first || t === null ? '' : `<span class="${diff > 0 ? 'pr-up' : diff < 0 ? 'pr-down' : ''}">${diff > 0 ? '+' : ''}${r0(diff)}</span>`;
        const warn = x.in_bom === false ? '<span class="pr-warn">not in the BOM</span>' : '';
        if (draft) {
            h += `<tr><td>${i + 1}</td>
                <td class="w-part"><input type="text" list="dl-parts" value="${esc(x.part)}" onchange="setL(${i},'part',this.value,true)">${warn}</td>
                <td><input type="text" value="${esc(x.descr)}" onchange="setL(${i},'descr',this.value)"></td>
                <td class="w-qty"><input type="text" inputmode="decimal" class="num" value="${x.qty ?? ''}" onchange="setL(${i},'qty',this.value,true)"></td>
                <td class="num">${first && t !== null ? r0(t) : ''}</td><td class="num">${dcell}</td>
                <td class="w-reason"><select onchange="setL(${i},'reason',this.value)">${reasons.map(r => `<option ${r === x.reason ? 'selected' : ''}>${esc(r)}</option>`).join('')}</select></td>
                <td><input type="text" list="dl-customers" value="${esc(x.customer)}" onchange="setL(${i},'customer',this.value)"></td>
                <td><input type="text" value="${esc(x.note)}" onchange="setL(${i},'note',this.value)"></td>
                <td><button class="btn btn-outline btn-sm" title="Remove the line" onclick="delLine(${i})">&times;</button></td></tr>`;
        } else {
            h += `<tr><td>${i + 1}</td><td><b>${esc(x.part)}</b>${warn}</td><td>${esc(x.descr)}</td><td class="num strong">${r0(x.qty)}</td>
                <td class="num">${first && t !== null ? r0(t) : ''}</td><td class="num">${dcell}</td><td>${esc(x.reason)}</td><td>${esc(x.customer)}</td><td class="hint no-margin">${esc(x.note)}</td></tr>`;
        }
    });
    if (!PR.lines.length) h += `<tr><td colspan="10" class="muted-cell">No lines yet.${draft ? ' Add a line or paste from Excel.' : ''}</td></tr>`;
    $('ed-table').innerHTML = h + '</tbody>';
    // TAFE's parts not in the schedule (as edited now)
    const lineKeys = Object.keys(tot);
    const only = Object.entries(d.tafe_map).filter(([tk]) => !lineKeys.some(k => k === tk || matchKey(k, tk))).map(([, v]) => v);
    $('tafe-only-card').style.display = only.length ? '' : 'none';
    $('tafe-only').innerHTML = '<thead><tr><th>Part no</th><th>Description</th><th class="num">TAFE qty</th>' + (draft ? '<th></th>' : '') + '</tr></thead><tbody>'
        + only.map(x => `<tr><td><b>${esc(x.part)}</b></td><td>${esc(x.descr || '')}</td><td class="num">${r0(x.qty)}</td>
            ${draft ? `<td><button class="btn btn-outline btn-sm" onclick='addFromTafe(${JSON.stringify(x).replace(/'/g, "&#39;")})'>Add</button></td>` : ''}</tr>`).join('') + '</tbody>';
    renderStats();
}

function matchKey(a, b) {
    const [s, l] = a.length <= b.length ? [a, b] : [b, a];
    return s.length >= 8 && l.startsWith(s) && l.length - s.length <= 2;
}

function setL(i, f, v, redraw) {
    PR.lines[i][f] = v;
    if (f === 'part') {
        PR.lines[i].in_bom = PR.meta.parts.length ? PR.meta.parts.some(p => matchKey(norm(p.part), norm(v)) || norm(p.part) === norm(v)) : null;
        const p = PR.meta.parts.find(p => norm(p.part) === norm(v));
        if (p && !PR.lines[i].descr) PR.lines[i].descr = p.name || '';
    }
    dirty();
    if (redraw) renderLines();
}

function addLine(x) {
    PR.lines.push(Object.assign({ part: '', descr: '', qty: '', reason: 'Other', customer: 'TAFE', note: '', in_bom: null }, x || {}));
    dirty(); renderLines();
    if (!x) { const ins = $('ed-table').querySelectorAll('tbody tr:last-child input'); if (ins[0]) ins[0].focus(); }
}

function addFromTafe(x) { addLine({ part: x.part, descr: x.descr || '', qty: x.qty, reason: 'TAFE schedule', customer: 'TAFE', in_bom: true }); }

function delLine(i) { PR.lines.splice(i, 1); dirty(); renderLines(); }

function openPaste() { $('ps-text').value = ''; openModal('paste-modal'); $('ps-text').focus(); }

function pasteLines() {
    const reasons = PR.meta.reasons;
    let n = 0, bad = [];
    $('ps-text').value.split(/\r?\n/).forEach((row, i) => {
        if (!row.trim()) return;
        const c = row.split('\t').map(s => s.trim());
        if (c.length === 1) { const m = row.trim().match(/^(\S+)\s+([\d.,]+)$/); if (m) { c[0] = m[1]; c[1] = m[2]; } }
        const isNum = v => v !== undefined && /^-?[\d,]*\.?\d+$/.test(String(v).trim());
        let descr = '';
        // copied from TAFE's sheet as Part no, Description, Qty: take the description and move on
        if (!isNum(c[1]) && isNum(c[2])) { descr = c[1]; c.splice(1, 1); }
        const q = parseFloat(String(c[1] || '').replace(/,/g, ''));
        if (!c[0] || isNaN(q)) { bad.push(i + 1); return; }
        const reason = reasons.find(r => r.toLowerCase() === String(c[2] || '').toLowerCase()) || $('ps-reason').value;
        const p = PR.meta.parts.find(p => norm(p.part) === norm(c[0]));
        PR.lines.push({ part: c[0], descr: descr || (p ? p.name || '' : ''), qty: q, reason, customer: c[3] || $('ps-customer').value, note: c[4] || '',
            in_bom: PR.meta.parts.length ? PR.meta.parts.some(p => norm(p.part) === norm(c[0]) || matchKey(norm(p.part), norm(c[0]))) : null });
        n++;
    });
    closeModal('paste-modal');
    if (n) { dirty(); renderLines(); }
    showToast(`${n} line(s) added${bad.length ? `; rows ${bad.join(', ')} skipped (part and qty needed)` : ''}`, bad.length ? 'danger' : 'success', 6000);
}

async function saveSched(quiet) {
    let d;
    const btn = $('ed-save');
    setBusy(btn, true, 'Saving…');
    try { d = await apiJson('/api/production/schedules/' + PR.cur.id, 'PUT', { lines: PR.lines, note: $('ed-note').value }); }
    catch (e) { showToast(esc(e.message), 'danger', 7000); return false; }
    finally { setBusy(btn, false); }
    $('ed-dirty').textContent = '';
    show(d);
    if (!quiet) showToast('Saved', 'success');
    loadList();
    return true;
}

async function releaseSched() {
    if (PR.dirty && !(await saveSched(true))) return;
    const d = PR.cur;
    const ok = await confirmBox(`Release ${d.month_label} V${d.version} to Stores?`,
        `${d.totals.parts} parts, ${r0(d.totals.sdew)} nos. Stores will check it against the stock.${PR.list.some(s => s.month === d.month && s.status === 'RELEASED') ? ' The version released before is marked superseded.' : ''} After this, a change makes a new version.`);
    if (!ok) return;
    let r;
    try { r = await apiJson(`/api/production/schedules/${d.id}/release`, 'POST'); } catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    showToast(`Released to Stores: ${esc(r.month_label)} V${r.version}. Step 3 now shows the parts to buy.`, 'success', 6000);
    show(r); loadList(); loadSteps();
}

async function newVersion() {
    let r;
    try { r = await apiJson(`/api/production/schedules/${PR.cur.id}/new-version`, 'POST'); } catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    showToast(`Draft V${r.version} made from V${PR.cur.version}: change it, then release it`, 'success', 6000);
    show(r); loadList(); loadSteps();
}

async function deleteDraft() {
    const d = PR.cur;
    if (!(await confirmBox(`Delete the draft ${d.month_label} V${d.version}?`, 'Its lines are deleted. Released versions are not touched.'))) return;
    try { await api('/api/production/schedules/' + d.id, { method: 'DELETE' }); } catch (e) { return showToast(esc(e.message), 'danger'); }
    PR.dirty = false; PR.cur = null; $('ed').style.display = 'none';
    showToast('Draft deleted', 'success'); loadList(); loadSteps();
}

function downloadSched() {
    if (PR.dirty) showToast('Downloading the last saved lines (save first for the changes)', 'info');
    downloadFile(`/api/production/schedules/${PR.cur.id}.xlsx`, $('ed-xlsx'), 'SDEW schedule.xlsx');
}

function gotoProcure(id) { PC.want = id || PR.cur.id; switchView('procure'); }

// ---------------------------------------------------------------- TAFE revisions
function readFile(input) {
    const f = input.files && input.files[0];
    if (!f) return Promise.resolve(null);
    return new Promise((ok, bad) => {
        const r = new FileReader();
        r.onload = () => ok({ name: f.name, data: r.result });
        r.onerror = () => bad(new Error('Could not read ' + f.name));
        r.readAsDataURL(f);
    });
}

const CHG = { added: 'Added', removed: 'Removed', up: 'More', down: 'Less' };

async function uploadTafe(save) {
    const f = await readFile($('tf-file'));
    if (!f) return showToast('Choose TAFE\'s schedule Excel first', 'danger');
    const month = $('tf-month').value || WK.month;
    const b = { ...f, plant: WK.plant, sheet: $('tf-sheet').value || null, month, received_on: $('tf-date').value, label: $('tf-label').value, save };
    let d;
    try { d = await apiJson('/api/production/tafe', 'POST', b); } catch (e) {
        const m = /has no column for/.test(e.message)
            ? `${esc(e.message)}. Choose that month at the top (Working on), or under More options if the file is for another month.` : esc(e.message);
        $('tf-check').innerHTML = `<div class="sv-note">${m}</div>`;
        return showToast(m, 'danger', 9000);
    }
    TF.check = d;
    if (d.sheets.length > 1) {
        $('tf-sheet').style.display = '';
        $('tf-sheet').innerHTML = d.sheets.map(s => `<option ${s === d.sheet ? 'selected' : ''}>${esc(s)}</option>`).join('');
    }
    $('tf-save').disabled = d.saved;
    const ch = d.changes;
    $('tf-check').innerHTML = `<div class="pr-result ${d.saved ? 'ok' : ''}"><p>TAFE's schedule for <b>${esc(d.plant)} ${monLabel(d.month)}</b>: ${d.parts} parts, ${r0(d.total)} nos.
        It ${d.saved ? 'is kept as' : 'will be kept as'} <b>revision R${d.rev_no}</b>
        ${d.compared_with ? `· compared with ${d.compared_with}: ${ch.length ? `<b>${ch.length} change(s)</b>, listed below` : 'no change'}.` : '· the first one for this month.'}</p>
        <p class="hint no-margin">Read from sheet "${esc(d.sheet)}" (months in the file: ${d.months.map(monLabel).join(', ')}).</p>
        ${d.saved ? `<p class="no-margin"><b>Kept.</b> Next: <button class="btn btn-primary btn-sm" onclick="switchView('prep')">Step 2: SDEW schedule →</button></p>` : '<p class="no-margin">If that is right, press <b>Keep it</b>.</p>'}</div>`
        + (ch.length && d.compared_with ? '<div class="table-wrapper"><table class="data-table compact"><thead><tr><th>Part no</th><th>Description</th><th>Change</th><th class="num">Was</th><th class="num">Now</th></tr></thead><tbody>'
            + ch.map(c => `<tr><td><b>${esc(c.part)}</b></td><td>${esc(c.descr || '')}</td><td class="${c.change === 'down' || c.change === 'removed' ? 'pr-down' : 'pr-up'}">${CHG[c.change]}</td>
                <td class="num">${r0(c.old)}</td><td class="num">${r0(c.new)}</td></tr>`).join('') + '</tbody></table></div>' : '');
    if (d.saved) {
        $('tf-file').value = ''; $('tf-label').value = ''; $('tf-month').value = '';
        await loadMeta();
        loadSteps();
        loadTafe();
    }
}

async function loadTafe() {
    let d;
    try { d = await api(`/api/production/tafe?month=${encodeURIComponent($('tf-list-month').value)}&plant=${encodeURIComponent($('tf-list-plant').value)}`); } catch (e) { return showToast(esc(e.message), 'danger'); }
    $('tf-table').innerHTML = '<thead><tr><th>Plant</th><th>Month</th><th>Revision</th><th>Received</th><th>Note</th><th>File</th><th>Months in the file</th><th class="num">Parts</th><th class="num">Total nos</th><th>Uploaded by</th><th></th></tr></thead><tbody>'
        + (d.revisions.map(r => `<tr><td>${esc(r.plant)}</td><td><b>${esc(r.month_label)}</b></td><td><b>R${r.rev_no}</b></td><td>${shortDate(r.received_on)}</td><td>${esc(r.label || '')}</td>
            <td class="hint no-margin">${esc(r.file_name || '')}</td><td class="hint no-margin">${esc(r.months.join(', '))}</td><td class="num">${r.parts}</td><td class="num">${r0(r.total)}</td>
            <td class="hint no-margin">${esc(r.created_by || '')} ${when(r.created_at)}</td>
            <td style="white-space:nowrap"><button class="btn btn-outline btn-sm" onclick="loadCompare('${r.month}', ${jsArg(r.plant)})">Compare</button>
            <button class="btn btn-outline btn-sm" onclick="deleteTafe(${r.id}, ${jsArg(`${r.plant} ${r.month_label} R${r.rev_no}`)})">Remove</button></td></tr>`).join('')
            || `<tr><td colspan="11" class="muted-cell">Nothing uploaded${$('tf-all').checked ? ` for ${esc(WK.plant)}` : ` for ${esc(WK.plant)} ${monLabel(WK.month)}`} yet: upload TAFE's schedule above.</td></tr>`) + '</tbody>';
}

async function deleteTafe(id, name) {
    if (!(await confirmBox(`Remove TAFE ${name}?`, 'The revision and its quantities are removed. SDEW schedules made from it are not changed.'))) return;
    try { await api('/api/production/tafe/' + id, { method: 'DELETE' }); } catch (e) { return showToast(esc(e.message), 'danger'); }
    showToast('Removed', 'success'); loadTafe(); loadSteps();
}

async function loadCompare(month, plant) {
    const m = month || WK.month;
    const pl = plant || WK.plant;
    if (!m) return showToast('Keep a TAFE revision first', 'info');
    try { TF.cmp = await api(`/api/production/tafe/compare?month=${m}&plant=${encodeURIComponent(pl)}`); } catch (e) { return showToast(esc(e.message), 'danger'); }
    $('cmp-card').style.display = '';
    renderCompare();
    $('cmp-card').scrollIntoView({ behavior: 'smooth' });
}

function renderCompare() {
    const d = TF.cmp, only = $('cmp-only').checked;
    $('cmp-title').textContent = d.revisions.length ? `${d.plant} ${d.month_label}: TAFE's ${d.revisions.length} revision(s) side by side (green = more than before, red = less)` : `Nothing uploaded for ${d.plant} ${d.month_label} yet`;
    const tot = d.revisions.map((_, i) => d.parts.reduce((a, p) => a + (p.qty[i] || 0), 0));
    $('cmp-table').innerHTML = `<thead><tr><th>Part no</th><th>Description</th>${d.revisions.map(r => `<th class="num">R${r.rev_no}<br><small>${shortDate(r.received_on)}</small></th>`).join('')}</tr></thead><tbody>`
        + d.parts.filter(p => !only || p.changed).map(p => `<tr class="${p.changed ? 'pr-chg' : ''}"><td><b>${esc(p.part)}</b></td><td>${esc(p.descr || '')}</td>
            ${p.qty.map((q, i) => { const b = i ? p.qty[i - 1] : q; const c = i && (q || 0) !== (b || 0) ? ((q || 0) > (b || 0) ? 'pr-up' : 'pr-down') : ''; return `<td class="num ${c}">${q === null ? '–' : r0(q)}</td>`; }).join('')}</tr>`).join('')
        + `<tr><td colspan="2"><b>Total</b></td>${tot.map(t => `<td class="num"><b>${r0(t)}</b></td>`).join('')}</tr></tbody>`;
}

async function importSheets(save) {
    const f = await readFile($('tf-file'));
    if (!f) return showToast('Choose the schedule Excel first', 'danger');
    let d;
    try { d = await apiJson('/api/production/tafe/sheets', 'POST', { ...f, plant: WK.plant, save }); } catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    const keep = d.sheets.filter(x => x.keep && x.month).length;
    $('tf-sheets-save').disabled = d.saved || !keep;
    $('tf-check').innerHTML = `<p class="hint">${esc(d.file)} · plant <b>${esc(d.plant)}</b>: ${d.sheets.length} sheet(s), ${keep} month(s) to keep. ${d.saved ? `<b>Kept ${d.kept}.</b>` : keep ? 'If that is right, press Keep all months.' : 'Nothing new to keep.'}</p>
        <div class="table-wrapper"><table class="data-table compact"><thead><tr><th>Sheet</th><th>Month</th><th class="num">Parts</th><th class="num">Total</th><th></th></tr></thead><tbody>`
        + d.sheets.map(x => `<tr><td>${esc(x.sheet)}</td><td><b>${esc(x.label || '')}</b></td><td class="num">${x.parts ?? ''}</td><td class="num">${r0(x.total)}</td><td class="hint no-margin">${esc(x.note || '')}</td></tr>`).join('')
        + '</tbody></table></div>';
    if (d.saved) { $('tf-file').value = ''; await loadMeta(); $('tf-all').checked = true; syncWork(); loadTafe(); loadSteps(); }
}

// ---------------------------------------------------------------- schedule vs supply
const SV = { d: null, tab: 'months', src: null };
const SERIES = [['schedule', 'Schedule', '--s-sched'], ['dr', 'DR raised', '--s-dr'], ['supplied', 'Supplied', '--s-sup']];
const ymAdd = (m, n) => { let [y, mo] = m.split('-').map(Number); mo += n; while (mo < 1) { mo += 12; y--; } while (mo > 12) { mo -= 12; y++; } return `${y}-${String(mo).padStart(2, '0')}`; };

async function svPreset(p) {
    const src = SV.src || {};
    const last = [src.schedule && src.schedule.last, src.tally && (src.tally.last || '').slice(0, 7), thisMonth()].filter(Boolean).sort().pop();
    if (p === 'sched') {
        if (!src.schedule || !src.schedule.first) return showToast('No TAFE schedule kept for this plant yet', 'info');
        $('sv-from').value = src.schedule.first; $('sv-to').value = src.schedule.last;
    } else if (p === 'fy') {
        const t = thisMonth(), [y, m] = t.split('-').map(Number);
        $('sv-from').value = `${m >= 4 ? y : y - 1}-04`; $('sv-to').value = t;
    } else { $('sv-to').value = last; $('sv-from').value = ymAdd(last, -(p - 1)); }
    loadSupply();
}

async function loadSupply(fresh) {
    const pl = $('sv-plant').value || 'DBR';
    if (fresh || !SV.src || SV.src.plant !== pl) {
        try { SV.src = await api('/api/production/supply/sources?plant=' + encodeURIComponent(pl)); } catch (e) { return showToast(esc(e.message), 'danger'); }
        const s = SV.src;
        $('sv-sources').innerHTML = 'Schedule = TAFE\'s schedules uploaded in step 1. DR raised = the DRs in the Pending DRs app. Supplied = SDEW\'s invoices pulled from Tally by GRIN &amp; Payments.<br>' + [
            `<b>Tally invoices</b> (${esc(s.tally.app)}): ${s.tally.invoices ? `${r0(s.tally.invoices)} to ${esc(s.party)}, ${shortDate(s.tally.first)} – ${shortDate(s.tally.last)}, last pulled ${when(s.tally.pulled_at)}` : 'none yet'}`,
            `<b>DRs</b> (${esc(s.drs.app)}): ${s.drs.drs ? `${r0(s.drs.drs)} DRs, ${shortDate(s.drs.first)} – ${shortDate(s.drs.last)}, last fetched ${when(s.drs.fetched_at)}` : 'none yet'}`,
            `<b>TAFE schedules</b>: ${s.schedule.revisions ? `${s.schedule.revisions} revision(s), ${monLabel(s.schedule.first)} – ${monLabel(s.schedule.last)}` : 'none uploaded yet (step 1)'}`].join(' &nbsp;·&nbsp; ');
    }
    if (!$('sv-from').value && !$('sv-to').value) { $('sv-to').value = WK.month; $('sv-from').value = ymAdd(WK.month, -5); }   // 6 months up to the month chosen
    // while a year is being typed into a month box (2, 20, 202 ...) wait quietly for a full, sensible range
    const f = $('sv-from').value, to = $('sv-to').value, ok = v => !v || /^(19|20)\d\d-\d\d$/.test(v);
    if (!ok(f) || !ok(to) || (f && to && f > to)) return;
    const q = new URLSearchParams({ plant: pl, from: f, to, part: $('sv-part').value.trim(), which: $('sv-which').value });
    $('sv-chart').style.opacity = SV.d ? .45 : 1;
    try { SV.d = await api('/api/production/supply?' + q); } catch (e) { $('sv-chart').style.opacity = 1; return showToast(esc(e.message), 'danger', 7000); }
    $('sv-chart').style.opacity = 1;
    const d = SV.d;
    $('sv-from').value = d.m1; $('sv-to').value = d.m2;
    const t = d.totals;
    $('sv-title').textContent = `${d.plant}${d.part ? ' · ' + d.part + (d.part_name ? ' ' + d.part_name : '') : ' · all scheduled parts'} · ${monLabel(d.m1)} – ${monLabel(d.m2)}`;
    $('sv-stats').innerHTML = [['TAFE scheduled (nos)', r0(t.schedule)], ['DRs raised by TAFE', r0(t.dr)], ['SDEW supplied, every part', r0(t.supplied)],
        ['Supplied of the scheduled parts', r0(t.supplied_in_sched_months)], ['Supplied as % of schedule', t.supply_pct === null ? '–' : t.supply_pct + '%'],
        ['Still short of the schedule', r0(Math.max(t.schedule - t.supplied_in_sched_months, 0))]]
        .map(([l, v]) => `<div class="st-stat"><small>${esc(l)}</small><b>${v}</b></div>`).join('');
    $('sv-legend').innerHTML = SERIES.map(([, l, c]) => `<span><i style="background:var(${c})"></i>${l}</span>`).join('');
    $('sv-notes').innerHTML = d.notes.map(n => `<div class="sv-note">${esc(n)}</div>`).join('');
    drawChart();
    showSvTab(SV.tab);
}

function niceMax(v) {
    if (v <= 0) return 10;
    const p = Math.pow(10, Math.floor(Math.log10(v))), f = v / p;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
}
const kfmt = v => v >= 100000 ? (v / 100000).toFixed(v % 100000 ? 1 : 0) + 'L' : v >= 1000 ? (v / 1000).toFixed(v % 1000 ? 1 : 0) + 'k' : String(v);

function drawChart() {
    const d = SV.d, box = $('sv-chart');
    const rows = d.months, n = rows.length;
    const W = Math.max(box.clientWidth || 900, n * 62 + 70), H = 320, L = 52, R = 12, T = 14, B = 34;
    const pw = W - L - R, ph = H - T - B;
    const max = niceMax(Math.max(1, ...rows.flatMap(r => [r.schedule || 0, r.dr, r.supplied])));
    const y = v => T + ph - (v / max) * ph;
    const gw = pw / n, bw = Math.max(4, Math.min(18, (gw - 14) / 3 - 2));
    const svgNS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(svgNS, 'svg');
    svg.setAttribute('width', W); svg.setAttribute('height', H); svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', `Schedule, DR raised and supplied by month, ${d.plant}`);
    const el = (tag, attrs, parent = svg) => { const e = document.createElementNS(svgNS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); parent.appendChild(e); return e; };
    for (let i = 0; i <= 4; i++) {
        const v = max * i / 4, yy = y(v);
        el('line', { x1: L, x2: W - R, y1: yy, y2: yy, class: i ? 'grid' : 'base' });
        el('text', { x: L - 8, y: yy + 4, 'text-anchor': 'end', class: 'ax' }).textContent = kfmt(v);
    }
    const css = getComputedStyle(box.closest('.sv-card'));
    rows.forEach((r, i) => {
        const gx = L + i * gw, cx = gx + gw / 2, x0 = cx - (3 * bw + 4) / 2;
        SERIES.forEach(([k, , c], j) => {
            const v = r[k] || 0;
            if (!v) return;
            const x = x0 + j * (bw + 2), yy = y(v), h = T + ph - yy, rad = Math.min(4, h, bw / 2);
            el('path', { d: `M${x},${T + ph} V${yy + rad} Q${x},${yy} ${x + rad},${yy} H${x + bw - rad} Q${x + bw},${yy} ${x + bw},${yy + rad} V${T + ph} Z`, fill: css.getPropertyValue(c).trim() });
        });
        el('text', { x: cx, y: H - B + 16, 'text-anchor': 'middle', class: 'ax' }).textContent = r.label;
        if (r.supply_pct !== null && n <= 18) el('text', { x: cx, y: H - 4, 'text-anchor': 'middle', class: 'pct' }).textContent = r.supply_pct + '%';
        const hit = el('rect', { x: gx, y: T, width: gw, height: ph + 22, class: 'hit', tabindex: 0 });
        const show = ev => svTip(r, ev, hit);
        hit.addEventListener('pointermove', show); hit.addEventListener('focus', show);
        hit.addEventListener('pointerleave', () => { $('sv-tip').style.display = 'none'; });
        hit.addEventListener('blur', () => { $('sv-tip').style.display = 'none'; });
        hit.addEventListener('click', () => { if (!d.part) { SV.tab = 'parts'; SV.month = r.month; showSvTab('parts'); } });
    });
    box.replaceChildren(svg);
}

function svTip(r, ev, hit) {
    const tip = $('sv-tip');
    tip.replaceChildren();
    const t = document.createElement('div'); t.className = 't';
    t.textContent = `${r.label}${r.rev ? ' · TAFE R' + r.rev : ' · no schedule kept'}`; tip.appendChild(t);
    SERIES.forEach(([k, l, c]) => {
        const row = document.createElement('div'); row.className = 'r';
        const key = document.createElement('span'); key.className = 'k';
        const i = document.createElement('i'); i.style.background = `var(${c})`; key.appendChild(i); key.appendChild(document.createTextNode(l));
        const b = document.createElement('b'); b.textContent = k === 'schedule' && r.schedule === null ? '–' : r0(r[k] || 0);
        row.appendChild(b); row.appendChild(key); tip.appendChild(row);
    });
    const f = document.createElement('div'); f.className = 'r';
    f.style.marginTop = '.25rem'; f.textContent = (r.supply_pct === null ? 'No schedule kept · ' : `Scheduled parts ${r.supply_pct}% supplied · `) + `${r0(r.invoices)} invoice(s), ${r0(r.dr_count)} DR line(s)`;
    tip.appendChild(f);
    tip.style.setProperty('--s-sched', '#257de0'); tip.style.setProperty('--s-dr', '#f47230'); tip.style.setProperty('--s-sup', '#00b894');
    tip.style.display = 'block';
    const rc = hit.getBoundingClientRect();
    const x = ev && ev.clientX ? ev.clientX : rc.left + rc.width / 2, yy = ev && ev.clientY ? ev.clientY : rc.top + 40;
    const w = tip.offsetWidth;
    tip.style.left = Math.min(window.innerWidth - w - 8, x + 14) + 'px';
    tip.style.top = (yy + 14) + 'px';
}

function showSvTab(t) {
    SV.tab = t;
    const d = SV.d;
    $('sv-tabs').innerHTML = [['months', 'By month'], ['parts', 'By part' + (SV.month ? ' · ' + monLabel(SV.month) : '')]]
        .map(([k, l]) => `<button class="st-chip ${k === t ? 'on' : ''}" onclick="${k === 'months' ? 'SV.month=null;' : ''}showSvTab('${k}')">${l}</button>`).join('')
        + (SV.month && t === 'parts' ? ` <button class="st-chip" onclick="SV.month=null;showSvTab('parts')">All months</button>` : '');
    const pct = v => v === null || v === undefined ? '–' : `<span class="sv-pill ${v < 90 ? 'pr-down' : v > 110 ? 'pr-up' : ''}">${v}%</span>`;
    if (t === 'months') {
        $('sv-table').innerHTML = '<thead><tr><th>Month</th><th>TAFE revision</th><th class="num">Schedule</th><th class="num">DR raised</th><th class="num">Supplied (all parts)</th><th class="num">Supplied, scheduled parts</th><th class="num">Supplied %</th><th class="num">Schedule − supplied</th><th class="num">Invoices</th><th class="num">DR lines</th></tr></thead><tbody>'
            + d.months.map(r => `<tr><td><b>${esc(r.label)}</b></td><td>${r.rev ? 'R' + r.rev : '<span class="hint no-margin">none</span>'}</td><td class="num">${r.schedule === null ? '–' : r0(r.schedule)}</td>
                <td class="num">${r0(r.dr)}</td><td class="num strong">${r0(r.supplied)}</td><td class="num">${r.schedule === null ? '' : r0(r.supplied_sched)}</td><td class="num">${pct(r.supply_pct)}</td><td class="num">${r.gap === null ? '' : r0(r.gap)}</td>
                <td class="num">${r0(r.invoices)}</td><td class="num">${r0(r.dr_count)}</td></tr>`).join('') + '</tbody>';
        return;
    }
    let parts = d.parts;
    if (SV.month) {
        // one month: recompute from that month's rows on the server
        api('/api/production/supply?' + new URLSearchParams({ plant: d.plant, from: SV.month, to: SV.month, which: d.which })).then(x => renderParts(x.parts, pct)).catch(e => showToast(esc(e.message), 'danger'));
        return;
    }
    renderParts(parts, pct);
}

function renderParts(parts, pct) {
    $('sv-table').innerHTML = '<thead><tr><th>Part no</th><th>Description</th><th class="num">Schedule</th><th class="num">DR raised</th><th class="num">Supplied</th><th class="num">Supplied %</th><th class="num">Schedule − supplied</th><th class="num">Months scheduled</th><th></th></tr></thead><tbody>'
        + (parts.map(p => `<tr><td><b>${esc(p.part)}</b></td><td>${esc(p.descr || '')}</td><td class="num">${r0(p.schedule)}</td><td class="num">${r0(p.dr)}</td>
            <td class="num strong">${r0(p.supplied)}</td><td class="num">${pct(p.supply_pct)}</td><td class="num ${p.gap > 0 ? 'st-red' : ''}">${p.gap === null ? '' : r0(p.gap)}</td><td class="num">${p.months || '<span class="hint no-margin">not scheduled</span>'}</td>
            <td><button class="btn btn-outline btn-sm" onclick="svPart(${jsArg(p.part)})">Graph</button></td></tr>`).join('')
            || '<tr><td colspan="9" class="muted-cell">No part in the schedule for this period.</td></tr>') + '</tbody>';
}

function svPart(p) { $('sv-part').value = p; SV.month = null; SV.tab = 'months'; loadSupply(); window.scrollTo({ top: 0, behavior: 'smooth' }); }

function downloadSupply() {
    const d = SV.d; if (!d) return;
    const q = new URLSearchParams({ plant: d.plant, from: d.m1, to: d.m2, part: d.part || '', which: d.which });
    downloadFile('/api/production/supply.xlsx?' + q, $('sv-xlsx'), 'Schedule vs supply.xlsx');
}

window.addEventListener('resize', () => debounced(() => { if (SV.d && $('supply-view').classList.contains('active')) drawChart(); }, 200));

// ---------------------------------------------------------------- parts to procure
async function loadProcureList() {
    let d;
    try { d = await api('/api/production/schedules'); } catch (e) { return showToast(esc(e.message), 'danger'); }
    const rel = d.schedules.filter(s => s.status !== 'DRAFT');
    // the released schedule of the plant and month chosen at the top, unless one was asked for
    const mine = rel.find(s => s.plant === WK.plant && s.month === WK.month && s.status === 'RELEASED');
    const cur = PC.want || (mine && mine.id) || '';
    PC.want = null;
    $('pc-sched').innerHTML = (mine ? '' : `<option value="">${esc(WK.plant)} ${monLabel(WK.month)}: not released yet</option>`)
        + rel.map(s => `<option value="${s.id}">${esc(s.plant)} ${esc(s.month_label)} V${s.version}${s.status === 'SUPERSEDED' ? ' (replaced by a newer version)' : ''}</option>`).join('');
    $('pc-sched').value = cur && rel.some(s => String(s.id) === String(cur)) ? cur : '';
    loadProcure();
}

const pcParams = () => {
    const p = new URLSearchParams();
    if ($('pc-allow').value !== '') p.set('allowance', $('pc-allow').value);
    if ($('pc-safety').value !== '') p.set('safety', $('pc-safety').value);
    return p.toString();
};

async function saveSafety() {
    const v = $('pc-safety').value;
    if (v === '') return showToast('Type the safety stock %', 'warning');
    try { await apiJson('/api/stores/settings', 'PUT', { safety_pct: v }); showToast(`Safety stock ${esc(v)}% kept for everyone (Production and Stores)`, 'success'); }
    catch (e) { showToast(esc(e.message), 'danger'); }
}

async function loadProcure() {
    const id = $('pc-sched').value;
    $('pc-xlsx').disabled = !id;
    if (!id) {
        $('pc-stats').innerHTML = ''; $('pc-tabs').innerHTML = '';
        $('pc-table').innerHTML = `<tbody><tr><td class="muted-cell">The ${esc(WK.plant)} ${monLabel(WK.month)} SDEW schedule is not released yet. Release it in step 2, then the parts to buy show here.
            <br><button class="btn btn-primary btn-sm" style="margin-top:.5rem" onclick="switchView('prep')">Step 2: SDEW schedule →</button></td></tr></tbody>`;
        return;
    }
    try { PC.rep = await api(`/api/production/schedules/${id}/procure?${pcParams()}`); } catch (e) { $('pc-table').innerHTML = ''; return showToast(esc(e.message), 'danger', 7000); }
    const d = PC.rep, s = d.summary;
    if ($('pc-allow').value === '') $('pc-allow').value = d.allowance_pct;
    if ($('pc-safety').value === '') $('pc-safety').value = d.safety_pct;
    $('pc-safety-note').innerHTML = `<b>Safety stock ${n0(d.safety_pct)}%</b>: to buy = needed + safety stock (${n0(d.safety_pct)}% of what the month needs, or the item's min stock in Stores › Master data where that is more) − in stores, for raw material and bought-out parts. So ${n0(d.safety_pct)}% is still in stores after the month is made. Change it under More options.`;
    const bought = d.child_parts.filter(c => c.short > 0 && c.bought_out).length;
    $('pc-stats').innerHTML = [['Main parts to make', r0(s.to_make)], ['Child parts short', s.short, s.short > 0], ['… to order from suppliers', bought, bought > 0],
        ['… to make from our raw material', s.short - bought], ['Raw material sizes', d.raw_material.length],
        ...Object.entries(d.to_buy_kg_by_type).filter(([, v]) => v).map(([t, v]) => [`${t} to buy (kg)`, r0(v)]),
        ['Missing data (see the last tab)', d.needs_input.length + d.not_in_bom.length, (d.needs_input.length + d.not_in_bom.length) > 0]]
        .map(([l, v, hot]) => `<div class="st-stat ${hot ? 'hot' : ''}"><small>${esc(l)}</small><b>${v}</b></div>`).join('');
    showPcTab(PC.tab);
}

function showPcTab(t) {
    PC.tab = t;
    const d = PC.rep;
    const tabs = [['short', 'Child parts short', d.child_parts.filter(c => c.short > 0).length], ['bought', 'To order from suppliers', d.child_parts.filter(c => c.short > 0 && c.bought_out).length],
        ['rm', 'Raw material to buy', d.raw_material.length], ['mains', 'Main parts', d.mains.length], ['needs', 'Missing data', d.needs_input.length + d.not_in_bom.length]];
    $('pc-tabs').innerHTML = tabs.map(([k, l, n]) => `<button class="st-chip ${k === t ? 'on' : ''}" onclick="showPcTab('${k}')">${l} (${n})</button>`).join('');
    const childRows = list => `<thead><tr><th>Child part</th><th>Name</th><th>How we get it</th><th class="num">Needed</th><th class="num" title="Bought-out parts only: made parts carry it in their raw material">Safety stock ${n0(d.safety_pct)}%</th><th class="num">In stores</th><th class="num">Still required / to order</th><th>Used in</th><th>Made from / supplier</th></tr></thead><tbody>`
        + (list.map(c => `<tr><td><b>${esc(c.code)}</b></td><td>${esc(c.name || '')}</td><td>${c.bought_out ? '<span class="st-k out">Bought out</span>' : 'Made'}</td>
            <td class="num">${r0(c.need)}</td><td class="num">${c.safety != null ? r0(c.safety) : '<span class="muted" title="in its raw material">–</span>'}</td><td class="num">${r0(c.in_stores)}</td><td class="num strong ${c.short > 0 ? 'st-red' : ''}">${r0(c.short)}</td>
            <td class="hint no-margin">${esc(c.used_in.join('; '))}</td><td class="hint no-margin">${esc(c.bought_out ? c.supplier || '' : c.made_from || '')}</td></tr>`).join('')
            || '<tr><td colspan="9" class="muted-cell">Nothing here.</td></tr>') + '</tbody>';
    let h;
    const rmList = d.raw_material.filter(r => !PC.rmGroup || r.group === PC.rmGroup);
    $('pc-rmcards').style.display = t === 'rm' ? '' : 'none';
    if (t === 'rm') $('pc-rmcards').innerHTML = rmCards(d);
    if (t === 'short') h = childRows(d.child_parts.filter(c => c.short > 0));
    else if (t === 'bought') h = childRows(d.child_parts.filter(c => c.short > 0 && c.bought_out));
    else if (t === 'rm') h = `<thead><tr><th>Raw material</th><th>Kind</th><th class="num">Pieces</th><th class="num">Kg needed</th><th class="num">Safety stock ${n0(d.safety_pct)}% (kg)</th><th class="num">Kg in stores</th><th class="num">Kg to buy</th><th class="num">Bought length / sheet</th><th class="num">Lengths / sheets to buy</th><th>Note</th></tr></thead><tbody>`
        + (rmList.map(r => `<tr><td><b>${esc(r.name)}</b></td><td>${esc(r.group || r.type)}</td><td class="num">${r0(r.pieces)}</td><td class="num">${n0(r.kg)}</td><td class="num">${n0(r.safety_kg)}</td>
            <td class="num">${n0(r.in_stores_kg)}</td><td class="num strong">${n0(r.to_buy_kg)}</td><td class="num">${r.sheet ? esc(r.sheet) : r0(r.std_len)}</td><td class="num strong" title="${esc(r.lengths_note || '')}">${r.lengths ?? ''}</td>
            <td class="hint no-margin">${r.sheet_kg ? `${r.sheets_in_stores ? r.sheets_in_stores + ' sheet(s) in stores' : 'no sheets in stores'}${r.no_kg ? ` · ${r.no_kg} part(s) cut by the supplier from whole sheets` : ''}` : (r.no_kg ? r.no_kg + ' part(s) without kg' : '')}</td></tr>`).join('')
            || `<tr><td colspan="10" class="muted-cell">${PC.rmGroup ? `No ${esc(PC.rmGroup)} raw material needed.` : 'No raw material needed.'}</td></tr>`) + '</tbody>';
    else if (t === 'mains') h = '<thead><tr><th>Main part</th><th>Name</th><th class="num">Planned</th><th class="num">In stores</th><th class="num">To make</th><th>BOM</th></tr></thead><tbody>'
        + d.mains.map(x => `<tr><td><b>${esc(x.part)}</b></td><td>${esc(x.name || '')}</td><td class="num">${r0(x.planned)}</td><td class="num">${r0(x.in_stores)}</td>
            <td class="num strong">${r0(x.to_make)}</td><td>${x.in_bom ? '' : '<span class="st-red">not in the BOM</span>'}</td></tr>`).join('') + '</tbody>';
    else h = '<thead><tr><th>Main part</th><th>Child part</th><th>Raw material as written</th><th>Missing</th></tr></thead><tbody>'
        + d.needs_input.map(n => `<tr><td>${esc(n.main)}</td><td><b>${esc(n.code)}</b> ${esc(n.name || '')}</td><td class="hint no-margin">${esc(n.rm_written || '')} ${esc(n.length_written || '')}</td><td><span class="st-k count">${esc(n.missing)}</span></td></tr>`).join('')
        + d.not_in_bom.map(x => `<tr><td><b>${esc(x.part)}</b></td><td>${esc(x.name || '')}</td><td></td><td><span class="st-k out">not in the BOM: nothing worked out for it</span></td></tr>`).join('')
        + ((d.needs_input.length + d.not_in_bom.length) ? '' : '<tr><td colspan="4" class="muted-cell">Nothing missing.</td></tr>')
        + '</tbody><caption class="hint" style="caption-side:bottom;text-align:left">Missing kg / cut lengths are entered in the Stores app (Schedule report → Needs input).</caption>';
    $('pc-table').innerHTML = h;
}

// one tile per raw material group (CDS, ERW, CDW, Pipes, Hex, Sheet, Round bar, MS): total kg and metres needed;
// a click shows only that group in the list, a second click shows all again
const RM_COLORS = { CDS: '#2563eb', ERW: '#0891b2', CDW: '#7c3aed', Pipes: '#0d9488', Hex: '#d97706', Sheet: '#64748b', 'Round bar': '#16a34a', MS: '#b91c1c' };
function rmCards(d) {
    const gs = d.rm_groups || [];
    const all = `<button class="rm-card ${PC.rmGroup ? '' : 'active'}" style="--c:#1e3a5f" onclick="rmPick('')">
        <div class="k">All raw material</div><div class="v">${d.raw_material.length}</div><div class="s">sizes</div></button>`;
    return all + gs.map(g => `<button class="rm-card ${PC.rmGroup === g.group ? 'active' : ''} ${g.items ? '' : 'none'}" style="--c:${RM_COLORS[g.group] || '#475569'}" onclick="rmPick(${jsArg(g.group)})">
        <div class="k">${esc(g.group)}</div>
        <div class="v">${g.kg ? n0(Math.round(g.kg * 10) / 10) + ' <small>kg</small>' : (g.items ? '<small>kg not known</small>' : '0')}</div>
        <div class="s">${g.metres ? n0(Math.round(g.metres * 10) / 10) + ' m · ' : ''}${g.items} size${g.items === 1 ? '' : 's'}${g.safety_kg ? ` · safety ${n0(Math.round(g.safety_kg * 10) / 10)} kg` : ''}${g.to_buy_kg ? ` · to buy ${n0(Math.round(g.to_buy_kg))} kg` : ' · nothing to buy'}</div>
        ${g.no_kg ? `<div class="h">${g.no_kg} without kg</div>` : ''}</button>`).join('');
}
function rmPick(g) { PC.rmGroup = PC.rmGroup === g ? '' : g; showPcTab('rm'); }

function downloadProcure() {
    const id = $('pc-sched').value;
    if (!id) return;
    downloadFile(`/api/production/schedules/${id}/procure.xlsx?${pcParams()}`, $('pc-xlsx'), 'Parts to procure.xlsx');
}

// ---------------------------------------------------------------- start
(async () => {
    $('tf-date').value = today();
    loadWork();
    try { await loadMeta(); } catch (e) { showToast(esc(e.message), 'danger'); }
    await loadSteps();
    const h = location.hash.replace('#', '');
    const next = WK.next === 'floor' ? 'procure' : (WK.next || 'prep');
    switchView(VIEWS.includes(h) ? h : next);
})();
