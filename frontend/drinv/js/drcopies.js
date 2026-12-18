// DR copies tab: TAFE's Delivery Request page (TAFE copy + Vendor copy on one A4) for the DRs ticked, printed in bulk.
const DRC = { data: null, plant: '', show: 'todo', open: 'sent', ticked: new Set(), q: '' };
const drcEl = id => document.getElementById(id);

// a loading cover over the tab while the hub answers
function drcBusy(msg) {
    const el = drcEl('drc-loading');
    if (!el) return;
    el.style.display = msg ? 'flex' : 'none';
    if (msg) el.querySelector('span').textContent = msg;
}

async function loadDrCopies() {
    const p = new URLSearchParams({ since: drcEl('drc-from').value || '', until: drcEl('drc-to').value || '' });
    drcBusy('Loading DRs…');
    try { DRC.data = await api('/api/drinv/drcopies?' + p); } catch (e) { drcBusy(''); return showToast(e.message, 'danger'); }
    drcBusy('');
    renderDrCopies();
}

// Sent to Tally: the dates are the invoice dates (blank = all)
function drcInDates(iso) {
    const f = drcEl('drc-from').value, t = drcEl('drc-to').value;
    return (!f || (iso || '') >= f) && (!t || (iso || '') <= t);
}

function drcShown() {
    const q = DRC.q.trim().toUpperCase();
    return (DRC.data ? DRC.data.drs : []).filter(d =>
        (!DRC.plant || d.plant === DRC.plant) &&
        (DRC.open === 'all' || (DRC.open === 'sent' ? d.sent && drcInDates(d.sent_date) : d.pending)) &&
        (DRC.show === 'all' || (DRC.show === 'todo') === !d.printed_at) &&
        (!q || `${d.dr_no} ${d.parts} ${d.invoices.join(' ')} ${d.lines.map(l => l.part_name + ' ' + l.order_no).join(' ')}`.toUpperCase().includes(q)));
}

function renderDrCopies() {
    if (!DRC.data) return;
    const all = DRC.data.drs, list = drcShown();
    const todo = all.filter(d => !d.printed_at && (DRC.open === 'all' || (DRC.open === 'sent' ? d.sent && drcInDates(d.sent_date) : d.pending)));
    const list2 = DRC.open === 'sent' ? [...list].sort((a, b) => (b.sent_date || '').localeCompare(a.sent_date || '') || b.dr_no.localeCompare(a.dr_no)) : list;
    const chip = (grp, k, label) => `<button class="dc-chip ${DRC[grp] === k ? 'on' : ''}" onclick="DRC.${grp}='${k}';renderDrCopies()">${label}</button>`;
    drcEl('drc-plants').innerHTML = chip('plant', '', 'All plants') + DRC.data.plants.map(p =>
        chip('plant', p, `${esc(p)} <b>${todo.filter(d => d.plant === p).length}</b>`)).join('');
    // every chip shows how many DRs it would list (with the plant and the other chip group as they are)
    const inOpen = (d, o) => o === 'all' || (o === 'sent' ? d.sent && drcInDates(d.sent_date) : d.pending);
    const inShow = (d, s) => s === 'all' || (s === 'todo') === !d.printed_at;
    const nOpen = o => all.filter(d => (!DRC.plant || d.plant === DRC.plant) && inOpen(d, o) && inShow(d, DRC.show)).length;
    const nShow = s => all.filter(d => (!DRC.plant || d.plant === DRC.plant) && inOpen(d, DRC.open) && inShow(d, s)).length;
    drcEl('drc-show').innerHTML = chip('open', 'sent', `Sent to Tally <b>${nOpen('sent')}</b>`) + chip('open', 'pending', `Pending DRs <b>${nOpen('pending')}</b>`)
        + chip('open', 'all', `All DRs <b>${nOpen('all')}</b>`) + ' '
        + chip('show', 'todo', `Not printed <b>${nShow('todo')}</b>`) + chip('show', 'done', `Printed <b>${nShow('done')}</b>`) + chip('show', 'all', `All <b>${nShow('all')}</b>`);
    const ticked = list.filter(d => DRC.ticked.has(d.dr_no));
    drcEl('drc-sel').textContent = (ticked.length ? `${ticked.length} DR(s) ticked · ` : '')
        + (DRC.data.fetched ? `Pending DRs read from TAFE Channel ${when(DRC.data.fetched)}` : '');
    drcEl('drc-bulk').textContent = `Print all shown (${list.length})`;
    drcEl('drc-bulk').disabled = !list.length;
    const lines = d => d.lines.map(l => `<div><b>${esc(l.part)}</b> ${esc(l.part_name)} <span class="di-small">· ${esc(l.order_no)} · ${num(l.qty)} nos${l.req != null ? ` (${num(l.req)} × ${num(l.unit_size)} ${esc(l.bin)})` : ''}</span></div>`).join('');
    drcEl('drc-table').innerHTML = `<thead><tr><th><input type="checkbox" onchange="drcTickAll(this.checked)" ${list.length && list.every(d => DRC.ticked.has(d.dr_no)) ? 'checked' : ''}></th>
        <th>DR no</th><th>Issued</th><th>Plant</th><th>Parts</th><th>Status</th><th>Invoice</th><th>Printed</th><th></th></tr></thead><tbody>`
        + (list2.map(d => `<tr class="${d.printed_at ? 'stk-done' : ''}">
        <td><input type="checkbox" ${DRC.ticked.has(d.dr_no) ? 'checked' : ''} onchange="drcTick('${esc(d.dr_no)}',this.checked)"></td>
        <td><b>${esc(d.dr_no)}</b>${d.source === 'upload' ? `<div class="di-small">${/^MAN/i.test(d.dr_no) ? 'manual DR (filled from the invoice)' : 'from the uploaded DR'}</div>` : ''}</td>
        <td style="white-space:nowrap">${dmy(d.issue_date || '')}</td><td>${esc(d.plant)}</td><td>${lines(d)}</td>
        <td class="di-small">${esc(d.status)}</td><td>${d.sent_invoices.length ? d.sent_invoices.map(i => `<b>${esc(i.inv_no)}</b> <span class="di-small">${dmy(i.inv_date || '')} · in Tally</span>`).join('<br>') : d.invoices.map(esc).join(', ')}</td>
        <td class="di-small">${d.printed_at ? `${esc(when(d.printed_at))}<div>${esc(d.printed_by || '')}${d.prints > 1 ? ` · ${d.prints} times` : ''}</div>` : ''}</td>
        <td style="white-space:nowrap"><button class="btn btn-sm btn-outline" onclick="drcPrint(['${esc(d.dr_no)}'])">Print</button>
            <button class="btn btn-sm btn-outline" title="See it without printing" onclick="drcView('${esc(d.dr_no)}')">View</button>
            ${d.printed_at ? `<button class="btn btn-sm btn-danger-text" title="Back to Not printed" onclick="drcUndo('${esc(d.dr_no)}')">↺</button>` : ''}</td></tr>`).join('')
        || `<tr><td colspan="9" class="muted-cell">${DRC.show === 'todo' ? 'Every DR shown here is printed.' : 'No DR in these dates.'}</td></tr>`) + '</tbody>';
}

function drcTick(k, on) { on ? DRC.ticked.add(k) : DRC.ticked.delete(k); renderDrCopies(); }
function drcTickAll(on) { drcShown().forEach(d => on ? DRC.ticked.add(d.dr_no) : DRC.ticked.delete(d.dr_no)); renderDrCopies(); }
function drcView(no) { window.open('/api/drinv/drcopies/print?mode=view&nos=' + encodeURIComponent(no), '_blank'); }

// opens the DR copies in a new tab with the print box, and marks them printed
async function drcPrint(nos) {
    if (!nos.length) return showToast('Tick the DRs first', 'warning');
    if (nos.length > 20 && !confirm(`Print ${nos.length} DR copies (${nos.length} A4 pages) and mark them printed?`)) return;
    window.open('/api/drinv/drcopies/print?mode=print&nos=' + encodeURIComponent(nos.join(',')), '_blank');
    try { await apiJson('/api/drinv/drcopies/printed', 'POST', { nos }); } catch (e) { return showToast(e.message, 'danger'); }
    nos.forEach(k => DRC.ticked.delete(k));
    loadDrCopies();
}
// ticked printed DRs back to Not printed (e.g. after a print that did not come out)
async function drcUndoTicked() {
    const nos = drcShown().filter(d => DRC.ticked.has(d.dr_no) && d.printed_at).map(d => d.dr_no);
    if (!nos.length) return showToast('Tick printed DRs first (Printed list)', 'warning');
    if (!confirm(`Put ${nos.length} DR(s) back to Not printed?`)) return;
    drcBusy('Saving…');
    try { await apiJson('/api/drinv/drcopies/printed', 'POST', { nos, undo: true }); } catch (e) { drcBusy(''); return showToast(e.message, 'danger'); }
    nos.forEach(k => DRC.ticked.delete(k));
    loadDrCopies();
}
function drcPrintTicked() { drcPrint(drcShown().filter(d => DRC.ticked.has(d.dr_no)).map(d => d.dr_no)); }
function drcPrintShown() { drcPrint(drcShown().map(d => d.dr_no)); }
async function drcUndo(no) {
    try { await apiJson('/api/drinv/drcopies/printed', 'POST', { nos: [no], undo: true }); } catch (e) { return showToast(e.message, 'danger'); }
    loadDrCopies();
}
