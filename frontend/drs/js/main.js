// Pending DRs: TAFE Channel's DR Itemwise Report (last 90 days, every TAFE plant), fetched by the hub.
const DR = { data: null, plant: '', status: '', view: 'drs', q: '', busy: false };
const ST = { 'OPEN': ['open', 'Open'], 'PENDING FOR INVOICE UPDATION': ['inv', 'Pending for invoice updation'],
    'PENDING FOR LR UPDATION': ['lr', 'Pending for LR updation'] };
const stb = s => { const x = ST[s] || ['grey', s]; return `<span class="dr-b ${x[0]}">${esc(x[1])}</span>`; };
const q0 = n => (parseFloat(n) || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
function todayIsoDr() { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); }
const ageCls = a => a == null ? '' : a <= 7 ? 'a-0' : a <= 15 ? 'a-1' : a <= 30 ? 'a-2' : 'a-3';

async function load(auto = true) {
    try { DR.data = await api('/api/drs/summary'); } catch (e) { return showToast(e.message, 'danger'); }
    render();
    if (auto && DR.data.stale && !DR.busy) fetchNow(true);
}

function render() {
    const d = DR.data;
    const f = d.fetched ? new Date(d.fetched) : null;
    const today = d.today || todayIsoDr();
    document.getElementById('dr-when').innerHTML = `<div class="dr-range">
            <span class="rg"><small>From</small><b>${dmy(d.since)}</b></span><i>→</i>
            <span class="rg"><small>To</small><b>${dmy(today)}</b></span>
            <span class="rg today"><small>Today</small><b>${esc(dayName(today))} ${dmy(today)}</b></span>
            <span class="rg-n">${d.days} days of DRs</span></div>` + (f
        ? `Fetched from TAFE Channel <b>${esc(f.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }))}</b>
           ${d.stale ? '<span class="old">· older than ' + d.stale_hours + ' hours</span>' : ''}`
        : 'Not fetched from TAFE Channel yet - press Fetch now.');
    const card = (key, title, p) => {
        const a = p.age || {}, tot = Object.values(a).reduce((x, y) => x + y, 0) || 1;
        const sts = d.statuses.map(s => (p.status || {})[s] ? `${stb(s)}<b style="font-size:.78rem">${p.status[s]}</b>` : '').join(' ');
        return `<div class="dr-card ${DR.plant === key ? 'on' : ''}" onclick="DR.plant='${key}';render()">
            <h3>${title}</h3>
            <div class="big">${p.pending || 0}<small>pending DRs</small></div>
            ${(() => {   // today's DRs + the older ones = the total, DRs and nos
                const t = d.today || todayIsoDr(), ls = d.pending.filter(r => !key || r.plant === key);
                const tn = ls.filter(r => r.issue_date === t), on = ls.filter(r => r.issue_date !== t);
                const sq = a => q0(a.reduce((x, r) => x + (r.qty || 0), 0));
                return `<div class="dr-split"><span><small>Today · ${dmy(t).slice(0, 5)}</small><b>${tn.length}</b><em>${sq(tn)} nos</em></span><i>+</i>
                    <span><small>Old</small><b>${on.length}</b><em>${sq(on)} nos</em></span><i>=</i>
                    <span class="tot"><small>Total</small><b>${ls.length}</b><em>${sq(ls)} nos</em></span></div>`;
            })()}
            <div class="sub">${q0(p.pending_qty)} nos · ${p.drs || 0} DRs in 90 days${p.oldest ? ` · oldest ${dmy(p.oldest)}` : ''}${p.lr_wait ? ` · ${p.lr_wait} invoiced, waiting for LR (not counted)` : ''}</div>
            <div class="st">${sts || '<span class="muted">nothing pending</span>'}</div>
            <div class="dr-age">${['0-7', '8-15', '16-30', '31+'].map((k, i) => `<span class="a${i}" style="width:${100 * (a[k] || 0) / tot}%" title="${k} days: ${a[k] || 0}"></span>`).join('')}</div>
            <div class="dr-age-l"><span>0-7 d: ${a['0-7'] || 0}</span><span>8-15: ${a['8-15'] || 0}</span><span>16-30: ${a['16-30'] || 0}</span><span>31+: ${a['31+'] || 0}</span></div>
        </div>`;
    };
    const by = Object.fromEntries(d.plants.map(p => [p.plant, p]));
    const all = { pending: d.total.pending, pending_qty: d.total.pending_qty, drs: d.total.drs, status: {}, age: {} };
    d.plants.forEach(p => {
        Object.entries(p.status).forEach(([k, v]) => { all.status[k] = (all.status[k] || 0) + v; });
        Object.entries(p.age).forEach(([k, v]) => { all.age[k] = (all.age[k] || 0) + v; });
        if (p.oldest && (!all.oldest || p.oldest < all.oldest)) all.oldest = p.oldest;
        all.lr_wait = (all.lr_wait || 0) + (p.lr_wait || 0);
    });
    // MDU and DBR always; the other plants once TAFE Channel has DRs for them
    const keys = (d.order || ['MDU', 'DBR']).filter(k => ['MDU', 'DBR'].includes(k) || by[k]);
    const lab = d.labels || {};
    document.getElementById('dr-cards').innerHTML = card('', `Total (${keys.join(' + ')})`, all) +
        keys.map(k => card(k, `${k} · ${lab[k] || ''}`, by[k] || {})).join('');
    const chips = (id, list, cur, set) => {
        document.getElementById(id).innerHTML = list.map(([k, l, n]) =>
            `<button class="dr-chip ${cur === k ? 'on' : ''}" onclick="${set}='${k}';render()">${esc(l)}${n != null ? ` <b>${n}</b>` : ''}</button>`).join('');
    };
    const pend = d.pending.filter(r => !DR.plant || r.plant === DR.plant);
    chips('dr-plant', [['', 'All plants'], ...keys.map(k => [k, k])], DR.plant, 'DR.plant');
    chips('dr-status', [['', 'All pending', pend.length], ...d.statuses.map(s => [s, ST[s][1], pend.filter(r => r.status === s).length])], DR.status, 'DR.status');
    chips('dr-view', [['drs', 'DR list'], ['parts', 'By part']], DR.view, 'DR.view');
    renderTable();
}

function shown() {
    const q = (DR.q || '').toLowerCase().trim();
    return DR.data.pending.filter(r => (!DR.plant || r.plant === DR.plant) && (!DR.status || r.status === DR.status) &&
        (!q || [r.dr_no, r.part, r.part_name, r.order_no].some(x => (x || '').toLowerCase().includes(q))));
}

function renderTable() {
    const t = document.getElementById('dr-table');
    const rs = shown();
    if (DR.view === 'parts') {
        const m = {};
        rs.forEach(r => {
            const k = `${r.plant}|${r.part}`;
            const x = m[k] = m[k] || { plant: r.plant, part: r.part, name: r.part_name, drs: 0, qty: 0, oldest: r.issue_date, age: r.age };
            x.drs++; x.qty += r.qty || 0;
            if (r.issue_date < x.oldest) { x.oldest = r.issue_date; x.age = r.age; }
        });
        const ps = Object.values(m).sort((a, b) => b.drs - a.drs || (b.age || 0) - (a.age || 0));
        t.innerHTML = `<thead><tr><th>Plant</th><th>Part</th><th>Part name</th><th class="num">Pending DRs</th><th class="num">Quantity</th>
            <th>Oldest DR</th><th class="num">Age</th></tr></thead><tbody>` + ps.map(x => `<tr><td><b>${esc(x.plant)}</b></td>
            <td class="mono">${esc(x.part)}</td><td>${esc(x.name)}</td><td class="num"><b>${x.drs}</b></td><td class="num">${q0(x.qty)}</td>
            <td>${dmy(x.oldest)}</td><td class="num age ${ageCls(x.age)}">${x.age ?? ''} d</td></tr>`).join('') + '</tbody>';
        document.getElementById('dr-foot').textContent = `${ps.length} part(s), ${rs.length} pending DR(s), ${q0(rs.reduce((a, r) => a + (r.qty || 0), 0))} nos.`;
        return;
    }
    t.innerHTML = `<thead><tr><th>Plant</th><th>DR no</th><th>Issued</th><th class="num">Age</th><th>PO</th><th>Part</th><th>Part name</th>
        <th>Bin / box</th><th class="num">Units × size</th><th class="num">Quantity</th><th>Status</th><th>Arrival</th></tr></thead><tbody>` +
        rs.map(r => `<tr><td><b>${esc(r.plant)}</b></td><td><span class="drno">${esc(r.dr_no)}</span></td>
            <td>${dmy(r.issue_date)} <span class="muted">${esc(r.issue_time || '')}</span></td>
            <td class="num age ${ageCls(r.age)}">${r.age ?? ''} d</td><td class="mono">${esc(r.order_no)}</td><td class="mono">${esc(r.part)}</td>
            <td>${esc(r.part_name)}</td><td>${esc(r.bin)}</td><td class="num">${q0(r.req_units)} × ${q0(r.unit_size)}</td>
            <td class="num"><b>${q0(r.qty)}</b></td><td>${stb(r.status)}</td><td>${r.arrival ? dmy(r.arrival) : ''}</td></tr>`).join('') + '</tbody>';
    document.getElementById('dr-foot').textContent = `${rs.length} pending DR(s), ${q0(rs.reduce((a, r) => a + (r.qty || 0), 0))} nos.`;
}

// Fetch now: one call reads as many 30-day searches as fit (the website stops a call at 5 minutes); carry on until done
async function fetchNow(auto = false) {
    if (DR.busy) return;
    DR.busy = true;
    const btn = document.getElementById('btn-fetch');
    setBusy(btn, true, 'Fetching…');
    const log = document.getElementById('dr-log');
    log.style.display = '';
    log.textContent = (auto ? 'Data older than 3 hours - fetching from TAFE Channel by itself…\n' : 'Fetching from TAFE Channel…\n');
    let done = [];
    try {
        for (let i = 0; i < 8; i++) {
            const r = await apiJson('/api/drs/refresh', 'POST', { done });
            (r.log || []).forEach(l => { log.textContent += l + '\n'; });
            log.scrollTop = log.scrollHeight;
            done = r.done || done;
            if (!r.more) break;
        }
        log.textContent += 'Done.\n';
        showToast('Pending DRs fetched from TAFE Channel', 'success');
        setTimeout(() => { log.style.display = 'none'; }, 6000);
    } catch (e) {
        log.textContent += 'Stopped: ' + e.message + '\n';
        showToast(e.message, 'danger');
    } finally {
        DR.busy = false;
        setBusy(btn, false);
        load(false);
    }
}

// the office's own pending sheet (MDU PEN 01-12-2026 ...): the plant chosen above, or all
async function downloadPen(btn) {
    const t = new Date(), stamp = `${String(t.getDate()).padStart(2, '0')}-${String(t.getMonth() + 1).padStart(2, '0')}-${t.getFullYear()}`;
    const ok = await downloadFile(`/api/drs/excel${DR.plant ? `?plant=${DR.plant}` : ''}`, btn, `${DR.plant ? DR.plant + ' ' : ''}PEN ${stamp}.xlsx`);
    if (ok) loadHistory();      // the server kept this download: show it in History
}

function dayName(iso) {
    const d = new Date(iso + 'T00:00:00');
    return isNaN(d) ? '' : d.toLocaleDateString('en-IN', { weekday: 'short' });
}

// navbar: Pending DRs | History (same as the other pages)
function switchView(name) {
    document.querySelectorAll('.view-section').forEach(el => el.classList.remove('active'));
    document.querySelectorAll('.nav-btn').forEach(el => el.classList.remove('active'));
    document.getElementById(`${name}-view`).classList.add('active');
    document.getElementById(`nav-${name}-btn`).classList.add('active');
    if (name === 'history') loadHistory();
}

// History: every PEN sheet Excel downloaded, with its time, stored by the server
async function loadHistory() {
    let r;
    try { r = await api('/api/drs/history'); } catch (e) { return showToast(e.message, 'danger'); }
    const items = r.items || [];
    document.getElementById('hist-n').textContent = items.length;
    const kb = n => n ? `${Math.max(1, Math.round(n / 1024))} KB` : '';
    const tm = iso => { const x = new Date(iso); return isNaN(x) ? '' : x.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' }); };
    document.getElementById('hist-table').innerHTML = items.length
        ? `<thead><tr><th class="num">#</th><th>Downloaded on</th><th>Time</th><th>File</th><th>Plant</th><th class="num">Pending DRs</th>
            <th class="num">Quantity</th><th>DRs from</th><th>DRs to</th><th>By</th><th></th></tr></thead><tbody>` +
          items.map((x, i) => `<tr><td class="num muted">${items.length - i}</td><td><b>${dmy((x.at || '').slice(0, 10))}</b></td>
            <td>${esc(tm(x.at))}</td><td>${esc(x.name)} <span class="muted">${kb(x.size)}</span></td><td>${esc(x.plant || 'All')}</td>
            <td class="num"><b>${x.drs ?? ''}</b></td><td class="num">${q0(x.qty)}</td><td>${dmy(x.since)}</td><td>${dmy(x.upto)}</td>
            <td>${esc(x.user || '')}</td>
            <td><button class="btn btn-secondary btn-sm" onclick="downloadFile('/api/drs/history/${x.id}', this, '${esc(x.name)}')">Download</button></td></tr>`).join('') + '</tbody>'
        : '<tbody><tr><td class="muted" style="padding:1rem">No Excel downloaded yet. Each time Download Excel (PEN sheet) is pressed, the file is kept here with its time.</td></tr></tbody>';
    document.getElementById('hist-foot').textContent = items.length ? `${items.length} download(s) kept.` : '';
}

load();
loadHistory();
