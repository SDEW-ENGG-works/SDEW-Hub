// Stickers tab: one packing tag per box of every numbered invoice; pick by plant, tick, print in bulk.
const STK = { data: null, plant: '', show: 'todo', ticked: new Set(), q: '' };
const stkEl = id => document.getElementById(id);

async function loadStickers() {
    const p = new URLSearchParams({ since: stkEl('stk-from').value || '', until: stkEl('stk-to').value || '' });
    try { STK.data = await api('/api/drinv/stickers?' + p); } catch (e) { return showToast(e.message, 'danger'); }
    if (!stkEl('stk-from').value) stkEl('stk-from').value = STK.data.since;
    const s = STK.data.settings;
    stkEl('stk-w').value = s.width; stkEl('stk-h').value = s.height; stkEl('stk-layout').value = s.layout;
    stkEl('stk-cols').value = s.cols; stkEl('stk-rows').value = s.rows;
    stkEl('stk-grid').style.display = s.layout === 'a4' ? '' : 'none';
    renderStickers();
}

function stkShown() {
    const q = STK.q.trim().toUpperCase();
    return (STK.data ? STK.data.stickers : []).filter(s =>
        (!STK.plant || s.plant === STK.plant) &&
        (STK.show === 'all' || (STK.show === 'todo') === !s.printed_at) &&
        (!q || `${s.inv_no} ${s.part} ${s.name} ${s.dr_no}`.toUpperCase().includes(q)));
}

function renderStickers() {
    if (!STK.data) return;
    const all = STK.data.stickers, list = stkShown();
    const todo = all.filter(s => !s.printed_at);
    const chip = (grp, k, label) => `<button class="dc-chip ${STK[grp] === k ? 'on' : ''}" onclick="STK.${grp}='${k}';renderStickers()">${label}</button>`;
    const boxes = ss => ss.reduce((a, s) => a + (s.each ? s.each.length : 0), 0);
    stkEl('stk-plants').innerHTML = chip('plant', '', `All plants`) + STK.data.plants.map(p =>
        chip('plant', p, `${esc(p)} <b>${boxes(todo.filter(s => s.plant === p))}</b>`)).join('');
    stkEl('stk-show').innerHTML = chip('show', 'todo', `Not printed <b>${boxes(todo)}</b>`) + chip('show', 'done', 'Printed') + chip('show', 'all', 'All');
    const ticked = list.filter(s => STK.ticked.has(s.key));
    stkEl('stk-sel').textContent = ticked.length ? `${ticked.length} line(s) ticked · ${boxes(ticked)} sticker(s)` : '';
    stkEl('stk-bulk').textContent = `Print all shown (${boxes(list)} stickers)`;
    stkEl('stk-bulk').disabled = !boxes(list);
    const each = s => !s.each.length ? '<span class="stk-warn">give the boxes</span>'
        : s.odd ? `<span class="stk-warn" title="boxes × qty per box is not the invoice qty">${s.each.join(' + ')} ≠ ${num(s.total)}</span>`
        : s.each.length > 1 && s.each[0] !== s.each[s.each.length - 1] ? `<div class="di-small">${s.each.join(' + ')}</div>` : '';
    stkEl('stk-table').innerHTML = `<thead><tr><th><input type="checkbox" onchange="stkTickAll(this.checked)" ${list.length && list.every(s => STK.ticked.has(s.key)) ? 'checked' : ''}></th>
        <th>Invoice</th><th>Date</th><th>Customer</th><th>Part no</th><th>Part name (on the sticker)</th><th class="num">Invoice qty</th>
        <th class="num">Boxes</th><th class="num">Qty / box</th><th>Printed</th><th></th></tr></thead><tbody>`
        + (list.map(s => `<tr class="${s.printed_at ? 'stk-done' : ''}">
        <td><input type="checkbox" ${STK.ticked.has(s.key) ? 'checked' : ''} onchange="stkTick('${s.key}',this.checked)"></td>
        <td><b>${esc(s.inv_no)}</b>${s.status !== 'sent' ? '<div class="di-small">not in Tally yet</div>' : ''}</td>
        <td style="white-space:nowrap">${dmy(s.inv_date || '')}</td><td>${esc(s.customer)}</td><td><b>${esc(s.part)}</b></td>
        <td><input class="stk-in stk-name" value="${esc(s.name)}" onchange="stkChange('${s.key}','name',this.value)"></td>
        <td class="num">${num(s.total)}</td>
        <td class="num"><input class="stk-in stk-n" inputmode="numeric" value="${s.boxes ?? ''}" onchange="stkChange('${s.key}','boxes',this.value)"></td>
        <td class="num"><input class="stk-in stk-n" inputmode="numeric" value="${s.per_box ?? ''}" onchange="stkChange('${s.key}','per_box',this.value)">${each(s)}</td>
        <td class="di-small">${s.printed_at ? `${esc(when(s.printed_at))}<div>${esc(s.printed_by || '')}${s.prints > 1 ? ` · ${s.prints} times` : ''}</div>` : ''}</td>
        <td style="white-space:nowrap"><button class="btn btn-sm btn-outline" onclick="stkPrint(['${s.key}'])">Print ${s.each.length || ''}</button>
            ${s.printed_at ? `<button class="btn btn-sm btn-danger-text" title="Back to Not printed" onclick="stkUndo('${s.key}')">↺</button>` : ''}</td></tr>`).join('')
        || `<tr><td colspan="11" class="muted-cell">${STK.show === 'todo' ? 'Every sticker in these dates is printed.' : 'No invoice in these dates.'}</td></tr>`) + '</tbody>';
}

function stkTick(k, on) { on ? STK.ticked.add(k) : STK.ticked.delete(k); renderStickers(); }
function stkTickAll(on) { stkShown().forEach(s => on ? STK.ticked.add(s.key) : STK.ticked.delete(s.key)); renderStickers(); }

async function stkChange(key, field, value) {
    let r;
    try { r = await apiJson('/api/drinv/stickers/change', 'POST', { key, [field]: value }); }
    catch (e) { return showToast(e.message, 'danger'); }
    const i = STK.data.stickers.findIndex(s => s.key === key);
    if (i >= 0 && r && r.key) STK.data.stickers[i] = r;
    renderStickers();
}

// opens the stickers in a new tab with the print box, and marks them printed
async function stkPrint(keys) {
    keys = keys.filter(k => { const s = STK.data.stickers.find(x => x.key === k); return s && s.each.length; });
    if (!keys.length) return showToast('Nothing to print: give the number of boxes first', 'warning');
    window.open('/api/drinv/stickers/print?mode=print&keys=' + encodeURIComponent(keys.join(',')), '_blank');
    try { await apiJson('/api/drinv/stickers/printed', 'POST', { keys }); } catch (e) { return showToast(e.message, 'danger'); }
    keys.forEach(k => STK.ticked.delete(k));
    loadStickers();
}
function stkPrintTicked() {
    const keys = stkShown().filter(s => STK.ticked.has(s.key)).map(s => s.key);
    if (!keys.length) return showToast('Tick the invoices first', 'warning');
    stkPrint(keys);
}
function stkPrintShown() { stkPrint(stkShown().map(s => s.key)); }
async function stkUndo(key) {
    try { await apiJson('/api/drinv/stickers/printed', 'POST', { keys: [key], undo: true }); } catch (e) { return showToast(e.message, 'danger'); }
    loadStickers();
}

async function stkSaveSize() {
    const b = { width: stkEl('stk-w').value, height: stkEl('stk-h').value, layout: stkEl('stk-layout').value,
        cols: stkEl('stk-cols').value, rows: stkEl('stk-rows').value };
    try { await apiJson('/api/drinv/stickers/settings', 'POST', b); } catch (e) { return showToast(e.message, 'danger'); }
    stkEl('stk-grid').style.display = b.layout === 'a4' ? '' : 'none';
    showToast('Sticker size saved', 'success');
}
