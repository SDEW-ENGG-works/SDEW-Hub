// History page: every CHEP template made, download again.

appState.runTicks = new Set();

async function loadRuns() {
    const tb = document.getElementById('runs-tbody');
    try {
        const runs = await api('/api/chep/runs');
        const ids = new Set(runs.map(r => r.id));
        appState.runTicks = new Set([...appState.runTicks].filter(id => ids.has(id)));
        appState.runCount = runs.length;
        tb.innerHTML = runs.length ? runs.map(r => {
            const s = r.summary || {};
            return `<tr><td><input type="checkbox" class="run-tick" value="${r.id}" ${appState.runTicks.has(r.id) ? 'checked' : ''} onchange="tickRun(${r.id}, this.checked)"></td><td>${esc(when(r.created_at))}</td><td class="strong">${esc(r.file_name)}</td>
                <td>${shortDate(r.doc_date)}</td><td>${esc(s.source || '')}</td><td>${esc((s.sheets || []).join(', '))}</td>
                <td class="num">${inr(s.invoices || 0, 0)}</td><td class="num">${inr(s.cheps || 0, 0)}</td><td class="num">${inr(s.rows || 0, 0)}</td>
                <td>${r.leap_status ? `<span class="status-badge ${{ verified: 'active', problems: 'warn', error: 'inactive', processing: 'sent' }[r.leap_status] || 'muted'}">${esc(leapStatusText(r))}</span>` : '<span class="muted">—</span>'}</td>
                <td class="row-actions">
                    <button class="btn btn-outline btn-sm" onclick="downloadRun(${r.id})">Download</button>
                    <button class="btn btn-outline btn-sm" onclick="switchView('leap'); loadLeapPage(${r.id})">LEAP</button>
                    <button class="btn btn-danger-text btn-sm" onclick="deleteRun(${r.id})">Delete</button></td></tr>`;
        }).join('') : `<tr><td colspan="11" class="muted-cell">No CHEP template made yet</td></tr>`;
        updateCombineButton();
    } catch (e) {
        showToast(e.message, 'danger');
    }
}

function tickRun(id, on) {
    if (on) appState.runTicks.add(id); else appState.runTicks.delete(id);
    updateCombineButton();
}

function tickAllRuns(on) {
    document.querySelectorAll('.run-tick').forEach(cb => { cb.checked = on; tickRun(parseInt(cb.value, 10), on); });
}

function updateCombineButton() {
    const n = appState.runTicks.size;
    const btn = document.getElementById('btn-combine');
    btn.disabled = n < 2;
    btn.lastChild.textContent = n >= 2 ? ` Combine ${n} files & download` : ' Combine & download';
    document.getElementById('runs-all').checked = n > 0 && n === appState.runCount;
}

// Ticked files -> one CHEP template sheet (oldest first; an invoice in two files is taken once).
async function combineRuns() {
    const btn = document.getElementById('btn-combine');
    setBusy(btn, true, 'Combining…');
    try {
        const res = await fetch('/api/chep/runs/combine', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ids: [...appState.runTicks] }),
        });
        if (res.status === 401) { location.replace('/login.html'); return; }
        if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.error || `Server error ${res.status}`); }
        const blob = await res.blob();
        const cd = res.headers.get('Content-Disposition') || '';
        const m = cd.match(/filename\*=UTF-8''([^;]+)/) || cd.match(/filename="([^"]+)"/);
        const name = m ? decodeURIComponent(m[1]) : 'BulkTransfer Template combined.xlsx';
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url; a.download = name;
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 5000);
        const note = decodeURIComponent(res.headers.get('X-Combine-Note') || '');
        showToast(`<b>${esc(name)}</b>${note ? ' — ' + esc(note) : ''}`, 'success', 7000);
    } catch (e) {
        showToast(e.message, 'danger', 6000);
    } finally {
        setBusy(btn, false);
        updateCombineButton();
    }
}

async function deleteRun(id) {
    if (!await confirmBox('Delete this file?', 'It is removed from the history. The packing list stays.')) return;
    await apiJson(`/api/chep/runs/${id}`, 'DELETE');
    await refreshBootstrap();
    loadRuns();
}


// ---------------------------------------------------------------- History tabs
appState.histTab = 'runs';
function histTab(t) {
    appState.histTab = t;
    document.querySelectorAll('.hist-tab').forEach(b => b.classList.toggle('on', b.dataset.t === t));
    ['runs', 'packing', 'graph'].forEach(k => { document.getElementById('hist-' + k).style.display = k === t ? '' : 'none'; });
    document.getElementById('hist-actions').style.display = t === 'runs' ? '' : 'none';
    if (t === 'packing') loadPacking();
    if (t === 'graph') loadBoxGraph();
}

const boxText = bs => (bs || []).map(b => `<span style="white-space:nowrap">${b.box ? esc(b.box) + (b.lid ? '-' + esc(b.lid) : '') : '?'} <b>${b.n}</b></span>`).join(' · ');

async function loadPacking() {
    const el = document.getElementById('packing-table');
    let list;
    try { list = await api('/api/chep/packing'); } catch (e) { return showToast(e.message, 'danger'); }
    el.innerHTML = `<thead><tr><th>Uploaded</th><th>File</th><th>Sheets (latest day)</th><th class="num">Invoices</th><th class="num">CHEP</th><th>Boxes</th><th>CHEP files made</th><th></th></tr></thead><tbody>`
        + (list.map(b => {
            const cur = b.sheets.filter(s => s.current), older = b.sheets.length - cur.length;
            const inv = cur.reduce((a, s) => a + s.lines, 0), ch = cur.reduce((a, s) => a + s.cheps, 0);
            const sheets = cur.map(s => `<div class="pk-sheet"><b>${esc(s.name)}</b> <span class="muted">${esc(s.plant || '?')} · ${s.date ? shortDate(s.date) : 'no date'} · ${s.lines} inv</span><div class="pk-box">${boxText(s.boxes)}</div></div>`).join('');
            return `<tr><td style="white-space:nowrap">${esc(when(b.uploaded_at))}</td><td class="strong">${esc(b.name)}</td>
                <td>${sheets}${older ? `<div class="muted" style="font-size:.74rem">+ ${older} older sheet${older > 1 ? 's' : ''} in the file</div>` : ''}</td>
                <td class="num">${inv}</td><td class="num">${ch}</td>
                <td>${boxText(mergeBoxes(cur))}</td>
                <td>${b.runs ? `<span class="status-badge active">${b.runs}</span>` : '<span class="muted">none</span>'}</td>
                <td class="row-actions">${b.has_file ? `<button class="btn btn-outline btn-sm" onclick="downloadPacking(${b.id}, this)">Download</button>` : ''}
                    <button class="btn btn-outline btn-sm" onclick="openPacking(${b.id})">Open</button></td></tr>`;
        }).join('') || '<tr><td colspan="8" class="muted-cell">No packing list uploaded yet</td></tr>') + '</tbody>';
}

function mergeBoxes(sheets) {
    const m = {};
    sheets.forEach(s => (s.boxes || []).forEach(b => { const k = b.code; m[k] = m[k] ? { ...m[k], n: m[k].n + b.n } : { ...b }; }));
    return Object.values(m);
}

async function downloadPacking(id, btn) {
    setBusy(btn, true, '…');
    try {
        const res = await fetch(`/api/chep/packing/${id}/file`);
        if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.error || `Server error ${res.status}`); }
        const blob = await res.blob(), cd = res.headers.get('Content-Disposition') || '';
        const m = cd.match(/filename\*=UTF-8''([^;]+)/) || cd.match(/filename="([^"]+)"/);
        const a = document.createElement('a'), url = URL.createObjectURL(blob);
        a.href = url; a.download = m ? decodeURIComponent(m[1]) : 'packing list.xls';
        document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (e) { showToast(e.message, 'danger'); }
    setBusy(btn, false);
}

async function openPacking(id) {
    switchView('create'); await openBatch(id);
}

// ---------------------------------------------------------------- boxes per month (stacked bars by box size)
const BOX_COLORS = ['#2563eb', '#16a34a', '#d97706', '#9333ea', '#0891b2', '#dc2626'];
async function loadBoxGraph() {
    let d;
    try { d = await api('/api/chep/boxes/monthly'); } catch (e) { return showToast(e.message, 'danger'); }
    // every size and lid in Settings is shown, even when it is 0
    const sizes = [...new Set([...d.sizes.map(s => s.box), ...d.months.flatMap(m => Object.keys(m.by_size))])];
    const lids = [...new Set([...(d.lids || []).map(l => l.lid), ...d.months.flatMap(m => Object.keys(m.by_lid || {}))])];
    const lidName = l => { const x = (d.lids || []).find(y => y.lid === l); return `Lid ${l}` + (x ? ` (${x.boxes.join('/')})` : ''); };
    const col = b => BOX_COLORS[sizes.indexOf(b) % BOX_COLORS.length];
    const mName = k => new Date(k + '-01T00:00:00').toLocaleString('en-IN', { month: 'short', year: '2-digit' });
    const fmt = n => (n || 0).toLocaleString('en-IN');
    const total = d.months.reduce((a, m) => a + m.total, 0), lidT = d.months.reduce((a, m) => a + (m.lids || 0), 0);
    const cart = d.months.reduce((a, m) => a + (m.cartons || 0), 0);
    document.getElementById('graph-sub').textContent = d.months.length ? `${fmt(total)} CHEP boxes, ${fmt(lidT)} lids and ${fmt(cart)} carton boxes in ${d.months.length} month${d.months.length > 1 ? 's' : ''} · CHEP from the CHEP files made, cartons from the packing lists (an invoice counted once)` : '';
    document.getElementById('box-legend').innerHTML = sizes.map(b => `<span><i style="background:${col(b)}"></i>${esc(b)}</span>`).join('')
        + '<span><i style="background:#94a3b8"></i>Carton</span>';
    const max = Math.max(1, ...d.months.map(m => Math.max(m.total, m.cartons || 0)));
    document.getElementById('box-chart').innerHTML = d.months.length ? d.months.map(m => `
        <div class="bc-col" title="${esc(mName(m.month))}: ${m.total} CHEP boxes&#10;${sizes.map(b => `${b}: ${m.by_size[b] || 0}`).join('&#10;')}&#10;Lids: ${m.lids || 0}&#10;Carton boxes: ${m.cartons || 0}">
            <div style="display:flex;gap:4px;align-items:flex-end">
            <div><div class="bc-n">${fmt(m.total)}</div>
            <div class="bc-bar" style="height:${Math.round(220 * m.total / max)}px">${sizes.filter(b => m.by_size[b]).map(b =>
                `<div style="background:${col(b)};flex:${m.by_size[b]}"></div>`).join('')}</div></div>
            <div><div class="bc-n" style="color:#64748b">${fmt(m.cartons)}</div>
            <div class="bc-bar" style="height:${Math.round(220 * (m.cartons || 0) / max)}px;width:22px;min-width:22px"><div style="background:#94a3b8;flex:1"></div></div></div>
            </div>
            <div class="bc-m">${esc(mName(m.month))}</div></div>`).join('')
        : '<div class="muted-cell" style="padding:2rem">No CHEP file made yet</div>';
    const plants = [...new Set(d.months.flatMap(m => Object.keys(m.by_plant)))].sort();
    document.getElementById('box-table').innerHTML = d.months.length ? `<thead><tr><th>Month</th>${sizes.map(b => `<th class="num">${esc(b)}</th>`).join('')}<th class="num">CHEP boxes</th>
        ${lids.map(l => `<th class="num">${esc(lidName(l))}</th>`).join('')}<th class="num">Lids</th>
        ${plants.map(p => `<th class="num">${esc(p)}</th>`).join('')}<th class="num">Carton boxes</th></tr></thead><tbody>`
        + [...d.months].reverse().map(m => `<tr><td>${esc(mName(m.month))}</td>${sizes.map(b => `<td class="num">${m.by_size[b] || 0}</td>`).join('')}<td class="num strong">${m.total}</td>
        ${lids.map(l => `<td class="num">${(m.by_lid || {})[l] || 0}</td>`).join('')}<td class="num strong">${m.lids || 0}</td>
        ${plants.map(p => `<td class="num">${m.by_plant[p] || 0}</td>`).join('')}
        <td class="num strong" title="${m.carton_invoices || 0} invoices in cartons${Object.entries(m.carton_by_plant || {}).map(([p, n]) => `&#10;${p}: ${n}`).join('')}">${m.cartons || 0}</td></tr>`).join('') + '</tbody>' : '';
}
