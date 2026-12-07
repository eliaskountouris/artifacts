/* artifacts model player: runs an artsim model through the server and animates its trace. */
'use strict';
{
  const CFG = window.ARTIFACTS_CONFIG || {};
  const $ = s => document.querySelector(s);
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const PALETTE = ['#2563eb', '#e11d48', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777', '#65a30d', '#ea580c', '#4f46e5'];
  const colorOf = id => {
    if (id == null) return '#e5e7eb';
    if (typeof id === 'number') return PALETTE[((id % PALETTE.length) + PALETTE.length) % PALETTE.length];
    let h = 0; for (const ch of String(id)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    return PALETTE[h % PALETTE.length];
  };
  const base = `${CFG.base || ''}/api/artifacts/${CFG.artifact}`;
  const key = (CFG.view || '').replaceAll('/', '__');
  const LBL = 170;   // shared left label column for chart + waveform so their cycle axes line up
  let schema = null, trace = null, frame = 0, playing = false, timer = null, params = {}, runSeq = 0;
  let sigIndex = {}, diagramBinds = [], tokEls = new Map();

  async function api(url, body) {
    const r = await fetch(url, body ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Artifacts': '1' }, body: JSON.stringify(body) } : {});
    const t = await r.text();
    let j; try { j = JSON.parse(t); } catch { j = { error: t }; }
    if (!r.ok) throw new Error(j.error || r.statusText);
    return j;
  }

  /* ---------------------------------------------------------------- formatting */
  function fmt(sig, x) {
    if (x == null) return '–';
    if (typeof x !== 'number') return String(x);
    const w = sig?.width || 32;
    switch (sig?.fmt) {
      case 'dec': return String(x);
      case 'signed': { const m = 2 ** w; return String(x >= m / 2 ? x - m : x); }
      case 'bin': return w === 1 ? String(x) : x.toString(2).padStart(w, '0');
      default: return '0x' + x.toString(16);
    }
  }
  const hex = x => typeof x === 'number' ? '0x' + x.toString(16) : String(x);

  /* fill in signals that weren't probed on a cycle with their previous value */
  function normalize(t) {
    const lastV = {};
    for (const f of t.frames) {
      for (const s of t.signals) { if (s.name in f.v) lastV[s.name] = f.v[s.name]; else if (s.name in lastV) f.v[s.name] = lastV[s.name]; }
    }
    sigIndex = Object.fromEntries(t.signals.map(s => [s.name, s]));
    return t;
  }

  /* ---------------------------------------------------------------- params */
  function buildParams() {
    const box = $('#params');
    const entries = Object.entries(schema.params || {});
    box.innerHTML = entries.map(([k, p]) => {
      const v = params[k] ?? p.default, id = 'p-' + k;
      let ctl;
      if (p.type === 'bool') ctl = `<input type="checkbox" id="${id}" ${v ? 'checked' : ''}>`;
      else if (p.choices) ctl = `<select id="${id}">${p.choices.map(c => `<option ${c == v ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select>`;
      else if ((p.type === 'int' || p.type === 'float') && p.lo != null && p.hi != null)
        ctl = `<input type="range" id="${id}-r" min="${p.lo}" max="${p.hi}" step="${p.step ?? (p.type === 'int' ? 1 : (p.hi - p.lo) / 100)}" value="${v}">
               <input type="number" id="${id}" min="${p.lo}" max="${p.hi}" step="${p.step ?? 'any'}" value="${v}">`;
      else ctl = `<input type="${p.type === 'str' ? 'text' : 'number'}" id="${id}" value="${esc(v)}">`;
      const dice = /seed/i.test(k) ? `<button type="button" data-rand="${k}" title="New random seed">Randomize</button>` : '';
      return `<div class="param"><label for="${id}" title="${esc(p.doc || '')}">${esc(k)}${p.doc ? ' · ' + esc(p.doc) : ''}</label><div class="row">${ctl}${dice}</div></div>`;
    }).join('') + `<div class="param"><label for="p-cycles">cycles</label><div class="row"><input type="number" id="p-cycles" value="${schema.max_cycles}" min="1"></div></div>
      <div class="param"><label>&nbsp;</label><div class="row"><button class="primary" id="rerun">Run</button><button id="defaults">Defaults</button></div></div>`;
    for (const [k, p] of entries) {
      const el = $('#p-' + k), r = $('#p-' + k + '-r');
      const read = () => p.type === 'bool' ? el.checked : p.type === 'int' ? parseInt(el.value, 10) : p.type === 'float' ? parseFloat(el.value) : el.value;
      el.addEventListener('input', () => { if (r) r.value = el.value; params[k] = read(); scheduleRun(); });
      el.addEventListener('change', () => { params[k] = read(); scheduleRun(); });
      if (r) r.addEventListener('input', () => { el.value = r.value; params[k] = read(); scheduleRun(); });
    }
    box.querySelectorAll('[data-rand]').forEach(b => b.onclick = () => {
      const k = b.dataset.rand, v = Math.floor(Math.random() * 1e6);
      $('#p-' + k).value = v; params[k] = v; scheduleRun();
    });
    $('#p-cycles').addEventListener('change', scheduleRun);
    $('#rerun').onclick = () => run();
    $('#defaults').onclick = () => { params = {}; buildParams(); run(); };
  }
  let runTimer;
  const scheduleRun = () => { clearTimeout(runTimer); runTimer = setTimeout(run, 350); };

  async function run() {
    const seq = ++runSeq;
    $('#status').textContent = 'running…';
    try {
      const t = await api(`${base}/sim/run?view=${encodeURIComponent(CFG.view)}`, { params, cycles: +$('#p-cycles')?.value || undefined });
      if (seq !== runSeq) return;
      $('#error').hidden = true;
      load(t, Math.min(frame, t.frames.length - 1));
      $('#status').textContent = `ran ${new Date().toLocaleTimeString()}`;
    } catch (e) {
      if (seq !== runSeq) return;
      $('#status').textContent = 'error';
      $('#error').hidden = false;
      $('#error').innerHTML = `<section><div class="err">${esc(e.message)}</div></section>`;
    }
  }

  /* ---------------------------------------------------------------- render */
  function load(t, f) {
    trace = normalize(t);
    $('#title').textContent = t.meta.name;
    $('#doc').textContent = t.meta.doc || '';
    document.title = t.meta.name;
    const s = t.summary;
    const b = $('#badge'); b.hidden = !s.checks;
    b.className = 'badge ' + (s.failures ? 'bad' : 'ok');
    b.textContent = s.failures ? `${s.failures} of ${s.checks} checks failed` : `${s.checks} checks passed`;
    b.onclick = () => s.first_failure && seek(s.first_failure.c);
    $('#scrub').max = t.frames.length - 1;
    $('#sec-lanes').hidden = $('#sec-chart').hidden = !t.stages.length;
    $('#sec-wave').hidden = !t.signals.length;
    $('#sec-values').hidden = !t.signals.length;
    $('#sec-arrays').hidden = !t.arrays.length;
    $('#fails').innerHTML = t.checks.filter(c => !c.ok).slice(0, 60).map(c =>
      `<button data-c="${c.c}" title="${esc(c.msg)}">@${c.c}</button>`).join('') || '<span style="color:var(--dim)">none</span>';
    $('#fails').querySelectorAll('button').forEach(x => x.onclick = () => seek(+x.dataset.c));
    tokEls.forEach(el => el.remove()); tokEls.clear();
    buildLanes();
    if (t.meta.diagram_svg) setDiagram(t.meta.diagram_svg); else $('#sec-diagram').hidden = true;
    initStructure(t);
    seek(f);
  }

  function seek(f) {
    if (!trace) return;
    const before = frame;
    frame = Math.max(0, Math.min(trace.frames.length - 1, f | 0));
    if (SC.view) SC.view.frame(frame, trace, frame === before + 1 ? (playing ? Math.min(900, 1000 / +$('#speed').value) : 420) : 0);
    $('#scrub').value = frame;
    $('#cyc').textContent = `cycle ${trace.frames[frame].c} / ${trace.frames.length - 1}`;
    window.__artifactsState = { frame, params: trace.meta.params };
    drawLanes(); drawChart(); drawWave(); drawState(); drawDiagram();
  }

  /* pipeline lanes with moving tokens */
  let laneGeo = [];
  function buildLanes() {
    const box = $('#lanes'); box.innerHTML = ''; laneGeo = [];
    if (!trace.stages.length) return;
    const W = box.clientWidth || 1200, n = trace.stages.length, gap = 26, sw = (W - gap * (n - 1)) / n;
    trace.stages.forEach((st, i) => {
      const x = i * (sw + gap);
      laneGeo.push({ x, w: sw });
      box.insertAdjacentHTML('beforeend', `<div class="stage" style="left:${x}px;width:${sw}px"><b>${esc(st)}</b></div>`);
      if (i < n - 1) box.insertAdjacentHTML('beforeend', `<div class="reg" style="left:${x + sw + gap / 2 - 3}px"></div>`);
    });
  }
  function drawLanes() {
    if (!trace.stages.length) return;
    const box = $('#lanes'), fr = trace.frames[frame], seen = new Set();
    box.querySelectorAll('.bubble').forEach(e => e.remove());
    trace.stages.forEach((st, i) => {
      const t = fr.s[st], g = laneGeo[i];
      if (!t) { box.insertAdjacentHTML('beforeend', `<div class="bubble" style="left:${g.x}px;width:${g.w}px;text-align:center">bubble</div>`); return; }
      const k = String(t.id); seen.add(k);
      let el = tokEls.get(k);
      if (!el) {
        el = document.createElement('div'); el.className = 'tok'; el.style.background = colorOf(t.id);
        el.style.left = (g.x + 10) + 'px'; el.style.opacity = '0';
        box.appendChild(el); tokEls.set(k, el);
        requestAnimationFrame(() => { el.style.opacity = '1'; });
      }
      el.textContent = t.label; el.title = `token ${t.id} in ${st}`;
      el.style.left = (g.x + 10) + 'px'; el.style.width = (g.w - 20) + 'px'; el.style.opacity = '1';
    });
    for (const [k, el] of tokEls) if (!seen.has(k)) { tokEls.delete(k); el.style.opacity = '0'; setTimeout(() => el.remove(), 250); }
  }

  /* shared cycle window for chart + waveform */
  function windowFor(W) {
    const N = trace.frames.length, win = Math.min(N, Math.max(16, Math.floor((W - LBL - 10) / 14)), 128);
    const c0 = Math.max(0, Math.min(N - win, frame - Math.floor(win / 2)));
    return { c0, win, cw: (W - LBL - 10) / win };
  }
  function axis(c0, win, cw, H) {
    let s = '';
    const every = cw < 12 ? 10 : 5;
    for (let i = 0; i < win; i++) {
      const c = c0 + i, x = LBL + i * cw;
      if (c % every === 0) s += `<text x="${x + 2}" y="12" class="tick">${c}</text>`;
      s += `<line x1="${x}" y1="16" x2="${x}" y2="${H}" class="grid"/>`;
    }
    const cx = LBL + (frame - c0) * cw;
    return s + `<rect x="${cx}" y="16" width="${cw}" height="${H - 16}" class="cursor"/>`;
  }
  function clickSeek(el, c0, cw) {
    el.onclick = e => { const r = el.getBoundingClientRect(), x = e.clientX - r.left - LBL; if (x >= 0) seek(c0 + Math.floor(x / cw)); };
  }

  function drawChart() {
    if (!trace.stages.length) return;
    const el = $('#chart'), W = el.clientWidth || 1200, { c0, win, cw } = windowFor(W), RH = 24, H = 20 + trace.stages.length * RH;
    let s = axis(c0, win, cw, H);
    trace.stages.forEach((st, r) => {
      const y = 18 + r * RH;
      s += `<text x="${LBL - 8}" y="${y + 16}" text-anchor="end">${esc(st)}</text>`;
      for (let i = 0; i < win; i++) {
        const t = trace.frames[c0 + i]?.s[st];
        if (!t) continue;
        s += `<rect x="${LBL + i * cw + 1}" y="${y + 2}" width="${Math.max(1, cw - 2)}" height="${RH - 4}" rx="3" fill="${colorOf(t.id)}"><title>${esc(t.label)} @${c0 + i}</title></rect>`;
        if (cw > 22) s += `<text x="${LBL + i * cw + cw / 2}" y="${y + 16}" text-anchor="middle" style="fill:#fff;font-size:11px">${esc(String(t.label).slice(0, Math.floor(cw / 7)))}</text>`;
      }
    });
    el.innerHTML = `<svg width="${W}" height="${H}">${s}</svg>`;
    clickSeek(el, c0, cw);
  }

  function drawWave() {
    if (trace.wave) return drawWaveLanes();
    const sigs = trace.signals;
    if (!sigs.length) return;
    const el = $('#wave'), W = el.clientWidth || 1200, { c0, win, cw } = windowFor(W), RH = 26, H = 22 + sigs.length * RH;
    let s = axis(c0, win, cw, H);
    sigs.forEach((sig, r) => {
      const y = 20 + r * RH, hi = y + 5, lo = y + RH - 5, mid = y + RH / 2;
      s += `<text x="${LBL - 8}" y="${mid + 4}" text-anchor="end">${esc(sig.name)}</text>`;
      if (sig.width === 1) {
        let d = '';
        for (let i = 0; i < win; i++) {
          const v = trace.frames[c0 + i].v[sig.name], yv = v ? hi : lo, x = LBL + i * cw;
          d += (i ? `L${x},${yv}` : `M${x},${yv}`) + `L${x + cw},${yv}`;
        }
        s += `<path d="${d}" class="bit"/>`;
      } else {
        let i = 0;
        while (i < win) {
          const v = trace.frames[c0 + i].v[sig.name];
          let j = i + 1;
          while (j < win && trace.frames[c0 + j].v[sig.name] === v) j++;
          const x0 = LBL + i * cw, x1 = LBL + j * cw, e = Math.min(4, (x1 - x0) / 3);
          if (v == null) s += `<line x1="${x0}" y1="${mid}" x2="${x1}" y2="${mid}" stroke="#cbd5e1"/>`;
          else {
            s += `<polygon points="${x0},${mid} ${x0 + e},${hi} ${x1 - e},${hi} ${x1},${mid} ${x1 - e},${lo} ${x0 + e},${lo}" class="bus"/>`;
            const label = fmt(sig, v);
            if (label.length * 7 + 8 < x1 - x0) s += `<text x="${(x0 + x1) / 2}" y="${mid + 4}" text-anchor="middle">${esc(label)}</text>`;
          }
          i = j;
        }
      }
    });
    el.innerHTML = `<svg width="${W}" height="${H}">${s}</svg>`;
    clickSeek(el, c0, cw);
  }

  // Signals from trace.wave: the WaveDrom JSON made by scripts/trace2wave.py inside the model run
  function drawWaveLanes() {
    if (drawWaveLanes.src !== trace.wave) { drawWaveLanes.src = trace.wave; drawWaveLanes.rows = WaveLanes.parse(trace.wave); }
    const rows = drawWaveLanes.rows, tick = trace.wave.head?.tick || 0;
    const el = $('#wave'), W = el.clientWidth || 1200, { c0, win, cw } = windowFor(W), RH = 24, GH = 18;
    let y = 20, body = '';
    for (const r of rows) {
      if (r.spacer) { y += 8; continue; }
      const depth = r.group ? r.group.split('.').length : 0;
      if (r.header) {
        body += `<text x="${8 + depth * 10}" y="${y + 13}" class="wl-g">${esc(r.header)}</text><line x1="${LBL}" x2="${W - 10}" y1="${y + 9}" y2="${y + 9}" class="wl-gl"/>`;
        y += GH; continue;
      }
      body += `<text x="${LBL - 8}" y="${y + RH / 2 + 4}" text-anchor="end">${esc(r.name)}</text>`;
      body += WaveLanes.row(r.cells, c0 - tick, win, cw, LBL, y, RH);
      y += RH;
    }
    const H = y + 4;
    el.innerHTML = `<svg width="${W}" height="${H}">${WaveLanes.DEFS}${axis(c0, win, cw, H)}${body}</svg>`;
    clickSeek(el, c0, cw);
    drawWaveLanes.window = [c0, c0 + win];
  }
  if (CFG.readonly) $("#wv-save").hidden = true;
  $('#wv-copy').onclick = async () => {
    if (!trace?.wave) return;
    const text = JSON.stringify(trace.wave, null, 1);
    let ok = false;
    try { await navigator.clipboard.writeText(text); ok = true; } catch {
      const ta = Object.assign(document.createElement('textarea'), { value: text });
      document.body.appendChild(ta); ta.select(); ok = document.execCommand('copy'); ta.remove();
    }
    const b = $('#wv-copy'), was = b.textContent;
    b.textContent = ok ? 'Copied ✓' : 'Copy failed'; setTimeout(() => { b.textContent = was; }, 1400);
  };
  $('#wv-save').onclick = async () => {
    const [start, end] = drawWaveLanes.window || [0, trace.frames.length];
    $('#status').textContent = 'writing WaveDrom…';
    try {
      const r = await api(`${base}/sim/wave?view=${encodeURIComponent(CFG.view)}`, { params, cycles: +$('#p-cycles')?.value || undefined, start, end });
      $('#status').textContent = `wrote ${r.view} (cycles ${start}–${end - 1})`;
    } catch (e) { $('#status').textContent = 'error: ' + e.message; }
  };

  function drawState() {
    const fr = trace.frames[frame], prev = trace.frames[frame - 1];
    $('#values').innerHTML = trace.signals.map(sig => {
      const v = fr.v[sig.name], chg = prev && prev.v[sig.name] !== v;
      return `<tr class="${chg ? 'chg' : ''}"><td>${esc(sig.name)}</td><td class="v">${esc(fmt(sig, v))}</td></tr>`;
    }).join('');
    $('#arrays').innerHTML = trace.arrays.map(a => {
      const vals = fr.a[a.name] || [], pv = prev?.a[a.name] || [];
      return `<div class="mono" style="font-size:12px;color:var(--dim)">${esc(a.name)} (${vals.filter(x => x != null).length}/${vals.length})</div>
        <div class="arr mono">${vals.map((x, i) => `<span class="cell ${x == null ? 'empty' : ''} ${prev && pv[i] !== x ? 'chg' : ''}" title="${esc(a.labels?.[i] ?? i)}">${x == null ? '·' : esc(hex(x))}</span>`).join('')}</div>`;
    }).join('');
    const fails = trace.checks.filter(c => c.c === fr.c && !c.ok);
    $('#events').innerHTML = [...fr.e.map(e => `<div class="ev ${e.level}">${esc(e.msg)}</div>`),
      ...fails.map(c => `<div class="ev fail">check failed: ${esc(c.msg)}</div>`)].join('') || '<span style="color:var(--dim)">none</span>';
  }

  /* custom SVG diagram with data-* bindings */
  function setDiagram(svgText) {
    if (setDiagram.last === svgText) return;       // same diagram: keep bindings
    setDiagram.last = svgText;
    $('#diagram').innerHTML = svgText;
    $('#sec-diagram').hidden = false;
    diagramBinds = [];
    for (const el of $('#diagram').querySelectorAll('*')) {
      for (const attr of ['text', 'fill', 'stroke', 'show', 'class', 'opacity', 'transform']) {
        const expr = el.getAttribute('data-' + attr);
        if (!expr) continue;
        try {
          const fn = new Function('v', 's', 'a', 'c', 'hex', 'color', `return (${expr});`);
          diagramBinds.push({ el, attr, fn, base: el.getAttribute('class') || '' });
        } catch (e) { console.warn('bad binding', expr, e); }
      }
    }
  }
  function drawDiagram() {
    if (!diagramBinds.length) return;
    const fr = trace.frames[frame];
    const v = n => fr.v[n], s = st => fr.s[st] || null, a = n => fr.a[n] || [];
    const color = t => colorOf(t && typeof t === 'object' ? t.id : t);
    for (const b of diagramBinds) {
      let r;
      try { r = b.fn(v, s, a, fr.c, hex, color); } catch { r = undefined; }
      if (b.attr === 'text') b.el.textContent = r ?? '';
      else if (b.attr === 'show') b.el.style.visibility = r ? 'visible' : 'hidden';
      else if (b.attr === 'class') b.el.setAttribute('class', (b.base + ' ' + (r || '')).trim());
      else if (r != null) b.el.setAttribute(b.attr, r);
    }
  }

  /* ---------------------------------------------------------------- structure (schematic)
     Sources: the model's own schematic() and/or RTL extracted by `artifacts rtl` (rtl/<top>.json in the
     artifact). RTL nets pick up trace values by name: `net` at the top, `u_add.sum` (path below the top) inside. */
  const SC = { view: null, src: null, rtl: null, rtlName: null, path: null };
  async function loadRtl(t) {
    const names = CFG.rtl || [];
    if (!names.length) return null;
    const want = t.meta.rtl_top ? names.find(n => n === t.meta.rtl_top + '.json') : null;
    const name = want || (names.length === 1 ? names[0] : null);
    if (!name) return null;
    if (SC.rtlName === name && SC.rtl) return SC.rtl;
    try {
      const r = await fetch(`${CFG.base || ''}/a/${CFG.artifact}/rtl/${encodeURIComponent(name)}`);
      SC.rtl = r.ok ? await r.json() : null; SC.rtlName = name;
    } catch { SC.rtl = null; }
    return SC.rtl;
  }
  async function initStructure(t) {
    const model = t.meta.schematic && (t.meta.schematic.nodes?.length || t.meta.schematic.error) ? t.meta.schematic : null;
    const rtl = await loadRtl(t);
    const srcs = [model && 'model', rtl && 'rtl'].filter(Boolean);
    $('#sec-struct').hidden = !srcs.length;
    if (!srcs.length) { SC.view = null; return; }
    if (!SC.src || !srcs.includes(SC.src)) SC.src = t.meta.rtl_top && rtl ? 'rtl' : srcs[0];
    $('#sc-src').innerHTML = srcs.length > 1 ? srcs.map(s => `<a data-s="${s}" class="${s === SC.src ? 'on' : ''}">${s === 'rtl' ? 'RTL (slang)' : 'Model'}</a>`).join('') : '';
    $('#sc-src').querySelectorAll('a').forEach(a => a.onclick = () => { SC.src = a.dataset.s; initStructure(trace); });
    if (!SC.view) SC.view = Schematic.mount($('#sc-host'), {
      colorOf, fmt: (key, v) => { const s = typeof v === 'boolean' ? String(+v) : fmt(sigIndex[key], v); return s.length > 12 ? s.slice(0, 11) + '…' : s; },
      onEnter: n => { const p = `${SC.path}.${n.id}`; if (SC.rtl?.instances.some(i => i.path === p)) { SC.path = p; showStructure(true); } },
      onHover: s => { $('#sc-hint').textContent = s; },
    });
    showStructure(!showStructure.done);
    showStructure.done = true;
  }
  function showStructure(refit) {
    const t = trace;
    let sch, lookup;
    if (SC.src === 'rtl' && SC.rtl) {
      const top = SC.rtl.instances[0].path;
      if (!SC.path || !SC.rtl.instances.some(i => i.path === SC.path)) SC.path = top;
      const inst = SC.rtl.instances.find(i => i.path === SC.path);
      sch = SC.rtl.schematics[inst.module];
      const rel = SC.path === top ? '' : SC.path.slice(top.length + 1);
      const rmap = {};
      for (const [k, v] of Object.entries(t.meta.rtl_map || {})) if (typeof v === 'string') rmap[v] = k;
      // a net inside a submodule: probed under its own path, or (for a port) whatever drives it in the parent
      const at = (path, net, depth = 0) => {
        const r = path === top ? '' : path.slice(top.length + 1);
        const cands = r ? [`${r}.${net}`, `${path}.${net}`] : [net, `${top}.${net}`];
        for (const c of cands) { if (sigIndex[c]) return c; if (rmap[c] && sigIndex[rmap[c]]) return rmap[c]; }
        if (path === top || depth > 8) return null;
        const me = SC.rtl.instances.find(i => i.path === path);
        const port = me?.ports.find(p => p.name === net);
        if (port && /^[A-Za-z_]\w*(\[\d+\])?$/.test(port.conn || '')) {
          const parent = SC.rtl.instances.map(i => i.path).filter(q => path.startsWith(q + '.')).sort((x, y) => y.length - x.length)[0] || top;
          return at(parent, port.conn, depth + 1);
        }
        return null;
      };
      lookup = net => at(SC.path, net);
      const parts = SC.path.split('.');
      $('#sc-crumb').innerHTML = parts.map((p, i) => `<a data-p="${esc(parts.slice(0, i + 1).join('.'))}" class="${i === parts.length - 1 ? 'cur' : ''}">${esc(p)}</a>`).join('<span>›</span>') +
        `<span style="margin-left:6px">${esc(inst.module)}${Object.keys(inst.params || {}).length ? ' #(' + esc(Object.entries(inst.params).map(([k, v]) => `${k}=${v}`).join(', ')) + ')' : ''}</span>`;
      $('#sc-crumb').querySelectorAll('a').forEach(a => a.onclick = () => { SC.path = a.dataset.p; showStructure(true); });
      $('#sc-up').hidden = SC.path === top;
      $('#sc-up').onclick = () => { SC.path = SC.path.split('.').slice(0, -1).join('.'); showStructure(true); };
    } else {
      sch = t.meta.schematic;
      lookup = net => sigIndex[net] ? net : null;
      $('#sc-crumb').innerHTML = `<span>${esc(sch?.name || '')} · declared by the model</span>`;
      $('#sc-up').hidden = true;
    }
    SC.view.show(sch, { lookup });
    if (refit) SC.view.fit(); else SC.view.setZoom(SC.view.zoom);
    SC.view.frame(frame, trace, 0);
  }
  $('#sc-fit').onclick = () => SC.view?.fit();
  $('#sc-1').onclick = () => SC.view?.setZoom(1);

  /* ---------------------------------------------------------------- transport */
  function setPlaying(p) {
    playing = p; $('#play').textContent = p ? 'Pause' : 'Play';
    clearInterval(timer);
    if (p) timer = setInterval(() => {
      if (frame >= trace.frames.length - 1) return setPlaying(false);
      seek(frame + 1);
    }, 1000 / +$('#speed').value);
  }
  $('#play').onclick = () => { if (trace) { if (!playing && frame >= trace.frames.length - 1) seek(0); setPlaying(!playing); } };
  $('#speed').onchange = () => playing && setPlaying(true);
  $('#first').onclick = () => seek(0);
  $('#last').onclick = () => seek(1e9);
  $('#prev').onclick = () => seek(frame - 1);
  $('#next').onclick = () => seek(frame + 1);
  $('#scrub').oninput = e => seek(+e.target.value);

  /* ---------------------------------------------------------------- Code tab (#code): the Python, read-only */
  const KW = new Set('False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case'.split(' '));
  const BI = new Set('self cls print len range int float str bool list dict set tuple min max abs sum any all enumerate zip isinstance super round sorted reversed map filter open hex bin'.split(' '));
  const escH = t => t.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  const TOKEN = /("""[\s\S]*?"""|'''[\s\S]*?'''|[rbfuRBFU]{0,2}"(?:\\.|[^"\\\n])*"|[rbfuRBFU]{0,2}'(?:\\.|[^'\\\n])*'|#[^\n]*|@[\w.]+|0x[0-9a-fA-F_]+|\b\d[\d_]*(?:\.\d+)?(?:[eE][-+]?\d+)?\b|\b[A-Za-z_]\w*\b)/g;
  const SV_KW = new Set('module endmodule input output inout logic wire reg bit int integer signed unsigned parameter localparam typedef enum struct packed always always_ff always_comb always_latch assign begin end if else case casez casex endcase default for genvar generate endgenerate posedge negedge or and not function endfunction task endtask return interface endinterface modport import package endpackage initial forever repeat while unique priority'.split(' '));
  const SV_TOKEN = /(\/\/[^\n]*|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\\n])*"|\d*'s?[dhbo][0-9a-fA-F_xzXZ?]+|'[01xz]|\b\d[\d_]*\b|\$\w+|`\w+|\b[A-Za-z_]\w*\b)/g;
  function highlightSV(src) {
    let out = '', last = 0;
    for (const m of src.matchAll(SV_TOKEN)) {
      out += escH(src.slice(last, m.index));
      const t = m[0];
      const cls = t.startsWith('//') || t.startsWith('/*') ? 'c' : t[0] === '"' ? 's' : /^[\d']/.test(t) ? 'n'
        : t[0] === '$' || t[0] === '`' ? 'd' : SV_KW.has(t) ? 'k' : '';
      const body = escH(t);
      out += cls ? body.split('\n').map(x => `<span class="tk-${cls}">${x}</span>`).join('\n') : body;
      last = m.index + t.length;
    }
    out += escH(src.slice(last));
    return out.split('\n').map(l => `<span class="l">${l || ' '}</span>`).join('');
  }
  function highlight(src, name = '') {
    if (/\.(sv|svh|v|vh)$/.test(name)) return highlightSV(src);
    let out = '', last = 0, prev = '';
    for (const m of src.matchAll(TOKEN)) {
      out += escH(src.slice(last, m.index));
      const t = m[0]; let cls = '';
      if (t[0] === '#') cls = 'c';
      else if (/^[rbfuRBFU]{0,2}["']/.test(t)) cls = 's';
      else if (t[0] === '@') cls = 'd';
      else if (/^\d|^0x/.test(t)) cls = 'n';
      else if (KW.has(t)) cls = 'k';
      else if (prev === 'def' || prev === 'class') cls = 'f';
      else if (BI.has(t)) cls = 'b';
      // tokens may span lines (docstrings): close and reopen the span at each newline so lines stay intact
      const body = escH(t);
      out += cls ? body.split('\n').map(x => `<span class="tk-${cls}">${x}</span>`).join('\n') : body;
      if (/^\w+$/.test(t)) prev = t;
      last = m.index + t.length;
    }
    out += escH(src.slice(last));
    return out.split('\n').map(l => `<span class="l">${l || ' '}</span>`).join('');
  }
  const SRC = CFG.source || [];
  function showSource(i) {
    const f = SRC[i];
    $('#code-files').innerHTML = SRC.map((x, k) => `<button data-i="${k}" class="${k === i ? 'on' : ''}">${escH(x.name)}<span class="role">${x.role}</span></button>`).join('');
    $('#code-path').textContent = f ? f.path : '';
    $('#code').innerHTML = f ? highlight(f.text, f.name) : 'no source';
  }
  $('#code-files').addEventListener('click', e => { const b = e.target.closest('button'); if (b) showSource(+b.dataset.i); });
  function showPane() {
    const code = location.hash === '#code';
    $('#pane-code').hidden = !code; $('#pane-sim').hidden = code;
    document.querySelectorAll('#seg a').forEach(a => a.classList.toggle('on', (a.dataset.pane === 'code') === code));
    if (code && !$('#code').innerHTML) showSource(0);
    if (code && playing) $('#play').click();
  }
  $('#seg').addEventListener('click', e => {
    const a = e.target.closest('a'); if (!a) return;
    e.preventDefault();
    if (a.dataset.pane === 'code') location.hash = 'code';
    else { history.pushState(null, '', location.pathname + location.search); showPane(); dispatchEvent(new HashChangeEvent('hashchange')); }
  });
  addEventListener('hashchange', showPane);
  showPane();
  addEventListener('keydown', e => {
    if (e.target.closest('input,select,textarea') || location.hash === '#code') return;
    if (e.key === ' ') { e.preventDefault(); $('#play').click(); }
    else if (e.key === 'ArrowRight') seek(frame + 1);
    else if (e.key === 'ArrowLeft') seek(frame - 1);
    else if (e.key === 'Home') seek(0);
    else if (e.key === 'End') seek(1e9);
  });
  const ro = new ResizeObserver(() => { if (trace) { buildLanes(); tokEls.forEach(el => el.remove()); tokEls.clear(); seek(frame); } });
  ro.observe(document.body);

  /* ---------------------------------------------------------------- boot */
  (async () => {
    if (CFG.shot && CFG.last) {   // screenshot: render the last run synchronously at the drawn frame
      schema = { params: {}, max_cycles: CFG.last.trace.meta.cycles };
      params = CFG.last.params || {};
      load(CFG.last.trace, CFG.frame ?? 0);
      return;
    }
    try {
      schema = await api(`${base}/sim/describe?view=${encodeURIComponent(CFG.view)}`);
      const init = CFG.init || null;     // a shared link: the exact params + cycle it was made at
      if (init?.params) {
        for (const k of Object.keys(schema.params)) if (k in init.params) params[k] = init.params[k];
        if (Number.isInteger(init.frame)) frame = init.frame;
      } else if (!CFG.readonly) {
        try {
          const last = await api(`/a/${CFG.artifact}/sim/${key}.last.json`);
          for (const k of Object.keys(schema.params)) if (last.params && k in last.params) params[k] = last.params[k];
        } catch { /* no previous run */ }
      }
      buildParams();
      await run();
    } catch (e) {
      $('#error').hidden = false;
      $('#error').innerHTML = `<section><div class="err">${esc(e.message)}</div></section>`;
    }
  })();
}
