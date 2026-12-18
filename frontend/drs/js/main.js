// Pending DRs: TAFE Channel's DR Itemwise Report (every pending DR, every TAFE plant), fetched by the hub.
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
    if (document.getElementById('daily-view').classList.contains('active')) renderDaily();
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
            <span class="rg-n">${Math.round((new Date(today) - new Date(d.since)) / 864e5) + 1} days · from the oldest pending DR</span></div>` + (f
        ? `Fetched from TAFE Channel <b>${esc(f.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }))}</b>
           ${d.stale ? '<span class="old">· older than ' + d.stale_hours + ' hours</span>' : ''}`
        : 'Not fetched from TAFE Channel yet - press Fetch now.');
    const card = (key, title, p) => {
        const a = p.age || {}, tot = Object.values(a).reduce((x, y) => x + y, 0) || 1;
        // counted from the pending list itself, so Open + Pending for invoice updation = the pending DRs = TAFE Channel's count
        const stn = s => d.pending.filter(r => (!key || r.plant === key) && r.status === s).length;
        const sts = d.statuses.map(s => stn(s) ? `${stb(s)}<b style="font-size:.78rem">${stn(s)}</b>` : '').join(' ');
        return `<div class="dr-card ${DR.plant === key ? 'on' : ''}" onclick="DR.plant='${key}';render()">
            <h3>${title}</h3>
            <div class="big">${p.pending || 0}<small>pending DRs</small></div>
            ${(() => {   // today's DRs + the older ones = the total, DRs and nos
                const t = d.today || todayIsoDr(), ls = d.pending.filter(r => !key || r.plant === key);
                const tn = ls.filter(r => r.issue_date === t), on = ls.filter(r => r.issue_date !== t);
                const sq = a => q0(a.reduce((x, r) => x + (r.qty || 0), 0));
                const td = (d.daily || []).filter(x => x.date === t && (!key || x.plant === key));
                const iss = td.reduce((a, x) => a + x.drs, 0), dn = iss - tn.filter(r => !r.hub_done).length, pc = iss ? Math.round(100 * dn / iss) : 0;
                return `<div class="dr-split"><span title="Today's DRs still pending / issued today"><small>Today · ${dmy(t).slice(0, 5)}</small><b>${tn.length}<var class="of">/${iss}</var></b><em>${sq(tn)} nos · <var class="pc ${pc >= 100 ? 'full' : ''}" title="Of the ${iss} DRs TAFE issued today, ${dn} are invoiced (TAFE updated, or sent to Tally from DR → Invoice)">${iss ? `${dn} of today's invoiced · ${pc}%` : 'no DR today'}</var></em></span><i>+</i>
                    <span><small>Old</small><b>${on.length}</b><em>${sq(on)} nos</em></span><i>=</i>
                    <span class="tot"><small>Total</small><b>${ls.length}</b><em>${sq(ls)} nos</em></span></div>` + (() => {
                    // invoiced from DR -> Invoice but TAFE Channel still shows them pending: what is really left to invoice
                    const hd = ls.filter(r => r.hub_done), left = ls.filter(r => !r.hub_done);
                    const it = Object.entries(d.inv_today || {}).filter(([k]) => !key || k === key)
                        .reduce((a, [, x]) => ({ drs: a.drs + x.drs, manual: a.manual + x.manual }), { drs: 0, manual: 0 });
                    return `<div class="dr-left" title="TAFE's pending count minus the DRs already invoiced and sent to Tally from DR → Invoice">
                        <span><small>Invoiced in hub</small><b>${hd.length}</b><em>${sq(hd)} nos · TAFE not updated yet</em></span><i>→</i>
                        <span class="tot"><small>Still to invoice</small><b>${left.length}</b><em>${sq(left)} nos</em></span>
                        <span class="today" title="Invoices sent to Tally today from DR → Invoice, for DRs of any date"><small>Invoiced today</small><b>${it.drs}</b><em>DR${it.drs === 1 ? '' : 's'}${it.manual ? ` + ${it.manual} manual DR${it.manual === 1 ? '' : 's'}` : ''} sent to Tally today (DRs of any date)</em></span></div>`;
                })();
            })()}
            <div class="sub">${q0(p.pending_qty)} nos · ${p.drs || 0} DRs read${p.oldest ? ` · oldest ${dmy(p.oldest)}` : ''}${p.lr_wait ? ` · ${p.lr_wait} invoiced, waiting for LR (not counted)` : ''}${p.hub_done ? ` · includes ${p.hub_done} already invoiced from DR → Invoice (TAFE still shows them pending; left out of the PEN sheet)` : ''}</div>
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
        all.hub_done = (all.hub_done || 0) + (p.hub_done || 0);
    });
    // MDU and DBR always; the other plants once TAFE Channel has DRs for them
    const keys = (d.order || ['MDU', 'DBR']).filter(k => ['MDU', 'DBR'].includes(k) || by[k] || (d.inv_today || {})[k]);
    Object.keys(d.inv_today || {}).forEach(k => { if (!keys.includes(k) && k !== '?') keys.push(k); });   // e.g. SBM: manual DRs only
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
            <td class="num"><b>${q0(r.qty)}</b></td><td>${stb(r.status)}${r.hub_done ? '<div class="muted" style="font-size:.72rem">invoiced in hub</div>' : ''}</td><td>${r.arrival ? dmy(r.arrival) : ''}</td></tr>`).join('') + '</tbody>';
    document.getElementById('dr-foot').textContent = `${rs.length} pending DR(s), ${q0(rs.reduce((a, r) => a + (r.qty || 0), 0))} nos.`;
}

// Fetch now: one call reads as many 10-day searches as fit (the website stops a call at 5 minutes); carry on until done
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
        for (let i = 0; i < 30; i++) {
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
    if (name === 'daily') renderDaily();
}

// ---------- DRs per day: issued, done (invoiced) and pending each day, as a line chart (point to point)
const DD = { plant: '', measure: 'drs', show: 'count', range: 30 };
function renderDaily() {
    const d = DR.data;
    if (!d) return;
    const keys = [...new Set((d.daily || []).map(x => x.plant))].sort((a, b) => (d.order || []).indexOf(a) - (d.order || []).indexOf(b));
    const chips = (id, list, cur, set) => {
        document.getElementById(id).innerHTML = list.map(([k, l]) =>
            `<button class="dr-chip ${String(cur) === String(k) ? 'on' : ''}" onclick="${set}=${typeof k === 'number' ? k : `'${k}'`};renderDaily()">${esc(l)}</button>`).join('');
    };
    chips('dd-plant', [['', 'All plants'], ...keys.map(k => [k, k])], DD.plant, 'DD.plant');
    chips('dd-measure', [['count', 'Issued · done · pending'], ['pct', 'Completion %']], DD.show, 'DD.show');
    chips('dd-range', [[30, 'Last 30 days'], [60, '60 days'], [90, '90 days']], DD.range, 'DD.range');
    const end = new Date((d.today || todayIsoDr()) + 'T00:00:00');
    const days = [];
    for (let i = DD.range - 1; i >= 0; i--) {
        const t = new Date(end); t.setDate(end.getDate() - i);
        days.push({ date: new Date(t - t.getTimezoneOffset() * 60000).toISOString().slice(0, 10), drs: 0, qty: 0, pending: 0, pending_qty: 0 });
    }
    const by = Object.fromEntries(days.map(x => [x.date, x]));
    (d.daily || []).forEach(x => {
        const t = by[x.date];
        if (!t || (DD.plant && x.plant !== DD.plant)) return;
        t.drs += x.drs; t.qty += x.qty; t.pending += x.pending; t.pending_qty += x.pending_qty;
    });
    days.forEach(x => { x.done = x.drs - x.pending; x.pct = x.drs ? 100 * x.done / x.drs : null; });
    const work = days.filter(x => x.drs), last = days[days.length - 1];
    const sum = k => work.reduce((a, x) => a + x[k], 0);
    const pc = (a, b) => b ? Math.round(100 * a / b) : 0;
    document.getElementById('dd-stats').innerHTML = `
        <span><small>Today ${dmy(last.date).slice(0, 5)}</small><b>${q0(last.pending)}<span class="of">/${q0(last.drs)}</span></b>pending / issued · ${q0(last.done)} done</span>
        <span><small>Today's completion</small><b class="${pc(last.done, last.drs) >= 100 ? 'ok' : ''}">${pc(last.done, last.drs)}%</b>${q0(last.done)} of ${q0(last.drs)} invoiced</span>
        <span><small>${DD.range} days</small><b>${pc(sum('done'), sum('drs'))}%</b>${q0(sum('done'))} of ${q0(sum('drs'))} invoiced · ${q0(sum('pending'))} pending</span>
        <span><small>Per day</small><b>${q0(work.length ? sum('drs') / work.length : 0)}</b>DRs issued on average</span>`;
    // series
    const S = DD.show === 'pct'
        ? [{ k: 'pct', name: 'Completion %', cls: 'l-pct' }]
        : [{ k: 'drs', name: 'Issued', cls: 'l-iss' }, { k: 'done', name: 'Done (invoiced)', cls: 'l-done' }, { k: 'pending', name: 'Pending', cls: 'l-pend' }];
    document.getElementById('dd-legend').innerHTML = S.map(s => `<span><i class="${s.cls}"></i>${s.name}</span>`).join('');
    const W = Math.max(680, document.getElementById('dd-chart').clientWidth || 0), H = 280, L = 40, R = 14, B = 28, T = 14, pw = W - L - R, ph = H - B - T;
    let max = DD.show === 'pct' ? 100 : Math.max(1, ...days.map(x => x.drs));
    const raw = max / 4, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const tick = DD.show === 'pct' ? 25 : [1, 2, 5, 10].map(k => k * mag).find(k => k >= raw);
    const top = Math.ceil(max / tick) * tick;
    const X = i => L + (days.length === 1 ? pw / 2 : i * pw / (days.length - 1)), Y = v => T + ph - (v / top) * ph;
    let svg = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="DRs per day">`;
    days.forEach((x, i) => { if (new Date(x.date + 'T00:00:00').getDay() === 0) svg += `<rect class="sun" x="${X(i) - pw / days.length / 2}" y="${T}" width="${pw / days.length}" height="${ph}"/>`; });
    for (let v = 0; v <= top + 1e-9; v += tick)
        svg += `<line class="grid" x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${L - 5}" y="${Y(v) + 3}" text-anchor="end">${q0(v)}${DD.show === 'pct' ? '%' : ''}</text>`;
    S.forEach(s => {
        let dpath = '', pen = false;
        // days with no DR (Sundays, holidays) are skipped: the line runs straight from the day before to the day after
        days.forEach((x, i) => { const v = x[s.k]; if (v == null || !x.drs) return; dpath += `${pen ? 'L' : 'M'}${X(i).toFixed(1)},${Y(v).toFixed(1)}`; pen = true; });
        if (DD.show === 'pct') {          // a soft fill under the % line, like a price chart
            const pts = days.map((x, i) => x.pct == null ? null : [X(i), Y(x.pct)]).filter(Boolean);
            if (pts.length > 1) svg += `<path class="area" d="M${pts[0][0]},${Y(0)}L${pts.map(p => p.join(',')).join('L')}L${pts[pts.length - 1][0]},${Y(0)}Z"/>`;
        }
        svg += `<path class="line ${s.cls}" d="${dpath}"/>`;
        days.forEach((x, i) => { if (x[s.k] != null && x.drs) svg += `<circle class="pt ${s.cls}" cx="${X(i)}" cy="${Y(x[s.k])}" r="${days.length > 60 ? 2 : 3}"/>`; });
    });
    // hover strip per day: one tooltip with every number of that day
    const step = pw / Math.max(1, days.length - 1);
    days.forEach((x, i) => {
        const tip = `${dmy(x.date)} ${dayName(x.date)}\nIssued ${q0(x.drs)} DR lines (${q0(x.qty)} nos)\nDone ${q0(x.done)} · Pending ${q0(x.pending)}\nCompletion ${x.drs ? Math.round(x.pct) + '%' : '-'}`;
        svg += `<rect class="hov" x="${X(i) - step / 2}" y="${T}" width="${step}" height="${ph}"><title>${esc(tip)}</title></rect>`;
        const every = days.length > 45 ? 7 : days.length > 20 ? 3 : 1;
        if ((days.length - 1 - i) % every === 0) svg += `<text x="${X(i)}" y="${H - B + 16}" text-anchor="middle">${x.date.slice(8, 10)}/${x.date.slice(5, 7)}</text>`;
    });
    svg += `<line x1="${L}" x2="${W - R}" y1="${T + ph}" y2="${T + ph}" stroke="#cbd5e1"/></svg>`;
    document.getElementById('dd-chart').innerHTML = svg;
    if (!window._ddResize) { window._ddResize = true; window.addEventListener('resize', () => { if (document.getElementById('daily-view').classList.contains('active')) renderDaily(); }); }
    document.getElementById('dd-table').innerHTML = `<thead><tr><th>Issue date</th><th>Day</th><th class="num">Issued</th><th class="num">Done</th>
        <th class="num">Pending</th><th class="num">Completion</th><th class="num">Quantity</th><th class="num">Pending qty</th></tr></thead><tbody>` +
        work.slice().reverse().map(x => { const p = Math.round(x.pct); return `<tr><td><b>${dmy(x.date)}</b></td><td>${dayName(x.date)}</td>
            <td class="num"><b>${q0(x.drs)}</b></td><td class="num">${q0(x.done)}</td>
            <td class="num">${x.pending ? `<b style="color:#b45309">${q0(x.pending)}</b>` : '0'}</td>
            <td class="num"><span class="dd-pc"><span style="width:${p}%"></span></span><b>${p}%</b></td>
            <td class="num">${q0(x.qty)}</td><td class="num">${q0(x.pending_qty)}</td></tr>`; }).join('') + '</tbody>';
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
