/* WaveDrom lane language -> per-cycle cells, drawn WaveDrom-style. The model player renders its Signals section
   from trace.wave (made by scripts/trace2wave.py, the one deterministic generator), so what you see is exactly what
   `artifacts wave` writes to a .wave.json.

   WaveLanes.parse(wave)  -> [{name, group, cells:[{k:'0'|'1'|'x'|'z'|'p'|'d', d, c}]}]
   WaveLanes.svg(rows, {c0, win, cw, x0, y0, rh}) -> svg markup (no <svg> wrapper) */
'use strict';
(function () {
  const COLOURS = { '=': '#ffffff', '2': '#ffffff', '3': '#ffffb4', '4': '#ffe0b9', '5': '#b9e0ff', '6': '#ccfdfe', '7': '#cdfdc5', '8': '#f0c1fb', '9': '#f5c2c0' };
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  function lane(l) {
    const cells = [], data = l.data ? (Array.isArray(l.data) ? l.data : String(l.data).split(/\s+/)) : [];
    let di = 0, prev = { k: 'x' };
    for (const ch of String(l.wave || '')) {
      if (ch === '.' || ch === '|') { cells.push({ ...prev, cont: true }); continue; }
      let cell;
      if (ch in COLOURS) cell = { k: 'd', d: data[di++] ?? '', c: COLOURS[ch] };
      else if (ch === 'p' || ch === 'P' || ch === 'n' || ch === 'N') cell = { k: 'p' };
      else if (ch === '1' || ch === 'h' || ch === 'H' || ch === 'u') cell = { k: '1' };
      else if (ch === '0' || ch === 'l' || ch === 'L' || ch === 'd') cell = { k: '0' };
      else if (ch === 'z') cell = { k: 'z' };
      else cell = { k: 'x' };
      cells.push(cell); prev = cell;
    }
    return cells;
  }

  function parse(w) {
    const rows = [];
    const walk = (items, group) => {
      for (const it of items || []) {
        if (Array.isArray(it)) { rows.push({ header: String(it[0]), group }); walk(it.slice(1), group ? `${group}.${it[0]}` : String(it[0])); }
        else if (it && typeof it === 'object' && 'wave' in it) rows.push({ name: it.name || '', group, cells: lane(it) });
        else rows.push({ spacer: true });
      }
    };
    walk(w?.signal, '');
    return rows;
  }

  // one row, cells c0..c0+win
  function row(cells, c0, win, cw, x0, y, rh) {
    const hi = y + 4, lo = y + rh - 4, mid = y + rh / 2, e = Math.min(3, cw / 4);
    let s = '';
    const get = i => cells[c0 + i];
    for (let i = 0; i < win; i++) {
      const c = get(i); if (!c) break;
      const x = x0 + i * cw, xn = x + cw, p = get(i - 1);
      const changed = !c.cont;
      if (c.k === 'p') {                                   // clock: rising edge at the cycle start
        s += `<path d="M${x},${lo}L${x},${hi}L${x + cw / 2},${hi}L${x + cw / 2},${lo}L${xn},${lo}" class="wl-line"/>`;
        continue;
      }
      if (c.k === '0' || c.k === '1') {
        const yv = c.k === '1' ? hi : lo;
        if (changed && p && (p.k === '0' || p.k === '1') && p.k !== c.k) s += `<path d="M${x - e / 2},${p.k === '1' ? hi : lo}L${x + e / 2},${yv}L${xn},${yv}" class="wl-line"/>`;
        else s += `<path d="M${x},${yv}L${xn},${yv}" class="wl-line"/>`;
        continue;
      }
      if (c.k === 'z') { s += `<path d="M${x},${mid}L${xn},${mid}" class="wl-z"/>`; continue; }
      // data / x: hexagon spans the whole run starting here (or at the window edge)
      if (!changed && i > 0) continue;
      let j = i + 1;
      while (j < win && get(j) && get(j).cont) j++;
      const xe = x0 + j * cw, ee = Math.min(e, (xe - x) / 3);
      const lft = changed ? ee : 0, rgt = (get(j) && j < win) ? ee : 0;
      const pts = `${x},${mid} ${x + lft},${hi} ${xe - rgt},${hi} ${xe},${mid} ${xe - rgt},${lo} ${x + lft},${lo}`;
      if (c.k === 'x') s += `<polygon points="${pts}" class="wl-x"/>`;
      else {
        s += `<polygon points="${pts}" class="wl-bus" style="fill:${c.c}"/>`;
        const lab = String(c.d), room = xe - x - 2 * ee - 4;
        const shown = lab.length * 6.6 <= room ? lab : room > 20 ? lab.slice(0, Math.max(1, Math.floor(room / 6.6) - 1)) + '…' : '';
        if (shown) s += `<text x="${(x + xe) / 2}" y="${mid + 4}" class="wl-d"><title>${esc(lab)}</title>${esc(shown)}</text>`;
        else s += `<rect x="${x}" y="${hi}" width="${xe - x}" height="${lo - hi}" fill="transparent"><title>${esc(lab)}</title></rect>`;
      }
    }
    return s;
  }

  const DEFS = `<defs><pattern id="wl-hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
    <line x1="0" y1="0" x2="0" y2="5" stroke="#9ca3af" stroke-width="1.2"/></pattern></defs>`;

  window.WaveLanes = { parse, row, DEFS };
})();
