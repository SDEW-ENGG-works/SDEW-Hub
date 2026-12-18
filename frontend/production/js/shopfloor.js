// Production page - Shop floor: the Intercom (assign, Production / Painting / Dispatch boards, Stock, Done, Parts & flow).
const FL = { tab: 'assign', parts: [], pmap: {}, plan: null, cal: null, calMonth: null, day: null, tasks: [], cur: null, pu: null };
const FL_TABS = [['assign', 'Assign'], ['production', 'Production'], ['painting', 'Painting'], ['dispatch', 'Dispatch'], ['stock', 'Stock'], ['done', 'Done'], ['parts', 'Parts & flow']];
const FLOWS = { normal: 'Production → Painting → Dispatch', blue: 'Production → Dispatch', yellow: 'Painting → Dispatch' };
const badge = c => `<span class="fl-badge ${c}" title="${FLOWS[c]}">${c === 'normal' ? 'Normal' : c === 'blue' ? 'Blue' : 'Yellow'}</span>`;
const flPlant = () => $('fl-plant').value || 'DBR';
const t12 = t => { if (!t) return ''; const [h, m] = t.split(':').map(Number); if (isNaN(h)) return t; return `${((h + 11) % 12) + 1}:${String(m || 0).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`; };

async function openFloor() {
    if (!FL.day) { FL.calMonth = WK.month; FL.day = WK.month === today().slice(0, 7) ? today() : WK.month + '-01'; }
    if (!FL.parts.length) await loadFlParts();
    flTab(FL.tab);
}

function flReload() { FL.plan = null; flTab(FL.tab); }

const FL_HELP = {
    assign: 'Pick the day on the calendar, then press Assign on a main part: type how many child parts you have, and the hub works out the assemblies. The list shows the month\'s schedule, what is given already and the balance.',
    production: 'Work given to production. Press Production done on a task (or tick a single child part) when it is made. Tasks past their due date are listed first, under Pending.',
    painting: 'Work waiting for painting. Press Painting done when it is painted; Undo sends it back a step.',
    dispatch: 'Work ready to dispatch. Press Dispatched when it leaves.',
    stock: 'Assemblies made for stock. Press Push to production when you want to build them into an order.',
    done: 'Everything dispatched. Undo dispatch if it was pressed by mistake.',
    parts: 'Each main part\'s flow: Normal = Production → Painting → Dispatch; Blue = Production → Dispatch; Yellow = Painting → Dispatch. Change a flow or a name here.',
};

function flTab(t) {
    FL.tab = t;
    if ($('fl-help')) $('fl-help').textContent = FL_HELP[t] || '';
    $('fl-tabs').innerHTML = FL_TABS.map(([k, l]) => `<button class="st-chip ${k === t ? 'on' : ''}" onclick="flTab('${k}')">${l}</button>`).join('');
    $('fl-assign').style.display = t === 'assign' ? '' : 'none';
    $('fl-parts').style.display = t === 'parts' ? '' : 'none';
    $('fl-board').style.display = ['production', 'painting', 'dispatch', 'stock', 'done'].includes(t) ? '' : 'none';
    if (t === 'assign') loadAssign();
    else if (t === 'parts') { renderParts(); loadFlowSeed(); }
    else loadBoard();
}

async function loadFlParts() {
    try { const d = await api('/api/production/ic/parts'); FL.parts = d.parts; FL.pmap = Object.fromEntries(d.parts.map(p => [p.key, p])); }
    catch (e) { showToast(esc(e.message), 'danger'); }
}

// ---------------------------------------------------------------- assign: calendar + parts with the month's plan
async function loadAssign() {
    const m = FL.calMonth;
    try {
        [FL.cal, FL.plan] = await Promise.all([api(`/api/production/ic/calendar?month=${m}&plant=${encodeURIComponent(flPlant())}`), api(`/api/production/ic/plan?month=${m}&plant=${encodeURIComponent(flPlant())}`)]);
    } catch (e) { return showToast(esc(e.message), 'danger'); }
    drawCal(); renderAssign();
}

function calMove(n) { FL.calMonth = ymAdd(FL.calMonth, n); loadAssign(); }

function drawCal() {
    const m = FL.calMonth, [y, mo] = m.split('-').map(Number);
    $('cal-title').textContent = new Date(y, mo - 1, 1).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
    const first = (new Date(y, mo - 1, 1).getDay() + 6) % 7, days = new Date(y, mo, 0).getDate();
    let h = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].map(d => `<span class="dow">${d}</span>`).join('') + '<span></span>'.repeat(first);
    for (let d = 1; d <= days; d++) {
        const iso = `${m}-${String(d).padStart(2, '0')}`, c = FL.cal.days[iso];
        h += `<button class="${iso === FL.day ? 'on' : ''} ${iso === today() ? 'today' : ''}" onclick="pickDay('${iso}')" title="${c ? `${c.tasks} task(s), production ${c.production}, stock ${c.stock}` : ''}">${d}<small>${c ? c.tasks : ''}</small></button>`;
    }
    $('cal').innerHTML = h;
    const c = FL.cal.days[FL.day];
    $('cal-pick').innerHTML = `Assigning for <b>${shortDate(FL.day)}</b>${c ? ` · ${c.tasks} task(s) already` : ''}`;
}

function pickDay(iso) { FL.day = iso; drawCal(); }

function renderAssign() {
    const plan = FL.plan || { parts: {} }, q = norm($('as-q').value), only = $('as-sched').checked;
    $('as-src').textContent = plan.source ? `Schedule: ${plan.source}` : `No schedule for ${flPlant()} ${plan.month_label || ''}: showing all parts`;
    const planOf = k => plan.parts[k] || Object.entries(plan.parts).find(([pk]) => matchKey(pk, k))?.[1];
    let rows = FL.parts.map(p => ({ p, pl: planOf(p.key) }));
    if (only && plan.source) rows = rows.filter(r => r.pl && r.pl.schedule !== null && r.pl.schedule !== undefined);
    if (q) rows = rows.filter(r => r.p.key.includes(q) || norm(r.p.name).includes(q));
    rows.sort((a, b) => ((b.pl && b.pl.balance) || -1e12) - ((a.pl && a.pl.balance) || -1e12) || a.p.key.localeCompare(b.p.key));
    $('as-table').innerHTML = '<thead><tr><th>Main part</th><th>Name</th><th>Flow</th><th class="num">Child parts</th><th class="num">Schedule</th><th class="num">Assigned</th><th class="num">Done</th><th class="num">Balance</th><th></th><th></th></tr></thead><tbody>'
        + (rows.slice(0, 400).map(({ p, pl }) => {
            const pct = pl && pl.schedule ? Math.min(100, Math.round(pl.assigned / pl.schedule * 100)) : 0;
            return `<tr><td><b>${esc(p.part)}</b></td><td>${esc(p.name || '')}</td><td>${badge(p.color)}</td><td class="num">${p.children.length || '–'}</td>
            <td class="num">${pl && pl.schedule != null ? r0(pl.schedule) : ''}</td><td class="num">${pl ? r0(pl.assigned) : ''}</td><td class="num">${pl ? r0(pl.done) : ''}</td>
            <td class="num strong ${pl && pl.balance > 0 ? 'st-red' : ''}">${pl && pl.balance != null ? r0(pl.balance) : ''}</td>
            <td>${pl && pl.schedule ? `<div class="fl-bar" title="${pct}% assigned"><i style="width:${pct}%"></i></div>` : ''}</td>
            <td><button class="btn btn-primary btn-sm" onclick="openAssign(${jsArg(p.key)})">Assign</button></td></tr>`;
        }).join('') || '<tr><td colspan="10" class="muted-cell">No main part found.</td></tr>') + '</tbody>';
}

function openAssign(key) {
    const p = FL.pmap[key]; FL.cur = p;
    const pl = FL.plan && (FL.plan.parts[key] || Object.entries(FL.plan.parts).find(([pk]) => matchKey(pk, key))?.[1]);
    $('as-title').textContent = `Assign ${p.part} · ${shortDate(FL.day)} · ${flPlant()}`;
    $('as-flow').innerHTML = `${badge(p.color)} &nbsp;${FLOWS[p.color]} &nbsp;·&nbsp; ${esc(p.name || '')}${pl && pl.balance != null ? ` &nbsp;·&nbsp; schedule balance <b>${r0(pl.balance)}</b>` : ''}`;
    const has = p.children.length > 0;
    $('as-manual').style.display = has ? 'none' : '';
    $('as-pc').value = ''; $('as-sc').value = '';
    $('as-kids').innerHTML = !has ? '<p class="hint">This part has no child parts: type the counts.</p>' : `
        <div class="st-filters"><label>Fill for <input type="text" inputmode="numeric" id="as-fillp" style="width:6rem" placeholder="0"> assemblies to production</label>
        <label>and <input type="text" inputmode="numeric" id="as-fills" style="width:6rem" placeholder="0"> to stock</label>
        <button class="btn btn-outline btn-sm" onclick="asFill()">Fill child counts</button></div>
        <div class="table-wrapper"><table class="data-table compact pr-grid"><thead><tr><th>Child part</th><th>Name</th><th class="num">Per assembly</th><th class="num">Production count</th><th class="num">Stock count</th></tr></thead><tbody>`
        + p.children.map((c, i) => `<tr><td><b>${esc(c.part)}</b>${c.bought_out ? ' <span class="st-k out">bought out</span>' : ''}</td><td>${esc(c.name || '')}</td><td class="num">${n0(c.qty)}</td>
            <td class="w-qty"><input type="text" inputmode="numeric" class="num" id="as-p${i}" oninput="asCalc()"></td><td class="w-qty"><input type="text" inputmode="numeric" class="num" id="as-s${i}" oninput="asCalc()"></td></tr>`).join('') + '</tbody></table></div>';
    document.querySelectorAll('.as-prod').forEach(e => { e.style.display = p.color === 'yellow' ? 'none' : ''; });
    document.querySelectorAll('.as-paint').forEach(e => { e.style.display = p.color === 'blue' ? 'none' : ''; });
    ['as-pd', 'as-pt', 'as-nd', 'as-nt', 'as-dd', 'as-dt', 'as-note'].forEach(id => { $(id).value = ''; });
    $('as-pd').value = FL.day;
    asCalc();
    openModal('as-modal');
}

function asFill() {
    const p = FL.cur, np = parseInt($('as-fillp').value || 0, 10), ns = parseInt($('as-fills').value || 0, 10);
    p.children.forEach((c, i) => { $('as-p' + i).value = np ? np * c.qty : ''; $('as-s' + i).value = ns ? ns * c.qty : ''; });
    asCalc();
}

function asCounts() {
    const p = FL.cur;
    if (!p.children.length) return { prod: parseInt($('as-pc').value || 0, 10) || 0, stock: parseInt($('as-sc').value || 0, 10) || 0, missP: 0, missS: 0, anyP: false, anyS: false };
    let prod = Infinity, stock = Infinity, missP = 0, missS = 0, anyP = false, anyS = false;
    p.children.forEach((c, i) => {
        const a = parseInt($('as-p' + i).value || 0, 10) || 0, b = parseInt($('as-s' + i).value || 0, 10) || 0;
        if (a > 0) { anyP = true; prod = Math.min(prod, Math.floor(a / (c.qty || 1))); } else missP++;
        if (b > 0) { anyS = true; stock = Math.min(stock, Math.floor(b / (c.qty || 1))); } else missS++;
    });
    return { prod: missP ? 0 : prod, stock: missS ? 0 : stock, missP, missS, anyP, anyS };
}

function asCalc() {
    const c = asCounts(), p = FL.cur;
    $('as-calc').innerHTML = [['Assemblies to production', c.prod, p.children.length && c.anyP && c.missP ? `${c.missP} child part(s) without a count` : 'from the BOM'],
        ['Assemblies to stock', c.stock, p.children.length && c.anyS && c.missS ? `${c.missS} child part(s) without a count` : 'from the BOM']]
        .map(([l, v, n]) => `<div class="st-stat ${v > 0 ? '' : ''}"><small>${l}</small><b>${r0(v) || 0}</b><div class="hint no-margin">${esc(p.children.length ? n : 'typed')}</div></div>`).join('');
    $('as-go').textContent = c.prod > 0 && c.stock > 0 ? `Assign: production ${c.prod}, stock ${c.stock}` : c.stock > 0 ? `Push ${c.stock} to stock` : c.prod > 0 ? `Assign ${c.prod} to production` : 'Assign';
    $('as-go').disabled = !(c.prod > 0 || c.stock > 0);
}

async function assignTask() {
    const p = FL.cur, c = asCounts();
    const b = {
        main: p.key, plant: flPlant(), assigned_date: FL.day, mode: c.prod > 0 && c.stock > 0 ? 'both' : c.stock > 0 ? 'stock' : 'production',
        due_date: $('as-pd').value, due_time: t12($('as-pt').value), painting_due_date: $('as-nd').value, painting_due_time: t12($('as-nt').value),
        dispatch_due_date: $('as-dd').value, dispatch_due_time: t12($('as-dt').value), note: $('as-note').value,
        production_count: $('as-pc').value, stock_count: $('as-sc').value,
        children: p.children.map((ch, i) => ({ key: ch.key, production: $('as-p' + i) ? $('as-p' + i).value : 0, stock: $('as-s' + i) ? $('as-s' + i).value : 0 })),
    };
    let t;
    setBusy($('as-go'), true, 'Assigning…');
    try { t = await apiJson('/api/production/ic/tasks', 'POST', b); } catch (e) { setBusy($('as-go'), false); return showToast(esc(e.message), 'danger', 7000); }
    setBusy($('as-go'), false);
    closeModal('as-modal');
    showToast(`${esc(t.part)}: production ${r0(t.production_count)}, stock ${r0(t.stock_count)} on ${shortDate(t.assigned_date)}${t.stores ? ` · Stores told (request #${t.stores.id})` : ""}`, 'success');
    loadAssign();
}

// ---------------------------------------------------------------- boards
async function loadBoard() {
    const st = FL.tab;
    const q = new URLSearchParams({ stage: st, plant: flPlant() });
    if ($('bd-date').value && st !== 'done') q.set('date', $('bd-date').value);
    if (st === 'done') { const d = $('bd-date').value; q.set('from', d || ymdAdd(today(), -14)); if (d) q.set('to', d); }
    try { FL.tasks = (await api('/api/production/ic/tasks?' + q)).tasks; } catch (e) { return showToast(esc(e.message), 'danger'); }
    renderBoard();
}

const ymdAdd = (d, n) => { const x = new Date(d + 'T00:00:00'); x.setDate(x.getDate() + n); return `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`; };   // local date (toISOString is UTC: a day early in India)

function renderBoard() {
    const st = FL.tab, q = norm($('bd-q').value);
    let ts = FL.tasks.filter(t => !q || norm(t.part).includes(q) || norm(t.name).includes(q));
    const over = t => st === 'production' ? t.overdue_production : st === 'painting' ? t.overdue_painting : st === 'dispatch' ? t.overdue_dispatch : false;
    const pend = ts.filter(over), cur = ts.filter(t => !over(t));
    const sum = ts.reduce((a, t) => a + (st === 'stock' ? t.stock_remaining : t.production_count || 0), 0);
    $('bd-count').textContent = `${ts.length} task(s) · ${r0(sum)} ${st === 'stock' ? 'in stock' : 'assemblies'}${st === 'done' ? ($('bd-date').value ? '' : ' · last 14 days') : ''}`;
    const empty = { production: 'Nothing in production.', painting: 'Nothing waiting for painting.', dispatch: 'Nothing waiting for dispatch.', stock: 'No made-for-stock assemblies.', done: 'Nothing dispatched in this period.' }[st];
    $('bd-list').innerHTML = (pend.length ? `<div class="fl-sec over">Pending: ${pend.length} overdue</div>` + pend.map(t => card(t, true)).join('') : '')
        + (cur.length ? (pend.length ? '<div class="fl-sec">Current</div>' : '') + cur.map(t => card(t, false)).join('') : '')
        + (ts.length ? '' : `<div class="card"><p class="muted-cell">${empty}</p></div>`);
}

function card(t, over) {
    const st = FL.tab;
    const due = st === 'production' ? [t.due_date, t.due_time] : st === 'painting' ? [t.painting_due_date, t.painting_due_time] : st === 'dispatch' ? [t.dispatch_due_date, t.dispatch_due_time] : [null];
    const kids = t.child_items.length ? `<div class="fl-kids">` + t.child_items.map(c => {
        let right = '';
        if (st === 'production') right = c.production_ticked ? '<span class="ok">✓ made</span>' : `<button class="btn btn-outline btn-sm" onclick="flTick('${t.id}','child_production','${c.id}')">Made</button>`;
        else if (st === 'painting') right = c.painting_ticked ? '<span class="ok">✓ painted</span>' : `<button class="btn btn-outline btn-sm" onclick="flTick('${t.id}','child_painting','${c.id}')">Painted</button>`;
        const cnt = st === 'stock' ? `stock ${r0(c.stock_remaining)} / ${r0(c.stock_count)}` : `${r0(c.production_count)} pcs`;
        return `<div class="fl-kid"><span class="kp">${esc(c.part)}</span><span class="kn">${esc(c.name || '')}</span><span>${cnt}</span>${right}</div>`;
    }).join('') + '</div>' : '';
    const acts = [];
    if (st === 'production') acts.push(`<button class="btn btn-primary btn-sm" onclick="flTick('${t.id}','production')">Production done</button>`);
    if (st === 'painting') { acts.push(`<button class="btn btn-primary btn-sm" onclick="flTick('${t.id}','painting')">Painting done</button>`); if (t.production_ticked) acts.push(`<button class="btn btn-outline btn-sm" onclick="flUndo('${t.id}','production')">Undo production</button>`); }
    if (st === 'dispatch') { acts.push(`<button class="btn btn-primary btn-sm" onclick="flTick('${t.id}','dispatch')">Dispatched</button>`); acts.push(`<button class="btn btn-outline btn-sm" onclick="flUndo('${t.id}','${t.painting_ticked ? 'painting' : 'production'}')">Undo ${t.painting_ticked ? 'painting' : 'production'}</button>`); }
    if (st === 'stock') { acts.push(`<button class="btn btn-primary btn-sm" onclick="openPush('${t.id}')">Push to production</button>`); }
    if (st === 'done') acts.push(`<button class="btn btn-outline btn-sm" onclick="flUndo('${t.id}','dispatch')">Undo dispatch</button>`);
    if (st !== 'done') acts.push(`<button class="btn btn-outline btn-sm" onclick="flRemove('${t.id}',${jsArg(t.part)})">Remove</button>`);
    const counts = st === 'stock' ? `<span>Stock <b>${r0(t.stock_remaining)}</b> of ${r0(t.stock_count)}</span>` : `<span>Assemblies <b>${r0(t.production_count)}</b></span>${t.stock_count ? `<span>Stock ${r0(t.stock_remaining)} / ${r0(t.stock_count)}</span>` : ''}`;
    return `<div class="fl-card ${over ? 'over' : ''}"><div class="fl-card-h"><span class="pn">${esc(t.part)}</span><span>${esc(t.name || '')}</span>${badge(t.color)}
        ${due[0] ? `<span class="fl-due ${over ? 'over' : ''}">Due ${shortDate(due[0])}${due[1] ? ' ' + esc(due[1]) : ' (end of day)'}</span>` : ''}${st === 'done' ? `<span class="fl-due">Dispatched ${when(t.dispatch_at)} ${esc(t.dispatch_by || '')}</span>` : ''}</div>
        <div class="fl-meta">${counts}<span>Assigned ${shortDate(t.assigned_date)}</span><span>${esc(t.plant || '')}</span>${t.production_at ? `<span>Made ${when(t.production_at)}</span>` : ''}${t.painting_at ? `<span>Painted ${when(t.painting_at)}</span>` : ''}${t.note ? `<span>${esc(t.note)}</span>` : ''}${t.stores ? `<span title="Stores &gt; From Production, request #${t.stores.id}: what the stores manager has given out for this task">Stores: <b>${esc(t.stores.text)}</b></span>` : ''}</div>
        ${kids}<div class="fl-acts">${acts.join('')}</div></div>`;
}

async function flTick(id, action, item) {
    try { await apiJson(`/api/production/ic/tasks/${id}/tick`, 'POST', { action, item_id: item }); } catch (e) { return showToast(esc(e.message), 'danger'); }
    if (!action.startsWith('child')) showToast({ production: 'Production done', painting: 'Painting done', dispatch: 'Dispatched' }[action], 'success');
    loadBoard();
}

async function flUndo(id, stage) {
    if (!(await confirmBox(`Undo ${stage}?`, 'The task goes back to the board it came from.'))) return;
    try { await apiJson(`/api/production/ic/tasks/${id}/undo`, 'POST', { stage }); } catch (e) { return showToast(esc(e.message), 'danger'); }
    loadBoard();
}

async function flRemove(id, part) {
    if (!(await confirmBox(`Remove the task for ${part}?`, 'It leaves every board (kept in the hub as removed).'))) return;
    try { await api(`/api/production/ic/tasks/${id}`, { method: 'DELETE' }); } catch (e) { return showToast(esc(e.message), 'danger'); }
    loadBoard();
}

// ---------------------------------------------------------------- stock -> production
async function openPush(id) {
    const t = FL.tasks.find(x => x.id === id); FL.pu = t;
    $('pu-title').textContent = `Push to production: ${t.part}`;
    $('pu-info').textContent = `${r0(t.stock_remaining)} assemblies' worth in stock (assigned ${shortDate(t.assigned_date)}). Build the same assembly, or another one these child parts make.`;
    $('pu-n').value = ''; $('pu-due').value = today(); $('pu-msg').textContent = '';
    let sug = [];
    try { sug = (await apiJson('/api/production/ic/suggest', 'POST', { child_parts: t.child_items.map(c => ({ key: c.child_key, count: c.stock_remaining })) })).suggestions; } catch (e) { /* the same assembly still works */ }
    const opts = [{ main: t.main_key, part: t.part, name: t.name, max_assemblies: t.stock_remaining }].concat(sug.filter(s => s.main !== t.main_key && s.max_assemblies > 0));
    FL.pu.opts = opts;
    $('pu-target').innerHTML = opts.map(o => `<option value="${esc(o.main)}">${esc(o.part)} ${esc(o.name || '')} · up to ${r0(o.max_assemblies)}</option>`).join('');
    $('pu-sug').innerHTML = sug.length ? '<thead><tr><th>Could build</th><th>Name</th><th class="num">Assemblies</th><th class="num">Child parts matched</th></tr></thead><tbody>'
        + sug.slice(0, 8).map(s => `<tr><td><b>${esc(s.part)}</b></td><td>${esc(s.name || '')}</td><td class="num">${r0(s.max_assemblies)}</td><td class="num">${s.matched} / ${s.total}</td></tr>`).join('') + '</tbody>' : '';
    puCheck();
    openModal('ps2-modal');
}

function puCheck() {
    const o = FL.pu.opts.find(x => x.main === $('pu-target').value), n = parseInt($('pu-n').value || 0, 10);
    const max = Math.min(o ? o.max_assemblies : 0, FL.pu.stock_remaining);
    $('pu-msg').textContent = n > max ? `At most ${r0(max)}.` : n > 0 ? `${n} × ${o.part} go to production; ${r0(FL.pu.stock_remaining - n)} left in stock.` : '';
    $('pu-go').disabled = !(n > 0 && n <= max);
}

async function pushStock() {
    let r;
    try { r = await apiJson(`/api/production/ic/tasks/${FL.pu.id}/push`, 'POST', { count: $('pu-n').value, target: $('pu-target').value, due_date: $('pu-due').value }); } catch (e) { return showToast(esc(e.message), 'danger', 7000); }
    closeModal('ps2-modal');
    showToast(`${r0(r.new_task.production_count)} × ${esc(r.new_task.part)} pushed to production`, 'success');
    loadBoard();
}

// ---------------------------------------------------------------- parts & flow
function renderParts() {
    const q = norm($('pt-q').value), c = $('pt-color').value;
    const rows = FL.parts.filter(p => (!q || p.key.includes(q) || norm(p.name).includes(q)) && (!c || p.color === c));
    $('pt-count').textContent = `${rows.length} of ${FL.parts.length} main parts`;
    $('pt-table').innerHTML = '<thead><tr><th>Main part</th><th>Name</th><th>Flow</th><th class="num">Child parts</th><th>From</th></tr></thead><tbody>'
        + rows.slice(0, 600).map(p => `<tr><td><b>${esc(p.part)}</b></td>
            <td><input type="text" class="fl-name" value="${esc(p.name || '')}" onchange="setPart(${jsArg(p.key)},{name:this.value})" style="width:100%;padding:.25rem .4rem;border:1px solid #e2e8f0;border-radius:6px;font:inherit;font-size:.82rem"></td>
            <td><select onchange="setPart(${jsArg(p.key)},{color:this.value})" style="padding:.25rem .4rem;border:1px solid #cbd5e1;border-radius:6px;font:inherit;font-size:.82rem">
                ${['normal', 'blue', 'yellow'].map(x => `<option value="${x}" ${x === p.color ? 'selected' : ''}>${x === 'normal' ? 'Normal' : x === 'blue' ? 'Blue' : 'Yellow'}: ${FLOWS[x]}</option>`).join('')}</select></td>
            <td class="num" title="${esc(p.children.map(k => `${k.part} x${k.qty}`).join(', '))}">${p.children.length || '–'}</td><td class="hint no-margin">${esc(p.source)}</td></tr>`).join('') + '</tbody>';
}

async function setPart(key, b) {
    let p;
    try { p = await apiJson('/api/production/ic/parts/' + encodeURIComponent(key), 'PUT', b); } catch (e) { return showToast(esc(e.message), 'danger'); }
    Object.assign(FL.pmap[key], p);
    const i = FL.parts.findIndex(x => x.key === key); if (i >= 0) FL.parts[i] = FL.pmap[key];
    showToast(`${esc(p.part)}: ${b.color ? FLOWS[p.color] : 'name saved'}`, 'success');
}

let AP = [];
function openAddPart() { AP = [{ part: '', name: '', qty: 1 }]; ['ap-part', 'ap-name'].forEach(id => { $(id).value = ''; }); $('ap-color').value = 'normal'; apDraw(); openModal('ap-modal'); }
function apAdd() { AP.push({ part: '', name: '', qty: 1 }); apDraw(); }
function apDraw() {
    $('ap-kids').innerHTML = '<thead><tr><th>Child part no</th><th>Name</th><th class="num">Per assembly</th><th></th></tr></thead><tbody>'
        + AP.map((c, i) => `<tr><td><input type="text" value="${esc(c.part)}" onchange="AP[${i}].part=this.value"></td><td><input type="text" value="${esc(c.name)}" onchange="AP[${i}].name=this.value"></td>
            <td class="w-qty"><input type="text" class="num" value="${c.qty}" onchange="AP[${i}].qty=this.value"></td><td><button class="btn btn-outline btn-sm" onclick="AP.splice(${i},1);apDraw()">&times;</button></td></tr>`).join('') + '</tbody>';
}
async function savePart() {
    let p;
    try { p = await apiJson('/api/production/ic/parts', 'POST', { part: $('ap-part').value, name: $('ap-name').value, color: $('ap-color').value, children: AP }); } catch (e) { return showToast(esc(e.message), 'danger', 6000); }
    closeModal('ap-modal');
    showToast(`${esc(p.part)} added`, 'success');
    await loadFlParts(); renderParts();
}

// ---------------------------------------------------------------- the flow colours seed file (kept in the database)
async function seedB64(f) {
    const buf = await f.arrayBuffer();
    if (typeof CompressionStream !== 'undefined') {
        const out = new Uint8Array(await new Response(new Blob([buf]).stream().pipeThrough(new CompressionStream('gzip'))).arrayBuffer());
        let bin = '';
        for (let i = 0; i < out.length; i += 0x8000) bin += String.fromCharCode.apply(null, out.subarray(i, i + 0x8000));
        return { name: f.name, data: btoa(bin), gz: true };
    }
    let bin = '';
    const u = new Uint8Array(buf);
    for (let i = 0; i < u.length; i += 0x8000) bin += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
    return { name: f.name, data: btoa(bin) };
}

function seedNote(files) {
    const f = (files || [])[0];
    if (!f || !$('seed-note')) return;
    $('seed-note').textContent = 'Flow colours seed file (intercom_flow.json): ' + (f.on_pc_folder ? 'from the PC folder'
        : f.in_db ? `in the database (${f.source === 'PC folder' ? 'copied from the SDEW PC' : 'uploaded'} ${when(f.at)})` : 'not in the database yet')
        + (f.in_db || f.on_pc_folder ? (f.loaded ? ', loaded' : ', not loaded yet') : '');
}

async function loadFlowSeed() {
    try { seedNote((await api('/api/production/seed')).files); } catch (e) { /* the note stays as it is */ }
}

async function uploadFlowSeed() {
    const f = ($('seed-file').files || [])[0];
    if (!f) return showToast('Choose intercom_flow.json', 'danger');
    setBusy($('seed-save'), true, 'Uploading…');
    try {
        const d = await apiJson('/api/production/seed', 'POST', { files: [await seedB64(f)] });
        seedNote(d.files);
        $('seed-file').value = '';
        showToast('Flow colours kept and loaded (colours changed here are kept)', 'success', 6000);
        await loadFlParts(); renderParts();
    } catch (e) { showToast(esc(e.message), 'danger', 9000); } finally { setBusy($('seed-save'), false); }
}
