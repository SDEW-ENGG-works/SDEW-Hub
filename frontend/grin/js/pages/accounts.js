// Reminders > Accounts: the TAFE OUTSTANDING Excel + mail to TAFE's bill-passing team.
// The sheet is made by the server from the Status data (unpaid invoices; GRN DONE = the GRINed ones).

const ACC = { data: null, dirty: false };

function mailModeNow() {
    try { return localStorage.getItem('grin.mailMode') || 'buyers'; } catch (e) { return 'buyers'; }
}

function mailMode(m) {
    try { localStorage.setItem('grin.mailMode', m); } catch (e) { /* not remembered */ }
    document.getElementById('mails-buyers').style.display = m === 'buyers' ? '' : 'none';
    document.getElementById('mails-accounts').style.display = m === 'accounts' ? '' : 'none';
    document.getElementById('mm-buyers').classList.toggle('active', m === 'buyers');
    document.getElementById('mm-accounts').classList.toggle('active', m === 'accounts');
    if (m === 'accounts') loadAccounts(); else loadMails();
}
document.addEventListener('DOMContentLoaded', () => { if (mailModeNow() === 'accounts') mailMode('accounts'); });

const accAsOf = () => (document.getElementById('as-of').value ? `as_of=${document.getElementById('as-of').value}` : '');
const accL = n => { const v = parseFloat(n) || 0; return v >= 1e7 ? `₹${(v / 1e7).toFixed(2)} Cr` : v >= 1e5 ? `₹${(v / 1e5).toFixed(2)} L` : `₹${inr(v, 0)}`; };

async function loadAccounts() {
    try {
        ACC.data = await api(`/api/grin/accounts?${accAsOf()}`);
    } catch (e) {
        document.getElementById('acc-banners').innerHTML = `<div class="banner danger">${esc(e.message)}</div>`;
        return;
    }
    const d = ACC.data, s = d.settings;
    if (!ACC.dirty) accFill(s);
    const b = [];
    if (d.test_to) b.push(`<div class="banner info"><b>Test mode:</b> the mail goes to <b>${esc(d.test_to)}</b>, not to TAFE. Clear "Send test mails to" on Settings when you are happy.</div>`);
    if (!d.smtp.ready) b.push(`<div class="banner">Mail sending is not set up yet: connect the Gmail account (SMTP with an App Password) in the hub's settings, then Send works.</div>`);
    document.getElementById('acc-banners').innerHTML = b.join('');
    document.getElementById('acc-stats').innerHTML = `
        <div class="acc-stat"><small>Outstanding (not paid)</small><b>${accL(d.summary.all.value)}</b><span>${d.summary.all.n} invoices</span></div>
        <div class="acc-stat grn"><small>GRN done, not paid</small><b>${accL(d.summary.grn.value)}</b><span>${d.summary.grn.n} invoices</span></div>
        <div class="acc-stat dim"><small>Not GRINed yet</small><b>${accL(d.summary.all.value - d.summary.grn.value)}</b><span>${d.summary.all.n - d.summary.grn.n} invoices</span></div>`;
    document.getElementById('btn-acc-send').disabled = !d.smtp.ready;
    accHistory(d.history);
    accRender();
}

function accFill(s) {
    document.getElementById('acc-to').value = s.to;
    document.getElementById('acc-cc').value = s.cc;
    document.getElementById('acc-subject').value = s.subject;
    document.getElementById('acc-body').value = s.body;
    document.getElementById('acc-sig').value = s.signature;
    document.getElementById('acc-sh-all').checked = s.sheets.includes('all');
    document.getElementById('acc-sh-grn').checked = s.sheets.includes('grn');
}

function accForm() {
    return {
        to: document.getElementById('acc-to').value, cc: document.getElementById('acc-cc').value,
        subject: document.getElementById('acc-subject').value, body: document.getElementById('acc-body').value,
        signature: document.getElementById('acc-sig').value,
        sheets: ['all', 'grn'].filter(k => document.getElementById(`acc-sh-${k}`).checked),
    };
}

function accDirty() { ACC.dirty = true; accRender(); }

// the same look as the server's mail (services/accounts.py _html)
function accHtml(f) {
    const lines = f.signature.split('\n');
    const co = lines.findIndex(l => /engineering works|engg/i.test(l));
    const sig = lines.map((l, i) => {
        const t = esc(l);
        if (/^https?:\/\//.test(l.trim())) return `<a href="${t.trim()}" style="color:#6a1b9a">${t}</a>`;
        if (i === co) return `<b style="color:#7030a0">${t}</b>`;
        if (co < 0 || i < co) return t ? `<b>${t}</b>` : '';
        return t;
    });
    return `<div style="font-family:Verdana,Arial,sans-serif;font-size:13px;color:#000">${esc(f.body).replace(/\n/g, '<br>')}</div><br>
        <div style="font-family:'Times New Roman',serif;font-size:14px;color:#000">${sig.join('<br>')}</div>`;
}

function accRender() {
    if (!ACC.data) return;
    const f = accForm(), d = ACC.data;
    const list = v => (v || '').split(/[;,\s]+/).filter(a => a.includes('@'));
    const to = list(f.to), cc = list(f.cc);
    document.getElementById('acc-meta').innerHTML = `
        <div><span>To</span>${d.test_to ? `<b>${esc(d.test_to)}</b> <em>(test mode)</em>` : to.map(esc).join(', ') || '<em class="bad">no address</em>'}</div>
        ${cc.length && !d.test_to ? `<div><span>CC</span>${cc.map(esc).join(', ')}</div>` : ''}
        <div><span>From</span>${esc(d.smtp.sender || '(Gmail not connected)')}</div>
        <div><span>Subject</span><b>${esc(f.subject)}</b></div>`;
    document.getElementById('acc-preview').innerHTML = accHtml(f);
    const sheets = f.sheets.length ? f.sheets : ['grn'];
    const a = document.getElementById('acc-file');
    a.href = `/api/grin/accounts/xlsx?sheets=${sheets.join(',')}&${accAsOf()}`;
    document.getElementById('acc-file-name').textContent = `${d.file} · ${sheets.map(k => k === 'all' ? 'OUTSTANDING' : 'GRN DONE').join(' + ')}`;
}

async function accSave(quiet) {
    const btn = document.getElementById('btn-acc-save');
    setBusy(btn, true, 'Saving…');
    try {
        ACC.data = await apiJson('/api/grin/accounts', 'PUT', accForm());
        ACC.dirty = false;
        if (!quiet) showToast('Mail saved', 'success');
        setBusy(btn, false);
        accRender();
        return true;
    } catch (e) {
        showToast(e.message, 'danger', 8000);
        setBusy(btn, false);
        return false;
    }
}

function accReset() {
    accFill(ACC.data.defaults);
    accDirty();
    showToast('Standard mail put back - press Save to keep it', 'info');
}

async function accSend() {
    const d = ACC.data;
    if (!d) return;
    const f = accForm();
    const to = d.test_to || f.to;
    const sheets = (f.sheets.length ? f.sheets : ['grn']).map(k => k === 'all' ? `OUTSTANDING (${d.summary.all.n})` : `GRN DONE (${d.summary.grn.n})`).join(' + ');
    if (!(await confirmBox('Send the outstanding mail?', `To ${to}${!d.test_to && f.cc ? ` · CC ${f.cc}` : ''} — ${d.file}: ${sheets}`))) return;
    const btn = document.getElementById('btn-acc-send');
    setBusy(btn, true, 'Sending…');
    try {
        const asOf = document.getElementById('as-of').value;
        const r = await apiJson('/api/grin/accounts/send', 'POST', Object.assign(accForm(), { as_of: asOf || undefined }));
        ACC.dirty = false;
        showToast(r.test ? `Sent to the test address ${esc(r.to)}` : `Sent to ${esc(r.to)} with ${esc(r.file)}`, 'success', 6000);
    } catch (e) {
        showToast(e.message, 'danger', 9000);
    }
    setBusy(btn, false);
    loadAccounts();
}

function accHistory(h) {
    const cls = { Sent: 'active', Test: 'sent', Failed: 'inactive' };
    document.getElementById('acc-history').innerHTML = (h || []).length ? h.map(m => `<tr>
        <td>${esc(when(m.sent_at || m.created_at))}</td>
        <td><span class="status-badge ${cls[m.status] || 'muted'}">${esc(m.status)}</span>${m.error ? `<span class="sub" title="${esc(m.error)}"> ${esc(m.error.slice(0, 60))}</span>` : ''}</td>
        <td>${esc(m.to_addr || '')}</td><td style="white-space:normal;max-width:320px;font-size:0.74rem">${esc(m.cc || '')}</td>
        <td style="font-size:0.78rem">${esc(m.note || '')}</td></tr>`).join('')
        : '<tr><td colspan="5" class="muted-cell">Not sent from the hub yet</td></tr>';
}
