// DC item master: add / change / delete / import the items a DC can carry.
const MI = { items: [], parties: [], sel: new Set(), edit: null };

async function miLoad() {
    try { const d = await api('/api/dc/master'); MI.items = d.items; MI.parties = d.parties; }
    catch (e) { return showToast(e.message, 'danger'); }
    MI.sel.clear();
    const ps = [...new Set(MI.items.map(x => x.party).filter(Boolean))].sort();
    const cur = $('mi-party').value;
    $('mi-party').innerHTML = '<option value="">All parties</option><option value="-">No party</option>' +
        ps.map(p => `<option value="${esc(p)}">${esc(p)}</option>`).join('');
    $('mi-party').value = cur;
    $('mi-parties').innerHTML = MI.parties.map(p => `<option value="${esc(p)}">`).join('');
    $('mi-units').innerHTML = ((DC.meta && DC.meta.units) || ['KGS', 'MT', 'NOS', 'NO']).map(u => `<option value="${esc(u)}">`).join('');
    miRender();
}

function miRender() {
    $('items-n').textContent = MI.items.length;
    const words = $('mi-q').value.trim().toUpperCase().split(/\s+/).filter(Boolean);
    const p = $('mi-party').value;
    const list = MI.items.filter(x => (!p || (p === '-' ? !x.party : x.party === p)) &&
        words.every(w => `${x.item} ${x.party || ''} ${x.hsn || ''} ${x.descr || ''}`.toUpperCase().includes(w)));
    $('mi-del').style.display = MI.sel.size ? '' : 'none';
    $('mi-del').textContent = `Delete selected (${MI.sel.size})`;
    if (!MI.items.length) {
        $('mi-table').innerHTML = `<tbody><tr><td class="empty-state" style="padding:1.5rem">The master is empty, so DCs still suggest the items
            of past DCs. Press <b>Fill from past DCs</b> to copy those in (about every item sent before, with its last party, unit and rate),
            or <b>Import Excel / CSV</b>, or add items one by one.</td></tr></tbody>`;
        return;
    }
    const shown = list.slice(0, 500);
    const all = shown.length && shown.every(x => MI.sel.has(x.id));
    $('mi-table').innerHTML = `<thead><tr><th style="width:28px"><input type="checkbox" ${all ? 'checked' : ''} onchange="miSelAll(this.checked)"></th>
        <th>Item</th><th>Party</th><th>Unit</th><th class="r">Rate</th><th>HSN</th><th>Description</th><th>Last on a DC</th><th class="r">DCs</th></tr></thead><tbody>` +
        shown.map(x => `<tr class="click" onclick="miEdit(${x.id})">
            <td onclick="event.stopPropagation()"><input type="checkbox" ${MI.sel.has(x.id) ? 'checked' : ''} onchange="miSel(${x.id}, this.checked)"></td>
            <td><b>${esc(x.item)}</b></td><td>${esc(x.party || '')}</td><td>${esc(x.unit || '')}</td>
            <td class="r">${x.rate != null ? x.rate : ''}</td><td>${esc(x.hsn || '')}</td><td class="hint">${esc(x.descr || '')}</td>
            <td class="hint">${x.last ? dmy(x.last) : ''}</td><td class="r">${x.uses || ''}</td></tr>`).join('') + '</tbody>';
    $('mi-foot').innerHTML = `${list.length} of ${MI.items.length} items${list.length > 500 ? ' (first 500 shown - search to narrow)' : ''}. ` +
        'Import: an Excel or CSV with a header row. Needs an <b>Item</b> (or Part) column; Party, Unit, Rate, HSN and Description are optional. ' +
        'Items are matched by name: new ones are added, known ones updated where the sheet has a value.';
}

function miSel(id, on) { on ? MI.sel.add(id) : MI.sel.delete(id); miRender(); }
function miSelAll(on) {
    const words = $('mi-q').value.trim().toUpperCase().split(/\s+/).filter(Boolean), p = $('mi-party').value;
    MI.items.filter(x => (!p || (p === '-' ? !x.party : x.party === p)) &&
        words.every(w => `${x.item} ${x.party || ''} ${x.hsn || ''} ${x.descr || ''}`.toUpperCase().includes(w)))
        .slice(0, 500).forEach(x => on ? MI.sel.add(x.id) : MI.sel.delete(x.id));
    miRender();
}

function miEdit(id) {
    const x = id ? MI.items.find(i => i.id === id) : {};
    MI.edit = id || null;
    $('mi-title').textContent = id ? 'Change item' : 'Add item';
    $('mi-item').value = x.item || '';
    $('mi-p').value = x.party || '';
    $('mi-unit').value = x.unit || '';
    $('mi-rate').value = x.rate != null ? x.rate : '';
    $('mi-hsn').value = x.hsn || (id ? '' : (DC.meta && DC.meta.hsn) || '');
    $('mi-descr').value = x.descr || '';
    openModal('mi-modal');
    setTimeout(() => $('mi-item').focus(), 50);
}

async function miSave() {
    const b = { item: $('mi-item').value, party: $('mi-p').value, unit: $('mi-unit').value, rate: $('mi-rate').value,
        hsn: $('mi-hsn').value, descr: $('mi-descr').value };
    try {
        await apiJson('/api/dc/master' + (MI.edit ? '/' + MI.edit : ''), MI.edit ? 'PUT' : 'POST', b);
        closeModal('mi-modal');
        showToast(MI.edit ? 'Item changed' : 'Item added', 'success');
        miLoad();
    } catch (e) { showToast(e.message, 'danger'); }
}

async function miDelete() {
    const n = MI.sel.size;
    if (!n || !(await confirmBox('Delete items?', `${n} item(s) will be removed from the master. DCs already made keep them.`))) return;
    try {
        await apiJson('/api/dc/master/delete', 'POST', { ids: [...MI.sel] });
        showToast(`${n} item(s) deleted`, 'success');
        miLoad();
    } catch (e) { showToast(e.message, 'danger'); }
}

async function miHistory() {
    const btn = $('btn-mi-hist');
    setBusy(btn, true, 'Copying…');
    try {
        const r = await apiJson('/api/dc/master/history', 'POST', {});
        showToast(`${r.added} item(s) added from past DCs (${r.seen} seen; items already here kept as they are)`, 'success', 6000);
        miLoad();
    } catch (e) { showToast(e.message, 'danger'); }
    setBusy(btn, false);
}

async function miImport(inp) {
    const f = inp.files[0];
    inp.value = '';
    if (!f) return;
    const data = await new Promise((ok, bad) => {
        const r = new FileReader();
        r.onload = () => ok(String(r.result).split(',')[1] || '');
        r.onerror = bad;
        r.readAsDataURL(f);
    });
    try {
        const r = await apiJson('/api/dc/master/import', 'POST', { name: f.name, data });
        showToast(`${f.name}: ${r.added} added, ${r.updated} updated, ${r.same} unchanged${r.skipped ? ', ' + r.skipped + ' blank rows skipped' : ''}`, 'success', 7000);
        miLoad();
    } catch (e) { showToast(e.message, 'danger', 7000); }
}

// the badge in the nav: how many items the master has
api('/api/dc/master').then(d => { MI.items = d.items; MI.parties = d.parties; $('items-n').textContent = d.items.length; }).catch(() => {});
