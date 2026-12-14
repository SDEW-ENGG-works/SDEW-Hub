// DC <-> Tally. Before a new DC is saved, the last month's Delivery Notes are read from Tally so the number is
// Tally's real last DC + 1. After saving, the DC goes to Tally as a Delivery Note (Create, then Alter when
// changed, Cancel / Delete when cancelled / deleted here). Website: through the Tally bridge on this computer.
const BRIDGE = 'http://localhost:9001';
const ON_SITE = !['localhost', '127.0.0.1'].includes(location.hostname);
const BRIDGE_HELP = 'Tally is not reachable: the Tally bridge is not running on this computer (GRIN & Payments > Sources), or Tally is closed.';

async function tallyCall(xml) {
    if (!ON_SITE) return (await apiJson('/api/dc/tally', 'POST', { xml })).text;
    let r;
    try { r = await fetch(`${BRIDGE}/tally`, { method: 'POST', body: xml }); } catch (e) { throw new Error(BRIDGE_HELP); }
    const text = await r.text();
    if (!r.ok) { let m = text; try { m = JSON.parse(text).error; } catch (e) { /* text */ } throw new Error(m); }
    return text;
}

async function gzipB64(text) {
    if (typeof CompressionStream === 'undefined') return null;
    const stream = new Blob([text]).stream().pipeThrough(new CompressionStream('gzip'));
    const buf = new Uint8Array(await new Response(stream).arrayBuffer());
    let bin = '';
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    return btoa(bin);
}

async function tallyAnswer(xml) {
    const text = await tallyCall(xml);
    const gz = await gzipB64(text);
    return gz ? { gz } : { text };
}

// 1. the true last DC number: the last month's Delivery Notes from Tally -> the hub (throws if Tally can't be reached)
async function pullLastNo() {
    const plan = await api('/api/dc/tally/pull-plan');
    let r = null;
    for (const c of plan.chunks) {
        let ans;
        try { ans = await tallyAnswer(c.xml); } catch (e) {
            if (/bridge|reachable|answering/i.test(e.message)) throw e;
            ans = await tallyAnswer(c.xml_plain);          // a Tally without the Durga fields
        }
        r = await apiJson('/api/dc/tally/pull-save', 'POST', Object.assign({ from: c.from, to: c.to }, ans));
        if (r.ok === false) throw new Error('Tally: ' + r.error);
    }
    return r;
}

async function syncNumber(btn) {
    if (btn) setBusy(btn, true, 'Reading Tally...');
    try {
        const r = await pullLastNo();
        showToast(`Tally's last DC is ${r.last || '-'}: the next DC is ${r.next}`, 'success', 6000);
        DC.meta = null; await loadMeta();
        if (!DC.cur && $('f-no')) $('f-no').value = DC.meta.next_no + ' (given when saved)';
        if ($('list-view').classList.contains('active')) loadList();
    } catch (e) { showToast(e.message, 'danger', 9000); }
    if (btn) setBusy(btn, false);
}

// 2. send a saved DC to Tally. action '' = what it needs (Create / Alter / Cancel). -> true when Tally took it
async function pushDc(id, action = '', quiet = false) {
    try {
        let p = await api(`/api/dc/notes/${id}/tally` + (action ? '?action=' + action : ''));
        if (p.need_template) {
            // first time: read the newest Delivery Note in Tally in full and copy its format
            const t = await learnFormat(p.requests);
            if (!quiet) showToast(`Tally DC format copied from ${t.learned_from}`, 'info', 5000);
            p = await api(`/api/dc/notes/${id}/tally` + (action ? '?action=' + action : ''));
        }
        let r = await apiJson(`/api/dc/notes/${id}/tally-result`, 'POST', Object.assign({ action: p.action }, await tallyAnswer(p.xml)));
        if (!r.ok && r.retry) {           // was never in Tally: create it
            p = await api(`/api/dc/notes/${id}/tally?action=${r.retry}`);
            r = await apiJson(`/api/dc/notes/${id}/tally-result`, 'POST', Object.assign({ action: p.action }, await tallyAnswer(p.xml)));
        }
        if (!r.ok && r.missing_items && r.missing_items.length) {
            if (await askItems(r.missing_items)) {
                const x = await apiJson(`/api/dc/notes/${id}/tally-items`, 'POST', { items: r.missing_items });
                await tallyCall(x.xml);
                r = await apiJson(`/api/dc/notes/${id}/tally-result`, 'POST', Object.assign({ action: p.action }, await tallyAnswer(p.xml)));
            }
        }
        if (r.ok) {
            showToast(`DC ${p.dc_no}: ${{ Create: 'made', Alter: 'changed', Cancel: 'cancelled', Delete: 'deleted' }[p.action] || 'sent'} in Tally`, 'success', 6000);
            return true;
        }
        showToast(`DC ${p.dc_no} not sent to Tally: ${r.error}`, 'danger', 12000);
    } catch (e) { showToast('DC not sent to Tally: ' + e.message, 'danger', 12000); }
    return false;
}

// the newest Delivery Notes from Tally, a few days first; only the last 5 vouchers are posted (the website takes
// at most 4.5 MB in one request)
async function learnFormat(reqs) {
    for (const r of reqs) {
        const text = await tallyCall(r.xml);
        const err = text.match(/<LINEERROR>([\s\S]*?)<\/LINEERROR>/);
        if (err) throw new Error('Tally: ' + err[1]);
        const vs = (text.match(/<VOUCHER\b[\s\S]*?<\/VOUCHER>/g) || []).filter(v => v.includes('<ALLINVENTORYENTRIES.LIST>'));
        if (!vs.length) continue;
        const body = '<ENVELOPE>' + vs.slice(-5).join('\n') + '</ENVELOPE>';
        const gz = await gzipB64(body);
        return apiJson('/api/dc/tally/template', 'POST', gz ? { gz } : { text: body });
    }
    throw new Error('Tally has no Delivery Note with items in the last 90 days to copy the format from');
}

async function askItems(names) {
    $('confirm-reason').style.display = 'none'; $('confirm-yes').textContent = 'Create them in Tally';
    return confirmBox(`Tally has no stock item ${names.join(', ')}`,
        'Create ' + (names.length > 1 ? 'these items' : 'this item') + ' in Tally (unit as on the DC, group Primary) and send the DC again?');
}

// the Tally line under the form title
function tallyBadge(d) {
    const el = $('dc-tally');
    if (!el) return;
    if (!d) { el.innerHTML = ''; return; }
    const s = d.tally_status || '';
    const txt = { sent: ['tally', 'In Tally'], changed: ['warn', 'Changed here - not yet in Tally'], cancelled: ['cancelled', 'Cancelled in Tally'],
        error: ['cancelled', 'Not in Tally'], '': ['warn', 'Not yet in Tally'] }[s] || ['warn', s];
    const need = d.status === 'cancelled' ? s === 'sent' || s === 'changed' : s !== 'sent';
    el.innerHTML = `<span class="dc-b ${txt[0]}">${txt[1]}</span>` + (d.tally_at && s === 'sent' ? ` <span class="hint">${esc(when(d.tally_at))}</span>` : '')
        + (d.tally_msg ? ` <span class="hint" style="color:#991b1b">${esc(d.tally_msg)}</span>` : '')
        + (need ? ` <button class="btn btn-sm btn-outline" id="btn-push" onclick="pushAgain()">Send to Tally</button>` : '');
}

async function pushAgain() {
    if (!DC.cur) return;
    const b = $('btn-push');
    setBusy(b, true, 'Sending...');
    await pushDc(DC.cur.id);
    await openDc(DC.cur.id);
}
