// DC page: delivery challans made in the hub, printed like Tally's Delivery Note.
const DC = { meta: null, list: null, cur: null, party: null, lines: [] };
const FIELDS = ['dc_date', 'party', 'address', 'gstin', 'state', 'buyer_order_no', 'buyer_order_date', 'vehicle_no',
    'terms_delivery', 'mode_payment', 'reference', 'other_ref', 'dispatch_doc', 'dispatched_through', 'destination',
    'lr_no', 'pieces', 'packages', 'total_nos', 'total_kgs', 'job_label', 'eway_no', 'note'];
const $ = id => document.getElementById(id);
const num = v => { const n = parseFloat(String(v ?? '').replace(/,/g, '')); return isNaN(n) ? null : n; };

function switchView(v) {
    document.querySelectorAll('.view-section').forEach(s => s.classList.toggle('active', s.id === v + '-view'));
    $('nav-list-btn').classList.toggle('active', v === 'list');
    $('nav-form-btn').classList.toggle('active', v === 'form');
    if (v === 'list') { history.replaceState(null, '', '#'); loadList(); }
}

async function loadMeta() {
    DC.meta = await api('/api/dc/meta');
    $('party-list').innerHTML = DC.meta.parties.map(p => `<option value="${esc(p.name)}">${p.dcs ? p.dcs + ' DCs' : ''}</option>`).join('');
    $('state-list').innerHTML = DC.meta.states.map(s => `<option value="${esc(s)}">`).join('');
}

// total quantity only when every line has the same unit (6,000 NO + 1,205 KGS is not 7,205 of anything)
function oneUnit(ls) {
    const us = [...new Set(ls.map(l => l.unit || ''))];
    return us.length === 1 ? `${qty(ls.reduce((a, l) => a + (l.qty || 0), 0))} ${esc(us[0])}` : '';
}

async function loadList() {
    try { DC.list = await api('/api/dc/list?q=' + encodeURIComponent($('dc-q').value.trim())); }
    catch (e) { return showToast(e.message, 'danger'); }
    const s = DC.list.summary;
    $('dc-stats').innerHTML = [
        ['Next DC number', s.next_no],
        ['Last DC in Tally', s.last_tally_no || '-'],
        ['Made in the hub', s.hub.n || 0],
        ['Pulled from Tally', s.tally.n || 0]].map(([k, v]) => `<div class="dc-stat"><small>${k}</small><b>${esc(v)}</b></div>`).join('');
    $('tally-when').textContent = s.tally.pulled ? 'Pulled ' + when(s.tally.pulled) : '';
    const items = ls => ls.map(l => `${esc(l.item)} <b>${qty(l.qty)} ${esc(l.unit || '')}</b>`).join(' · ');
    const head = `<thead><tr><th>DC No</th><th>Date</th><th>Party</th><th>Items</th><th class="r">Qty</th><th class="r">Amount</th><th></th></tr></thead>`;
    $('hub-table').innerHTML = head + '<tbody>' + (DC.list.hub.map(d => `<tr class="click ${d.status === 'cancelled' ? 'cx' : ''}" onclick="openDc(${d.id})">
        <td><b>${d.dc_no}</b></td><td>${dmy(d.dc_date)}</td><td>${esc(d.party)}${d.vehicle_no ? `<div class="hint">${esc(d.vehicle_no)}</div>` : ''}</td>
        <td class="dc-items">${items(d.lines)}</td><td class="r">${oneUnit(d.lines)}</td><td class="r">${rupees(d.amount)}</td>
        <td><span class="dc-b ${d.status}">${d.status === 'cancelled' ? 'Cancelled' : 'Saved'}</span>
            ${d.status !== 'cancelled' ? `<button class="btn btn-sm btn-outline" onclick="event.stopPropagation();printDc(${d.id})">Print</button>` : ''}
            ${d.warnings.length ? `<div class="hint" style="color:#b45309">${esc(d.warnings[0])}</div>` : ''}</td></tr>`).join('')
        || '<tr><td colspan="7" class="muted-cell">No DC made in the hub yet - press + New DC.</td></tr>') + '</tbody>';
    $('tally-table').innerHTML = head + '<tbody>' + (DC.list.tally.map(d => `<tr class="${d.cancelled ? 'cx' : ''}">
        <td><b>${esc(d.vno)}</b></td><td>${dmy(d.vdate)}</td><td>${esc(d.party)}</td><td class="dc-items">${items(d.lines)}</td>
        <td class="r">${oneUnit(d.lines)}</td><td class="r">${rupees(d.amount)}</td>
        <td><button class="btn btn-sm btn-outline" title="Make a new DC with the same party and items" onclick="copyTally('${esc(d.vkey)}')">Copy to new</button></td></tr>`).join('')
        || '<tr><td colspan="7" class="muted-cell">No Tally DCs pulled yet.</td></tr>') + '</tbody>';
}

// ---------------------------------------------------------------- form
function fill(d) {
    FIELDS.forEach(k => { const el = $('f-' + k); if (el) el.value = d[k] ?? ''; });
    DC.lines = (d.lines || []).map(l => ({ ...l }));
    if (!DC.lines.length) DC.lines.push(blank());
    renderLines();
}
function addLine() { DC.lines.push(blank()); renderLines(); }
const blank = () => ({ item: '', descr: '', hsn: DC.meta ? DC.meta.hsn : '998898', qty: '', unit: '', rate: '', amount: null });

async function newDc(prefill) {
    if (!DC.meta) await loadMeta();
    DC.cur = null; DC.party = null;
    $('form-title').textContent = 'New DC';
    $('f-no').value = DC.meta.next_no + ' (given when saved)';
    ['btn-print', 'btn-cancel-dc'].forEach(b => $(b).style.display = 'none');
    $('btn-save').style.display = ''; $('btn-save').textContent = 'Save DC';
    fill(Object.assign({ dc_date: DC.meta.today, state: 'Tamil Nadu', job_label: DC.meta.job_label }, prefill || {}));
    $('item-list').innerHTML = '';
    if (prefill && prefill.party) await partyPicked(true);
    switchView('form');
    history.replaceState(null, '', '#new');
}

async function openDc(id) {
    if (!DC.meta) await loadMeta();
    let d;
    try { d = await api('/api/dc/notes/' + id); } catch (e) { return showToast(e.message, 'danger'); }
    DC.cur = d;
    $('form-title').textContent = `DC ${d.dc_no}` + (d.status === 'cancelled' ? ' (cancelled)' : '');
    $('form-desc').textContent = d.status === 'cancelled' ? `Cancelled${d.cancel_reason ? ': ' + d.cancel_reason : ''}. Kept for the record; the number is not used again.`
        : `Made by ${d.created_by || '-'} ${when(d.created_at)}${d.updated_at ? ', changed ' + when(d.updated_at) : ''}. Change anything and press Save.`;
    $('f-no').value = d.dc_no;
    fill(d);
    const live = d.status !== 'cancelled';
    $('btn-print').style.display = live ? '' : 'none';
    $('btn-cancel-dc').style.display = live ? '' : 'none';
    $('btn-save').style.display = live ? '' : 'none';
    $('btn-save').textContent = 'Save changes';
    await partyPicked(true);
    switchView('form');
    history.replaceState(null, '', '#dc=' + id);
}

async function partyPicked(keep) {
    const name = $('f-party').value.trim();
    if (!name) return;
    try { DC.party = await api('/api/dc/party?name=' + encodeURIComponent(name)); } catch (e) { return; }
    const p = DC.party;
    if (keep !== true || !$('f-address').value) $('f-address').value = p.address || $('f-address').value;
    if (keep !== true || !$('f-gstin').value) $('f-gstin').value = p.gstin || $('f-gstin').value;
    if (keep !== true) $('f-state').value = p.state || 'Tamil Nadu';
    if (keep !== true && !$('f-vehicle_no').value && p.last.vehicle_no) $('f-vehicle_no').value = p.last.vehicle_no;
    $('item-list').innerHTML = p.items.map(i => `<option value="${esc(i.item)}">${esc(i.unit)} @ ${i.rate ?? ''}</option>`).join('');
    if (keep !== true && !p.address && !$('f-address').value && DC.toasted !== name) (DC.toasted = name, showToast('New address for this party: type it once, it is kept for the next DC.', 'info'));
}

function renderLines() {
    const units = (DC.meta ? DC.meta.units : []).map(u => `<option value="${u}">`).join('');
    $('lines-table').innerHTML = `<thead><tr><th style="width:3%">#</th><th>Description of goods</th><th style="width:9%">HSN/SAC</th>
        <th style="width:11%">Quantity</th><th style="width:8%">Unit</th><th style="width:10%">Rate</th><th style="width:12%" class="r">Amount</th><th style="width:3%"></th></tr></thead>
        <tbody>${DC.lines.map((l, i) => `<tr>
        <td>${i + 1}</td>
        <td><input value="${esc(l.item)}" list="item-list" placeholder="EN3B 40 MM BLACK BAR" onchange="setLine(${i},'item',this.value,true)">
            <input class="descr" value="${esc(l.descr || '')}" placeholder="Second line (optional): Each Bar 3 Mtrs" onchange="setLine(${i},'descr',this.value)"></td>
        <td><input value="${esc(l.hsn || '')}" onchange="setLine(${i},'hsn',this.value)"></td>
        <td><input class="num" value="${l.qty ?? ''}" inputmode="decimal" oninput="setLine(${i},'qty',this.value)"></td>
        <td><input value="${esc(l.unit || '')}" list="unit-list" oninput="this.value=this.value.toUpperCase()" onchange="setLine(${i},'unit',this.value)"></td>
        <td><input class="num" value="${l.rate ?? ''}" inputmode="decimal" oninput="setLine(${i},'rate',this.value)"></td>
        <td class="amt" id="amt-${i}">${l.amount != null ? inr(l.amount) : ''}</td>
        <td><button class="btn-icon" title="Remove" onclick="DC.lines.splice(${i},1);if(!DC.lines.length)DC.lines.push(blank());renderLines()">✕</button></td>
        </tr>`).join('')}</tbody><datalist id="unit-list">${units}</datalist>`;
    totals();
}

function setLine(i, k, v, fromItem) {
    const l = DC.lines[i];
    l[k] = v;
    if (fromItem && DC.party) {
        const it = DC.party.items.find(x => x.item === v);
        if (it) { if (!l.unit) l.unit = it.unit; if (l.rate === '' || l.rate == null) l.rate = it.rate; if (!l.descr && it.descr) l.descr = it.descr; return renderLines(); }
    }
    const q = num(l.qty), r = num(l.rate);
    l.amount = q != null && r != null ? Math.round(q * r * 100) / 100 : null;
    const td = $('amt-' + i); if (td) td.textContent = l.amount != null ? inr(l.amount) : '';
    totals();
}

function totals() {
    const amt = DC.lines.reduce((a, l) => a + (l.amount || 0), 0);
    const us = [...new Set(DC.lines.filter(l => l.item).map(l => l.unit))];
    const q = DC.lines.reduce((a, l) => a + (num(l.qty) || 0), 0);
    $('dc-total').innerHTML = `${us.length === 1 && us[0] ? `<span>Total quantity <b>${qty(q)} ${esc(us[0])}</b></span>` : ''}
        <span>Total <b>${rupees(amt)}</b></span>`;
    const w = [];
    if (amt > (DC.meta ? DC.meta.eway_limit : 50000) && !$('f-eway_no').value.trim())
        w.push(`Value ${rupees(amt)} is above ₹50,000: an e-way bill is needed for the vehicle. Put its number in E-Way Bill No.`);
    $('dc-warn').textContent = w.join(' ');
}

function body() {
    const b = {};
    FIELDS.forEach(k => { const el = $('f-' + k); if (el) b[k] = el.value.trim(); });
    b.lines = DC.lines.filter(l => String(l.item || '').trim());
    return b;
}

async function saveDc() {
    const btn = $('btn-save');
    setBusy(btn, true, 'Saving...');
    let d;
    try {
        d = DC.cur ? await apiJson('/api/dc/notes/' + DC.cur.id, 'PUT', body()) : await apiJson('/api/dc/notes', 'POST', body());
    } catch (e) { setBusy(btn, false); return showToast(e.message, 'danger', 7000); }
    setBusy(btn, false);
    showToast(`DC ${d.dc_no} saved` + (d.warnings.length ? ' - ' + d.warnings[0] : ''), d.warnings.length ? 'warning' : 'success', 6000);
    DC.meta = null; await loadMeta();
    await openDc(d.id);
}

function printDc(id) {
    id = id || (DC.cur && DC.cur.id);
    if (id) window.open('/api/dc/notes/' + id + '/print', '_blank');
}

async function cancelDc() {
    if (!DC.cur) return;
    $('confirm-reason').value = '';
    if (!await confirmBox(`Cancel DC ${DC.cur.dc_no}?`, 'It stays in the list marked cancelled, and its number is not given again.')) return;
    try { await apiJson(`/api/dc/notes/${DC.cur.id}/cancel`, 'POST', { reason: $('confirm-reason').value }); }
    catch (e) { return showToast(e.message, 'danger'); }
    showToast(`DC ${DC.cur.dc_no} cancelled`, 'success');
    openDc(DC.cur.id);
}

function copyTally(vkey) {
    const t = DC.list.tally.find(x => x.vkey === vkey);
    if (!t) return;
    newDc({ party: t.party, lines: t.lines.map(l => ({ item: l.item, descr: '', hsn: '998898', qty: l.qty, unit: l.unit, rate: l.rate, amount: l.amount })) });
}

document.addEventListener('input', e => { if (e.target.id === 'f-eway_no') totals(); });
(async function init() {
    try { await loadMeta(); } catch (e) { showToast(e.message, 'danger'); }
    const h = location.hash;
    if (h.startsWith('#dc=')) openDc(+h.slice(4));
    else if (h === '#new' || h === '#form') newDc();
    else loadList();
})();
