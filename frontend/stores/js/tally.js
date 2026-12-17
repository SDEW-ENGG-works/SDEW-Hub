// Stores > From Tally: Purchase and Receipt Note (GRN) lines from Tally -> 'came in' entries.
// Tally is reached like DC does it: the PC hub asks its own Tally; the website goes through the Tally bridge of
// the computer in use (localhost:9001).
const TL = { status: 'new', lines: [], counts: {}, pick: new Set(), item: {} };
const TL_BRIDGE = 'http://localhost:9001';
const TL_ON_SITE = !['localhost', '127.0.0.1'].includes(location.hostname);
const TL_BRIDGE_HELP = 'Tally is not reachable: the Tally bridge is not running on this computer (GRIN & Payments > Sources), or Tally is closed.';
const TL_TABS = [['new', 'To take'], ['taken', 'Taken into stores'], ['skipped', 'Not for stores'], ['all', 'All']];
const tlId = r => `${r.vkey}#${r.seq}`;

async function tlCall(xml) {
    if (!TL_ON_SITE) return (await apiJson('/api/stores/tally', 'POST', { xml })).text;
    let r;
    try { r = await fetch(`${TL_BRIDGE}/tally`, { method: 'POST', body: xml }); } catch (e) { throw new Error(TL_BRIDGE_HELP); }
    const text = await r.text();
    if (!r.ok) { let m = text; try { m = JSON.parse(text).error; } catch (e) { /* text */ } throw new Error(m); }
    return text;
}

async function tlAnswer(xml) {
    const text = await tlCall(xml);
    const gz = await gzipB64(text);
    return gz ? { gz } : { text };
}

async function tallyCount() {
    try { const d = await api('/api/stores/tally/lines?status=new&from=9999-01-01'); $('tally-n').textContent = d.counts.new || 0; } catch (e) { /* no badge */ }
}

async function loadTally() {
    let d;
    try {
        const q = new URLSearchParams({ status: TL.status });
        d = await api('/api/stores/tally/lines?' + q);
    } catch (e) { return showToast(esc(e.message), 'danger'); }
    TL.lines = d.lines; TL.counts = d.counts;
    TL.pick = new Set(d.lines.filter(r => r.offer).map(tlId));
    TL.item = {};
    $('tally-n').textContent = d.counts.new || 0;
    const p = d.pulled || {};
    $('tl-last').textContent = p.at ? `Last pulled ${when(p.at)}: ${dmy(p.last_from)} to ${dmy(p.last_to)}${p.company ? ' · ' + p.company : ''}` : 'Not pulled yet';
    if (!$('tl-to').value) $('tl-to').value = today();
    if (!$('tl-from').value) {
        const f = p.last_to ? new Date(new Date(p.last_to).getTime() - 3 * 86400000) : new Date(Date.now() - 30 * 86400000);
        $('tl-from').value = `${f.getFullYear()}-${String(f.getMonth() + 1).padStart(2, '0')}-${String(f.getDate()).padStart(2, '0')}`;      // a few days back: vouchers entered late in Tally come too
    }
    const comps = d.companies || [];
    $('tl-comp-wrap').style.display = comps.length > 1 ? '' : 'none';
    if (comps.length > 1 && !$('tl-comp').options.length) $('tl-comp').innerHTML = comps.map(c => `<option>${esc(c)}</option>`).join('');
    $('tl-tabs').innerHTML = TL_TABS.map(([k, l]) => `<button class="st-chip ${k === TL.status ? 'on' : ''}" onclick="TL.status='${k}';loadTally()">${l}${k !== 'all' ? ` (${d.counts[k] || 0})` : ''}</button>`).join('');
    drawTally();
}

function tlFilter() { drawTally(); }

function tlNotes(r) {
    const n = [];
    if (r.cancelled) n.push('<span class="st-red">cancelled in Tally</span>');
    if (r.via_grn) n.push(`received on GRN ${esc(r.via_grn)}${r.grn_here ? '' : ' (that GRN is not pulled here)'}: take the GRN, not this`);
    if (r.maybe_typed) n.push(`<span class="st-red">typed by hand already?</span> came in ${dmy(r.maybe_typed.mdate)}${r.maybe_typed.ref ? ' · ' + esc(r.maybe_typed.ref) : ''}`);
    if (r.status === 'taken') {
        n.push(r.move_removed ? '<span class="st-red">the stores entry was removed (Register)</span>' : `in stores as ${esc(r.m_item || '')}`);
        if (r.gone) n.push('<span class="st-red">no longer in Tally (deleted or moved there)</span>');
        if (r.changed) n.push('<span class="st-red">Tally now has another quantity: change the entry in Register</span>');
    }
    if (r.order_no) n.push('PO ' + esc(r.order_no));
    return n.join('<br>');
}

function drawTally() {
    const q = ($('tl-q').value || '').trim().toUpperCase();
    const rows = TL.lines.filter(r => !q || [r.item, r.party, r.vno, r.match_item].some(x => String(x || '').toUpperCase().includes(q)));
    const open = r => r.status !== 'taken' && !r.cancelled;
    $('tl-table').innerHTML = `<thead><tr><th><input type="checkbox" onchange="tlAll(this.checked)" title="Tick all shown"></th><th>Date</th><th>Voucher</th><th>Supplier</th>
        <th>Tally item</th><th class="num">How many</th><th>Goes to (Stores part)</th><th>Note</th></tr></thead><tbody>`
        + (rows.map(r => {
            const id = tlId(r);
            const goes = open(r)
                ? `<input type="text" list="dl-items" value="${esc(TL.item[id] ?? r.match_item ?? '')}" placeholder="new part: ${esc(r.item)}"
                    onchange="TL.item[${jsArg(id)}]=this.value" style="width:100%;min-width:200px;padding:.25rem .4rem;border:1px solid ${r.match_key ? '#cbd5e1' : '#f59e0b'};border-radius:6px;font:inherit;font-size:.82rem">
                   <span class="hint no-margin">${r.match_key ? `matched by ${esc(r.match_how)}` : 'not in the master: becomes a new part unless you pick one'}</span>`
                : esc(r.match_item || '');
            return `<tr class="${r.cancelled ? 'st-removed' : ''}">
                <td>${open(r) ? `<input type="checkbox" ${TL.pick.has(id) ? 'checked' : ''} onchange="tlPick(${jsArg(id)}, this.checked)">` : ''}</td>
                <td>${dmy(r.vdate)}</td><td>${esc(r.vtype)} <b>${esc(r.vno)}</b>${r.reference ? `<br><span class="hint no-margin">${esc(r.reference)}</span>` : ''}</td>
                <td class="st-clip" title="${esc(r.party)}">${esc(r.party)}</td><td>${esc(r.item)}${r.godown ? `<br><span class="hint no-margin">${esc(r.godown)}</span>` : ''}</td>
                <td class="num">${units(r)}</td><td>${goes}</td><td class="hint no-margin">${tlNotes(r)}</td></tr>`;
        }).join('') || `<tr><td colspan="8" class="muted-cell">${TL.status === 'new' ? 'Nothing to take: pull from Tally.' : 'None.'}</td></tr>`) + '</tbody>';
    tlActions();
}

function tlPick(id, on) { if (on) TL.pick.add(id); else TL.pick.delete(id); tlActions(); }
function tlAll(on) {
    const q = ($('tl-q').value || '').trim().toUpperCase();
    TL.lines.filter(r => r.status !== 'taken' && !r.cancelled && (!q || [r.item, r.party, r.vno, r.match_item].some(x => String(x || '').toUpperCase().includes(q))))
        .forEach(r => (on ? TL.pick.add(tlId(r)) : TL.pick.delete(tlId(r))));
    drawTally();
}

function tlActions() {
    const n = TL.lines.filter(r => TL.pick.has(tlId(r))).length;
    $('tl-sel').textContent = n ? `${n} ticked` : '';
    const b = [];
    if (TL.status !== 'taken') b.push(`<button class="btn btn-primary btn-sm" id="tl-take" ${n ? '' : 'disabled'} onclick="takeTally()">Take into stores</button>`);
    if (TL.status === 'new' || TL.status === 'all') b.push(`<button class="btn btn-outline btn-sm" ${n ? '' : 'disabled'} onclick="skipTally(false)">Not for stores</button>`);
    if (TL.status === 'skipped') b.push(`<button class="btn btn-outline btn-sm" ${n ? '' : 'disabled'} onclick="skipTally(true)">Back to take</button>`);
    $('tl-actions').innerHTML = b.join(' ');
}

function tlPicked() {
    return TL.lines.filter(r => TL.pick.has(tlId(r))).map(r => ({ vkey: r.vkey, seq: r.seq, item: TL.item[tlId(r)] ?? '' }));
}

async function takeTally() {
    const ls = tlPicked();
    if (!ls.length) return;
    const typed = TL.lines.filter(r => TL.pick.has(tlId(r)) && (r.maybe_typed || r.via_grn)).length;
    if (typed && !await confirmBox(`${typed} ticked line(s) may be in stores already`,
        'They look typed by hand already, or came in on a GRN. Taking them too counts them twice. Take them anyway?')) return;
    setBusy($('tl-take'), true, 'Taking…');
    try {
        const d = await apiJson('/api/stores/tally/take', 'POST', { lines: ls });
        showToast(`${d.taken} line(s) taken into stores` + (d.skipped.length ? `. Not taken: ${esc(d.skipped.join('; '))}` : ''), d.skipped.length ? 'info' : 'success', 8000);
        await Promise.all([loadStockMap(), loadMeta()]);
        loadTally();
    } catch (e) { showToast(esc(e.message), 'danger', 8000); setBusy($('tl-take'), false); }
}

async function skipTally(undo) {
    const ls = tlPicked();
    if (!ls.length) return;
    try {
        const d = await apiJson('/api/stores/tally/skip', 'POST', { lines: ls, undo });
        showToast(`${d.changed} line(s) ${undo ? 'back to take' : 'marked not for stores'}`, 'success');
        loadTally();
    } catch (e) { showToast(esc(e.message), 'danger'); }
}

async function pullTally() {
    const from = $('tl-from').value, to = $('tl-to').value;
    if (!from || !to) return showToast('Choose From and To', 'danger');
    const q = new URLSearchParams({ from, to });
    if ($('tl-comp-wrap').style.display !== 'none') q.set('company', $('tl-comp').value);
    setBusy($('tl-pull'), true, 'Reading Tally…');
    const tot = { lines: 0, new: 0, gone: 0 };
    try {
        const p = await api('/api/stores/tally/plan?' + q);
        for (const [i, c] of p.chunks.entries()) {
            $('tl-progress').textContent = `Reading ${dmy(c.from)} to ${dmy(c.to)} (${i + 1} of ${p.chunks.length})…`;
            let ans, r;
            try { ans = await tlAnswer(c.xml); } catch (e) {
                if (/bridge|reachable|answering/i.test(e.message)) throw e;
                ans = await tlAnswer(c.xml_plain);
            }
            r = await apiJson('/api/stores/tally/save', 'POST', Object.assign({ from: c.from, to: c.to, company: p.company }, ans));
            if (r.ok === false) {          // a Tally that does not know $$IsPurchase / $$IsRcptNote: by the type names
                r = await apiJson('/api/stores/tally/save', 'POST', Object.assign({ from: c.from, to: c.to, company: p.company }, await tlAnswer(c.xml_plain)));
                if (r.ok === false) throw new Error('Tally: ' + r.error);
            }
            tot.lines += r.lines || 0; tot.new += r.new || 0; tot.gone += r.gone || 0;
        }
        await apiJson('/api/stores/tally/done', 'POST', Object.assign({ from, to, company: p.company }, tot));
        $('tl-progress').textContent = '';
        showToast(`Tally ${dmy(from)} to ${dmy(to)}: ${tot.lines} purchase / GRN lines, ${tot.new} new` + (tot.gone ? `; ${tot.gone} taken line(s) no longer in Tally` : ''), 'success', 7000);
        TL.status = 'new';
        loadTally();
    } catch (e) { $('tl-progress').textContent = ''; showToast(esc(e.message), 'danger', 10000); } finally { setBusy($('tl-pull'), false); }
}
