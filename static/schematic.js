/* Schematic renderer for the model player: registers, muxes, operators, memories, FSMs, instances, wired with
   bit widths, laid out by scripts/schematic.py. Live values from the trace sit on the wires; beats (probe
   token=) colour the wires they occupy and travel along the datapath between cycles.

   const view = Schematic.mount(host, { colorOf(token), fmt(net, v), onEnter(instNode), onHover(text) });
   view.show(sch, { lookup(net) -> trace key | null });
   view.frame(f, trace, animateMs)         // values / tokens at frame f; animate the step from f-1 */
'use strict';
(function () {
  const NS = 'http://www.w3.org/2000/svg';
  const el = (tag, attrs = {}, parent) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) if (v != null) e.setAttribute(k, v);
    if (parent) parent.appendChild(e);
    return e;
  };
  const txt = (parent, x, y, s, cls, anchor = 'middle') => { const t = el('text', { x, y, class: cls, 'text-anchor': anchor }, parent); t.textContent = s; return t; };
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  function pinPos(n, pin, side) {
    if (side === 'out') {
      const outs = n.outs || [];
      const i = Math.max(0, outs.indexOf(pin));
      return [n.x + n.w, n.y + n.h * (i + 1) / (outs.length + 1)];
    }
    if (n.kind === 'mux' && pin === 'sel') return [n.x + n.w / 2, n.y + n.h - n.h * 0.14];
    if (n.kind === 'reg' && pin === 'en') return [n.x, n.y + n.h - 12];
    const ins = (n.ins || []).filter(p => !(n.kind === 'mux' && p === 'sel') && !(n.kind === 'reg' && p === 'en'));
    const i = Math.max(0, ins.indexOf(pin));
    if (n.kind === 'reg') return [n.x, n.y + 20];
    return [n.x, n.y + n.h * (i + 1) / (ins.length + 1)];
  }

  function shape(g, n) {
    const { x, y, w, h } = n;
    switch (n.kind) {
      case 'port': {
        const inn = n.dir === 'in';
        const pts = inn ? `${x},${y} ${x + w - 12},${y} ${x + w},${y + h / 2} ${x + w - 12},${y + h} ${x},${y + h}`
                        : `${x + 12},${y} ${x + w},${y} ${x + w},${y + h} ${x + 12},${y + h} ${x},${y + h / 2}`;
        el('polygon', { points: pts, class: 'sc-port' }, g);
        txt(g, x + w / 2 - (inn ? 5 : -5), y + h / 2 + 4, n.id, 'sc-t sc-tb');
        if ((n.width || 1) > 1) txt(g, x + w / 2 - (inn ? 5 : -5), y + h + 11, `${n.signed ? 's' : ''}${n.width}b`, 'sc-tw');
        break;
      }
      case 'reg': {
        el('rect', { x, y, width: w, height: h, rx: 3, class: 'sc-reg' }, g);
        el('polyline', { points: `${x + w / 2 - 7},${y + h} ${x + w / 2},${y + h - 9} ${x + w / 2 + 7},${y + h}`, class: 'sc-clk' }, g);
        txt(g, x + 6, y + 24, 'D', 'sc-tp', 'start');
        txt(g, x + w - 6, y + h / 2 + 4, 'Q', 'sc-tp', 'end');
        if (n.en) txt(g, x + 6, y + h - 9, 'en', 'sc-tp', 'start');
        txt(g, x + w / 2, y - 6, n.label || n.id, 'sc-t sc-tb');
        const sub = [`${n.signed ? 's' : ''}${n.width}b`, n.rst != null ? `rst ${n.rst}` : null].filter(Boolean).join(' · ');
        txt(g, x + w / 2, y + h + 12, sub, 'sc-tw');
        n._val = txt(g, x + w / 2, y + h / 2 + 4, '', 'sc-val');
        break;
      }
      case 'mux': {
        const k = h * 0.14;
        el('polygon', { points: `${x},${y} ${x + w},${y + k} ${x + w},${y + h - k} ${x},${y + h}`, class: 'sc-mux' }, g);
        const ins = (n.ins || []).filter(p => p !== 'sel');
        ins.forEach((p, i) => {
          const c = (n.conds || [])[i];
          const lab = ins.length === 2 && n.sel ? (i === 0 ? '1' : '0') : c;     // 2:1 mux: the select text is below
          if (lab != null && ins.length <= 8) txt(g, x + 4, y + h * (i + 1) / (ins.length + 1) + 3, String(lab).slice(0, 14), 'sc-tp', 'start');
        });
        if (n.sel) txt(g, x + w / 2, y + h + 12, String(n.sel).slice(0, 28), 'sc-tc');
        break;
      }
      case 'op':
        el('circle', { cx: x + w / 2, cy: y + h / 2, r: w / 2, class: 'sc-op' }, g);
        txt(g, x + w / 2, y + h / 2 + 5, n.op || n.label, 'sc-top');
        if ((n.width || 1) > 1) txt(g, x + w / 2, y + h + 11, `${n.width}b`, 'sc-tw');
        break;
      case 'const':
        el('rect', { x, y, width: w, height: h, rx: 4, class: 'sc-const' }, g);
        txt(g, x + w / 2, y + h / 2 + 4, n.label, 'sc-tk');
        break;
      case 'slice':
        el('rect', { x, y, width: w, height: h, rx: 4, class: 'sc-slice' }, g);
        txt(g, x + w / 2, y + h / 2 + 4, n.label, 'sc-tk');
        break;
      case 'concat': case 'split':
        el('rect', { x, y, width: w, height: h, rx: 2, class: 'sc-bar' }, g);
        if (n.label && n.kind === 'concat' && n.label !== '{ }') txt(g, x + w / 2, y - 5, n.label, 'sc-tw');
        break;
      case 'mem': {
        el('rect', { x, y, width: w, height: h, rx: 4, class: 'sc-mem' }, g);
        for (let i = 1; i < 4; i++) el('line', { x1: x + 8, x2: x + w - 8, y1: y + 26 + i * 10, y2: y + 26 + i * 10, class: 'sc-memrow' }, g);
        txt(g, x + w / 2, y + 16, n.label || n.id, 'sc-t sc-tb');
        txt(g, x + w / 2, y + h - 8, `${n.depth} × ${n.width}b`, 'sc-tw');
        (n.ins || []).forEach((p, i) => txt(g, x + 5, y + h * (i + 1) / ((n.ins || []).length + 1) + 3, p, 'sc-tp', 'start'));
        (n.outs || []).forEach((p, i) => txt(g, x + w - 5, y + h * (i + 1) / ((n.outs || []).length + 1) + 3, p, 'sc-tp', 'end'));
        break;
      }
      case 'fsm': {
        el('rect', { x, y, width: w, height: h, rx: 14, class: 'sc-fsm' }, g);
        txt(g, x + w / 2, y + 16, 'FSM ' + n.id.replace(/^fsm_/, ''), 'sc-t sc-tb');
        n._states = (n.states || []).map((s, i) => txt(g, x + w / 2, y + 34 + i * 16, s, 'sc-st'));
        break;
      }
      case 'inst': {
        el('rect', { x, y, width: w, height: h, rx: 6, class: 'sc-inst' }, g);
        txt(g, x + w / 2, y + 17, n.id, 'sc-t sc-tb');
        txt(g, x + w / 2, y + 31, n.module, 'sc-tw');
        (n.ins || []).forEach(p => { const [, py] = pinPos(n, p, 'in'); txt(g, x + 5, py + 3, p, 'sc-tp', 'start'); });
        (n.outs || []).forEach(p => { const [, py] = pinPos(n, p, 'out'); txt(g, x + w - 5, py + 3, p, 'sc-tp', 'end'); });
        break;
      }
      case 'logic': {
        el('rect', { x, y, width: w, height: h, rx: 3, class: 'sc-logic' }, g);
        String(n.code || '').split('\n').slice(0, 10).forEach((l, i) => txt(g, x + 6, y + 15 + i * 13, l.slice(0, 30), 'sc-code', 'start'));
        break;
      }
      default:
        el('rect', { x, y, width: w, height: h, class: 'sc-logic' }, g);
        txt(g, x + w / 2, y + h / 2, n.label || n.id, 'sc-t');
    }
  }

  function route(e, a, b, lane, bottom) {
    const [x1, y1] = pinPos(a, e.out, 'out'), [x2, y2] = pinPos(b, e.pin, 'in');
    if (b.kind === 'mux' && e.pin === 'sel') {                    // select enters from below
      const mx = x1 + 10 + lane * 4;
      return [[x1, y1], [mx, y1], [mx, y2 + 16], [x2, y2 + 16], [x2, y2]];
    }
    if (x2 > x1 + 8 && !e.feedback) {
      const mx = Math.min(x2 - 8, x1 + 14 + (lane % 6) * 5);
      return [[x1, y1], [mx, y1], [mx, y2], [x2, y2]];
    }
    const yb = bottom + 14 + (lane % 8) * 6;                       // feedback: loop under everything
    return [[x1, y1], [x1 + 12, y1], [x1 + 12, yb], [x2 - 12, yb], [x2 - 12, y2], [x2, y2]];
  }
  const ptsStr = pts => pts.map(p => p.join(',')).join(' ');
  const plen = pts => pts.slice(1).reduce((s, p, i) => s + Math.abs(p[0] - pts[i][0]) + Math.abs(p[1] - pts[i][1]), 0);
  function along(pts, t) {
    let d = t * plen(pts);
    for (let i = 1; i < pts.length; i++) {
      const seg = Math.abs(pts[i][0] - pts[i - 1][0]) + Math.abs(pts[i][1] - pts[i - 1][1]);
      if (d <= seg || i === pts.length - 1) {
        const k = seg ? Math.min(1, d / seg) : 0;
        return [pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * k, pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * k];
      }
      d -= seg;
    }
    return pts[pts.length - 1];
  }

  function mount(host, opts = {}) {
    let sch = null, nodes = {}, edges = [], svg = null, lookup = () => null, zoom = 1, prevTokens = null, chips = [];
    host.classList.add('sc-host');

    function show(s, o = {}) {
      sch = s; lookup = o.lookup || (() => null); prevTokens = null;
      host.innerHTML = '';
      if (!s || !s.nodes?.length) { host.innerHTML = `<div class="sc-empty">${esc(s?.error || 'No structure for this view.')}</div>`; return; }
      nodes = Object.fromEntries(s.nodes.map(n => [n.id, { ...n }]));
      const bottom = Math.max(...Object.values(nodes).map(n => n.y + n.h + 14));
      const fbCount = s.edges.filter(e => e.feedback).length;
      const W = s.width || 1200, H = bottom + 30 + fbCount * 6;
      svg = el('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: 'sc-svg' }, host);
      svg.style.width = W * zoom + 'px';
      const gw = el('g', {}, svg), gn = el('g', {}, svg), gv = el('g', {}, svg);
      edges = s.edges.filter(e => nodes[e.from] && nodes[e.to]).map((e, i) => {
        const pts = route(e, nodes[e.from], nodes[e.to], i, bottom);
        const bus = (e.width || 1) > 1;
        const path = el('polyline', { points: ptsStr(pts), class: 'sc-w' + (bus ? ' sc-bus' : '') + (e.feedback ? ' sc-fb' : '') }, gw);
        const flow = el('polyline', { points: ptsStr(pts), class: 'sc-flow' + (bus ? ' sc-bus' : '') }, gw);
        const len = plen(pts);
        flow.style.strokeDasharray = `${len} ${len}`; flow.style.strokeDashoffset = len;
        const key = e.net ? lookup(e.net) : null;
        let tag = null;
        if (bus) {                                                         // bus width slash
          const [sx, sy] = along(pts, Math.min(0.5, 18 / Math.max(1, len)));
          el('line', { x1: sx - 4, y1: sy + 5, x2: sx + 4, y2: sy - 5, class: 'sc-slash' }, gw);
          txt(gw, sx + 3, sy - 6, String(e.width), 'sc-tw', 'start');
        }
        if (key) tag = { g: el('g', { class: 'sc-vtag' }, gv), pts };
        path.addEventListener('mouseenter', () => opts.onHover?.(`${e.net || '(internal)'} · ${e.width || 1} bit${(e.width || 1) > 1 ? 's' : ''}` + (key ? ` · trace: ${key}` : '')));
        return { ...e, pts, path, flow, len, key, tag };
      });
      for (const n of Object.values(nodes)) {
        const g = el('g', { class: 'sc-n sc-' + n.kind }, gn);
        shape(g, n);
        n._g = g;
        n._key = n.kind === 'reg' || n.kind === 'port' ? lookup(n.id) : n.kind === 'fsm' ? lookup(n.id.replace(/^fsm_/, '')) : null;
        const info = [n.kind === 'inst' ? `${n.id}: ${n.module}  (click to open)` : `${n.kind} ${n.label || n.id}`, n.title || '',
          n.width > 1 ? `${n.width} bits` : '', n.en ? `enable: ${n.en}` : '', n.rst != null ? `reset value: ${n.rst}` : '',
          n.clock ? `clock: ${n.clock}` : '', n.sel ? `select: ${n.sel}` : '', n.params && Object.keys(n.params).length ? 'params ' + JSON.stringify(n.params) : '',
          n.transitions?.length ? n.transitions.map(t => `${t.from} → ${t.to} when ${t.cond}`).join('\n') : ''].filter(Boolean).join('\n');
        el('title', {}, g).textContent = info;
        if (n.kind === 'inst') g.addEventListener('click', () => opts.onEnter?.(n));
      }
      chips = [];
      host.appendChild(svg);
    }

    function setZoom(z) { zoom = z; if (svg) svg.style.width = (+svg.getAttribute('width')) * zoom + 'px'; }
    function fit() { if (svg) setZoom(Math.min(1.4, (host.clientWidth - 8) / +svg.getAttribute('width'))); }

    // tokens on every wire: probed nets carry their token; combinational nodes pass on an input's token
    function tokensAt(trace, f) {
      const fr = trace.frames[f] || {}, t = fr.t || {};
      const tok = {};
      for (const e of edges) if (e.key && t[e.key] != null) tok[`${e.from}.${e.out}`] = t[e.key];
      for (const n of Object.values(nodes)) if (n._key && t[n._key] != null) tok[`${n.id}.${(n.outs || ['y'])[0]}`] = t[n._key];
      for (let pass = 0; pass < 6; pass++) {
        for (const n of Object.values(nodes)) {
          if (['reg', 'port', 'inst', 'mem', 'fsm'].includes(n.kind)) continue;
          const o = `${n.id}.${(n.outs || ['y'])[0]}`;
          if (tok[o] != null) continue;
          const inE = edges.filter(e => e.to === n.id && e.pin !== 'sel');
          const hit = inE.map(e => tok[`${e.from}.${e.out}`]).find(v => v != null);
          if (hit != null) tok[o] = hit;
        }
      }
      return tok;
    }

    function frame(f, trace, animMs = 0) {
      if (!svg || !trace) return;
      const fr = trace.frames[f] || { v: {} };
      const tok = tokensAt(trace, f);
      for (const e of edges) {
        const t = tok[`${e.from}.${e.out}`];
        const col = t != null ? opts.colorOf?.(t) : null;
        e.path.style.stroke = col || '';
        e.path.classList.toggle('sc-live', col != null);
        const was = prevTokens ? prevTokens[`${e.from}.${e.out}`] : undefined;
        if (animMs && col && was !== t) {                               // colour sweeps along the wire
          e.flow.style.transition = 'none'; e.flow.style.stroke = col; e.flow.style.strokeDashoffset = e.len;
          void e.flow.getBoundingClientRect();
          e.flow.style.transition = `stroke-dashoffset ${Math.round(animMs * 0.8)}ms cubic-bezier(.3,.7,.3,1)`;
          e.flow.style.strokeDashoffset = 0;
        } else if (!animMs) { e.flow.style.transition = 'none'; e.flow.style.strokeDashoffset = col ? 0 : e.len; e.flow.style.stroke = col || ''; }
        if (e.tag) {
          const v = fr.v[e.key];
          e.tag.g.innerHTML = '';
          if (v != null && !edges.some(o => o !== e && o.tag && o.from === e.from && o.out === e.out && edges.indexOf(o) < edges.indexOf(e))) {
            const s = opts.fmt ? opts.fmt(e.key, v) : String(v);
            const [px, py] = along(e.pts, Math.min(0.35, 46 / Math.max(1, e.len)));
            const wd = 7 * s.length + 10;
            el('rect', { x: px - wd / 2, y: py - 9, width: wd, height: 15, rx: 4, class: 'sc-vbox', style: col ? `stroke:${col}` : null }, e.tag.g);
            txt(e.tag.g, px, py + 2, s, 'sc-vt');
          }
        }
      }
      for (const n of Object.values(nodes)) {
        if (n._val) {
          const v = n._key ? fr.v[n._key] : null;
          n._val.textContent = v == null ? '' : (opts.fmt ? opts.fmt(n._key, v) : String(v));
          const t = n._key ? (fr.t || {})[n._key] : null;
          n._g.querySelector('rect').style.fill = t != null ? (opts.colorOf?.(t) + '22') : '';
          n._g.querySelector('rect').style.stroke = t != null ? opts.colorOf?.(t) : '';
        }
        if (n._states) { const v = n._key ? fr.v[n._key] : null; n._states.forEach(s => s.classList.toggle('on', v != null && String(v) === s.textContent)); }
      }
      if (animMs && prevTokens) runChips(tok, prevTokens, animMs);
      prevTokens = tok;
    }

    // a beat captured by a register this cycle: a chip rides the wires from where it was to where it is now
    function runChips(tok, prev, ms) {
      for (const c of chips) c.remove();
      chips = [];
      const seqSrc = n => ['reg', 'port', 'inst', 'mem'].includes(n.kind);
      for (const n of Object.values(nodes)) {
        if (!['reg', 'port'].includes(n.kind) || (n.kind === 'port' && n.dir !== 'out')) continue;
        const now = n.kind === 'reg' ? tok[`${n.id}.q`] : null;
        const dEdge = edges.find(e => e.to === n.id && (e.pin === 'd' || n.kind === 'port'));
        if (!dEdge) continue;
        const t = n.kind === 'reg' ? now : tok[`${dEdge.from}.${dEdge.out}`];
        if (t == null || prev[`${dEdge.from}.${dEdge.out}`] !== t) continue;
        if (n.kind === 'reg' && prev[`${n.id}.q`] === t) continue;           // no new beat captured
        const path = [dEdge];                                                 // walk back through comb logic
        let cur = nodes[dEdge.from];
        for (let i = 0; i < 12 && cur && !seqSrc(cur); i++) {
          const up = edges.find(e => e.to === cur.id && e.pin !== 'sel' && prev[`${e.from}.${e.out}`] === t);
          if (!up) break;
          path.unshift(up); cur = nodes[up.from];
        }
        const pts = path.flatMap(e => e.pts);
        const g = el('g', { class: 'sc-chip' }, svg);
        el('circle', { r: 7, fill: opts.colorOf?.(t) || '#64748b' }, g);
        txt(g, 0, 3.5, String(t).slice(0, 3), 'sc-chipt');
        chips.push(g);
        const t0 = performance.now(), dur = ms * 0.85;
        const step = now2 => {
          const k = Math.min(1, (now2 - t0) / dur), e2 = 1 - Math.pow(1 - k, 3);
          const [x, y] = along(pts, e2);
          g.setAttribute('transform', `translate(${x},${y})`);
          if (k < 1 && g.isConnected) requestAnimationFrame(step); else setTimeout(() => g.remove(), 60);
        };
        requestAnimationFrame(step);
      }
    }

    return { show, frame, fit, setZoom, get zoom() { return zoom; } };
  }

  window.Schematic = { mount };
})();
