// Fixtures page: TAFE fixture POs, advance -> TAFE approval -> MD approval -> balance.
const FX = { list: null, cur: null, chip: 'open' };
const $ = id => document.getElementById(id);
const r0 = n => '₹' + (Math.round(n || 0)).toLocaleString('en-IN');
const STEP_SHORT = ['PO', 'Adv. bill', 'Adv. recd', 'Made / trial', 'TAFE OK', 'MD OK', 'Bal. bill', 'Bal. recd'];

function switchView(v) {
    document.querySelectorAll('.view-section').forEach(s => s.classList.toggle('active', s.id === v + '-view'));
    $('nav-list-btn').classList.toggle('active', v === 'list' || v === 'detail');
    $('nav-md-btn').classList.toggle('active', v === 'md');
    if (v === 'list') { history.replaceState(null, '', '#'); loadList(); }
    if (v === 'md') { history.replaceState(null, '', '#md'); loadMd(); }
}

function pill(o) {
    const cls = o.old_po ? 'old' : o.stage_label === 'MD rejected' ? 'rej' : 's' + o.stage;
    return `<span class="fx-b ${cls}">${esc(o.stage_label)}</span>`;
}
const dots = o => `<div class="fx-dots">${o.steps.map(s => `<i class="${s.done ? 'd' : s.no === o.stage ? 'n' : ''}" title="${esc(s.name)}"></i>`).join('')}</div>`;

// ---------------------------------------------------------------- list
async function loadList() {
    try { FX.list = await api('/api/fixtures/list'); } catch (e) { return showToast(e.message, 'danger'); }
    renderList();
}

function renderList() {
    if (!FX.list) return;
    const L = FX.list, s = L.summary;
    $('list-n').textContent = s.orders;
    $('md-n').textContent = s.md_waiting;
    $('fx-stats').innerHTML = [
        ['Fixture POs', s.orders], ['PO value (with GST)', r0(s.value)], ['Billed', r0(s.billed)], ['Received', r0(s.received)],
        ['Billed, not received', r0(s.outstanding), s.outstanding > 0], ['Still to bill', r0(s.to_bill)],
        ['Waiting for MD', s.md_waiting, s.md_waiting > 0]]
        .map(([k, v, hot]) => `<div class="fx-stat ${hot ? 'hot' : ''}"><small>${k}</small><b>${esc(v)}</b></div>`).join('');
    const chips = [['open', 'Open'], ['all', 'All'], ...Object.keys(L.counts).map(k => [k, `${k} (${L.counts[k]})`])];
    $('fx-chips').innerHTML = chips.map(([k, l]) => `<button class="fx-chip ${FX.chip === k ? 'on' : ''}" onclick="FX.chip=${esc(JSON.stringify(k))};renderList()">${esc(l)}</button>`).join('');
    const q = $('fx-q').value.trim().toLowerCase();
    const rows = L.orders.filter(o => (FX.chip === 'all' || (FX.chip === 'open' ? o.stage < 9 : o.stage_label === FX.chip))
        && (!q || `${o.po_no} ${o.title} ${o.plant_name}`.toLowerCase().includes(q)));
    $('fx-table').innerHTML = `<thead><tr><th>PO</th><th>Plant</th><th>Fixtures</th><th class="r">PO value</th><th class="r">Advance due</th>
        <th class="r">Billed</th><th class="r">Received</th><th class="r">Balance to get</th><th>Where it is</th></tr></thead><tbody>`
        + (rows.map(o => `<tr class="click" onclick="openPo('${o.po_no}')">
        <td><b>${esc(o.po_no)}</b><div class="hint">${dmy(o.po_date)}</div></td><td>${esc(o.plant_name || o.plant)}</td>
        <td>${esc(o.title)}</td><td class="r">${r0(o.money.total)}</td><td class="r">${r0(o.money.advance)}</td>
        <td class="r">${r0(o.money.billed)}</td><td class="r">${r0(o.money.received)}</td><td class="r"><b>${r0(o.money.to_receive)}</b></td>
        <td>${pill(o)}${dots(o)}</td></tr>`).join('')
        || '<tr><td colspan="9" class="muted-cell">No fixture PO here.</td></tr>') + '</tbody>';
    $('fx-foot').textContent = `${rows.length} PO${rows.length === 1 ? '' : 's'}` + (L.hidden ? ` · ${L.hidden} hidden (not fixture POs)` : '');
}

async function addPo() {
    const po = prompt('PO number to follow in Fixtures (it must be in the PO master):');
    if (!po) return;
    try { const o = await apiJson('/api/fixtures/orders', 'POST', { po_no: po }); showToast(`PO ${o.po_no} added`, 'success'); openPo(o.po_no); }
    catch (e) { showToast(e.message, 'danger', 7000); }
}

// ---------------------------------------------------------------- one PO
async function openPo(po) {
    let o;
    try { o = await api('/api/fixtures/orders/' + po); } catch (e) { return showToast(e.message, 'danger'); }
    FX.cur = o;
    switchView('detail');
    history.replaceState(null, '', '#po=' + po);
    renderPo();
}

function renderPo() {
    const o = FX.cur, m = o.money;
    $('d-title').innerHTML = `PO ${esc(o.po_no)} ${pill(o)}`;
    $('d-desc').textContent = `${o.title} · ${o.plant_name || o.plant} · PO date ${dmy(o.po_date)} · ${o.fixtures} fixture${o.fixtures === 1 ? '' : 's'} · advance ${o.adv_pct}%`;
    $('d-steps').innerHTML = o.steps.map(s => `<div class="fx-step ${s.done ? 'd' : s.rejected ? 'rej' : s.no === o.stage ? 'now' : ''}">
        <span class="n">${s.done ? '✓' : s.no}</span><b>${esc(s.name)}</b>
        <div class="h">${s.when ? dmy(String(s.when).slice(0, 10)) + ' · ' : ''}${esc(s.how || (s.partly ? 'part GRINed' : ''))}</div></div>`).join('');
    $('d-money').innerHTML = [
        ['PO value', r0(m.basic) + ' + GST'], ['With GST', r0(m.total)], [`Advance ${o.adv_pct}%`, r0(m.advance)],
        ['Billed', r0(m.billed)], ['Received', r0(m.received)], ['Billed, not received', r0(m.outstanding), m.outstanding > 0],
        ['Balance to get', r0(m.to_receive), m.to_receive > 0]]
        .map(([k, v, hot]) => `<div class="fx-stat ${hot ? 'hot' : ''}"><small>${k}</small><b>${esc(v)}</b></div>`).join('');
    $('d-next').innerHTML = nextStep(o);
    // bills: Tally invoices, proformas, money typed here
    const inv = o.invoices.map(i => `<tr><td>Tax invoice <b>${esc(i.inv_no)}</b>${i.share < 1 ? ` <span class="hint">(${Math.round(i.share * 100)}% of ${r0(i.full_amount)})</span>` : ''}</td>
        <td>${dmy(i.inv_date)}</td><td class="r">${r0(i.amount)}</td>
        <td>${i.grin ? '<span class="fx-b s9">GRINed</span>' : '<span class="fx-b s2">Not GRINed</span>'}</td>
        <td>${i.paid ? `<span class="fx-b s9">Paid ${r0(i.paid)}</span><div class="hint">PV ${esc(i.pv)} · ${dmy(i.pv_date)}</div>` : '<span class="fx-b s3">Not paid</span>'}</td><td></td></tr>`);
    const pf = o.proformas.map(p => `<tr class="${p.status === 'cancelled' ? 'cx' : ''}"><td>${p.kind === 'advance' ? 'Advance' : 'Balance'} proforma <b>${esc(p.doc_no)}</b>
        ${p.tally_inv ? `<div class="hint">Tally invoice ${esc(p.tally_inv)}</div>` : ''}</td><td>${dmy(p.doc_date)}</td><td class="r">${r0(p.total)}</td>
        <td colspan="2" class="hint">${p.status === 'cancelled' ? 'cancelled' : p.kind === 'balance' ? `advance ${r0(p.less_advance)} adjusted` : `${p.pct}% of PO`}</td>
        <td style="white-space:nowrap">${p.status === 'cancelled' ? '' : `<button class="btn btn-sm btn-outline" onclick="window.open('/api/fixtures/bills/${p.id}/print','_blank')">Print</button>
        <button class="btn btn-sm btn-outline" onclick="billTally(${p.id})">Tally inv no</button>
        <button class="btn btn-sm btn-danger-text" onclick="cancelBill(${p.id})">Cancel</button>`}</td></tr>`);
    const rc = o.receipts.map(r => `<tr><td>Received <span class="hint">${esc(r.ref || '')} ${esc(r.note || '')}</span></td><td>${dmy(r.rdate)}</td>
        <td class="r">${r0(r.amount)}</td><td colspan="2" class="hint">typed by ${esc(r.created_by || '-')}</td>
        <td><button class="btn btn-sm btn-danger-text" onclick="delReceipt(${r.id})">Remove</button></td></tr>`);
    $('d-bills').innerHTML = '<thead><tr><th>Bill / money</th><th>Date</th><th class="r">Amount</th><th>TAFE GRIN</th><th>TAFE payment</th><th></th></tr></thead><tbody>'
        + ([...pf, ...inv, ...rc].join('') || '<tr><td colspan="6" class="muted-cell">No bill yet. Make the advance proforma, or bill it in Tally (it shows here by itself).</td></tr>') + '</tbody>';
    const live = o.proformas.filter(p => p.status !== 'cancelled');
    $('b-adv').disabled = live.some(p => p.kind === 'advance');
    $('b-bal').disabled = !o.can_balance || live.some(p => p.kind === 'balance');
    $('b-bal').title = o.can_balance ? '' : 'Only after the MD approves';
    $('d-made_on').value = o.made_on || '';
    $('d-made_note').value = o.made_note || '';
    $('d-files').innerHTML = o.files.length ? '<tbody>' + o.files.map(f => `<tr><td><span class="fx-b s4">${esc(o.kinds[f.kind] || f.kind)}</span></td>
        <td><a href="/api/fixtures/files/${f.id}" target="_blank">${esc(f.name)}</a> <span class="hint">${Math.ceil(f.size / 1024)} KB</span></td>
        <td class="hint">${esc(f.uploaded_by || '')} ${esc(when(f.uploaded_at))}</td>
        <td><button class="btn btn-sm btn-danger-text" onclick="delFile(${f.id})">Remove</button></td></tr>`).join('') + '</tbody>'
        : '<tbody><tr><td class="muted-cell">No document yet: trial report, photos, TAFE approval mail.</td></tr></tbody>';
    $('d-lines').innerHTML = '<thead><tr><th>#</th><th>Fixture code</th><th>Description</th><th class="r">Qty</th><th class="r">Rate</th><th class="r">Value</th><th class="r">GRINed</th></tr></thead><tbody>'
        + o.lines.map(l => `<tr><td>${l.line_no}</td><td><b>${esc(l.part)}</b></td><td>${esc(l.descr)}</td><td class="r">${qty(l.total_qty)} ${esc(l.uom || '')}</td>
        <td class="r">${rupees(l.rate)}</td><td class="r">${rupees(l.value)}</td>
        <td class="r">${(l.delivered_qty || 0) >= (l.total_qty || 0) && l.total_qty ? '<span class="fx-b s9">' + qty(l.delivered_qty) + '</span>' : qty(l.delivered_qty || 0)}</td></tr>`).join('') + '</tbody>';
    $('d-adv_pct').value = o.adv_pct; $('d-gst_pct').value = o.gst_pct; $('d-title_in').value = o.title_set || '';
    $('b-settle').textContent = o.settled_at ? 'Undo settle' : 'Settle by hand';
}

// what to do next, in words, with the button for it
function nextStep(o) {
    const m = o.money;
    if (o.settled_at) return `<b>Settled by hand</b> by ${esc(o.settled_by || '-')}: ${esc(o.settled_note || '')}`;
    if (o.old_po) return `<b>Check:</b> TAFE has GRINed every fixture on this PO but no Tally invoice since 1 Apr 2026 matches it. It was probably billed in 2025-26.
        If it is paid, press <b>Settle by hand</b> below with a note; if not, it is not a fixture PO, hide it.`;
    switch (o.stage) {
        case 2: return `<b>Next: raise the advance bill</b> - ${o.adv_pct}% of the PO = ${r0(m.advance)} with GST.
            <button class="btn btn-sm btn-primary" onclick="makeBill('advance')">Make advance proforma</button> or bill it in Tally against PO ${esc(o.po_no)} (it shows here by itself).`;
        case 3: return `<b>Next: advance to come</b> - ${r0(Math.max(Math.min(m.advance, m.billed || m.advance) - m.received, 0))} pending. TAFE Channel payments show here by themselves;
            money paid another way: <button class="btn btn-sm btn-outline" onclick="openModal('rc-modal')">Money received</button>`;
        case 4: return `<b>Next: make the fixture and do the trial.</b> When done, give the date / note and upload the trial report or photos below.`;
        case 5: return `<b>Waiting for TAFE approval.</b> It is taken from TAFE Channel by itself: the fixture GRINed on the PO, or the invoice GRINed / paid.
            TAFE approved by mail and not yet on TAFE Channel? Upload the mail and <button class="btn btn-sm btn-outline" onclick="tafeOk(true)">Mark TAFE approved</button>`;
        case 6: return o.md_status === 'rejected' ? `<b>MD rejected:</b> ${esc(o.md_remark || '')}. Sort it out, then the MD can approve on MD approval.`
            : `<b>Waiting for the MD.</b> The MD approves on <a href="#md" onclick="switchView('md');return false">MD approval</a>; then the balance bill can be made.`;
        case 7: return `<b>Next: raise the balance bill</b> - ${r0(m.total - m.billed)} (PO total less what is billed).
            <button class="btn btn-sm btn-primary" onclick="makeBill('balance')">Make balance proforma</button> or bill it in Tally.`;
        case 8: return `<b>Next: balance to come</b> - ${r0(m.to_receive)} pending.`;
        default: return o.stage === 9 ? `<b>Closed</b> - billed ${r0(m.billed)}, received ${r0(m.received)}.` : '';
    }
}

async function act(fn, msg) {
    try { FX.cur = await fn(); renderPo(); if (msg) showToast(msg, 'success'); } catch (e) { showToast(e.message, 'danger', 8000); }
}
const P = () => '/api/fixtures/orders/' + FX.cur.po_no;

async function makeBill(kind) {
    const o = FX.cur;
    $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Make it';
    const amt = kind === 'advance' ? o.money.advance : o.money.total - o.money.billed;
    if (!await confirmBox(`${kind === 'advance' ? 'Advance' : 'Balance'} proforma for PO ${o.po_no}?`, `About ${r0(amt)} with GST, dated today. It gets the next FX/PI number.`)) return;
    await act(() => apiJson(P() + '/bills', 'POST', { kind }), 'Proforma made');
    const p = FX.cur.proformas.filter(x => x.kind === kind && x.status !== 'cancelled').pop();
    if (p) window.open(`/api/fixtures/bills/${p.id}/print`, '_blank');
}
async function billTally(id) {
    const v = prompt('Tally tax invoice number made for this proforma:');
    if (v !== null) act(() => apiJson(`/api/fixtures/bills/${id}/tally`, 'POST', { inv_no: v }), 'Saved');
}
async function cancelBill(id) {
    $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Cancel it';
    if (await confirmBox('Cancel this proforma?', 'It stays in the list, crossed out.')) act(() => apiJson(`/api/fixtures/bills/${id}/cancel`, 'POST', {}), 'Cancelled');
}
async function saveReceipt() {
    const b = { amount: $('rc-amount').value, rdate: $('rc-date').value, ref: $('rc-ref').value, note: $('rc-note').value };
    await act(() => apiJson(P() + '/receipts', 'POST', b), 'Saved');
    closeModal('rc-modal'); ['rc-amount', 'rc-ref', 'rc-note'].forEach(k => $(k).value = '');
}
async function delReceipt(id) {
    $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Remove';
    if (await confirmBox('Remove this money received?', '')) act(() => api('/api/fixtures/receipts/' + id, { method: 'DELETE' }), 'Removed');
}
const saveMade = () => act(() => apiJson(P(), 'PUT', { made_on: $('d-made_on').value, made_note: $('d-made_note').value }), 'Saved');
const saveSettings = () => act(() => apiJson(P(), 'PUT', { adv_pct: $('d-adv_pct').value, gst_pct: $('d-gst_pct').value, title: $('d-title_in').value }), 'Saved');
const tafeOk = on => act(() => apiJson(P() + '/tafe-ok', 'POST', { on }), 'Marked');
async function settle() {
    if (FX.cur.settled_at) return act(() => apiJson(P() + '/settle', 'POST', { on: false }), 'Settle removed');
    $('confirm-reason').style.display = ''; $('confirm-reason').value = ''; $('confirm-yes').textContent = 'Settle';
    $('confirm-reason').placeholder = 'How it was billed / paid (e.g. billed and paid in 2025-26)';
    if (await confirmBox(`Settle PO ${FX.cur.po_no} by hand?`, 'Every step is taken as done. Use it only for POs billed and paid where the hub cannot see.'))
        act(() => apiJson(P() + '/settle', 'POST', { on: true, note: $('confirm-reason').value }), 'Settled');
}
async function hidePo() {
    $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Hide';
    if (!await confirmBox(`Hide PO ${FX.cur.po_no}?`, 'It is not a fixture PO. Add PO brings it back.')) return;
    try { await apiJson(P(), 'PUT', { hidden: true }); showToast('Hidden', 'success'); switchView('list'); } catch (e) { showToast(e.message, 'danger'); }
}
async function upload() {
    const files = [...$('f-file').files];
    if (!files.length) return showToast('Pick a file first', 'warning');
    for (const f of files) {
        const data = await new Promise((ok, bad) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = bad; r.readAsDataURL(f); });
        await act(() => apiJson(P() + '/files', 'POST', { name: f.name, mime: f.type, kind: $('f-kind').value, data }), `${f.name} uploaded`);
    }
    $('f-file').value = '';
}
async function delFile(id) {
    $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Remove';
    if (await confirmBox('Remove this document?', 'It is deleted from the hub.')) act(() => api('/api/fixtures/files/' + id, { method: 'DELETE' }), 'Removed');
}

// ---------------------------------------------------------------- MD approval
async function loadMd() {
    let d;
    try { d = await api('/api/fixtures/md'); } catch (e) { return showToast(e.message, 'danger'); }
    $('md-n').textContent = d.waiting.length;
    $('md-wait').innerHTML = d.waiting.map(o => {
        const m = o.money;
        return `<div class="md-card"><h3>PO ${esc(o.po_no)} - ${esc(o.title)} ${pill(o)}</h3>
        <div class="hint">${esc(o.plant_name || o.plant)} · PO date ${dmy(o.po_date)} · TAFE approval: ${esc(o.steps[4].how)}${o.made_note ? ' · ' + esc(o.made_note) : ''}</div>
        <div class="fx-stats">${[['Fixture value (with GST)', r0(m.total)], [`Advance ${o.adv_pct}%`, r0(m.advance)], ['Billed', r0(m.billed)],
            ['Received', r0(m.received)], ['Balance to bill', r0(Math.max(m.total - m.billed, 0))]]
            .map(([k, v]) => `<div class="fx-stat"><small>${k}</small><b>${v}</b></div>`).join('')}</div>
        <div class="md-files">${o.files.map(f => `<a href="/api/fixtures/files/${f.id}" target="_blank">📎 ${esc(f.name)}</a>`).join('') || '<span class="hint">No document uploaded</span>'}
            <a href="#po=${o.po_no}" onclick="openPo('${o.po_no}');return false">Open the PO →</a></div>
        ${o.md_status === 'rejected' ? `<p class="hint" style="color:#991b1b">Rejected before: ${esc(o.md_remark || '')}</p>` : ''}
        <textarea id="mdr-${o.po_no}" placeholder="Remark (needed to reject)"></textarea>
        <div class="fx-row"><button class="btn btn-primary" onclick="mdDecide('${o.po_no}','approved')">Approve</button>
        <button class="btn btn-danger-text" onclick="mdDecide('${o.po_no}','rejected')">Reject</button></div></div>`;
    }).join('') || '<div class="card"><p class="muted-cell">Nothing waiting for the MD.</p></div>';
    $('md-done').innerHTML = '<thead><tr><th>PO</th><th>Fixtures</th><th class="r">Value</th><th>Decision</th><th>By</th><th>When</th><th></th></tr></thead><tbody>'
        + (d.decided.map(o => `<tr><td><b>${esc(o.po_no)}</b></td><td>${esc(o.title)}</td><td class="r">${r0(o.money.total)}</td>
        <td><span class="fx-b ${o.md_status === 'approved' ? 's9' : 'rej'}">${esc(o.md_status)}</span> <span class="hint">${esc(o.md_remark || '')}</span></td>
        <td>${esc(o.md_by || '')}</td><td>${esc(when(o.md_at))}</td>
        <td><button class="btn btn-sm btn-outline" onclick="mdDecide('${o.po_no}','')">Undo</button></td></tr>`).join('')
        || '<tr><td colspan="7" class="muted-cell">None yet.</td></tr>') + '</tbody>';
}

async function mdDecide(po, decision) {
    const el = $('mdr-' + po);
    try {
        await apiJson('/api/fixtures/md/' + po, 'POST', { decision, remark: el ? el.value : '' });
        showToast(decision ? `PO ${po} ${decision}` : 'Decision undone', 'success');
        loadMd();
    } catch (e) { showToast(/403|not allowed|access/i.test(e.message) ? 'Only the MD (Fixtures - MD approval access) can approve' : e.message, 'danger', 8000); }
}

(function init() {
    const h = location.hash;
    if (h.startsWith('#po=')) openPo(h.slice(4));
    else if (h === '#md') switchView('md');
    else loadList();
    if (h === '#md' || h.startsWith('#po=')) api('/api/fixtures/list').then(d => { FX.list = d; $('list-n').textContent = d.summary.orders; $('md-n').textContent = d.summary.md_waiting; }).catch(() => {});
})();
