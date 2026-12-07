/* In-place draw.io editor for .drawio views, built on the mxGraph engine inside the draw.io viewer bundle.
   - renders exactly like draw.io; select, move, resize, connect, double-click to edit labels, undo, copy/paste
   - the viewer's left tool bar arms an insert tool (box, memory, FIFO, mux, text, note, group, connector)
   - a context bar over the selection applies the hardware styles from scripts/drawio.py
   - edits autosave to the same .drawio file (other pages of a multi-page file are kept)
   Labels are sanitised on load: a pasted .drawio could carry script, and this page is same-origin. */
'use strict';
const CFG = window.ARTIFACTS_CONFIG;
const BORDER = 24, SLACK = 160;
const container = document.getElementById('graph'), fmt = document.getElementById('fmt');

/* ---------------------------------------------------------------- styles (keep in sync with scripts/drawio.py) */
const FONT = 'fontFamily=Helvetica;fontSize=13;';
const BASE = 'whiteSpace=wrap;html=1;' + FONT;
const KIND = {
  logic: 'rounded=1;arcSize=12;fillColor=#d5e8d4;strokeColor=#82b366;',
  dsp: 'rounded=1;arcSize=12;fillColor=#fff2cc;strokeColor=#d6b656;fontStyle=1;',
  mem: 'shape=cylinder3;boundedLbl=1;backgroundOutline=1;size=8;fillColor=#dae8fc;strokeColor=#6c8ebf;',
  ctrl: 'rounded=1;arcSize=12;fillColor=#e1d5e7;strokeColor=#9673a6;',
  fifo: 'shape=process;size=0.12;backgroundOutline=1;fillColor=#d0f0f5;strokeColor=#0e7490;',
  io: 'rounded=1;arcSize=40;fillColor=#f8cecc;strokeColor=#b85450;',
  bus: 'rounded=0;fillColor=#ffe6cc;strokeColor=#d79b00;',
  reg: 'rounded=0;fillColor=#e6e6e6;strokeColor=#4d4d4d;',
  ext: 'rounded=1;arcSize=12;fillColor=#f5f5f5;strokeColor=#999999;dashed=1;fontColor=#555555;',
  note: 'shape=note;size=12;fillColor=#fffbe6;strokeColor=#c9b458;align=left;spacingLeft=8;fontSize=12;',
  mux: 'shape=trapezoid;perimeter=trapezoidPerimeter;direction=south;size=0.25;fillColor=#f5f5f5;strokeColor=#333333;',
  op: 'ellipse;fillColor=#ffffff;strokeColor=#333333;fontSize=16;fontStyle=1;',
  clock: 'ellipse;fillColor=#ffffff;strokeColor=#d79b00;dashed=1;',
};
const EDGE_BASE = 'edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;html=1;fontSize=11;labelBackgroundColor=#ffffff;';
const EDGE = {
  data: 'endArrow=block;endFill=1;strokeWidth=1.8;strokeColor=#333333;',
  ctrl: 'endArrow=open;endFill=0;strokeWidth=1;strokeColor=#7a5c8f;',
  feedback: 'endArrow=block;endFill=1;strokeWidth=1.6;strokeColor=#be123c;dashed=1;dashPattern=6 4;fontColor=#be123c;',
  bus: 'endArrow=block;endFill=1;strokeWidth=3.5;strokeColor=#d79b00;',
  clock: 'endArrow=open;strokeWidth=1;strokeColor=#d79b00;dashed=1;dashPattern=2 3;',
};
const GROUP = 'swimlane;startSize=30;html=1;' + FONT + 'fontStyle=1;rounded=1;arcSize=4;fillColor=#f8fafc;swimlaneFillColor=#f8fafc;strokeColor=#cbd5e1;container=1;collapsible=0;';
const PALETTE = {
  box: { w: 140, h: 60, style: BASE + KIND.logic, label: 'Block' },
  reg: { w: 140, h: 60, style: BASE + KIND.reg, label: 'Register' },
  op: { w: 56, h: 56, style: BASE + KIND.op, label: '+' },
  mem: { w: 110, h: 70, style: BASE + KIND.mem, label: 'BRAM' },
  fifo: { w: 140, h: 50, style: BASE + KIND.fifo, label: 'FIFO' },
  mux: { w: 40, h: 100, style: BASE + KIND.mux, label: '' },
  text: { w: 120, h: 30, style: 'text;html=1;align=center;verticalAlign=middle;' + FONT, label: 'Text' },
  note: { w: 180, h: 70, style: BASE + KIND.note, label: 'Note' },
  group: { w: 320, h: 200, style: GROUP, label: 'Group' },
};
const KIND_KEYS = ['shape', 'rounded', 'arcSize', 'fillColor', 'strokeColor', 'dashed', 'dashPattern', 'perimeter', 'direction',
  'size', 'boundedLbl', 'backgroundOutline', 'fontColor', 'align', 'spacingLeft'];
const BARE = ['ellipse', 'text', 'rhombus', 'triangle', 'swimlane', 'rounded'];
function parseStyle(s) {
  const named = [], kv = new Map();
  for (const part of (s || '').split(';')) {
    if (!part) continue;
    const i = part.indexOf('=');
    if (i < 0) named.push(part); else kv.set(part.slice(0, i), part.slice(i + 1));
  }
  return { named, kv };
}
const buildStyle = ({ named, kv }) => named.map(n => n + ';').join('') + [...kv].map(([k, v]) => `${k}=${v};`).join('');
function withKind(style, kind) {
  const st = parseStyle(style), add = parseStyle(KIND[kind]);
  st.named = st.named.filter(n => !BARE.includes(n));
  for (const k of KIND_KEYS) st.kv.delete(k);
  if (kind !== 'dsp' && kind !== 'op') st.kv.delete('fontStyle');
  st.named.push(...add.named);
  for (const [k, v] of add.kv) st.kv.set(k, v);
  if (!st.kv.has('whiteSpace')) st.kv.set('whiteSpace', 'wrap');
  if (!st.kv.has('html')) st.kv.set('html', '1');
  return buildStyle(st);
}
function withEdge(style, kind) {
  const st = parseStyle(style), add = parseStyle(EDGE[kind]);
  for (const k of ['endArrow', 'endFill', 'strokeWidth', 'strokeColor', 'dashed', 'dashPattern', 'fontColor']) st.kv.delete(k);
  for (const [k, v] of add.kv) st.kv.set(k, v);
  return buildStyle(st);
}
const setKey = (style, key, val) => { const st = parseStyle(style); if (val == null) st.kv.delete(key); else st.kv.set(key, String(val)); return buildStyle(st); };
const getKey = (style, key) => parseStyle(style).kv.get(key);

/* ---------------------------------------------------------------- graph */
if (CFG.shot) document.body.classList.add('shot');
const graph = new Graph(container);
const model = graph.getModel();
const RO = CFG.shot || CFG.readonly;
graph.setEnabled(!RO);
graph.setTooltips(false);
graph.setPanning(false);
graph.setConnectable(true);
graph.setAllowDanglingEdges(false);
graph.setDropEnabled(true);
graph.gridSize = 10;
graph.setGridEnabled(true);
graph.foldingEnabled = false;
if (!RO) new mxRubberband(graph);
graph.connectionHandler.addListener(mxEvent.CONNECT, (s, e) => {
  const edge = e.getProperty('cell');
  if (edge) model.setStyle(edge, EDGE_BASE + EDGE.data);
});

const um = new mxUndoManager(200);
const onUndoable = (s, e) => um.undoableEditHappened(e.getProperty('edit'));
model.addListener(mxEvent.UNDO, onUndoable);
graph.getView().addListener(mxEvent.UNDO, onUndoable);

let parsed = null, loading = false, dirty = false, saveTimer = null, lastSaved = CFG.text, pendingDisk = null;
let tx = BORDER, ty = BORDER;

function parseFile(text) {
  const doc = mxUtils.parseXml(text);
  const root = doc.documentElement;
  let diagram = null, modelNode = null;
  if (root.nodeName === 'mxfile') {
    diagram = root.getElementsByTagName('diagram')[0];
    if (!diagram) throw new Error('mxfile without a <diagram>');
    modelNode = diagram.getElementsByTagName('mxGraphModel')[0];
    if (!modelNode) modelNode = mxUtils.parseXml(Graph.decompress(diagram.textContent.trim())).documentElement;
  } else if (root.nodeName === 'mxGraphModel') modelNode = root;
  else throw new Error('not a draw.io file');
  return { doc, root, diagram, modelNode };
}
function sanitizeModel() {
  for (const cell of Object.values(model.cells || {})) {
    const v = cell.value;
    if (typeof v === 'string' && /[<&]/.test(v)) cell.value = Graph.sanitizeHtml(v);
    else if (v && v.nodeType === 1) {               // user objects: label attribute + custom attributes
      for (const a of [...v.attributes]) if (/[<&]/.test(a.value)) v.setAttribute(a.name, Graph.sanitizeHtml(a.value));
    }
  }
}
function load(text) {
  parsed = parseFile(text);
  loading = true;
  model.beginUpdate();
  try {
    model.clear();
    new mxCodec(parsed.modelNode.ownerDocument).decode(parsed.modelNode, model);
    sanitizeModel();
  } finally { model.endUpdate(); loading = false; }
  um.clear();
  // a stable origin, so drawings on top stay put: only shift when content goes into negative coordinates
  graph.view.setTranslate(0, 0);
  const b = graph.getGraphBounds();
  tx = BORDER - Math.min(0, Math.floor(b.x)); ty = BORDER - Math.min(0, Math.floor(b.y));
  graph.view.setTranslate(tx, ty);
  resize();
}
function resize() {
  const b = graph.getGraphBounds();
  const w = Math.max(640, Math.ceil(b.x + b.width + BORDER + SLACK)), h = Math.max(320, Math.ceil(b.y + b.height + BORDER + SLACK));
  container.style.width = w + 'px'; container.style.height = h + 'px';
  window.__artifactsSize = { w, h };
}

/* ---------------------------------------------------------------- save */
function serialize() {
  const node = new mxCodec(mxUtils.createXmlDocument()).encode(model);
  for (const a of [...parsed.modelNode.attributes]) if (!node.hasAttribute(a.name)) node.setAttribute(a.name, a.value);
  if (!parsed.diagram) return mxUtils.getXml(node);
  const d = parsed.diagram;
  while (d.firstChild) d.removeChild(d.firstChild);
  d.appendChild(parsed.doc.importNode(node, true));
  parsed.modelNode = d.firstChild;
  return mxUtils.getXml(parsed.root);
}
async function save() {
  if (RO) return;
  clearTimeout(saveTimer);
  const text = serialize();
  if (text === lastSaved) { dirty = false; return; }
  try {
    const r = await fetch(`/api/artifacts/${CFG.artifact}/file?path=${encodeURIComponent(CFG.view)}`, {
      method: 'PUT', headers: { 'X-Artifacts': '1', 'Content-Type': 'application/json' }, body: JSON.stringify({ text }) });
    if (!r.ok) throw new Error((await r.json()).error || r.statusText);
    lastSaved = text; dirty = false;
    parent.postMessage({ artifacts: 'status', msg: 'diagram saved ' + new Date().toLocaleTimeString() }, '*');
  } catch (e) { parent.postMessage({ artifacts: 'status', msg: 'diagram save failed: ' + e.message, err: true }, '*'); }
}
model.addListener(mxEvent.CHANGE, () => {
  if (loading) return;
  resize(); updateFmt();
  dirty = true; clearTimeout(saveTimer); saveTimer = setTimeout(save, 700);
});

// the viewer tells us when the file changed on disk (an agent edit, or our own save coming back)
async function checkDisk() {
  const text = await (await fetch(`${CFG.base || ''}/a/${CFG.artifact}/${CFG.view}?t=${Date.now()}`)).text();
  if (text === lastSaved) return;
  if (!dirty) { lastSaved = text; load(text); return; }
  pendingDisk = text; document.getElementById('banner').hidden = false;
}
document.getElementById('take-disk').onclick = () => { lastSaved = pendingDisk; load(pendingDisk); dirty = false; pendingDisk = null; document.getElementById('banner').hidden = true; };
document.getElementById('keep-mine').onclick = () => { lastSaved = pendingDisk; pendingDisk = null; document.getElementById('banner').hidden = true; save(); };

/* ---------------------------------------------------------------- insert tools (armed from the viewer's tool bar) */
let armed = null, layer = null;
function local(e) { const r = container.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
const snap = v => Math.round(v / graph.gridSize) * graph.gridSize;
const isContainer = c => c && (graph.isContainer?.(c) || /(^|;)(swimlane|container=1)/.test(model.getStyle(c) || ''));
function containerAt(x, y) {
  let c = graph.getCellAt(x, y, null, true, false);
  while (c && c !== graph.getDefaultParent() && !isContainer(c)) c = model.getParent(c);
  return c && isContainer(c) ? c : graph.getDefaultParent();
}
function vertexAt(x, y) {
  let c = graph.getCellAt(x, y, null, true, false);
  return c && model.isVertex(c) ? c : null;
}
function arm(tool) {
  if (RO) return;
  armed = tool && (PALETTE[tool] || tool === 'edge') ? tool : null;
  if (layer) { layer.remove(); layer = null; }
  if (!armed) return;
  graph.clearSelection();
  layer = document.createElement('div'); layer.id = 'insert';
  container.appendChild(layer);
  let p0 = null, ghost = null, src = null, line = null;
  layer.onpointerdown = e => {
    e.preventDefault(); layer.setPointerCapture(e.pointerId); p0 = local(e);
    if (armed === 'edge') {
      src = vertexAt(...p0);
      if (!src) { p0 = null; return; }
      layer.innerHTML = '<svg><line stroke="#2563eb" stroke-width="2" stroke-dasharray="5 4"/></svg>';
      line = layer.querySelector('line');
      const s = graph.view.getState(src);
      line.setAttribute('x1', s.getCenterX()); line.setAttribute('y1', s.getCenterY());
      line.setAttribute('x2', p0[0]); line.setAttribute('y2', p0[1]);
    } else { ghost = document.createElement('div'); ghost.className = 'ghost'; layer.appendChild(ghost); }
  };
  layer.onpointermove = e => {
    if (!p0) return;
    const p = local(e);
    if (line) { line.setAttribute('x2', p[0]); line.setAttribute('y2', p[1]); return; }
    if (ghost) Object.assign(ghost.style, { left: Math.min(p[0], p0[0]) + 'px', top: Math.min(p[1], p0[1]) + 'px', width: Math.abs(p[0] - p0[0]) + 'px', height: Math.abs(p[1] - p0[1]) + 'px' });
  };
  layer.onpointerup = e => {
    if (!p0) return;
    const p = local(e), tool = armed;
    arm(null);
    parent.postMessage({ artifacts: 'tool-done' }, '*');
    if (tool === 'edge') {
      const tgt = vertexAt(...p);
      if (src && tgt && tgt !== src) {
        const edge = graph.insertEdge(graph.getDefaultParent(), null, '', src, tgt, EDGE_BASE + EDGE.data);
        graph.setSelectionCell(edge);
      }
      return;
    }
    const spec = PALETTE[tool];
    let x, y, w = spec.w, h = spec.h;
    if (Math.hypot(p[0] - p0[0], p[1] - p0[1]) > 8) {
      x = Math.min(p[0], p0[0]); y = Math.min(p[1], p0[1]);
      w = Math.max(20, Math.abs(p[0] - p0[0])); h = Math.max(20, Math.abs(p[1] - p0[1]));
    } else { x = p0[0] - w / 2; y = p0[1] - h / 2; }
    const par = containerAt(p0[0], p0[1]);
    const ps = graph.view.getState(par);
    const ox = ps && par !== graph.getDefaultParent() ? ps.x : tx, oy = ps && par !== graph.getDefaultParent() ? ps.y : ty;
    const cell = graph.insertVertex(par, null, spec.label, snap(x - ox), snap(y - oy), snap(w) || w, snap(h) || h, spec.style);
    graph.setSelectionCell(cell);
    if (spec.label !== '') graph.startEditingAtCell(cell);
  };
}

/* ---------------------------------------------------------------- context bar */
const ICON = {
  dup: '⧉', front: '⤒', back: '⤓', del: '🗑', bold: '<b>B</b>', smaller: 'A−', bigger: 'A+', label: 'label',
};
function updateFmt() {
  const cells = graph.getSelectionCells();
  if (RO || !cells.length || graph.isEditing() || armed) { fmt.hidden = true; return; }
  const vertices = cells.filter(c => model.isVertex(c)), edges = cells.filter(c => model.isEdge(c));
  let html = '';
  if (vertices.length && !edges.length) {
    html += Object.entries(KIND).map(([k, s]) => {
      const kv = parseStyle(s).kv;
      return `<button class="sw" data-kind="${k}" title="${k}" style="--f:${kv.get('fillColor')};--s:${kv.get('strokeColor')}"></button>`;
    }).join('');
    html += `<span class="sep"></span><button data-a="bold" title="Bold">${ICON.bold}</button><button data-a="smaller" title="Smaller text">${ICON.smaller}</button><button data-a="bigger" title="Bigger text">${ICON.bigger}</button>`;
  }
  if (edges.length && !vertices.length) {
    html += Object.entries(EDGE).map(([k, s]) => `<button class="ek" data-edge="${k}" title="${k} edge" style="border-bottom:3px solid ${parseStyle(s).kv.get('strokeColor')}">${k}</button>`).join('');
    html += `<span class="sep"></span><button data-a="elbow" title="Orthogonal / straight">⌐ / ╱</button><button data-a="label" title="Edit label (Enter)">${ICON.label}</button>`;
  }
  html += `<span class="sep"></span><button data-a="dup" title="Duplicate (Ctrl+D)">${ICON.dup}</button><button data-a="front" title="To front">${ICON.front}</button><button data-a="back" title="To back">${ICON.back}</button><button data-a="del" title="Delete (Del)">${ICON.del}</button>`;
  fmt.innerHTML = html;
  fmt.hidden = false;
  const b = graph.getBoundingBox(cells);
  if (!b) { fmt.hidden = true; return; }
  const fw = fmt.offsetWidth, fh = fmt.offsetHeight;
  let top = b.y - fh - 10;
  if (top < 4) top = b.y + b.height + 10;
  fmt.style.top = top + 'px';
  fmt.style.left = Math.max(4, Math.min(b.x, container.offsetWidth - fw - 4)) + 'px';
}
fmt.addEventListener('mousedown', e => e.preventDefault());       // keep the selection
fmt.addEventListener('click', e => {
  const t = e.target.closest('button'); if (!t) return;
  const cells = graph.getSelectionCells();
  model.beginUpdate();
  try {
    if (t.dataset.kind) for (const c of cells) if (model.isVertex(c) && !isContainer(c)) model.setStyle(c, withKind(model.getStyle(c), t.dataset.kind));
    if (t.dataset.edge) for (const c of cells) if (model.isEdge(c)) model.setStyle(c, withEdge(model.getStyle(c), t.dataset.edge));
    const a = t.dataset.a;
    if (a === 'bold') for (const c of cells) { const fs = +(getKey(model.getStyle(c), 'fontStyle') || 0); model.setStyle(c, setKey(model.getStyle(c), 'fontStyle', fs ^ 1)); }
    if (a === 'smaller' || a === 'bigger') for (const c of cells) {
      const sz = +(getKey(model.getStyle(c), 'fontSize') || 13);
      model.setStyle(c, setKey(model.getStyle(c), 'fontSize', Math.max(6, sz + (a === 'bigger' ? 1 : -1))));
    }
    if (a === 'elbow') for (const c of cells) {
      const st = model.getStyle(c);
      model.setStyle(c, setKey(st, 'edgeStyle', getKey(st, 'edgeStyle') === 'orthogonalEdgeStyle' ? 'none' : 'orthogonalEdgeStyle'));
    }
    if (a === 'front') graph.orderCells(false, cells);
    if (a === 'back') graph.orderCells(true, cells);
  } finally { model.endUpdate(); }
  if (t.dataset.a === 'dup') duplicate();
  if (t.dataset.a === 'del') graph.removeCells(graph.getDeletableCells(cells), true);
  if (t.dataset.a === 'label' && cells[0]) graph.startEditingAtCell(cells[0]);
});
function duplicate() {
  const cells = graph.getSelectionCells();
  if (!cells.length) return;
  const copies = graph.moveCells(cells, graph.gridSize * 2, graph.gridSize * 2, true);
  graph.setSelectionCells(copies);
}
graph.getSelectionModel().addListener(mxEvent.CHANGE, updateFmt);
graph.addListener(mxEvent.EDITING_STARTED, updateFmt);
graph.addListener(mxEvent.EDITING_STOPPED, updateFmt);

/* ---------------------------------------------------------------- keys */
document.addEventListener('keydown', e => {
  if (RO || graph.isEditing() || e.target.closest?.('input,textarea,[contenteditable=true]')) return;
  const k = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey, cells = graph.getSelectionCells();
  const done = () => { e.preventDefault(); e.stopPropagation(); };
  if (e.key === 'Escape') { if (armed) { arm(null); parent.postMessage({ artifacts: 'tool-done' }, '*'); return done(); } if (cells.length) { graph.clearSelection(); return done(); } return; }
  if (mod && k === 'z') { e.shiftKey ? um.redo() : um.undo(); return done(); }
  if (mod && k === 'y') { um.redo(); return done(); }
  if (mod && k === 'a') { graph.selectAll(); return done(); }
  if (mod && k === 'c' && cells.length) { mxClipboard.copy(graph); return done(); }
  if (mod && k === 'x' && cells.length) { mxClipboard.cut(graph); return done(); }
  if (mod && k === 'v' && !mxClipboard.isEmpty()) { mxClipboard.paste(graph); return done(); }
  if (mod && k === 'd') { duplicate(); return done(); }
  if (mod && k === 's') { save(); return done(); }
  if (!cells.length) return;
  if (e.key === 'Delete' || e.key === 'Backspace') { graph.removeCells(graph.getDeletableCells(cells), true); return done(); }
  if (e.key === 'Enter' || e.key === 'F2') { graph.startEditingAtCell(cells[0]); return done(); }
  const step = e.shiftKey ? graph.gridSize : 1;
  const mv = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
  if (mv) { graph.moveCells(graph.getMovableCells(cells), mv[0], mv[1]); return done(); }
}, true);

/* ---------------------------------------------------------------- viewer messages */
addEventListener('message', e => {
  if (e.source !== parent) return;
  const d = e.data || {};
  if (d.artifacts === 'drawio-tool') arm(d.tool);
  if (d.artifacts === 'file-changed') checkDisk();
});
window.__artifactsForwardWheel = true;     // the viewer pans / zooms this view

/* ---------------------------------------------------------------- start */
try { load(CFG.text); }
catch (e) { document.body.innerHTML = `<pre style="color:#b42300;padding:24px">Could not open this diagram: ${String(e.message || e).replace(/</g, '&lt;')}</pre>`; window.__artifactsSize = { w: 700, h: 200 }; }
addEventListener('beforeunload', () => { if (dirty) save(); });
