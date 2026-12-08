// Shirdi Sai page: its DCs to SDEW (step 1) and the tax invoice for each 10 days (step 2).
const S = { meta: null, cur: null, lines: [], dcs: [], filter: 'all', parts: [] };
const $ = id => document.getElementById(id);
const num = v => { const n = parseFloat(String(v ?? '').replace(/,/g, '')); return isNaN(n) ? null : n; };
const r2 = n => Math.round((n + Number.EPSILON) * 100) / 100;
const dd = iso => iso ? `${iso.slice(8, 10)}-${iso.slice(5, 7)}-${iso.slice(0, 4)}` : '';
const VIEWS = ['form', 'dcs', 'inv', 'parts'];

function switchView(v) {
    document.querySelectorAll('.view-section').forEach(s => s.classList.toggle('active', s.id === v + '-view'));
    VIEWS.forEach(k => $('nav-' + k + '-btn').classList.toggle('active', k === v));
    if (v !== 'form') history.replaceState(null, '', '#' + v);
    if (v === 'dcs') loadDcs();
    if (v === 'inv') loadInvoices();
    if (v === 'parts') loadParts();
}

async function loadMeta() {
    S.meta = await api('/api/ssew/meta');
    steps();
}

// the two steps at the top: next DC number, and the periods waiting for an invoice
function steps() {
    const m = S.meta, due = m.periods.filter(p => p.due);
    $('due-n').style.display = due.length ? '' : 'none';
    $('due-n').textContent = due.length;
    $('dc-n').textContent = m.periods.reduce((a, x) => a + x.dcs.length, 0);
    const p = m.periods;
    $('ss-steps').innerHTML = `<div class="st"><small>Step 1 · next DC</small><b>${esc(m.next_dc)}</b> <span class="hint">FY ${esc(m.fy)}</span></div>
        <div class="st ${due.length ? 'due' : ''}" onclick="switchView('inv')"><small>Step 2 · invoice every 10 days · next ${esc(m.next_inv)}</small>${p.length
            ? p.map(x => `<b>${esc(x.label)}</b>: ${x.dcs.length} DC${x.dcs.length > 1 ? 's' : ''} to bill${x.due ? ' <b style="color:#b45309">· due</b>' : ''}`).join('<br>')
            : 'Every DC is billed.'}</div>`;
}

// ---------------------------------------------------------------- DC form
const blank = () => ({ part: '', descr: '', hsn: S.meta ? S.meta.hsn : '7306', qty: '', rate: '', value: null });
function addLine() { S.lines.push(blank()); renderLines(); }

async function newDc() {
    if (!S.meta) await loadMeta();
    S.cur = null;
    $('form-title').textContent = 'New DC';
    $('form-desc').textContent = 'Step 1: a DC for each lot sent to Sri Durga Engineering Works. Type the part number or any words of it: the description and rate come in by themselves.';
    $('f-no').value = S.meta.next_dc + ' (given when saved)';
    $('f-dc_date').value = S.meta.today; $('f-vehicle_no').value = ''; $('f-note').value = '';
    S.lines = [blank()];
    buttons(true, false);
    renderLines(); showPeriod();
    switchView('form');
    history.replaceState(null, '', '#');
}

function buttons(live, saved, billed) {
    $('btn-print').style.display = saved && live ? '' : 'none';
    $('btn-cancel').style.display = saved && live && !billed ? '' : 'none';
    $('btn-delete').style.display = saved && !billed ? '' : 'none';
    $('btn-save').style.display = live && !billed ? '' : 'none';
    $('btn-save').textContent = saved ? 'Save changes' : 'Save DC';
    $('btn-preview').style.display = live ? '' : 'none';
    document.querySelectorAll('#form-view input').forEach(i => { if (i.id !== 'f-no') i.disabled = !live || !!billed; });
}

async function openDc(id) {
    if (!S.meta) await loadMeta();
    let d;
    try { d = await api('/api/ssew/dcs/' + id); } catch (e) { return showToast(e.message, 'danger'); }
    S.cur = d;
    const billed = !!d.invoice_id, live = d.status !== 'cancelled';
    $('form-title').textContent = `DC ${d.no}` + (live ? '' : ' (cancelled)');
    $('form-desc').innerHTML = !live ? `Cancelled${d.cancel_reason ? ': ' + esc(d.cancel_reason) : ''}. Kept for the record.`
        : billed ? `On invoice <b>${esc(String(d.inv_no).padStart(5, '0'))}</b>. To change this DC, delete that invoice first (Invoices), then make it again.`
        : `Made by ${esc(d.created_by || '-')} ${esc(when(d.created_at))}. Not billed yet: change anything and press Save.`;
    $('f-no').value = d.no;
    $('f-dc_date').value = d.dc_date; $('f-vehicle_no').value = d.vehicle_no || ''; $('f-note').value = d.note || '';
    S.lines = d.lines.map(l => ({ ...l }));
    buttons(live, true, billed);
    renderLines(); showPeriod();
    if (billed || !live) document.querySelectorAll('#lines-table input, #lines-table button').forEach(i => i.disabled = true);
    switchView('form');
    history.replaceState(null, '', '#dc=' + id);
}

function showPeriod() {
    const v = $('f-dc_date').value;
    if (!v) return void ($('f-period').textContent = '');
    const d = +v.slice(8, 10), y = +v.slice(0, 4), m = +v.slice(5, 7), last = new Date(y, m, 0).getDate();
    const [a, b] = d <= 10 ? [1, 10] : d <= 20 ? [11, 20] : [21, last];
    const mon = new Date(y, m - 1, 1).toLocaleString('en-GB', { month: 'short' });
    $('f-period').textContent = `Billed on the invoice for ${a} - ${b} ${mon} ${y} (made on ${b}-${String(m).padStart(2, '0')}-${y}).`;
}

function renderLines() {
    $('lines-table').innerHTML = `<thead><tr><th style="width:3%">#</th><th style="width:22%">Part No.</th><th>Description</th><th style="width:7%">HSN</th>
        <th style="width:10%">Qty (Nos)</th><th style="width:10%">Rate</th><th style="width:12%" class="r">Value</th><th style="width:3%"></th></tr></thead>
        <tbody>${S.lines.map((l, i) => `<tr>
        <td>${i + 1}</td>
        <td><input value="${esc(l.part)}" autocomplete="off" oninput="S.lines[${i}].part=this.value;partSearch(${i},this)" onfocus="partSearch(${i},this)" onkeydown="sugKey(event,${i})" onblur="setTimeout(hideSug,200)"></td>
        <td><input value="${esc(l.descr || '')}" onchange="setLine(${i},'descr',this.value)"></td>
        <td><input value="${esc(l.hsn || '')}" onchange="setLine(${i},'hsn',this.value)"></td>
        <td><input class="num" value="${l.qty ?? ''}" inputmode="decimal" oninput="setLine(${i},'qty',this.value)"></td>
        <td><input class="num" value="${l.rate ?? ''}" inputmode="decimal" oninput="setLine(${i},'rate',this.value)"></td>
        <td class="amt" id="amt-${i}">${l.value != null ? inr(l.value) : ''}</td>
        <td><button class="btn-icon" title="Remove" onclick="S.lines.splice(${i},1);if(!S.lines.length)S.lines.push(blank());renderLines()">✕</button></td>
        </tr>`).join('')}</tbody>`;
    totals();
}

function setLine(i, k, v) {
    const l = S.lines[i];
    l[k] = v;
    const q = num(l.qty), r = num(l.rate);
    l.value = q != null && r != null ? r2(q * r) : null;
    const td = $('amt-' + i); if (td) td.textContent = l.value != null ? inr(l.value) : '';
    totals();
}

function totals() {
    const ls = S.lines.filter(l => l.part);
    const q = ls.reduce((a, l) => a + (num(l.qty) || 0), 0), v = ls.reduce((a, l) => a + (l.value || 0), 0);
    $('dc-total').innerHTML = `<span>${ls.length} part${ls.length === 1 ? '' : 's'}</span><span>Total quantity <b>${qty(q)} Nos</b></span>
        <span>Value <b>${rupees(v)}</b> <span class="hint">+ GST on the invoice</span></span>`;
}

// ---------------------------------------------------------------- part search: every word typed, any order
const SUG = { i: -1, list: [], at: 0, seq: 0 };
async function partSearch(i, el) {
    const q = el.value.trim(), seq = ++SUG.seq;
    if (q.length < 2) return hideSug();
    let r;
    try { r = await api('/api/ssew/parts?q=' + encodeURIComponent(q)); } catch (e) { return; }
    if (seq !== SUG.seq) return;
    SUG.i = i; SUG.list = r.parts.slice(0, 30); SUG.at = 0;
    const box = $('item-sug'), rc = el.getBoundingClientRect(), card = box.parentElement.getBoundingClientRect();
    box.style.left = (rc.left - card.left) + 'px'; box.style.top = (rc.bottom - card.top + 2) + 'px'; box.style.width = Math.max(rc.width * 2.2, 440) + 'px';
    const words = q.toUpperCase().split(/\s+/).filter(Boolean);
    const mark = t => esc(t).replace(new RegExp('(' + words.map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'gi'), '<b>$1</b>');
    box.innerHTML = SUG.list.length ? SUG.list.map((x, k) => `<div class="sg ${k === 0 ? 'on' : ''}" onmousedown="pickPart(${k})">
        <span>${mark(x.part)} <span class="hint">${mark(x.descr || '')}</span></span><small>${x.rate != null ? '₹ ' + x.rate : 'no rate'}</small></div>`).join('')
        : '<div class="sg none">New part: give its description and rate on this line, it is kept for the next DC.</div>';
    box.style.display = 'block';
}
function hideSug() { $('item-sug').style.display = 'none'; SUG.i = -1; }
function pickPart(k) {
    const x = SUG.list[k], l = S.lines[SUG.i];
    if (!x || !l) return;
    l.part = x.part; l.descr = x.descr || ''; l.hsn = x.hsn || l.hsn;
    if (x.rate != null) l.rate = x.rate;
    const q = num(l.qty), r = num(l.rate);
    l.value = q != null && r != null ? r2(q * r) : null;
    const i = SUG.i;
    hideSug(); renderLines();
    const row = $('lines-table').querySelectorAll('tbody tr')[i];
    if (row) row.querySelectorAll('input.num')[0].focus();
}
function sugKey(e, i) {
    if (e.key === 'Enter' && $('item-sug').style.display !== 'block' && i === S.lines.length - 1 && S.lines[i].part) { e.preventDefault(); return addLine(); }
    if ($('item-sug').style.display !== 'block' || SUG.i !== i || !SUG.list.length) return;
    const n = SUG.list.length;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        SUG.at = (SUG.at + (e.key === 'ArrowDown' ? 1 : n - 1)) % n;
        $('item-sug').querySelectorAll('.sg').forEach((d, k) => d.classList.toggle('on', k === SUG.at));
    } else if (e.key === 'Enter') { e.preventDefault(); pickPart(SUG.at); }
    else if (e.key === 'Escape') hideSug();
}

function body() {
    return { dc_date: $('f-dc_date').value, vehicle_no: $('f-vehicle_no').value.trim(), note: $('f-note').value.trim(),
        lines: S.lines.filter(l => String(l.part || '').trim()) };
}

async function saveDc() {
    const btn = $('btn-save');
    setBusy(btn, true, 'Saving...');
    let d;
    try { d = S.cur ? await apiJson('/api/ssew/dcs/' + S.cur.id, 'PUT', body()) : await apiJson('/api/ssew/dcs', 'POST', body()); }
    catch (e) { setBusy(btn, false); return showToast(e.message, 'danger', 8000); }
    setBusy(btn, false);
    showToast(`DC ${d.no} saved`, 'success');
    await loadMeta();
    await openDc(d.id);
}

function printDc(id) {
    id = id || (S.cur && S.cur.id);
    if (id) window.open(`/api/ssew/dcs/${id}/print?mode=print`, '_blank');
}

async function previewDc(id) {
    if (id) return void window.open(`/api/ssew/dcs/${id}/print?mode=pdf`, '_blank');
    if (S.cur && S.cur.invoice_id) return previewDc(S.cur.id);
    const btn = $('btn-preview'), w = window.open('', '_blank');
    setBusy(btn, true, 'Preview...');
    try {
        const res = await fetch('/api/ssew/dc-preview' + (S.cur ? '?id=' + S.cur.id : ''), {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body()) });
        if (!res.ok) throw new Error(((await res.json().catch(() => ({}))).error) || 'Server error ' + res.status);
        const html = await res.text();
        if (w) { w.document.open(); w.document.write(html); w.document.close(); }
    } catch (e) { if (w) w.close(); showToast(e.message, 'danger', 6000); }
    setBusy(btn, false);
}

async function deleteDc() {
    if (!S.cur) return;
    $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Yes, delete it';
    if (!await confirmBox(`Delete DC ${S.cur.no}?`, 'It is removed for good. Use Cancel DC instead if it already went with the material.')) return;
    try { await api('/api/ssew/dcs/' + S.cur.id, { method: 'DELETE' }); } catch (e) { return showToast(e.message, 'danger', 7000); }
    showToast(`DC ${S.cur.no} deleted`, 'success');
    S.cur = null; await loadMeta(); switchView('dcs');
}

async function cancelDc() {
    if (!S.cur) return;
    $('confirm-reason').style.display = ''; $('confirm-reason').value = ''; $('confirm-yes').textContent = 'Yes, cancel it';
    if (!await confirmBox(`Cancel DC ${S.cur.no}?`, 'It stays in the list marked cancelled and is not billed.')) return;
    try { await apiJson(`/api/ssew/dcs/${S.cur.id}/cancel`, 'POST', { reason: $('confirm-reason').value }); }
    catch (e) { return showToast(e.message, 'danger', 7000); }
    showToast(`DC ${S.cur.no} cancelled`, 'success');
    await loadMeta(); openDc(S.cur.id);
}

// ---------------------------------------------------------------- DCs list
async function loadDcs() {
    try { S.dcs = (await api('/api/ssew/dcs?q=' + encodeURIComponent($('dc-q').value.trim()))).dcs; }
    catch (e) { return showToast(e.message, 'danger'); }
    renderDcs();
}
function renderDcs() {
    const chip = (k, l) => `<button class="dc-chip ${S.filter === k ? 'on' : ''}" onclick="S.filter='${k}';renderDcs()">${l}</button>`;
    $('dc-chips').innerHTML = chip('all', 'All') + chip('tobill', 'To bill') + chip('billed', 'Billed') + chip('cancelled', 'Cancelled');
    const list = S.dcs.filter(d => S.filter === 'all' ? true : S.filter === 'cancelled' ? d.status === 'cancelled'
        : d.status !== 'cancelled' && (S.filter === 'billed') === !!d.invoice_id);
    const parts = ls => ls.map(l => `<div>${esc(l.part)} <span class="hint">${esc(l.descr || '')}</span> <b>${qty(l.qty)}</b> <span class="hint">@ ${l.rate}</span></div>`).join('');
    $('dcs-table').innerHTML = `<thead><tr><th>DC No</th><th>Date</th><th>Parts</th><th class="r">Qty</th><th class="r">Value</th><th>Invoice</th><th></th></tr></thead><tbody>`
        + (list.map(d => `<tr class="click ${d.status === 'cancelled' ? 'cx' : ''}" onclick="openDc(${d.id})">
        <td><b>${esc(d.no)}</b></td><td style="white-space:nowrap">${dd(d.dc_date)}</td><td class="dc-items">${parts(d.lines)}</td>
        <td class="r">${qty(d.qty)}</td><td class="r">${rupees(d.value)}</td>
        <td>${d.status === 'cancelled' ? `<span class="dc-b cancelled" title="${esc(d.cancel_reason || '')}">Cancelled</span>`
            : d.invoice_id ? `<span class="dc-b billed">Inv ${esc(String(d.inv_no).padStart(5, '0'))}</span>` : '<span class="dc-b tobill">To bill</span>'}</td>
        <td class="dc-act" onclick="event.stopPropagation()"><button class="btn btn-sm btn-outline" onclick="previewDc(${d.id})">Preview</button>
            <button class="btn btn-sm btn-outline" onclick="printDc(${d.id})">Print</button></td></tr>`).join('')
        || '<tr><td colspan="7" class="muted-cell">No DC here.</td></tr>') + '</tbody>';
}

// ---------------------------------------------------------------- invoices
async function loadInvoices() {
    let r;
    try { r = await api('/api/ssew/invoices'); } catch (e) { return showToast(e.message, 'danger'); }
    S.meta.periods = r.periods; steps();
    $('periods').innerHTML = r.periods.map((p, k) => `<div class="card ss-per ${p.due ? 'due' : ''}">
        <div class="row"><h3>${esc(p.label)}</h3>
        <span class="sum">${p.dcs.length} DC${p.dcs.length > 1 ? 's' : ''} · ${qty(p.qty)} Nos · ${rupees(p.value)} + GST</span>
        <span class="grow"></span>
        ${p.due ? '' : '<span class="hint">Period not over yet; you can still bill it now.</span>'}
        <label>Invoice date <input type="date" id="pd-${k}" value="${p.period_to}"></label>
        <button class="btn btn-primary" id="pb-${k}" onclick="makeInvoice(${k})">Make invoice ${esc(String(p.next_no).padStart(5, '0'))}</button></div>
        <div class="dcl">${p.dcs.map(d => `<label><input type="checkbox" checked data-p="${k}" value="${d.id}"> DC <b>${esc(d.no)}</b> ${dd(d.dc_date)} · ${rupees(d.value)}</label>`).join('')}</div></div>`).join('')
        || '<div class="card"><p class="hint" style="margin:0">Every DC is on an invoice. Make the DCs of the next days on New DC.</p></div>';
    S.periods = r.periods;
    $('inv-table').innerHTML = `<thead><tr><th>Inv No</th><th>Date</th><th>Period</th><th class="r">DCs</th><th class="r">Qty</th><th class="r">Bill value</th>
        <th class="r">CGST</th><th class="r">SGST</th><th class="r">Grand total</th><th></th></tr></thead><tbody>`
        + (r.invoices.map(v => `<tr><td><b>${esc(v.no)}</b></td><td>${dd(v.inv_date)}</td><td>${esc(v.label)}</td><td class="r">${v.n_dcs}</td>
        <td class="r">${qty(v.qty)}</td><td class="r">${inr(v.bill)}</td><td class="r">${inr(v.cgst)}</td><td class="r">${inr(v.sgst)}</td>
        <td class="r"><b>${rupees(v.total)}</b></td>
        <td class="dc-act"><span class="ss-print">
            <button class="btn btn-sm btn-outline" title="Original and Accounts copy as one PDF" onclick="invPdf(${v.id},'both')">Preview</button>
            <button class="btn btn-sm btn-outline" title="Original For Buyer and Accounts Copy" onclick="invPrint(${v.id},'both')">Print both</button>
            <button class="btn btn-sm btn-outline" onclick="invPrint(${v.id},'original')">Original</button>
            <button class="btn btn-sm btn-outline" onclick="invPrint(${v.id},'accounts')">Accounts</button>
            <button class="btn btn-sm btn-danger-text" onclick="deleteInvoice(${v.id},'${esc(v.no)}')">Delete</button></span></td></tr>`).join('')
        || '<tr><td colspan="10" class="muted-cell">No invoice yet.</td></tr>') + '</tbody>';
}

async function makeInvoice(k) {
    const p = S.periods[k];
    const ids = [...document.querySelectorAll(`input[data-p="${k}"]:checked`)].map(i => +i.value);
    if (!ids.length) return showToast('Tick at least one DC', 'warning');
    const btn = $('pb-' + k);
    setBusy(btn, true, 'Making...');
    let v;
    try { v = await apiJson('/api/ssew/invoices', 'POST', { period_from: p.period_from, inv_date: $('pd-' + k).value, dc_ids: ids }); }
    catch (e) { setBusy(btn, false); return showToast(e.message, 'danger', 7000); }
    showToast(`Invoice ${v.no} made: ${rupees(v.total)}`, 'success', 6000);
    await loadMeta(); loadInvoices();
    invPdf(v.id, 'both');
}

const invPdf = (id, copy) => window.open(`/api/ssew/invoices/${id}/print?mode=pdf&copy=${copy}`, '_blank');
const invPrint = (id, copy) => window.open(`/api/ssew/invoices/${id}/print?mode=print&copy=${copy}`, '_blank');

async function deleteInvoice(id, no) {
    $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Yes, delete it';
    if (!await confirmBox(`Delete invoice ${no}?`, 'Its DCs go back to "to bill", so you can change them and make the invoice again.')) return;
    try { await api('/api/ssew/invoices/' + id, { method: 'DELETE' }); } catch (e) { return showToast(e.message, 'danger'); }
    showToast(`Invoice ${no} deleted`, 'success');
    await loadMeta(); loadInvoices();
}

// ---------------------------------------------------------------- parts and rates
async function loadParts() {
    try { S.parts = (await api('/api/ssew/parts?q=' + encodeURIComponent($('pt-q').value.trim()))).parts; }
    catch (e) { return showToast(e.message, 'danger'); }
    $('parts-table').innerHTML = `<thead><tr><th style="width:22%">Part No.</th><th>Description</th><th class="r" style="width:10rem">Rate (₹ / No)</th><th>Last DC</th><th></th></tr></thead><tbody>`
        + (S.parts.map((p, i) => `<tr><td><b>${esc(p.part)}</b></td>
        <td><input class="pt-descr" id="pd-d-${i}" value="${esc(p.descr || '')}"></td>
        <td class="r"><input class="pt-rate" id="pd-r-${i}" value="${p.rate ?? ''}" inputmode="decimal"></td>
        <td>${dd(p.last)}</td><td><button class="btn btn-sm btn-outline" onclick="savePart(${i})">Save</button></td></tr>`).join('')
        || '<tr><td colspan="5" class="muted-cell">No part with these words.</td></tr>') + '</tbody>';
}

async function savePart(i, p) {
    p = p || { ...S.parts[i], descr: $('pd-d-' + i).value, rate: $('pd-r-' + i).value };
    try { await apiJson('/api/ssew/parts', 'POST', p); } catch (e) { return showToast(e.message, 'danger'); }
    showToast(`${p.part}: rate ₹ ${p.rate} saved`, 'success');
    loadParts();
}

function addPart() {
    const part = prompt('Part number');
    if (!part) return;
    const descr = prompt('Description (printed beside the part no)') || '';
    const rate = prompt('Rate (₹ per No)') || '';
    savePart(-1, { part, descr, rate, hsn: S.meta.hsn });
}

(async function init() {
    try { await loadMeta(); } catch (e) { return showToast(e.message, 'danger'); }
    const h = location.hash.slice(1);
    if (h.startsWith('dc=')) openDc(+h.slice(3));
    else if (VIEWS.includes(h) && h !== 'form') switchView(h);
    else newDc();
})();
