// Stores > From Production: tasks assigned on Production > Shop floor, what the shop floor will collect.
// Nothing leaves stores on its own: the stores manager types to whom, date, time and how many, and saves the
// Given out entries here (linked to the request); the request then shows what is still to give.
const RQ = { show: 'open', list: [] };
const RQ_TABS = [['open', 'To give out'], ['done', 'Collected / cancelled'], ['all', 'All']];
const RQ_KIND = { CHILD: 'Child part', RM: 'Raw material', MAIN: 'Main part' };
const RQ_STATE = { waiting: 'warning', partly: 'info', collected: 'success', cancelled: 'secondary' };
const rqU = u => u === 'nos' ? 'Nos' : u === 'kgs' ? 'Kgs' : 'Mtrs';

async function requestsCount() {
    try { const d = await api('/api/stores/requests/count'); $('rq-n').textContent = d.open || 0; } catch (e) { /* no badge */ }
}

async function loadRequests() {
    let d;
    try {
        d = await api('/api/stores/requests?' + new URLSearchParams({ show: RQ.show, q: $('rq-q').value.trim() }));
    } catch (e) { return showToast(esc(e.message), 'danger'); }
    RQ.list = d.requests;
    $('rq-n').textContent = d.open || 0;
    $('rq-tabs').innerHTML = RQ_TABS.map(([k, l]) => `<button class="st-chip ${k === RQ.show ? 'on' : ''}" onclick="RQ.show='${k}';loadRequests()">${l}${k === 'open' ? ` (${d.open || 0})` : ''}</button>`).join('');
    $('rq-list').innerHTML = d.requests.map(rqCard).join('') ||
        `<div class="card"><p class="muted-cell no-margin">${RQ.show === 'open' ? 'Nothing to give out: every task assigned in Production has been collected.' : 'No requests.'}</p></div>`;
}

function rqAmt(o, units) {
    return units.filter(u => o && o[u]).map(u => `${n0(o[u])} ${rqU(u)}`).join(', ');
}

function rqCard(r) {
    const open = r.state === 'waiting' || r.state === 'partly';
    const total = (r.production_count || 0) + (r.stock_count || 0);
    const head = `<div class="rq-head">
        <span class="badge ${RQ_STATE[r.state]}">${esc(r.state_text)}</span>
        <b>#${r.id} · ${esc(r.main)}</b> ${r.main_name ? esc(r.main_name) : ''}
        <span class="st-grow"></span>
        <span class="hint no-margin">${esc(r.plant || '')} · assigned ${dmy(r.assigned_date)}${r.due_date ? ` · production due ${dmy(r.due_date)}${r.due_time ? ' ' + esc(r.due_time) : ''}` : ''}</span>
    </div>
    <p class="hint no-margin">${n0(total)} assemblies${r.stock_count ? ` (${n0(r.production_count)} for production, ${n0(r.stock_count)} for stock)` : ''}${r.note ? ' · ' + esc(r.note) : ''}
        ${r.close_note || r.closed_by ? ` · ${r.status === 'cancelled' ? 'Cancelled' : 'Marked collected'}${r.closed_by ? ' by ' + esc(r.closed_by) : ''}${r.closed_at ? ' ' + when(r.closed_at) : ''}${r.close_note ? ': ' + esc(r.close_note) : ''}` : ''}</p>`;
    const rows = r.lines.map(ln => {
        const units = ['nos', 'kgs', 'mtrs'].filter(u => ln[u]);
        const giveUnits = units.length ? units : ['nos'];
        const stock = ln.in_stores ? rqAmt(ln.in_stores, ['nos', 'kgs', 'mtrs']) || '0' : '0';
        const inputs = open && ln.state !== 'given' ? giveUnits.map(u =>
            `<label class="rq-in">${rqU(u)} <input type="number" min="0" step="any" id="rq-${r.id}-${ln.id}-${u}" data-to="${ln.to_give[u] ?? ''}"></label>`).join('') : '';
        const moves = ln.moves.map(m => `${dmy(m.mdate)} ${esc(m.mtime || '')}: ${rqAmt(m, ['nos', 'kgs', 'mtrs'])} to ${esc(m.party || '')}`).join('<br>');
        return `<tr>
            <td>${RQ_KIND[ln.kind] || esc(ln.kind)}</td>
            <td><b>${esc(ln.item)}</b>${ln.detail ? `<div class="hint no-margin">${esc(ln.detail)}</div>` : ''}${moves ? `<div class="hint no-margin">Given: ${moves}</div>` : ''}</td>
            <td class="num">${rqAmt(ln, units) || '<span class="muted">-</span>'}</td>
            <td class="num">${rqAmt(ln.given, ['nos', 'kgs', 'mtrs']) || '0'}</td>
            <td class="num">${ln.state === 'given' ? '<span class="badge success">Given</span>' : (rqAmt(ln.to_give, units) || '')}</td>
            <td class="num">${stock}</td>
            <td>${inputs}</td>
        </tr>`;
    }).join('');
    const form = open ? `<div class="rq-form">
            <div class="form-group"><label>Given to <span class="required">*</span></label><input type="text" id="rq-${r.id}-party" list="dl-people" placeholder="Who collected it"></div>
            <div class="form-group"><label>Date <span class="required">*</span></label><input type="date" id="rq-${r.id}-mdate" value="${today()}"></div>
            <div class="form-group"><label>Time</label><input type="time" id="rq-${r.id}-mtime" value="${nowTime()}"></div>
            <div class="form-group"><label>Department</label><input type="text" id="rq-${r.id}-dept" list="dl-depts"></div>
            <div class="rq-btns">
                <button class="btn btn-secondary" onclick="rqFill(${r.id})" title="Put what is still to give in every box">Fill what is to give</button>
                <button class="btn btn-primary" onclick="rqGive(${r.id}, this)">Save Given out</button>
                <button class="btn btn-secondary" onclick="rqClose(${r.id})" title="Nothing more will be collected for this task (a substitute was given, or the child parts instead of their raw material)">Mark collected</button>
            </div>
        </div>` : (r.status === 'closed' ? `<div class="rq-btns"><button class="btn btn-secondary" onclick="rqReopen(${r.id})">Open again</button></div>` : '');
    return `<div class="card rq-card">${head}
        <div class="table-wrapper"><table class="data-table compact">
            <thead><tr><th>What</th><th>Part / raw material</th><th class="num">Asked</th><th class="num">Given</th><th class="num">To give</th><th class="num">In stores</th><th>${open ? 'Give now' : ''}</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="7" class="muted-cell">No child parts or raw material found in the BOM for this part.</td></tr>'}</tbody>
        </table></div>${form}</div>`;
}

function rqFill(rid) {
    document.querySelectorAll(`input[id^="rq-${rid}-"][data-to]`).forEach(i => { if (i.dataset.to) i.value = i.dataset.to; });
}

async function rqGive(rid, btn) {
    const r = RQ.list.find(x => x.id === rid);
    if (!r) return;
    const lines = [];
    r.lines.forEach(ln => {
        const x = { line_id: ln.id };
        let any = false;
        ['nos', 'kgs', 'mtrs'].forEach(u => {
            const el = $(`rq-${rid}-${ln.id}-${u}`);
            if (el && el.value !== '' && parseFloat(el.value) > 0) { x[u] = el.value; any = true; }
        });
        if (any) lines.push(x);
    });
    const b = { lines };
    ['party', 'mdate', 'mtime', 'dept'].forEach(f => { b[f] = $(`rq-${rid}-${f}`).value; });
    if (!b.party.trim()) return showToast('Type who collected it (Given to)', 'warning');
    if (!lines.length) return showToast('Type how many you give on at least one line', 'warning');
    setBusy(btn, true, 'Saving…');
    try {
        const d = await apiJson(`/api/stores/requests/${rid}/give`, 'POST', b);
        showToast(`Given out: ${lines.length} line(s) to ${esc(b.party)}. ${esc(d.state_text)}.`, 'success');
        await loadRequests();
        loadStockMap().catch(() => { });
        loadMeta().catch(() => { });
    } catch (e) {
        showToast(esc(e.message), 'danger');
    } finally { setBusy(btn, false); }
}

async function rqClose(rid) {
    const note = prompt('Mark this request collected: nothing more will be given for it.\nNote (optional), e.g. "child parts given instead of raw material":', '');
    if (note === null) return;
    try {
        await apiJson(`/api/stores/requests/${rid}/close`, 'POST', { note });
        showToast('Marked collected', 'success');
        loadRequests();
    } catch (e) { showToast(esc(e.message), 'danger'); }
}

async function rqReopen(rid) {
    try {
        await apiJson(`/api/stores/requests/${rid}/close`, 'POST', { reopen: true });
        showToast('Opened again', 'success');
        loadRequests();
    } catch (e) { showToast(esc(e.message), 'danger'); }
}
