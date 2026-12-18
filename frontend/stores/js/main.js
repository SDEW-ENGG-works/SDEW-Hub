// Stores page: daily came in / given out, stock in stores, register, schedule report, BOM & data.
const ST = { meta: null, stock: {}, today: [], reg: [], cur: null, edit: null };
const SC = { check: null, list: [], cur: null, rep: null, tab: 'short' };
const $ = id => document.getElementById(id);
const VIEWS = ['entry', 'stock', 'master', 'tally', 'requests', 'register', 'schedule', 'data'];
const MS = { items: [], kind: '', cur: null, below: false };
const UNITS = ['nos', 'kgs', 'mtrs'];
const n0 = v => (v === null || v === undefined || v === '') ? '' : (Math.round(v * 1000) / 1000).toLocaleString('en-IN');
const r0 = v => (v === null || v === undefined || v === '') ? '' : Math.round(v).toLocaleString('en-IN');
const units = r => UNITS.filter(u => r[u]).map(u => `${n0(r[u])} ${u === 'nos' ? 'Nos' : u === 'kgs' ? 'Kgs' : 'Mtrs'}`).join(', ') || '0';
const KIND = { IN: 'Came in', OUT: 'Given out', OPEN: 'Opening stock', COUNT: 'Count' };
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
const nowTime = () => new Date().toTimeString().slice(0, 5);

function switchView(v) {
    document.querySelectorAll('.view-section').forEach(s => s.classList.toggle('active', s.id === v + '-view'));
    VIEWS.forEach(k => $('nav-' + k + '-btn').classList.toggle('active', k === v));
    if (v === 'entry') loadToday();
    if (v === 'stock') loadStock();
    if (v === 'master') loadMaster();
    if (v === 'tally') loadTally();
    if (v === 'requests') loadRequests();
    if (v === 'register') loadRegister();
    if (v === 'schedule') loadSchedules();
    if (v === 'data') loadData();
}

async function loadMeta() {
    ST.meta = await api('/api/stores/meta');
    const s = ST.meta.suggestions;
    const fill = (id, list) => { $(id).innerHTML = list.map(x => `<option value="${esc(x)}">`).join(''); };
    fill('dl-items', s.items); fill('dl-suppliers', s.suppliers); fill('dl-people', s.people); fill('dl-depts', s.depts);
}

async function loadStockMap() {
    const d = await api('/api/stores/stock');
    ST.stock = {};
    d.items.forEach(r => { ST.stock[r.key] = r; });
    $('stock-n').textContent = d.count;
}

// the key an item is kept under (same rule as the server): a part number at the start, else the whole text
function itemKey(t) {
    const u = String(t || '').trim().toUpperCase();
    const first = (u.split(' ')[0] || '').replace(/[^A-Z0-9]/g, '');
    if ((first.length >= 6 && /\d/.test(first) && /[A-Z]/.test(first)) || (first.length >= 8 && /^\d+$/.test(first))) return first;
    return u.replace(/[^A-Z0-9]/g, '');
}

function showStock(p) {
    const k = itemKey($(p + '-item').value), r = ST.stock[k];
    $(p + '-now').textContent = !k ? '' : r ? `In stores now: ${units(r)}` : 'Not in stores yet';
}

// ---------------------------------------------------------------- daily entry
function resetForm(p) {
    $(p + '-mdate').value = today();
    $(p + '-mtime').value = nowTime();
    ['item', 'nos', 'kgs', 'mtrs', 'note'].forEach(f => { if ($(`${p}-${f}`)) $(`${p}-${f}`).value = ''; });
    if ($(p + '-ref')) $(p + '-ref').value = '';
    $(p + '-now').textContent = '';
}

async function saveMove(p) {
    const b = { kind: p === 'in' ? 'IN' : 'OUT', mdate: $(p + '-mdate').value, mtime: $(p + '-mtime').value, item: $(p + '-item').value,
        party: $(p + '-party').value, note: $(p + '-note').value };
    UNITS.forEach(u => { b[u] = $(`${p}-${u}`).value; });
    if (p === 'in') b.ref = $('in-ref').value; else b.dept = $('out-dept').value;
    setBusy($(p + '-save'), true, 'Saving…');
    try {
        const m = await apiJson('/api/stores/moves', 'POST', b);
        showToast(`${KIND[m.kind]}: ${esc(m.item)} — ${units(m)}`, 'success');
        resetForm(p);
        await Promise.all([loadStockMap(), loadToday(), loadMeta()]);
        $(p + '-item').focus();
    } catch (e) { showToast(esc(e.message), 'danger', 7000); } finally { setBusy($(p + '-save'), false); }
}

function moveRow(m, actions) {
    const who = m.kind === 'IN' ? `from ${esc(m.party || '')}` : m.kind === 'OUT' ? `to ${esc(m.party || '')}${m.dept ? ' · ' + esc(m.dept) : ''}` : '';
    return `<tr class="${m.removed ? 'st-removed' : ''}"><td>${dmy(m.mdate)} <span class="hint no-margin">${esc(m.mtime || '')}</span></td>
        <td><span class="st-k ${m.kind.toLowerCase()}">${KIND[m.kind]}</span></td>
        <td><a href="#" onclick="openItem(${jsArg(m.item_key)});return false;"><b>${esc(m.item)}</b></a></td>
        <td class="num">${m.kind === 'COUNT' ? 'diff ' : ''}${units(m)}</td><td>${who}</td><td>${esc(m.ref || '')}</td><td class="hint no-margin">${esc(m.note || '')}</td>
        <td class="hint no-margin">${esc(m.created_by || '')}</td><td style="white-space:nowrap">${actions ? actions(m) : ''}</td></tr>`;
}
const MOVE_HEAD = '<thead><tr><th>Date / time</th><th>Entry</th><th>Part</th><th class="num">How many</th><th>From / to</th><th>Bill / DC</th><th>Note</th><th>By</th><th></th></tr></thead>';
const editBtns = m => (m.kind === 'IN' || m.kind === 'OUT') && !m.removed
    ? `<button class="btn btn-outline btn-sm" onclick="openEdit(${m.id})">Change</button> <button class="btn btn-outline btn-sm" onclick="removeMove(${m.id})">Remove</button>`
    : m.removed ? `<button class="btn btn-outline btn-sm" onclick="restoreMove(${m.id})">Put back</button>` : '';

async function loadToday() {
    let d;
    try { d = await api(`/api/stores/moves?from=${today()}&to=${today()}`); } catch (e) { return showToast(e.message, 'danger'); }
    ST.today = d.moves;
    const inn = d.moves.filter(m => m.kind === 'IN').length, out = d.moves.filter(m => m.kind === 'OUT').length;
    $('today-sum').textContent = `${inn} came in · ${out} given out`;
    $('today-table').innerHTML = MOVE_HEAD + '<tbody>' + (d.moves.map(m => moveRow(m, editBtns)).join('')
        || '<tr><td colspan="9" class="muted-cell">Nothing entered today yet.</td></tr>') + '</tbody>';
}

// ---------------------------------------------------------------- stock
async function loadStock() {
    let d;
    try { d = await api('/api/stores/stock?q=' + encodeURIComponent($('stock-q').value.trim())); } catch (e) { return showToast(e.message, 'danger'); }
    $('stock-table').innerHTML = `<thead><tr><th>Part</th><th>Name</th><th class="num">Nos</th><th class="num">Kgs</th><th class="num">Mtrs</th><th>Last came in</th><th>Last given out</th><th></th></tr></thead><tbody>`
        + (d.items.map(r => `<tr class="clickable ${r.nos < 0 || r.kgs < 0 || r.mtrs < 0 ? 'st-neg' : ''}" onclick="openItem(${jsArg(r.key)})"><td><b>${esc(r.item)}</b></td><td>${esc(r.name || '')}</td>
            <td class="num strong">${n0(r.nos)}</td><td class="num">${r.kgs ? n0(r.kgs) : ''}</td><td class="num">${r.mtrs ? n0(r.mtrs) : ''}</td>
            <td>${dmy(r.last_in)}</td><td>${dmy(r.last_out)}</td>
            <td><button class="btn btn-outline btn-sm" onclick="event.stopPropagation();openCount(${esc(JSON.stringify(r.item))})">Count</button></td></tr>`).join('')
            || '<tr><td colspan="8" class="muted-cell">No stock yet. Load the opening stock on BOM &amp; data, or enter what came in.</td></tr>') + '</tbody>';
    $('stock-foot').textContent = `${d.count} part${d.count === 1 ? '' : 's'}`;
}

async function openItem(key) {
    let d;
    try { d = await api('/api/stores/item?key=' + encodeURIComponent(key)); } catch (e) { return showToast(e.message, 'danger'); }
    $('it-title').textContent = d.item;
    $('it-stats').innerHTML = `<div class="st-stat"><small>In stores now</small><b>${esc(units(d.stock))}</b></div>`
        + `<div class="st-stat"><small>Entries</small><b>${d.moves.length}</b></div>`;
    $('it-sup').innerHTML = d.suppliers.length ? `<p class="hint">Came in from: ${d.suppliers.map(s => `${esc(s.party)} (${esc(units(s))})`).join(' · ')}</p>` : '';
    $('it-table').innerHTML = '<thead><tr><th>Date / time</th><th>Entry</th><th class="num">How many</th><th>From / to</th><th>Bill / DC</th><th>Note</th><th class="num">Stock after</th></tr></thead><tbody>'
        + d.moves.map(m => `<tr class="${m.removed ? 'st-removed' : ''}"><td>${dmy(m.mdate)} ${esc(m.mtime || '')}</td><td><span class="st-k ${m.kind.toLowerCase()}">${KIND[m.kind]}</span>${m.removed ? ' (removed)' : ''}</td>
            <td class="num">${units(m)}</td><td>${esc(m.party || '')}${m.dept ? ' · ' + esc(m.dept) : ''}</td><td>${esc(m.ref || '')}</td><td class="hint no-margin">${esc(m.note || '')}</td>
            <td class="num">${esc(units(m.after))}</td></tr>`).join('') + '</tbody>';
    openModal('item-modal');
}

function openCount(item) {
    $('ct-item').value = item || '';
    UNITS.forEach(u => { $('ct-' + u).value = ''; });
    $('ct-note').value = '';
    $('ct-mdate').value = today();
    showStock('ct');
    openModal('count-modal');
}

async function saveCount() {
    const b = { item: $('ct-item').value, mdate: $('ct-mdate').value, note: $('ct-note').value };
    UNITS.forEach(u => { b[u] = $('ct-' + u).value; });
    try {
        const r = await apiJson('/api/stores/count', 'POST', b);
        showToast(r.changed ? `Counted: stores now ${units(r.stock)}` : 'Same as the book: nothing changed', 'success');
        closeModal('count-modal');
        await loadStockMap(); loadStock();
    } catch (e) { showToast(esc(e.message), 'danger', 7000); }
}

// ---------------------------------------------------------------- master data
const MS_FIELDS = ['part_no', 'name', 'kind', 'unit', 'raw_material', 'spec', 'cut_mm', 'kg_pp', 'supplier', 'min_stock', 'other_names', 'note'];
async function loadMaster() {
    let d;
    try { d = await api(`/api/stores/master?q=${encodeURIComponent($('ms-q').value.trim())}&kind=${encodeURIComponent(MS.kind)}&below=${MS.below}`); }
    catch (e) { return showToast(e.message, 'danger'); }
    MS.items = d.items;
    const total = Object.values(d.kinds).reduce((a, k) => a + k.n, 0);
    $('master-n').textContent = total;
    $('ms-kinds').innerHTML = [['', `All (${total})`], ...Object.entries(d.kinds).map(([k, v]) => [k, `${v.name} (${v.n})`])]
        .map(([k, l]) => `<button class="st-chip ${MS.kind === k && !MS.below ? 'on' : ''}" onclick="MS.kind='${k}';MS.below=false;loadMaster()">${esc(l)}</button>`).join('')
        + `<button class="st-chip st-chip-warn ${MS.below ? 'on' : ''}" onclick="MS.below=!MS.below;MS.kind='';loadMaster()">Below safety stock (${d.below || 0})</button>`;
    const sf = d.safety || {};
    $('ms-safety').innerHTML = `Safety stock: <b>${n0(sf.pct)}%</b> of ${sf.schedules && sf.schedules.length ? `${esc(sf.month || '')}'s need (${esc(sf.schedules.join(', '))})` : `the month's need (no schedule for ${esc(sf.month || 'this month')} yet)`}, for raw material and bought-out parts; an item's own min stock wins where it is more. Items in red hold less.`;
    const show = d.items.slice(0, 1000);
    $('ms-table').innerHTML = `<thead><tr><th>Part no / item</th><th>Name</th><th>Kind</th><th class="num">In stores now</th><th class="num">Safety stock</th><th class="num">Opening</th>
        <th class="num">Came in</th><th class="num">Given out</th><th>Last in / out</th><th>Raw material</th><th class="num">Cut mm</th><th class="num">Kg/pc</th>
        <th>Used in</th><th>Supplier</th><th></th></tr></thead><tbody>`
        + (show.map(it => `<tr class="${it.low ? 'st-neg' : ''}"><td><a href="#" onclick="openItem(${jsArg(it.item_key)});return false;"><b>${esc(it.part_no || it.item_key)}</b></a></td>
            <td>${esc(it.name || '')}${it.other_names ? `<div class="hint no-margin">${esc(it.other_names)}</div>` : ''}</td>
            <td><span class="st-k ${it.kind === 'BOUGHT' ? 'out' : it.kind === 'RAW' ? 'open' : it.kind === 'NEW' ? 'count' : 'in'}">${esc(it.kind_name)}</span></td>
            <td class="num strong">${esc(units(it.stock))}${it.low ? ' <span class="st-red">below</span>' : ''}</td>
            <td class="num" title="${esc(it.safety_from || '')}">${it.safety_level ? `${n0(it.safety_level)} ${esc(it.safety_unit === 'Kgs' ? 'Kgs' : 'Nos')}` : ''}</td>
            <td class="num">${it.opening ? r0(it.opening) : ''}</td><td class="num">${it.came_in ? r0(it.came_in) : ''}</td><td class="num">${it.given_out ? r0(it.given_out) : ''}</td>
            <td class="hint no-margin">${dmy(it.last_in)}${it.last_out ? ' / ' + dmy(it.last_out) : ''}</td>
            <td class="hint no-margin st-clip" title="${esc(it.raw_material || '')}">${esc(it.raw_material || '')}</td><td class="num">${it.cut_mm ?? ''}</td><td class="num">${it.kg_pp ?? ''}</td>
            <td class="hint no-margin st-clip" title="${esc(it.used_in || '')}">${esc(it.used_in || '')}</td>
            <td class="hint no-margin st-clip" title="${esc(it.supplier || '')}">${esc(it.supplier || '')}</td>
            <td><button class="btn btn-outline btn-sm" onclick="openMasterEdit(${jsArg(it.item_key)})">Change</button></td></tr>`).join('')
            || `<tr><td colspan="15" class="muted-cell">${MS.below ? 'Nothing below its safety stock.' : 'Nothing here.'}</td></tr>`) + '</tbody>';
    $('ms-foot').textContent = `${d.count} item${d.count === 1 ? '' : 's'}${d.count > 1000 ? ' (first 1000 shown; search or Download Excel for all)' : ''}`;
}

function openMasterEdit(key) {
    const it = key ? MS.items.find(x => x.item_key === key) : null;
    MS.cur = it;
    $('ms-title').textContent = it ? `Change: ${it.part_no || it.item_key}` : 'Add an item to the master';
    MS_FIELDS.forEach(f => { $('ms-' + f).value = it ? (it[f] ?? '') : (f === 'kind' ? 'OTHER' : f === 'unit' ? 'Nos' : ''); });
    $('ms-part_no').readOnly = !!it;
    $('ms-hint').textContent = it ? `From: ${it.source || '-'}. What you change here is kept when the BOM or cutting details are loaded again.` : '';
    openModal('ms-modal');
}

async function saveMaster() {
    const b = {};
    MS_FIELDS.forEach(f => { b[f] = $('ms-' + f).value; });
    try {
        if (MS.cur) { delete b.part_no; await apiJson('/api/stores/master/' + encodeURIComponent(MS.cur.item_key), 'PUT', b); }
        else await apiJson('/api/stores/master', 'POST', b);
        showToast('Master saved', 'success');
        closeModal('ms-modal');
        loadMaster(); loadMeta();
    } catch (e) { showToast(esc(e.message), 'danger', 7000); }
}

// ---------------------------------------------------------------- register
async function loadRegister() {
    const p = new URLSearchParams({ kind: $('rg-kind').value, from: $('rg-from').value, to: $('rg-to').value, q: $('rg-q').value.trim(),
        removed: $('rg-removed').checked ? 'true' : 'false' });
    let d;
    try { d = await api('/api/stores/moves?' + p); } catch (e) { return showToast(e.message, 'danger'); }
    ST.reg = d.moves;
    $('rg-table').innerHTML = MOVE_HEAD + '<tbody>' + (d.moves.map(m => moveRow(m, editBtns)).join('')
        || '<tr><td colspan="9" class="muted-cell">No entries.</td></tr>') + '</tbody>';
    $('rg-foot').textContent = `${d.count} entr${d.count === 1 ? 'y' : 'ies'}${d.count >= 500 ? ' (newest 500; narrow the dates to see more)' : ''}`;
}

function findMove(id) { return [...ST.today, ...ST.reg].find(m => m.id === id); }

function openEdit(id) {
    const m = findMove(id);
    if (!m) return;
    ST.edit = m;
    $('ed-title').textContent = `Change: ${KIND[m.kind]}`;
    ['mdate', 'mtime', 'item', 'nos', 'kgs', 'mtrs', 'party', 'dept', 'ref', 'note'].forEach(f => { $('ed-' + f).value = m[f] ?? ''; });
    $('ed-party-l').textContent = m.kind === 'IN' ? 'From (supplier)' : 'Given to';
    $('ed-party').setAttribute('list', m.kind === 'IN' ? 'dl-suppliers' : 'dl-people');
    openModal('edit-modal');
}

async function saveEdit() {
    const b = {};
    ['mdate', 'mtime', 'item', 'nos', 'kgs', 'mtrs', 'party', 'dept', 'ref', 'note'].forEach(f => { b[f] = $('ed-' + f).value; });
    try {
        await apiJson('/api/stores/moves/' + ST.edit.id, 'PUT', b);
        showToast('Entry changed', 'success');
        closeModal('edit-modal');
        await loadStockMap(); loadToday(); loadRegister();
    } catch (e) { showToast(esc(e.message), 'danger', 7000); }
}

async function removeMove(id) {
    const m = findMove(id);
    if (!await confirmBox('Remove this entry?', `${KIND[m.kind]}: ${m.item} — ${units(m)}. It is kept under Removed and can be put back.`)) return;
    try { await apiJson(`/api/stores/moves/${id}/remove`, 'POST', {}); showToast('Removed', 'success'); }
    catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    await loadStockMap(); loadToday(); loadRegister();
}

async function restoreMove(id) {
    try { await apiJson(`/api/stores/moves/${id}/restore`, 'POST', {}); showToast('Put back', 'success'); }
    catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    await loadStockMap(); loadRegister();
}

// ---------------------------------------------------------------- files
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

// ---------------------------------------------------------------- schedule report
async function uploadSchedule(save) {
    const f = await readFile($('sc-file'));
    if (!f) return showToast('Choose the schedule Excel first', 'danger');
    const b = { ...f, title: $('sc-title').value.trim(), sheet: $('sc-sheet').value || null, save };
    let d;
    try { d = await apiJson('/api/stores/schedules', 'POST', b); } catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    SC.check = d;
    if (d.sheets.length > 1) {
        $('sc-sheet').style.display = '';
        $('sc-sheet').innerHTML = d.sheets.map(s => `<option ${s === d.sheet ? 'selected' : ''}>${esc(s)}</option>`).join('');
    }
    $('sc-save').disabled = d.saved;
    $('sc-check').innerHTML = `<p class="hint">Sheet <b>${esc(d.sheet)}</b>: ${d.parts} parts; ${d.months.map(m => `${esc(m)}${m === d.firm_month ? ' (firm)' : ''}: ${r0(d.total[m])}`).join(' · ')}.
        ${d.saved ? '<b>Saved.</b>' : d.sheets.length > 1 ? 'Another month in another sheet? Choose it and press Check again.' : 'Press Save schedule.'}</p>`;
    if (d.saved) { $('sc-file').value = ''; await loadSchedules(); openReport(d.id); }
}

async function loadSchedules() {
    let d;
    try { d = await api('/api/stores/schedules'); } catch (e) { return showToast(e.message, 'danger'); }
    SC.list = d.schedules;
    $('sc-table').innerHTML = '<thead><tr><th>Name</th><th>File</th><th>Months</th><th class="num">Parts</th><th>Uploaded</th><th></th></tr></thead><tbody>'
        + (d.schedules.map(s => `<tr><td><b>${esc(s.name)}</b></td><td>${esc(s.file_name || '')}</td>
            <td>${s.months.map(m => m === s.firm_month ? `<b>${esc(m)} (firm)</b>` : esc(m)).join(', ')}</td><td class="num">${s.parts}</td>
            <td class="hint no-margin">${when(s.created_at)} ${esc(s.created_by || '')}</td>
            <td style="white-space:nowrap"><button class="btn btn-primary btn-sm" onclick="openReport(${s.id})">Report</button>
            <button class="btn btn-outline btn-sm" onclick="deleteSchedule(${s.id})">Delete</button></td></tr>`).join('')
            || '<tr><td colspan="6" class="muted-cell">No schedule uploaded yet.</td></tr>') + '</tbody>';
}

async function deleteSchedule(id) {
    if (!await confirmBox('Delete this schedule?', 'Only the uploaded schedule is deleted; stores entries are not touched.')) return;
    try { await api('/api/stores/schedules/' + id, { method: 'DELETE' }); } catch (e) { return showToast(e.message, 'danger'); }
    if (SC.cur && SC.cur.id === id) { SC.cur = null; $('rep').style.display = 'none'; }
    loadSchedules();
}

function openReport(id) {
    SC.cur = SC.list.find(s => s.id === id) || { id, months: [], name: '' };
    $('rep-month').innerHTML = SC.cur.months.map(m => `<option value="${esc(m)}" ${m === SC.cur.firm_month ? 'selected' : ''}>${esc(m)}${m === SC.cur.firm_month ? ' (firm)' : ''}</option>`).join('');
    $('rep-allow').value = '';
    $('rep').style.display = '';
    loadReport();
}

function repParams() {
    const p = new URLSearchParams();
    if ($('rep-month').value) p.set('month', $('rep-month').value);
    if ($('rep-allow').value !== '') p.set('allowance', $('rep-allow').value);
    if ($('rep-safety').value !== '') p.set('safety', $('rep-safety').value);
    return p.toString();
}

async function loadReport() {
    let d;
    $('rep-table').innerHTML = '<tbody><tr><td class="muted-cell">Working it out…</td></tr></tbody>';
    try { d = await api(`/api/stores/schedules/${SC.cur.id}/report?${repParams()}`); } catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    SC.rep = d;
    if ($('rep-allow').value === '') $('rep-allow').value = d.allowance_pct;
    if ($('rep-safety').value === '') $('rep-safety').value = d.safety_pct;
    $('rep-safety-note').innerHTML = `<b>Safety stock ${n0(d.safety_pct)}%</b>: to buy = needed + safety stock − in stores (raw material and bought-out parts), so ${n0(d.safety_pct)}% of the month's need is still in stores after the month is made. An item's min stock in Master data wins where it is more. The % kept for everyone is set on BOM &amp; data.`;
    const s = d.summary;
    $('rep-title').textContent = `${d.schedule.name} · ${d.month}`;
    $('rep-stats').innerHTML = [
        ['Main parts', s.main_parts], ['Planned', r0(s.planned)], ['To make (after main parts in stores)', r0(s.to_make)],
        ['Child parts', s.child_parts], ['Still required', s.short, s.short > 0], ['Raw material sizes to buy', d.raw_material.filter(r => r.to_buy_kg).length],
        ...Object.entries(d.to_buy_kg_by_type).filter(([, v]) => v).map(([t, v]) => [`${t} to buy (kg)`, r0(v)]),
        ['Needs input', d.needs_input.length + d.not_in_bom.length, (d.needs_input.length + d.not_in_bom.length) > 0]]
        .map(([k, v, hot]) => `<div class="st-stat ${hot ? 'hot' : ''}"><small>${esc(k)}</small><b>${esc(v)}</b></div>`).join('');
    drawReport();
}

const REP_TABS = [['short', 'Still required'], ['all', 'All child parts'], ['rm', 'Raw material to buy'], ['mains', 'Main parts'], ['needs', 'Needs input']];
function drawReport() {
    const d = SC.rep, t = SC.tab;
    const cnt = { short: d.child_parts.filter(c => c.short > 0).length, all: d.child_parts.length, rm: d.raw_material.length, mains: d.mains.length,
        needs: d.needs_input.length + d.not_in_bom.length };
    $('rep-tabs').innerHTML = REP_TABS.map(([k, l]) => `<button class="st-chip ${t === k ? 'on' : ''}" onclick="SC.tab='${k}';drawReport()">${l} (${cnt[k]})</button>`).join('');
    const childRows = list => `<thead><tr><th>Child part</th><th>Name</th><th>How we get it</th><th class="num">Needed</th><th class="num" title="Bought-out parts only: made parts carry it in their raw material">Safety stock ${n0(d.safety_pct)}%</th><th class="num">In stores</th><th class="num">Still required / to order</th><th>Used in</th><th>Made from</th></tr></thead><tbody>`
        + (list.map(c => `<tr><td><b>${esc(c.code)}</b></td><td>${esc(c.name || '')}</td><td>${c.bought_out ? '<span class="st-k out">Bought out</span>' : 'Made from our raw material'}</td>
            <td class="num">${r0(c.need)}</td><td class="num">${c.safety != null ? r0(c.safety) : '<span class="muted" title="in its raw material">–</span>'}</td><td class="num">${r0(c.in_stores)}</td><td class="num strong ${c.short > 0 ? 'st-red' : ''}">${r0(c.short)}</td>
            <td class="hint no-margin">${esc(c.used_in.join('; '))}</td><td class="hint no-margin">${esc(c.made_from || '')}</td></tr>`).join('')
            || '<tr><td colspan="9" class="muted-cell">Nothing here.</td></tr>') + '</tbody>';
    let h;
    if (t === 'short') h = childRows(d.child_parts.filter(c => c.short > 0));
    else if (t === 'all') h = childRows(d.child_parts);
    else if (t === 'rm') h = `<thead><tr><th>Raw material</th><th>Type</th><th class="num">Pieces</th><th class="num">Metres +${d.allowance_pct}%</th><th class="num">Kg needed +${d.allowance_pct}%</th>
        <th class="num">Safety stock ${n0(d.safety_pct)}% (kg)</th><th class="num">Kg in stores</th><th class="num">Kg to buy</th><th class="num">Bought length (mm) / sheet</th><th class="num">Lengths / sheets to buy</th><th>Note</th></tr></thead><tbody>`
        + (d.raw_material.map(r => `<tr><td><b>${esc(r.name)}</b></td><td>${esc(r.type)}</td><td class="num">${r0(r.pieces)}</td><td class="num">${n0(r.metres)}</td>
            <td class="num">${n0(r.kg)}</td><td class="num">${n0(r.safety_kg)}</td><td class="num">${n0(r.in_stores_kg)}</td><td class="num strong">${n0(r.to_buy_kg)}</td><td class="num">${r.sheet ? esc(r.sheet) : r0(r.std_len)}</td>
            <td class="num strong" title="${esc(r.lengths_note || '')}">${r.lengths ?? ''}</td><td class="hint no-margin">${r.sheet_kg ? `${r.sheets_in_stores ? r.sheets_in_stores + ' sheet(s) in stores' : 'no sheets in stores'}${r.no_kg ? ` · ${r.no_kg} part(s) cut by the supplier from whole sheets` : ''}` : `${r.no_kg ? `${r.no_kg} part(s) without kg · ` : ''}${r.from_cutting ? 'cutting details' : ''}`}</td></tr>`).join('')
            || '<tr><td colspan="11" class="muted-cell">No raw material needed.</td></tr>') + '</tbody>';
    else if (t === 'mains') h = '<thead><tr><th>Main part</th><th>Name</th><th class="num">Planned</th><th class="num">In stores</th><th class="num">To make</th><th>BOM</th></tr></thead><tbody>'
        + d.mains.map(x => `<tr><td><b>${esc(x.part)}</b></td><td>${esc(x.name || '')}</td><td class="num">${r0(x.planned)}</td><td class="num">${r0(x.in_stores)}</td>
            <td class="num strong">${r0(x.to_make)}</td><td>${x.in_bom ? '' : '<span class="st-red">not in the BOM</span>'}</td></tr>`).join('') + '</tbody>';
    else h = '<thead><tr><th>Main part</th><th>Child part</th><th>Raw material as written</th><th>Missing</th><th>Give it</th></tr></thead><tbody>'
        + d.needs_input.map(n => `<tr><td>${esc(n.main)}</td><td><b>${esc(n.code)}</b> ${esc(n.name || '')}</td><td class="hint no-margin">${esc(n.rm_written || '')} ${esc(n.length_written || '')}</td>
            <td><span class="st-k count">${esc(n.missing)}</span></td>
            <td style="white-space:nowrap">${n.editable ? `<input type="number" step="any" min="0" placeholder="kg/pc" style="width:5rem" id="nk-${n.line_id}">
                <input type="number" step="any" min="0" placeholder="cut mm" style="width:5rem" id="nc-${n.line_id}">
                <button class="btn btn-outline btn-sm" onclick="saveNeed(${n.line_id})">Save</button>` : '<span class="hint no-margin">fix it in the BOM file</span>'}</td></tr>`).join('')
        + d.not_in_bom.map(x => `<tr><td><b>${esc(x.part)}</b></td><td colspan="2">${esc(x.name || '')}</td><td><span class="st-red">not in the BOM</span></td><td class="hint no-margin">add it to the BOM and load it again</td></tr>`).join('')
        + '</tbody>';
    $('rep-table').innerHTML = h;
}

async function saveNeed(id) {
    const b = {};
    if ($('nk-' + id).value !== '') b.kg_pp = $('nk-' + id).value;
    if ($('nc-' + id).value !== '') b.cut_mm = $('nc-' + id).value;
    if (!Object.keys(b).length) return showToast('Type the kg per piece or the cut length', 'danger');
    try { await apiJson('/api/stores/bom/' + id, 'PUT', b); showToast('Saved (kept when the BOM is loaded again)', 'success'); loadReport(); }
    catch (e) { showToast(esc(e.message), 'danger'); }
}

function downloadReport() {
    downloadFile(`/api/stores/schedules/${SC.cur.id}/report.xlsx?${repParams()}`, $('rep-xlsx'), 'Stores requirement.xlsx');
}

// ---------------------------------------------------------------- BOM & data
async function loadData() {
    let d;
    try { d = await api('/api/stores/data'); } catch (e) { return showToast(e.message, 'danger'); }
    $('data-stats').innerHTML = [
        ['Opening stock', d.opening.n ? `${d.opening.n} parts (as on ${dmy(d.opening.d)})` : 'not loaded', !d.opening.n],
        ['BOM', d.bom_main_parts ? `${d.bom_main_parts} main parts, ${d.bom_lines} lines` : 'not loaded', !d.bom_main_parts],
        ['BOM lines needing kg / length', d.bom_needs_input, d.bom_needs_input > 0],
        ['Cutting details', d.cutting ? `${d.cutting} child parts` : 'not loaded', !d.cutting]]
        .map(([k, v, hot]) => `<div class="st-stat ${hot ? 'hot' : ''}"><small>${esc(k)}</small><b>${esc(v)}</b></div>`).join('');
    $('allow').value = d.allowance_pct;
    $('safety').value = d.safety_pct;
    loadSeeds();
    if (!$('op-date').value) $('op-date').value = today();
    $('rm-table').innerHTML = '<thead><tr><th>Raw material</th><th>Type</th><th class="num">Kg per metre</th><th>Bought length (mm)</th></tr></thead><tbody>'
        + (d.rm_sizes.map(r => `<tr><td><b>${esc(r.name)}</b></td><td>${esc(r.kind)}</td><td class="num">${r.kg_per_m ? r.kg_per_m.toFixed(4) : ''}</td>
            <td>${r.kind === 'plate' ? '' : `<input type="number" min="0" step="1" style="width:7rem" value="${r.std_len ?? ''}" onchange="saveRm(${esc(JSON.stringify(r.name))}, this.value)">`}</td></tr>`).join('')
            || '<tr><td colspan="4" class="muted-cell">Load the BOM and the cutting details to see the sizes.</td></tr>') + '</tbody>';
}

// ---------------------------------------------------------------- seed files (kept in the database for the website)
async function gzipB64(buf) {
    if (typeof CompressionStream === 'undefined') return null;
    const stream = new Blob([buf]).stream().pipeThrough(new CompressionStream('gzip'));
    const out = new Uint8Array(await new Response(stream).arrayBuffer());
    let bin = '';
    for (let i = 0; i < out.length; i += 0x8000) bin += String.fromCharCode.apply(null, out.subarray(i, i + 0x8000));
    return btoa(bin);
}

async function readSeed(f) {
    const buf = await f.arrayBuffer();
    const gz = await gzipB64(buf);            // JSON shrinks ~10x: stays under the website's 4.5 MB per request
    if (gz) return { name: f.name, data: gz, gz: true };
    let bin = '';
    const u = new Uint8Array(buf);
    for (let i = 0; i < u.length; i += 0x8000) bin += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
    return { name: f.name, data: btoa(bin) };
}

function drawSeeds(files) {
    const from = f => f.on_pc_folder ? 'PC folder (in use here)' : f.in_db ? (f.source === 'PC folder' ? 'copied from the SDEW PC' : 'uploaded') : '';
    $('seed-table').innerHTML = '<thead><tr><th>File</th><th>What</th><th>App</th><th>In the database</th><th class="num">Size</th><th>Loaded</th></tr></thead><tbody>'
        + files.map(f => `<tr><td><b>${esc(f.name)}</b></td><td>${esc(f.what)}</td><td>${esc(f.app === 'stores' ? 'Stores' : 'Production')}</td>
            <td>${f.in_db ? `${esc(from(f))} · ${esc(when(f.at))}${f.by ? ' · ' + esc(f.by) : ''}` : f.on_pc_folder ? esc(from(f)) : '<span class="st-red">not yet</span>'}</td>
            <td class="num">${f.size ? (f.size / 1024).toLocaleString('en-IN', { maximumFractionDigits: 0 }) + ' KB' : ''}</td>
            <td>${f.loaded ? `yes${f.loaded_at ? ' · ' + esc(when(f.loaded_at)) : ''}` : (f.in_db || f.on_pc_folder) ? '<span class="st-red">not yet</span>' : ''}</td></tr>`).join('') + '</tbody>';
    const n = files.filter(f => f.in_db).length;
    $('seed-note').textContent = `${n} of ${files.length} in the database`;
}

async function loadSeeds() {
    try { drawSeeds((await api('/api/stores/seeds')).files); } catch (e) { showToast(esc(e.message), 'danger'); }
}

async function uploadSeeds() {
    const fs = [...($('seed-file').files || [])];
    if (!fs.length) return showToast('Choose the seed files (.json)', 'danger');
    setBusy($('seed-save'), true, 'Uploading…');
    try {
        const d = await apiJson('/api/stores/seeds', 'POST', { files: await Promise.all(fs.map(readSeed)) });
        drawSeeds(d.files);
        const pc = d.uploaded.filter(u => u.folder_wins).map(u => u.name);
        showToast(`Kept and loaded: ${d.uploaded.map(u => esc(u.name)).join(', ')}` + (pc.length ? `. On this PC the folder copy of ${esc(pc.join(', '))} is still the one used.` : ''), 'success', 8000);
        $('seed-file').value = '';
        await Promise.all([loadStockMap(), loadMeta()]);
        loadData();
    } catch (e) { showToast(esc(e.message), 'danger', 9000); } finally { setBusy($('seed-save'), false); }
}

async function saveRm(name, v) {
    try { await apiJson('/api/stores/rm', 'PUT', { name, std_len: v }); showToast(`${esc(name)}: ${v} mm`, 'success'); } catch (e) { showToast(esc(e.message), 'danger'); }
}

async function saveSafety() {
    try { await apiJson('/api/stores/settings', 'PUT', { safety_pct: $('safety').value }); showToast(`Safety stock ${esc($('safety').value)}% saved (Stores and Production)`, 'success'); } catch (e) { showToast(esc(e.message), 'danger'); }
}

async function saveAllowance() {
    try { await apiJson('/api/stores/settings', 'PUT', { allowance_pct: $('allow').value }); showToast('Allowance saved', 'success'); } catch (e) { showToast(esc(e.message), 'danger'); }
}

async function loadOpening(save) {
    const f = await readFile($('op-file'));
    if (!f) return showToast('Choose the opening stock Excel', 'danger');
    let d;
    try { d = await apiJson('/api/stores/load/opening', 'POST', { ...f, mdate: $('op-date').value, save }); } catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    $('op-save').disabled = d.saved;
    $('op-check').innerHTML = `<p class="hint">${d.lines} parts, ${r0(d.nos)} Nos in all, as on ${dmy(d.date)}.${d.replaces ? ` Replaces the ${d.replaces} opening lines loaded before.` : ''}
        ${d.saved ? ' <b>Loaded.</b>' : ' Press Load opening stock.'}</p>`;
    if (d.saved) { await Promise.all([loadStockMap(), loadMeta()]); loadData(); }
}

async function loadBom(save) {
    const fs = (await Promise.all([readFile($('bom-file')), readFile($('cp-file'))])).filter(Boolean);
    if (!fs.length) return showToast('Choose the BOM file and / or the child-parts sheet', 'danger');
    $('bom-check').innerHTML = '<p class="hint">Reading the file(s)…</p>';
    let d;
    try { d = await apiJson('/api/stores/load/bom', 'POST', { files: fs, save }); } catch (e) { $('bom-check').innerHTML = ''; return showToast(esc(e.message), 'danger', 8000); }
    $('bom-save').disabled = d.saved;
    $('bom-check').innerHTML = `<p class="hint"><b>${d.main_parts} main parts</b> (${d.from_sheet} from the child-parts sheet), ${d.lines} lines: ${d.child_lines} child parts,
        ${d.own_lines} own pipe sections, ${d.bought_lines} bought out. ${d.needs_input} lines need a kg or length.${d.saved ? ' <b>Loaded.</b>' : ' Press Load BOM.'}</p>`;
    if (d.saved) { loadMeta(); loadData(); }
}

async function loadCutting(save) {
    const f = await readFile($('cut-file'));
    if (!f) return showToast('Choose CUTTING_DETAILS.xlsx', 'danger');
    let d;
    try { d = await apiJson('/api/stores/load/cutting', 'POST', { ...f, save }); } catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    $('cut-save').disabled = d.saved;
    $('cut-check').innerHTML = `<p class="hint">${d.child_parts} child parts (${d.with_cut_length} with a cutting length); ${d.in_bom} are in the BOM.
        ${d.not_in_bom.length ? `Not matched to the BOM: ${esc(d.not_in_bom.join(', '))}.` : ''} ${d.listed_twice.length ? `Listed twice differently (not used): ${esc(d.listed_twice.join(', '))}.` : ''}
        ${d.saved ? ' <b>Loaded.</b>' : ' Press Load cutting details.'}</p>`;
    if (d.saved) { loadMeta(); loadData(); }
}

// ---------------------------------------------------------------- start
(async function init() {
    resetForm('in'); resetForm('out');
    try { await Promise.all([loadMeta(), loadStockMap()]); } catch (e) { return showToast(e.message, 'danger'); }
    tallyCount();
    requestsCount();
    const h = location.hash.replace('#', '');
    if (VIEWS.includes(h) && h !== 'entry') return switchView(h);
    loadToday();
})();
