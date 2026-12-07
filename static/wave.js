/* WaveDrom editor view: render the .wave.json on top, edit its source underneath, autosave to the file.
   The source is parsed with a small JSON5-style parser (unquoted keys, single quotes, comments, trailing commas),
   never eval'd: a .wave.json may come from a paste or another agent. */
'use strict';
const CFG = window.ARTIFACTS_CONFIG;
const $ = s => document.querySelector(s);
const src = $('#src'), gutter = $('#gutter'), wave = $('#wave'), statusEl = $('#status');
let saved = CFG.text;        // what the file holds (as far as we know)
let base = CFG.text;         // what we loaded from disk: Revert goes back here
let pending = null, saveTimer = null, renderTimer = null, errLine = 0;

/* ---------------------------------------------------------------- relaxed JSON parser */
function parseRelaxed(text) {
  let i = 0;
  const err = msg => { const line = text.slice(0, i).split('\n').length; const e = new Error(`line ${line}: ${msg}`); e.line = line; throw e; };
  const ws = () => {
    for (;;) {
      while (i < text.length && /\s/.test(text[i])) i++;
      if (text.startsWith('//', i)) { while (i < text.length && text[i] !== '\n') i++; continue; }
      if (text.startsWith('/*', i)) { const j = text.indexOf('*/', i + 2); if (j < 0) err('unclosed comment'); i = j + 2; continue; }
      return;
    }
  };
  const str = () => {
    const q = text[i++]; let out = '';
    while (i < text.length && text[i] !== q) {
      if (text[i] === '\n') err('newline in string');
      if (text[i] === '\\') {
        const c = text[++i];
        if (c === 'u') { out += String.fromCharCode(parseInt(text.slice(i + 1, i + 5), 16)); i += 5; continue; }
        out += { n: '\n', t: '\t', r: '\r', b: '\b', f: '\f' }[c] ?? c; i++; continue;
      }
      out += text[i++];
    }
    if (text[i] !== q) err('unclosed string');
    i++; return out;
  };
  const value = () => {
    ws();
    const c = text[i];
    if (c === '{') {
      i++; const o = {};
      for (;;) {
        ws(); if (text[i] === '}') { i++; return o; }
        let k;
        if (text[i] === '"' || text[i] === "'") k = str();
        else { const m = /^[A-Za-z_$][\w$]*/.exec(text.slice(i)); if (!m) err(`expected a key, found ${JSON.stringify(text[i] ?? 'end')}`); k = m[0]; i += k.length; }
        ws(); if (text[i] !== ':') err(`expected ':' after ${k}`); i++;
        o[k] = value(); ws();
        if (text[i] === ',') { i++; continue; }
        if (text[i] === '}') { i++; return o; }
        err(`expected ',' or '}', found ${JSON.stringify(text[i] ?? 'end')}`);
      }
    }
    if (c === '[') {
      i++; const a = [];
      for (;;) {
        ws(); if (text[i] === ']') { i++; return a; }
        a.push(value()); ws();
        if (text[i] === ',') { i++; continue; }
        if (text[i] === ']') { i++; return a; }
        err(`expected ',' or ']', found ${JSON.stringify(text[i] ?? 'end')}`);
      }
    }
    if (c === '"' || c === "'") return str();
    const m = /^(?:[-+]?(?:0x[0-9a-fA-F]+|\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+)|true|false|null)/.exec(text.slice(i));
    if (!m) err(`unexpected ${JSON.stringify(c ?? 'end of text')}`);
    i += m[0].length;
    return m[0] === 'true' ? true : m[0] === 'false' ? false : m[0] === 'null' ? null : Number(m[0]);
  };
  const v = value(); ws();
  if (i < text.length) err('unexpected text after the end');
  return v;
}

/* ---------------------------------------------------------------- render */
function render() {
  let obj;
  try { obj = parseRelaxed(src.value); errLine = 0; }
  catch (e) { errLine = e.line || 0; setGutter(); setStatus(e.message, 'err'); return false; }
  setGutter();
  const holder = document.createElement('div');
  holder.id = 'WaveDrom_Display_0';
  try {
    wave.replaceChildren(holder);
    WaveDrom.RenderWaveForm(0, obj, 'WaveDrom_Display_');
    const svg = holder.querySelector('svg');
    if (!svg) throw new Error('WaveDrom produced no drawing (is there a "signal" list?)');
    sizeSvg();
  } catch (e) {
    wave.innerHTML = '';
    const d = document.createElement('div'); d.className = 'error'; d.textContent = 'WaveDrom: ' + (e.message || e);
    wave.appendChild(d);
    return false;
  }
  return true;
}
function sizeSvg() {
  const svg = wave.querySelector('svg');
  if (!svg) return;
  const w0 = +svg.getAttribute('width') || svg.getBBox().width, z = $('#zoom').value;
  const avail = wave.clientWidth - 40;
  const w = z === 'fit' ? Math.min(avail, w0 * 2.5) : w0 * +z;
  svg.style.width = Math.round(w) + 'px';
}

function setGutter() {
  const n = src.value.split('\n').length;
  gutter.innerHTML = Array.from({ length: n }, (_, k) => k + 1 === errLine ? `<span class="bad">${k + 1}</span>` : String(k + 1)).join('\n');
  src.style.height = 'auto'; src.style.height = src.scrollHeight + 'px';
}
function setStatus(msg, cls = '') { statusEl.textContent = msg; statusEl.className = 'status ' + cls; }
function refreshButtons() {
  $('#save').disabled = src.value === saved;
  $('#revert').disabled = src.value === base;
}

/* ---------------------------------------------------------------- save / load */
async function save() {
  clearTimeout(saveTimer);
  const text = src.value;
  if (text === saved) return;
  try { parseRelaxed(text); } catch (e) { setStatus('not saved: ' + e.message, 'err'); return; }
  setStatus('saving…');
  try {
    if (CFG.readonly) return;
    const r = await fetch(`/api/artifacts/${CFG.artifact}/file?path=${encodeURIComponent(CFG.view)}`, {
      method: 'PUT', headers: { 'X-Artifacts': '1', 'Content-Type': 'application/json' }, body: JSON.stringify({ text }) });
    if (!r.ok) throw new Error((await r.json()).error || r.statusText);
    saved = text;
    setStatus('saved ' + new Date().toLocaleTimeString(), 'ok');
  } catch (e) { setStatus('save failed: ' + e.message, 'err'); }
  refreshButtons();
}
function load(text) {
  src.value = text; saved = text; base = text;
  $('#banner').hidden = true; pending = null;
  render(); refreshButtons();
}

src.addEventListener('input', () => {
  refreshButtons(); setGutter();
  clearTimeout(renderTimer); renderTimer = setTimeout(() => {
    if (render()) {
      setStatus('unsaved', 'dirty');
      clearTimeout(saveTimer); saveTimer = setTimeout(save, 1200);    // autosave once it parses
    }
  }, 150);
});
src.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(); return; }
  if (e.key === 'Tab' && !e.ctrlKey && !e.altKey) {
    e.preventDefault();
    document.execCommand('insertText', false, '  ');
  }
});
document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(); }
});
$('#save').onclick = save;
$('#revert').onclick = () => { src.value = base; render(); refreshButtons(); save(); };
$('#zoom').onchange = () => { localStorage.setItem('artifacts.waveZoom', $('#zoom').value); sizeSvg(); };
addEventListener('resize', sizeSvg);

// the viewer tells us when the file changed on disk (an agent edit, or our own save coming back)
async function checkDisk() {
  const text = await (await fetch(`${CFG.base || ''}/a/${CFG.artifact}/${CFG.view}?t=${Date.now()}`)).text();
  if (text === saved) return;
  if (src.value === saved) { load(text); setStatus('updated from disk', 'ok'); return; }
  pending = text; $('#banner').hidden = false;
}
addEventListener('message', e => { if (e.source === parent && e.data?.artifacts === 'file-changed') checkDisk(); });
$('#take-disk').onclick = () => { if (pending !== null) load(pending); };
$('#keep-mine').onclick = () => { saved = pending ?? saved; base = saved; pending = null; $('#banner').hidden = true; refreshButtons(); save(); };

/* ---------------------------------------------------------------- start */
$('#title').textContent = CFG.view.split('/').pop();
const z = CFG.shot ? CFG.zoom : CFG.init?.zoom || localStorage.getItem('artifacts.waveZoom');
if (CFG.readonly) {      // viewer link: the source is shown, not editable
  src.readOnly = true; $('#save').hidden = $('#revert').hidden = true;
  document.querySelector('.code-head span').textContent = 'read-only';
}
const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const G = CFG.generated;
if (G && !CFG.shot) {    // made by trace2wave from a model run: show where it came from and whether it still matches
  const g = $('#gen'), p = Object.entries(G.params || {}).map(([k, v]) => `${k}=${v}`).join(' ');
  const how = `<code>${esc(`artifacts wave ${CFG.artifact} ${G.view}${p ? ' ' + Object.entries(G.params).map(([k, v]) => `-p ${k}=${v}`).join(' ') : ''} --from ${G.cycles[0]} --to ${G.cycles[1]}`)}</code>`;
  g.className = G.status; g.hidden = false;
  g.innerHTML = G.status === 'ok' ? `Generated from <b>${esc(G.model)}</b> (${esc(G.view)}) cycles ${G.cycles[0]}–${G.cycles[1] - 1} by ${G.generator}; matches the current model. Read-only: regenerate rather than edit.`
    : G.status === 'stale' ? `<b>Stale:</b> the model (${esc(G.view)}) changed since this was generated. Regenerate: ${how}`
    : `<b>Hand-edited:</b> this no longer matches what the model produced. Regenerate: ${how}`;
  src.readOnly = true; $('#save').hidden = $('#revert').hidden = true;
}
if (z) $('#zoom').value = z;
const reportState = () => { window.__artifactsState = { zoom: $('#zoom').value }; };
reportState(); $('#zoom').addEventListener('change', reportState);
load(CFG.text);
if (!CFG.shot) setStatus('');
