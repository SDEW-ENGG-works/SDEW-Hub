// DC page: delivery challans made in the hub, printed like Tally's Delivery Note.
const DC = { meta: null, list: null, cur: null, party: null, lines: [] };
const FIELDS = ['dc_date', 'party', 'address', 'gstin', 'state', 'buyer_order_no', 'buyer_order_date', 'vehicle_no',
    'terms_delivery', 'currency', 'mode_payment', 'reference', 'other_ref', 'dispatch_doc', 'dispatched_through', 'destination',
    'lr_no', 'job_label', 'note'];
// kept as they were on a DC being changed (no longer on the form)
const KEEP = ['pieces', 'packages', 'total_nos', 'total_kgs', 'eway_no'];
const $ = id => document.getElementById(id);
const num = v => { const n = parseFloat(String(v ?? '').replace(/,/g, '')); return isNaN(n) ? null : n; };

function switchView(v) {
    document.querySelectorAll('.view-section').forEach(s => s.classList.toggle('active', s.id === v + '-view'));
    $('nav-list-btn').classList.toggle('active', v === 'list');
    $('nav-form-btn').classList.toggle('active', v === 'form');
    $('nav-items-btn').classList.toggle('active', v === 'items');
    if (v === 'list') { history.replaceState(null, '', '#list'); loadList(); }
    if (v === 'items') { history.replaceState(null, '', '#items'); miLoad(); }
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

// money in the DC's currency: ₹1,53,350.00 or $ 1,540.00
const money = (n, cur) => cur === 'USD' ? '$ ' + (parseFloat(n) || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : rupees(n);
const curNow = () => $('f-currency').value || 'INR';
const H = { range: 'all', status: 'live', tick: new Set() };
const isoDay = d => new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
function rangeDates(r) {
    const t = new Date(), today = isoDay(t);
    if (r === 'today') return [today, today];
    if (r === 'week') { const m = new Date(t); m.setDate(t.getDate() - ((t.getDay() + 6) % 7)); return [isoDay(m), today]; }
    if (r === 'month') return [today.slice(0, 8) + '01', today];
    if (r === 'last') { const f = new Date(t.getFullYear(), t.getMonth() - 1, 1), l = new Date(t.getFullYear(), t.getMonth(), 0); return [isoDay(f), isoDay(l)]; }
    return ['', ''];
}

async function loadList() {
    try { DC.list = await api('/api/dc/list?q=' + encodeURIComponent($('dc-q').value.trim())); }
    catch (e) { return showToast(e.message, 'danger'); }
    renderList();
}

function renderList() {
    if (!DC.list) return;
    const s = DC.list.summary;
    if (H.range !== 'custom') { const [f, t] = rangeDates(H.range); $('dc-from').value = f; $('dc-to').value = t; }
    const from = $('dc-from').value, to = $('dc-to').value;
    const chip = (grp, k, label) => `<button class="dc-chip ${H[grp] === k ? 'on' : ''}" onclick="H.${grp}='${k}';renderList()">${label}</button>`;
    $('dc-range').innerHTML = [['all', 'All'], ['today', 'Today'], ['week', 'This week'], ['month', 'This month'], ['last', 'Last month']]
        .map(([k, l]) => chip('range', k, l)).join('');
    $('dc-status').innerHTML = [['live', 'Saved'], ['cancelled', 'Cancelled'], ['any', 'Both']].map(([k, l]) => chip('status', k, l)).join('');
    const inDates = d => (!from || d >= from) && (!to || d <= to);
    const hub = DC.list.hub.filter(d => inDates(d.dc_date) && (H.status === 'any' || (H.status === 'live') === (d.status !== 'cancelled')));
    const live = DC.list.hub.filter(d => d.status !== 'cancelled');
    $('hist-n').textContent = live.length;
    const shown = hub.filter(d => d.status !== 'cancelled');
    const amt = shown.filter(d => d.currency !== 'USD').reduce((a, d) => a + (d.amount || 0), 0);
    const usdAmt = shown.filter(d => d.currency === 'USD').reduce((a, d) => a + (d.amount || 0), 0);
    $('dc-stats').innerHTML = [
        ['Next DC number', s.next_no],
        ['DCs shown', hub.length],
        ['Value shown', rupees(amt) + (usdAmt ? ' + ' + money(usdAmt, 'USD') : '')],
        ['Last DC in Tally', s.last_tally_no || '-']].map(([k, v]) => `<div class="dc-stat"><small>${k}</small><b>${esc(v)}</b></div>`).join('');
    const items = ls => ls.map(l => `<div>${esc(l.item)} <b>${qty(l.qty)} ${esc(l.unit || '')}</b>${l.rate != null ? ` <span class="hint">@ ${l.rate}</span>` : ''}</div>`).join('');
    // DCs that still have to go to Tally (not sent, changed here, failed, or cancelled here but still live in Tally)
    const needs = d => d.status === 'cancelled' ? ['sent', 'changed'].includes(d.tally_status) : d.tally_status !== 'sent';
    const due = hub.filter(needs);
    [...H.tick].forEach(id => { if (!due.some(d => d.id === id)) H.tick.delete(id); });
    $('dc-tbar').innerHTML = due.length
        ? `<span class="dc-b warn">${due.length} DC${due.length > 1 ? 's' : ''} not in Tally</span>
           <button class="btn btn-sm btn-primary" id="btn-send-ticked" onclick="sendTicked()" ${H.tick.size ? '' : 'disabled'}>Send ticked to Tally${H.tick.size ? ` (${H.tick.size})` : ''}</button>
           <button class="btn btn-sm btn-outline" onclick="H.tick=new Set(DC.dueIds);renderList()">Tick all not sent</button>
           <span class="hint">Tick DCs below, or press Send to Tally on a row. Tally must be open with the Tally bridge running.</span>`
        : (hub.length ? '<span class="dc-b tally">All DCs shown are in Tally</span>' : '');
    DC.dueIds = due.map(d => d.id);
    $('hub-table').innerHTML = `<thead><tr><th style="width:28px">${due.length ? `<input type="checkbox" title="Tick all not sent" ${due.every(d => H.tick.has(d.id)) ? 'checked' : ''} onchange="H.tick=this.checked?new Set(DC.dueIds):new Set();renderList()">` : ''}</th><th>DC No</th><th>Date</th><th>Party</th><th>Vehicle</th><th>Items</th><th class="r">Qty</th><th class="r">Amount</th>
        <th>Made by</th><th>Tally</th><th></th></tr></thead><tbody>` + (hub.map(d => `<tr class="click ${d.status === 'cancelled' ? 'cx' : ''}" onclick="openDc(${d.id})">
        <td onclick="event.stopPropagation()">${needs(d) ? `<input type="checkbox" ${H.tick.has(d.id) ? 'checked' : ''} onchange="tickDc(${d.id},this.checked)">` : ''}</td>
        <td><b>${d.dc_no}</b></td><td style="white-space:nowrap">${dmy(d.dc_date)}</td><td>${esc(d.party)}</td><td>${esc(d.vehicle_no || '')}</td>
        <td class="dc-items">${items(d.lines)}</td><td class="r">${oneUnit(d.lines)}</td><td class="r">${money(d.amount, d.currency)}</td>
        <td class="hint">${esc(d.created_by || '')}<div>${esc(when(d.created_at))}</div></td>
        <td>${d.tally_status === 'sent' || (d.status === 'cancelled' && d.tally_status === 'cancelled') ? '<span class="dc-b tally">In Tally</span>' : d.status === 'cancelled' && !d.tally_status ? '' : `<span class="dc-b warn" title="${esc(d.tally_msg || '')}">${d.tally_status === 'changed' ? 'Changed' : 'Not sent'}</span>`}</td>
        <td class="dc-act" onclick="event.stopPropagation()">${needs(d) ? `<button class="btn btn-sm btn-primary" onclick="sendDcs([${d.id}], this)">Send to Tally</button> ` : ''}${d.status === 'cancelled'
            ? `<span class="dc-b cancelled" title="${esc(d.cancel_reason || '')}">Cancelled</span>`
            : `<button class="btn btn-sm btn-outline" onclick="previewDc(${d.id})">Preview</button>
               <button class="btn btn-sm btn-outline" onclick="printDc(${d.id})">Print</button>`}
            <button class="btn btn-sm btn-danger-text" onclick="openDc(${d.id}).then(deleteDc)">Delete</button></td></tr>`).join('')
        || `<tr><td colspan="11" class="muted-cell">${DC.list.hub.length ? 'No DC in these dates.' : 'No DC made in the hub yet - make one on New DC.'}</td></tr>`) + '</tbody>';
    $('hub-foot').textContent = hub.length ? `${hub.length} DC${hub.length > 1 ? 's' : ''}${from || to ? ` from ${from ? dmy(from) : 'the start'} to ${to ? dmy(to) : 'today'}` : ''}` : '';
    $('tally-when').textContent = s.tally.pulled ? 'Pulled ' + when(s.tally.pulled) : '';
    const tally = DC.list.tally.filter(d => inDates(d.vdate));
    $('tally-table').innerHTML = `<thead><tr><th>DC No</th><th>Date</th><th>Party</th><th>Items</th><th class="r">Qty</th><th class="r">Amount</th><th></th></tr></thead><tbody>`
        + (tally.map(d => `<tr class="${d.cancelled ? 'cx' : ''}">
        <td><b>${esc(d.vno)}</b>${d.from_hub ? ' <span class="dc-b tally" title="Made in the hub and sent to Tally">hub</span>' : ''}</td><td>${dmy(d.vdate)}</td><td>${esc(d.party)}</td><td class="dc-items">${items(d.lines)}</td>
        <td class="r">${oneUnit(d.lines)}</td><td class="r">${rupees(d.amount)}</td>
        <td><button class="btn btn-sm btn-outline" title="Make a new DC with the same party and items" onclick="copyTally('${esc(d.vkey)}')">Copy to new</button></td></tr>`).join('')
        || '<tr><td colspan="7" class="muted-cell">No Tally DC in these dates.</td></tr>') + '</tbody>';
}

// ---------------------------------------------------------------- form
function fill(d) {
    FIELDS.forEach(k => { const el = $('f-' + k); if (el) el.value = d[k] ?? ''; });
    if (!$('f-currency').value) $('f-currency').value = 'INR';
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
    tallyBadge(null);
    $('f-no').value = DC.meta.next_no + ' (given when saved)';
    ['btn-print', 'btn-cancel-dc', 'btn-delete-dc'].forEach(b => $(b).style.display = 'none');
    $('btn-save').style.display = ''; $('btn-save').textContent = 'Save DC'; $('btn-preview').style.display = '';
    fill(Object.assign({ dc_date: DC.meta.today, state: 'Tamil Nadu', job_label: DC.meta.job_label, currency: 'INR' }, prefill || {}));
    if (prefill && prefill.party) await partyPicked(true);
    switchView('form');
    history.replaceState(null, '', '#');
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
    tallyBadge(d);
    const live = d.status !== 'cancelled';
    $('btn-print').style.display = live ? '' : 'none';
    $('btn-cancel-dc').style.display = live ? '' : 'none';
    $('btn-delete-dc').style.display = '';
    $('btn-preview').style.display = live ? '' : 'none';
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
    if (keep !== true && !p.address && !$('f-address').value && DC.toasted !== name) (DC.toasted = name, showToast('New address for this party: type it once, it is kept for the next DC.', 'info'));
}

function renderLines() {
    const units = (DC.meta ? DC.meta.units : []).map(u => `<option value="${u}">`).join('');
    $('lines-table').innerHTML = `<thead><tr><th style="width:3%">#</th><th>Description of goods</th><th style="width:9%">HSN/SAC</th>
        <th style="width:11%">Quantity</th><th style="width:8%">Unit</th><th style="width:10%">Rate</th><th style="width:12%" class="r">Amount</th><th style="width:3%"></th></tr></thead>
        <tbody>${DC.lines.map((l, i) => `<tr>
        <td>${i + 1}</td>
        <td><input value="${esc(l.item)}" autocomplete="off" oninput="DC.lines[${i}].item=this.value;itemSearch(${i},this)" onfocus="itemSearch(${i},this)" onkeydown="sugKey(event,${i})" onblur="setTimeout(hideSug,200)">
            <div class="lbl-note" style="margin-top:.3rem">Second line, printed under the item (optional)</div>
            <input class="descr" value="${esc(l.descr || '')}" onchange="setLine(${i},'descr',this.value)"></td>
        <td><input value="${esc(l.hsn || '')}" onchange="setLine(${i},'hsn',this.value)"></td>
        <td><input class="num" value="${l.qty ?? ''}" inputmode="decimal" oninput="setLine(${i},'qty',this.value)"></td>
        <td><input value="${esc(l.unit || '')}" list="unit-list" oninput="this.value=this.value.toUpperCase()" onchange="setLine(${i},'unit',this.value)"></td>
        <td><input class="num" value="${l.rate ?? ''}" inputmode="decimal" oninput="setLine(${i},'rate',this.value)"></td>
        <td class="amt" id="amt-${i}">${l.amount != null ? money(l.amount, curNow()) : ''}</td>
        <td><button class="btn-icon" title="Remove" onclick="DC.lines.splice(${i},1);if(!DC.lines.length)DC.lines.push(blank());renderLines()">✕</button></td>
        </tr>`).join('')}</tbody><datalist id="unit-list">${units}</datalist>`;
    totals();
}

function setLine(i, k, v) {
    const l = DC.lines[i];
    l[k] = v;
    const q = num(l.qty), r = num(l.rate);
    l.amount = q != null && r != null ? Math.round(q * r * 100) / 100 : null;
    const td = $('amt-' + i); if (td) td.textContent = l.amount != null ? money(l.amount, curNow()) : '';
    totals();
}

// ---------------------------------------------------------------- item search: every word typed, any order
const SUG = { i: -1, list: [], at: 0, seq: 0 };
async function itemSearch(i, el) {
    const q = el.value.trim(), seq = ++SUG.seq;
    if (q.length < 2) return hideSug();
    let r;
    try { r = await api(`/api/dc/items?q=${encodeURIComponent(q)}&party=${encodeURIComponent($('f-party').value.trim())}`); } catch (e) { return; }
    if (seq !== SUG.seq) return;
    SUG.i = i; SUG.list = r.items; SUG.at = 0;
    const box = $('item-sug'), rc = el.getBoundingClientRect(), card = box.parentElement.getBoundingClientRect();
    box.style.left = (rc.left - card.left) + 'px'; box.style.top = (rc.bottom - card.top + 2) + 'px'; box.style.width = Math.max(rc.width, 420) + 'px';
    const words = q.toUpperCase().split(/\s+/).filter(Boolean);
    const mark = t => esc(t).replace(new RegExp('(' + words.map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'gi'), '<b>$1</b>');
    box.innerHTML = SUG.list.length ? SUG.list.map((x, k) => `<div class="sg ${k === 0 ? 'on' : ''}" onmousedown="pickItem(${k})">
        <span>${mark(x.item)}</span><small>${x.mine ? '<em>this party</em> · ' : ''}${esc(x.unit || '')}${x.rate != null ? ' @ ' + x.rate : ''}</small></div>`).join('')
        : '<div class="sg none">No item with these words on any DC - it is kept as typed.</div>';
    box.style.display = 'block';
}
function hideSug() { $('item-sug').style.display = 'none'; SUG.i = -1; }
function pickItem(k) {
    const x = SUG.list[k], l = DC.lines[SUG.i];
    if (!x || !l) return;
    l.item = x.item;
    if (x.unit) l.unit = x.unit;
    if (x.rate != null) l.rate = x.rate;
    if (x.hsn) l.hsn = x.hsn;
    if (!l.descr && x.descr) l.descr = x.descr;
    const q = num(l.qty), r = num(l.rate);
    l.amount = q != null && r != null ? Math.round(q * r * 100) / 100 : null;
    const i = SUG.i;
    hideSug(); renderLines();
    const row = $('lines-table').querySelectorAll('tbody tr')[i];
    if (row) row.querySelectorAll('input.num')[0].focus();
}
function sugKey(e, i) {
    if ($('item-sug').style.display !== 'block' || SUG.i !== i || !SUG.list.length) return;
    const n = SUG.list.length;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        SUG.at = (SUG.at + (e.key === 'ArrowDown' ? 1 : n - 1)) % n;
        $('item-sug').querySelectorAll('.sg').forEach((d, k) => d.classList.toggle('on', k === SUG.at));
    } else if (e.key === 'Enter') { e.preventDefault(); pickItem(SUG.at); }
    else if (e.key === 'Escape') hideSug();
}

function totals() {
    const amt = DC.lines.reduce((a, l) => a + (l.amount || 0), 0);
    const us = [...new Set(DC.lines.filter(l => l.item).map(l => l.unit))];
    const q = DC.lines.reduce((a, l) => a + (num(l.qty) || 0), 0);
    $('dc-total').innerHTML = `${us.length === 1 && us[0] ? `<span>Total quantity <b>${qty(q)} ${esc(us[0])}</b></span>` : ''}
        <span>Total <b>${money(amt, curNow())}</b></span>`;
    $('dc-warn').textContent = '';
}

function body() {
    const b = {};
    FIELDS.forEach(k => { const el = $('f-' + k); if (el) b[k] = el.value.trim(); });
    if (DC.cur) KEEP.forEach(k => { b[k] = DC.cur[k] || ''; });
    b.lines = DC.lines.filter(l => String(l.item || '').trim());
    return b;
}

async function saveDc() {
    const btn = $('btn-save');
    let d;
    if (!DC.cur) {
        // the number: Tally's real last DC + 1 (someone may have typed a DC in Tally just now)
        setBusy(btn, true, 'Reading Tally...');
        try { await pullLastNo(); }
        catch (e) {
            setBusy(btn, false);
            $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Save anyway';
            if (!await confirmBox('Tally could not be read', e.message + ' The DC number comes from the last pull, so check it is not used in Tally. Save anyway?')) return;
        }
    }
    setBusy(btn, true, 'Saving...');
    try {
        d = DC.cur ? await apiJson('/api/dc/notes/' + DC.cur.id, 'PUT', body()) : await apiJson('/api/dc/notes', 'POST', body());
    } catch (e) { setBusy(btn, false); return showToast(e.message, 'danger', 7000); }
    setBusy(btn, false);
    showToast(`DC ${d.dc_no} saved` + (d.warnings.length ? ' - ' + d.warnings[0] : ''), d.warnings.length ? 'warning' : 'success', 6000);
    DC.meta = null; await loadMeta();
    setBusy(btn, true, 'Sending to Tally...');
    await pushDc(d.id);
    setBusy(btn, false);
    await openDc(d.id);
}

// Print: opens the DC and the print box straight away (the tab closes after printing)
function printDc(id) {
    id = id || (DC.cur && DC.cur.id);
    if (id) window.open(`/api/dc/notes/${id}/print?mode=print`, '_blank');
}

// Preview: the DC as a PDF in a new tab (a saved DC, or the form as it is before saving)
async function previewDc(id) {
    if (id) return void window.open(`/api/dc/notes/${id}/print?mode=pdf`, '_blank');
    const btn = $('btn-preview'), w = window.open('', '_blank');
    setBusy(btn, true, 'Preview...');
    try {
        const res = await fetch('/api/dc/preview' + (DC.cur ? '?id=' + DC.cur.id : ''), {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body()) });
        if (!res.ok) throw new Error(((await res.json().catch(() => ({}))).error) || 'Server error ' + res.status);
        const html = await res.text();
        if (w) { w.document.open(); w.document.write(html); w.document.close(); }
    } catch (e) { if (w) w.close(); showToast(e.message, 'danger', 6000); }
    setBusy(btn, false);
}

async function deleteDc() {
    if (!DC.cur) return;
    $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Yes, delete it';
    if (!await confirmBox(`Delete DC ${DC.cur.dc_no}?`, 'It is removed for good, not kept as cancelled. Use Cancel DC instead if it was already sent with the material.')) return;
    if (['sent', 'changed', 'cancelled'].includes(DC.cur.tally_status) && !await pushDc(DC.cur.id, 'Delete')) {
        $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Delete here only';
        if (!await confirmBox(`DC ${DC.cur.dc_no} is still in Tally`, 'It could not be deleted in Tally. Delete it here only (and delete it in Tally yourself)?')) return;
    }
    try { await api('/api/dc/notes/' + DC.cur.id, { method: 'DELETE' }); } catch (e) { return showToast(e.message, 'danger'); }
    showToast(`DC ${DC.cur.dc_no} deleted`, 'success');
    DC.cur = null; DC.meta = null; await loadMeta();
    switchView('list');
}

async function cancelDc() {
    if (!DC.cur) return;
    $('confirm-reason').style.display = ''; $('confirm-yes').textContent = 'Yes, cancel it';
    $('confirm-reason').value = '';
    if (!await confirmBox(`Cancel DC ${DC.cur.dc_no}?`, 'It stays in the list marked cancelled, and its number is not given again.')) return;
    try { await apiJson(`/api/dc/notes/${DC.cur.id}/cancel`, 'POST', { reason: $('confirm-reason').value }); }
    catch (e) { return showToast(e.message, 'danger'); }
    showToast(`DC ${DC.cur.dc_no} cancelled`, 'success');
    if (['sent', 'changed'].includes(DC.cur.tally_status)) await pushDc(DC.cur.id, 'Cancel');
    openDc(DC.cur.id);
}

function copyTally(vkey) {
    const t = DC.list.tally.find(x => x.vkey === vkey);
    if (!t) return;
    newDc({ party: t.party, lines: t.lines.map(l => ({ item: l.item, descr: '', hsn: '998898', qty: l.qty, unit: l.unit, rate: l.rate, amount: l.amount })) });
}

(async function init() {
    try { await loadMeta(); } catch (e) { showToast(e.message, 'danger'); }
    const h = location.hash;
    if (h.startsWith('#dc=')) openDc(+h.slice(4));
    else if (h === '#list') { switchView('list'); }
    else if (h === '#items') { switchView('items'); }
    else newDc();
    if (h !== '#list') api('/api/dc/list').then(d => { DC.list = DC.list || d; $('hist-n').textContent = d.hub.filter(x => x.status !== 'cancelled').length; }).catch(() => {});
})();


// DC history: tick DCs that are not in Tally and send them in one go (one after another)
function tickDc(id, on) { if (on) H.tick.add(id); else H.tick.delete(id); renderList(); }

async function sendTicked() { await sendDcs([...H.tick], $('btn-send-ticked')); }

async function sendDcs(ids, btn) {
    if (!ids.length) return;
    if (btn) setBusy(btn, true, 'Sending...');
    let ok = 0;
    for (const id of ids) {
        if (await pushDc(id, '', true)) { ok++; H.tick.delete(id); }
    }
    if (ids.length > 1) showToast(`${ok} of ${ids.length} DCs sent to Tally`, ok === ids.length ? 'success' : 'danger', 8000);
    if (btn) setBusy(btn, false);
    await loadList();
}
