/* artifacts viewer: HTML / draw.io / model / WaveDrom views + per-tab drawing layer + paste + handwriting->LaTeX. */
'use strict';

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
// viewer links (/v/<token>/) load this app in read-only mode for one artifact; every URL is under that prefix
const MODE = window.ARTIFACTS_MODE || { mode: 'edit' };
const VIEW = MODE.mode === 'view', BASE = MODE.base || '';
const U = url => url.startsWith('/') ? BASE + url : url;
const api = async (method, url, body) => {
  url = U(url);
  const headers = { 'X-Artifacts': '1' };
  if (body) headers['Content-Type'] = 'application/json';
  const r = await fetch(url, { method, headers, body: body ? JSON.stringify(body) : undefined });
  const j = r.headers.get('content-type')?.includes('json') ? await r.json() : await r.text();
  if (!r.ok) throw new Error(j.error || j || r.statusText);
  return j;
};
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

const COLORS = ['#e11d48', '#2563eb', '#16a34a', '#f59e0b', '#9333ea', '#111827', '#ffffff'];
const FRAME_KINDS = new Set(['html', 'drawio', 'sim', 'wavedrom']);
// page views fill the main area like a web page and scroll natively; the drawing is an overlay on top of them
const PAGE_KINDS = new Set(['html', 'sim', 'wavedrom']);
const isPage = () => PAGE_KINDS.has(S.viewInfo?.kind);
const pageW = () => Math.max(320, viewport.clientWidth);
// board views (draw.io) are an endless white canvas like draw.io itself: pan / zoom, no margin, and the editor
// surface always covers the visible area so you can drop shapes anywhere
const isBoard = () => S.viewInfo?.kind === 'drawio';
const CHUNK = 400;
function coverBoard() {
  if (!isBoard() || stage.hidden) return;
  const need = (v, t, c) => Math.max(c, Math.ceil(Math.ceil((v - t) / S.scale) / CHUNK) * CHUNK);
  const w = need(viewport.clientWidth, S.tx, S.cw || 0), h = need(viewport.clientHeight, S.ty, S.ch || 0);
  if (w > S.w || h > S.h) { S.w = Math.max(S.w, w); S.h = Math.max(S.h, h); layoutStage(); }
}
const DOC_W = 1200;      // layout width for markdown / latex
const FRAME_W = 1280;    // default width for html / model views

const S = {
  artifacts: [], projects: [], project: localStorage.getItem('artifacts.project') || '', art: null, view: null, viewInfo: null, tab: '', viewState: null,
  w: 1600, h: 1000, M: 240, scale: 1, tx: 0, ty: 0, R: 2,
  tool: 'cursor', color: COLORS[0], width: 3,
  strokes: [], undo: [], redo: [], selected: null,
  baseImage: null, dirty: false, saveTimer: null, version: null, lastPayload: null,
  seen: JSON.parse(localStorage.getItem('artifacts.seen') || '{}'),
  penSeen: false, sketchVisible: true, config: {}, frame: null, drawio: null, tokenIds: {},
};

const cvC = $('#cv-committed'), cvL = $('#cv-live');
const ctxC = cvC.getContext('2d'), ctxL = cvL.getContext('2d');
const viewport = $('#viewport'), stage = $('#stage');
const setStatus = (msg, err = false) => { const el = $('#status'); el.textContent = msg; el.classList.toggle('err', err); };
const layerKey = (view, tab) => {
  const t = String(tab || '').replace(/[^A-Za-z0-9_.-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60);
  return view.replaceAll('/', '__') + (t ? '#' + t : '');
};

/* ------------------------------------------------------------------ browser: projects > artifacts */
const KIND_LABEL = { html: 'page', sim: 'model', wavedrom: 'wave', drawio: 'diagram', image: 'image', svg: 'svg', markdown: 'notes', latex: 'tex' };
const isFresh = a => S.seen[a.id] && a.mtime > S.seen[a.id] + 1 && a.id !== S.art?.meta.id;
const shortName = n => n.replace(/^pastes\//, '').replace(/\.(sim\.py|wave\.json|drawio\.svg|drawio\.xml|[a-z0-9]+)$/i, '');
const ago = t => {
  const d = Date.now() / 1000 - t;
  if (d < 60) return 'just now'; if (d < 3600) return Math.floor(d / 60) + ' min ago';
  if (d < 86400) return Math.floor(d / 3600) + ' h ago';
  return new Date(t * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
};
const readmeLine = t => (t || '').split('\n').map(l => l.replace(/^#+\s*/, '').trim()).find(l => l) || '';
function setProject(name) {
  S.project = name;
  if (!name.startsWith('*')) S.realProject = name;
  localStorage.setItem('artifacts.project', name);
}
async function loadIndex(force = false) {
  const [projects, artifacts] = await Promise.all([api('GET', '/api/projects'), api('GET', '/api/artifacts')]);
  const sig = JSON.stringify([projects, artifacts]);
  S.indexStale = false;
  if (!force && sig === S.indexSig) return;           // nothing changed: keep the DOM (hover, menus, scroll)
  S.indexSig = sig;
  [S.projects, S.artifacts] = [projects, artifacts];
  if (!S.project.startsWith('*') && !S.projects.some(p => p.name === S.project)) setProject(S.projects[0]?.name || 'scratch');
  $('#art-project').innerHTML = S.projects.map(p => `<option value="${esc(p.name)}">${esc(p.title)}</option>`).join('');
  if (S.art) $('#art-project').value = S.art.meta.project;
  if (!$('#home').hidden) renderHome();
}
/* smart lists sit above the projects in the sidebar */
const SMART = {
  '*all': { title: 'All artifacts', icon: '▦', test: () => true },
  '*pinned': { title: 'Pinned', icon: '★', test: a => a.pinned },
  '*recent': { title: 'Recent', icon: '◷', test: a => Date.now() / 1000 - a.mtime < 7 * 86400 },
  '*archived': { title: 'Archived', icon: '⌫', test: a => a.archived },
};
const isSmart = n => n in SMART;
const realProject = () => isSmart(S.project) ? (S.realProject || S.projects[0]?.name || 'scratch') : S.project;
const SORTS = {
  updated: ['Last updated', (a, b) => b.mtime - a.mtime],
  created: ['Created', (a, b) => String(b.created || '').localeCompare(String(a.created || ''))],
  title: ['Title A–Z', (a, b) => a.title.localeCompare(b.title, undefined, { numeric: true, sensitivity: 'base' })],
  pages: ['Most pages', (a, b) => (b.views?.length || 0) - (a.views?.length || 0)],
};
S.sort = localStorage.getItem('artifacts.sort') || 'updated';
S.layout = localStorage.getItem('artifacts.layout') || 'grid';
S.kinds = new Set(); S.tags = new Set();

/* search: plain words match anywhere (title, description, README, page names, notes); plus
   tag:x  kind:model|page|wave|diagram|notes|image  is:pinned|archived|fresh  project:x */
const freeWords = words => words.filter(w => !/^[a-z]+:/.test(w)).join(' ');
let searchTimer = null;
function fetchHits() {                 // full-text search (README, notes, view names) runs on the server
  clearTimeout(searchTimer);
  const q = freeWords((S.query || '').toLowerCase().split(/\s+/).filter(Boolean));
  if (!q) { S.hits = null; return; }
  if (S.hits?.q === q) return;
  searchTimer = setTimeout(async () => {
    try {
      const ids = await api('GET', '/api/search?q=' + encodeURIComponent(q));
      if (freeWords((S.query || '').toLowerCase().split(/\s+/).filter(Boolean)) !== q) return;   // typed on meanwhile
      S.hits = { q, ids: new Set(ids) }; renderHome();
    } catch { /* keep the local match */ }
  }, 150);
}
function matches(a, words) {
  for (const w of words) {
    const c = w.indexOf(':');
    const [k, v] = c > 0 ? [w.slice(0, c), w.slice(c + 1)] : ['', w];
    if (!v) continue;
    if (k === 'tag') { if (!(a.tags || []).some(t => t.includes(v))) return false; }
    else if (k === 'kind') { if (!(a.views || []).some(x => x.kind === v || (KIND_LABEL[x.kind] || '').startsWith(v))) return false; }
    else if (k === 'is') { if (!({ pinned: a.pinned, archived: a.archived, fresh: isFresh(a) })[v]) return false; }
    else if (k === 'project') { if (!a.project.includes(v)) return false; }
    else if (S.hits?.q === freeWords(words)) { if (!S.hits.ids.has(a.id)) return false; }
    else if (![a.title, a.description, a.id, ...(a.tags || [])].join(' ').toLowerCase().includes(w)) return false;
  }
  return true;
}

function renderHome() {
  const live = S.artifacts.filter(a => !a.archived);
  const smartUl = $('#smart-list');
  smartUl.innerHTML = '';
  for (const [key, sm] of Object.entries(SMART)) {
    const n = (key === '*archived' ? S.artifacts : live).filter(sm.test).length;
    if (key === '*archived' && !n) continue;
    const li = document.createElement('li');
    li.className = key === S.project && !S.query ? 'sel' : '';
    li.innerHTML = `<span class="ico">${sm.icon}</span><span class="name">${esc(sm.title)}</span><span class="sub">${n}</span>`;
    li.onclick = () => { S.query = ''; $('#search').value = ''; goHome(key); };
    smartUl.appendChild(li);
  }
  const ul = $('#project-list');
  ul.innerHTML = '';
  for (const p of S.projects) {
    const li = document.createElement('li');
    const fresh = S.artifacts.some(a => a.project === p.name && isFresh(a));
    const n = live.filter(a => a.project === p.name).length;
    li.className = (p.name === S.project && !S.query ? 'sel' : '') + (fresh ? ' fresh' : '');
    li.innerHTML = `<span class="ico">${p.linked ? '↗' : '▢'}</span><span class="name">${esc(p.title)}</span><span class="sub">${n}</span>`;
    li.title = (p.linked ? 'stored in ' : '') + (p.dir || '') + '\ndouble-click to rename';
    li.onclick = () => { S.query = ''; $('#search').value = ''; goHome(p.name); };
    const rename = async () => {
      const title = prompt('Rename project (display title):', p.title);
      if (!title) return;
      await api('PATCH', `/api/projects/${encodeURIComponent(p.name)}`, { title }); loadIndex();
    };
    li.ondblclick = rename;
    li.oncontextmenu = e => {
      e.preventDefault(); e.stopPropagation();
      if (VIEW) return;
      showMenu(e.clientX, e.clientY, [['Open', () => goHome(p.name)], ['Rename…', rename], 'hr',
        [p.linked ? 'Delete project (unlinks; repo files stay)' : 'Delete project', () => deleteProject(p), 'danger']]);
    };
    // drop an artifact card here to move it
    li.ondragover = e => { if (S.dragId) { e.preventDefault(); li.classList.add('drop'); } };
    li.ondragleave = () => li.classList.remove('drop');
    li.ondrop = async e => {
      e.preventDefault(); li.classList.remove('drop');
      const id = S.dragId; S.dragId = null;
      if (!id) return;
      try { await api('PATCH', `/api/artifacts/${id}`, { project: p.name }); await loadIndex(); toast(`Moved to ${p.title}`); }
      catch (err) { toast(err.message, true); }
    };
    ul.appendChild(li);
  }
  renderTrash();

  const q = (S.query || '').toLowerCase();
  const words = q.split(/\s+/).filter(Boolean);
  const smart = SMART[S.project];
  const proj = S.projects.find(p => p.name === S.project);
  let scope;
  if (q) scope = S.artifacts.filter(a => (words.includes('is:archived') || !a.archived) && matches(a, words));
  else if (smart) scope = (S.project === '*archived' ? S.artifacts : live).filter(smart.test);
  else scope = live.filter(a => a.project === S.project);

  // filter chips: the page kinds and tags present in this scope
  const kindCount = {}, tagCount = {};
  for (const a of scope) {
    for (const k of new Set((a.views || []).map(v => v.kind))) kindCount[k] = (kindCount[k] || 0) + 1;
    for (const t of a.tags || []) tagCount[t] = (tagCount[t] || 0) + 1;
  }
  for (const k of [...S.kinds]) if (!kindCount[k]) S.kinds.delete(k);
  for (const t of [...S.tags]) if (!tagCount[t]) S.tags.delete(t);
  const chip = (cls, key, label, n, on) => `<button class="fchip ${cls}${on ? ' on' : ''}" data-key="${esc(key)}"><i></i>${esc(label)}<span>${n}</span></button>`;
  $('#filters').innerHTML =
    Object.entries(kindCount).sort((a, b) => b[1] - a[1]).map(([k, n]) => chip(`k-${k} kind`, k, KIND_LABEL[k] || k, n, S.kinds.has(k))).join('') +
    (Object.keys(tagCount).length ? '<span class="fsep"></span>' : '') +
    Object.entries(tagCount).sort((a, b) => b[1] - a[1]).slice(0, 14).map(([t, n]) => chip('tag', t, '#' + t, n, S.tags.has(t))).join('');
  $$('#filters .fchip').forEach(b => b.onclick = () => {
    const set = b.classList.contains('tag') ? S.tags : S.kinds;
    set.has(b.dataset.key) ? set.delete(b.dataset.key) : set.add(b.dataset.key);
    renderHome();
  });

  let list = scope.filter(a => [...S.kinds].every(k => (a.views || []).some(v => v.kind === k)) &&
                               [...S.tags].every(t => (a.tags || []).includes(t)));
  list = [...list].sort(SORTS[S.sort]?.[1] || SORTS.updated[1]);
  if (S.sort === 'updated' || S.sort === 'created') list.sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0));   // pinned first (stable)

  const plural = n => `${n} artifact${n === 1 ? '' : 's'}`;
  const filtered = list.length !== scope.length ? ` · ${list.length} shown` : '';
  $('#proj-title').textContent = q ? 'Search' : (smart?.title || proj?.title || S.project);
  $('#proj-meta').textContent = q ? `${scope.length} match${scope.length === 1 ? '' : 'es'} for “${S.query}” across all projects${filtered}`
    : smart ? plural(scope.length) + filtered
    : [plural(scope.length) + filtered, proj?.description, proj?.repo && 'repo ' + proj.repo].filter(Boolean).join(' · ');
  $('#btn-new').hidden = !!q || S.project === '*archived';
  $('#sort').value = S.sort;
  $$('#layout button').forEach(b => b.classList.toggle('on', b.dataset.layout === S.layout));

  const grid = $('#art-grid');
  const scopeKey = [S.project, q, S.layout, S.sort, [...S.kinds], [...S.tags]].join('|');
  grid.className = 'layout-' + S.layout + (scopeKey === S.lastScopeKey ? ' static' : '');
  S.lastScopeKey = scopeKey;
  grid.innerHTML = list.length ? '' : `<div class="empty-grid">${q || S.kinds.size || S.tags.size ? 'Nothing matches.' :
    smart ? 'Nothing here yet.' : 'No artifacts in this project yet. Click <b>New artifact</b>, paste a screenshot, or ask an agent (<code>artifacts new</code> from the project repo).'}</div>`;
  const showProj = q || smart;
  list.forEach((a, idx) => {
    const card = document.createElement('div');
    card.className = 'card' + (isFresh(a) ? ' fresh' : '') + (a.pinned ? ' pinned' : '') + (a.archived ? ' archived' : '');
    card.style.setProperty('--i', Math.min(idx, 16));
    card.draggable = true;
    const counts = {};
    for (const v of a.views || []) counts[v.kind] = (counts[v.kind] || 0) + 1;
    const chips = Object.entries(counts).map(([k, n]) => `<span class="chip k-${k}">${n > 1 ? n + ' ' : ''}${KIND_LABEL[k] || k}</span>`).join('');
    const tags = (a.tags || []).slice(0, 4).map(t => `<span class="tagchip">#${esc(t)}</span>`).join('');
    const mainKind = a.views?.[0]?.kind;
    const thumb = a.thumb
      ? `<div class="thumb"><img loading="lazy" src="/a/${a.id}/${a.thumb.split('/').map(encodeURIComponent).join('/')}?t=${Math.floor(a.mtime)}" alt=""></div>`
      : `<div class="thumb none"><div><b class="k-${mainKind}" style="color:var(--k)">${esc(KIND_LABEL[mainKind] || 'empty')}</b>${a.views?.length ? esc(shortName(a.views[0].name)) : 'no views yet'}</div></div>`;
    const desc = a.description || a.readme_line || '';
    card.innerHTML = `${thumb}<button class="pin" title="${a.pinned ? 'Unpin' : 'Pin'}">${a.pinned ? '★' : '☆'}</button><div class="body">
      <div class="title">${esc(a.title)}</div>
      ${desc ? `<div class="desc">${esc(desc)}</div>` : ''}
      <div class="meta">${showProj ? `<span class="proj">${esc(S.projects.find(p => p.name === a.project)?.title || a.project)}</span>` : ''}${chips}${tags}<span class="when">${ago(a.mtime)}</span></div></div>`;
    card.title = a.id + '\nright-click for more';
    card.onclick = () => { location.hash = '#' + a.id; };
    card.querySelector('.pin').onclick = e => { e.stopPropagation(); setFlag(a, 'pinned', !a.pinned); };
    card.oncontextmenu = e => { e.preventDefault(); e.stopPropagation(); cardMenu(a, e.clientX, e.clientY); };
    card.ondragstart = e => { S.dragId = a.id; card.classList.add('dragging'); e.dataTransfer.setData('text/plain', a.id); };
    card.ondragend = () => { card.classList.remove('dragging'); S.dragId = null; };
    grid.appendChild(card);
  });
}

async function setFlag(a, k, v) {
  try {
    await api('PATCH', `/api/artifacts/${a.id}`, { [k]: v });
    a[k] = v; renderHome();
    toast(k === 'pinned' ? (v ? 'Pinned' : 'Unpinned') : (v ? 'Archived: it is under Archived in the sidebar' : 'Restored'));
  } catch (e) { toast(e.message, true); }
}
async function editTags(a) {
  const t = prompt('Tags (space or comma separated):', (a.tags || []).join(' '));
  if (t === null) return;
  await api('PATCH', `/api/artifacts/${a.id}`, { tags: t.split(/[\s,]+/).filter(Boolean) });
  await loadIndex();
}
function cardMenu(a, x, y) {
  const m = $('#ctxmenu');
  const projects = S.projects.filter(p => p.name !== a.project);
  m.innerHTML = `
    <button data-act="open">Open</button>
    <button data-act="pin">${a.pinned ? 'Unpin' : 'Pin to top'}</button>
    <button data-act="rename">Rename…</button>
    <button data-act="tags">Edit tags…</button>
    ${projects.length ? `<hr><div class="sub-h">Move to</div>${projects.map(p => `<button data-act="move" data-p="${esc(p.name)}">${esc(p.title)}</button>`).join('')}` : ''}
    <hr><button data-act="viewer">Copy viewer link</button>
    <button data-act="archive">${a.archived ? 'Restore from archive' : 'Archive'}</button>
    <button data-act="delete" class="danger">Delete</button>`;
  m.hidden = false;
  const r = m.getBoundingClientRect();
  m.style.left = Math.max(8, Math.min(x, innerWidth - r.width - 8)) + 'px';
  m.style.top = Math.max(8, Math.min(y, innerHeight - r.height - 8)) + 'px';
  m.classList.remove('in'); void m.offsetWidth; m.classList.add('in');
  m.onclick = async e => {
    const b = e.target.closest('button'); if (!b) return;
    m.hidden = true;
    const act = b.dataset.act;
    try {
      if (act === 'open') location.hash = '#' + a.id;
      if (act === 'pin') setFlag(a, 'pinned', !a.pinned);
      if (act === 'archive') setFlag(a, 'archived', !a.archived);
      if (act === 'delete') await deleteArtifact(a);
      if (act === 'tags') editTags(a);
      if (act === 'rename') {
        const title = prompt('Title:', a.title);
        if (title) { await api('PATCH', `/api/artifacts/${a.id}`, { title }); await loadIndex(); }
      }
      if (act === 'move') { await api('PATCH', `/api/artifacts/${a.id}`, { project: b.dataset.p }); await loadIndex(); toast('Moved'); }
      if (act === 'viewer') {
        const l = await api('GET', `/api/artifacts/${a.id}/links`);
        await navigator.clipboard.writeText(l.viewer); toast('Viewer link copied');
      }
    } catch (err) { toast(err.message, true); }
  };
}
addEventListener('click', () => { $('#ctxmenu').hidden = true; });
addEventListener('scroll', () => { $('#ctxmenu').hidden = true; }, true);
$('#sort').innerHTML = Object.entries(SORTS).map(([k, [l]]) => `<option value="${k}">${l}</option>`).join('');
$('#sort').onchange = e => { S.sort = e.target.value; localStorage.setItem('artifacts.sort', S.sort); renderHome(); };
$$('#layout button').forEach(b => b.onclick = () => { S.layout = b.dataset.layout; localStorage.setItem('artifacts.layout', S.layout); renderHome(); });

/* toast with a button (Undo); stays a little longer */
function toastAction(msg, label, fn, ms = 8000) {
  const t = document.createElement('div');
  t.className = 'toast act'; t.innerHTML = `<span>${esc(msg)}</span><button>${esc(label)}</button>`;
  $('#toasts').appendChild(t);
  const close = () => { t.classList.add('out'); setTimeout(() => t.remove(), 220); };
  t.querySelector('button').onclick = async () => { close(); try { await fn(); } catch (e) { toast(e.message, true); } };
  setTimeout(close, ms);
}
/* the right-click menu: items = [[label, fn, cls?] | 'hr' | ['#heading']] */
function showMenu(x, y, items) {
  const m = $('#ctxmenu');
  m.innerHTML = items.map((it, i) => it === 'hr' ? '<hr>' : it[0].startsWith('#') ? `<div class="sub-h">${esc(it[0].slice(1))}</div>`
    : `<button data-i="${i}" class="${it[2] || ''}">${esc(it[0])}</button>`).join('');
  m.hidden = false;
  const r = m.getBoundingClientRect();
  m.style.left = Math.max(8, Math.min(x, innerWidth - r.width - 8)) + 'px';
  m.style.top = Math.max(8, Math.min(y, innerHeight - r.height - 8)) + 'px';
  m.classList.remove('in'); void m.offsetWidth; m.classList.add('in');
  m.onclick = async e => {
    const b = e.target.closest('button[data-i]'); if (!b) return;
    m.hidden = true;
    try { await items[+b.dataset.i][1](); } catch (err) { toast(err.message, true); }
  };
}
/* delete = move to workspace/.trash; Undo (or the Trash list in the sidebar) restores */
async function restoreTrash(entry, what) {
  await api('POST', `/api/trash/${encodeURIComponent(entry)}/restore`);
  await loadIndex();
  if (S.art && !$('#viewer').hidden) await refreshArtifact();
  toast(`Restored ${what}`);
}
async function deleteArtifact(a) {
  if (S.art?.meta.id === a.id) await flushSave();
  const r = await api('DELETE', `/api/artifacts/${a.id}`);
  if (S.art?.meta.id === a.id) await goHome(a.project);
  await loadIndex();
  toastAction(`Deleted “${a.title}”`, 'Undo', () => restoreTrash(r.trash, `“${a.title}”`));
}
async function deleteProject(p) {
  const r = await api('DELETE', `/api/projects/${encodeURIComponent(p.name)}`);
  if (S.project === p.name) setProject('*all');
  await loadIndex();
  const n = p.count ? ` and its ${p.count} artifact${p.count === 1 ? '' : 's'}` : '';
  toastAction(`Deleted project “${p.title}”${n}`, 'Undo', () => restoreTrash(r.trash, `project “${p.title}”`));
}
async function deleteView(name) {
  const id = S.art.meta.id;
  await flushSave();                       // a pending ink save must not recreate the layer after the delete
  const r = await api('DELETE', `/api/artifacts/${id}/views?view=${encodeURIComponent(name)}`);
  await refreshArtifact();
  if (S.view === name) { if (S.art.views.length) await openView(S.art.views[0].name); else { S.view = null; renderViewList(); showEmpty(); updateFooter(); } }
  toastAction(`Deleted ${shortName(name)}`, 'Undo', () => restoreTrash(r.trash, shortName(name)));
}
async function renderTrash() {
  const ul = $('#trash-list');
  let items = [];
  try { items = VIEW ? [] : await api('GET', '/api/trash'); } catch { /* older server */ }
  ul.innerHTML = '';
  if (!items.length) return;
  const li = document.createElement('li');
  li.innerHTML = `<span class="ico">🗑</span><span class="name">Trash</span><span class="sub">${items.length}</span>`;
  li.onclick = e => {
    e.stopPropagation();
    const r = li.getBoundingClientRect();
    const label = it => it.kind === 'artifact' ? (it.title || it.name) : it.kind === 'project' ? `project ${it.name}` : `${shortName(it.name)} (${it.artifact})`;
    showMenu(r.right + 6, r.top, [['#Restore'], ...items.slice(0, 25).map(it => [`${label(it)} · ${ago(Date.parse(it.deleted) / 1000)}`,
      () => restoreTrash(it.entry, label(it))])]);
  };
  ul.appendChild(li);
}

function toast(msg, err = false) {
  const t = document.createElement('div');
  t.className = 'toast' + (err ? ' err' : ''); t.textContent = msg;
  $('#toasts').appendChild(t);
  setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 220); }, 2200);
}
$('#search').addEventListener('input', e => { S.query = e.target.value.trim(); fetchHits(); renderHome(); });
$('#search').placeholder = 'Search everything…  try tag:axi  kind:model  is:pinned';
addEventListener('keydown', e => {      // "/" focuses search on the browser screen
  if (e.key === '/' && !$('#home').hidden && !e.target.closest('input,textarea,select')) { e.preventDefault(); $('#search').focus(); }
  if (e.key === 'Escape' && e.target === $('#search')) { $('#search').value = ''; S.query = ''; renderHome(); $('#search').blur(); }
});
$('#btn-new-project').onclick = async () => {
  const title = prompt('New project name:');
  if (!title) return;
  try {
    const p = await api('POST', '/api/projects', { title });
    await loadIndex(); goHome(p.name);
  } catch (e) { alert(e.message); }
};
$('#art-project').onchange = async e => {
  const to = e.target.value;
  if (!S.art || to === S.art.meta.project) return;
  try {
    await api('PATCH', `/api/artifacts/${S.art.meta.id}`, { project: to });
    setProject(to);
    await openArtifact(S.art.meta.id, S.view, S.tab);
    setStatus(`moved to ${to}`);
  } catch (err) { setStatus(err.message, true); e.target.value = S.art.meta.project; }
};

/* ------------------------------------------------------------------ screens */
async function closeViewer() {
  await flushSave();
  S.art = null; S.view = null; S.viewInfo = null; S.frame = null;
  $('#viewlayer').innerHTML = ''; stage.hidden = true;     // stops pages and models
}
async function goHome(project) {
  if (project) setProject(project);
  history.replaceState(null, '', '/#~' + encodeURIComponent(S.project));
  await showHome();
}
async function showHome() {
  if (S.art) await closeViewer();
  $('#viewer').hidden = true; $('#home').hidden = false;
  document.title = 'artifacts';
  if (S.indexStale) await loadIndex(true); else renderHome();
}
$('#btn-back').onclick = () => goHome(S.art?.meta.project);
$('#crumb-proj').onclick = e => { e.preventDefault(); goHome(S.art?.meta.project); };
$('#btn-new').onclick = async () => {
  const title = prompt('Title for the new artifact (starts with a blank drawing page):', 'Sketch ' + new Date().toLocaleString());
  if (!title) return;
  const p = await api('POST', '/api/artifacts', { title, blank: true, project: realProject() });
  location.hash = '#' + p.meta.id;
};

/* ------------------------------------------------------------------ viewer */
function markSeen(id) { S.seen[id] = Date.now() / 1000; localStorage.setItem('artifacts.seen', JSON.stringify(S.seen)); }

async function openArtifact(id, view, tab) {
  await flushSave();
  const p = await api('GET', `/api/artifacts/${id}`);
  S.art = p; S.lastPayload = JSON.stringify(p);
  setProject(p.meta.project);
  markSeen(id);
  $('#home').hidden = true; $('#viewer').hidden = false;
  document.title = p.meta.title + ' · artifacts';
  const proj = S.projects.find(x => x.name === p.meta.project);
  $('#crumb-proj').textContent = proj?.title || p.meta.project;
  $('#crumb-proj').href = '/#~' + encodeURIComponent(p.meta.project);
  S.tokenIds[p.token] = p.meta.id;
  $('#crumb-title').textContent = p.meta.title;
  $('#crumb-title').title = p.meta.description || p.meta.id;
  $('#art-project').value = p.meta.project;
  $('#comments').value = p.comments;
  $('#notes-dot').textContent = p.comments.trim() ? '•' : '';
  $('#art-title').value = p.meta.title || ''; $('#art-desc').value = p.meta.description || ''; $('#art-readme').value = p.readme || '';
  $('#art-dir').textContent = p.dir;
  togglePop(null);
  renderInk();
  const v = view && p.views.find(x => x.name === view) ? view : p.views[0]?.name;
  if (v) await openView(v, { tab }); else { S.view = null; renderViewList(); showEmpty(); updateFooter(); }
}

/* view tabs across the top; drawing layers in the side panel */
function renderViewList() {
  const bar = $('#view-tabs');
  bar.innerHTML = '';
  S.art.views.forEach((v, i) => {
    const b = document.createElement('button');
    b.className = `vtab k-${v.kind}` + (v.name === S.view ? ' sel' : '');
    b.setAttribute('role', 'tab');
    b.innerHTML = `<span class="kd"></span><span>${esc(shortName(v.name))}</span>${i === 0 && S.art.views.length > 1 ? '<span class="main">main</span>' : ''}${v.has_sketch ? '<span class="ink" title="has drawings"></span>' : ''}`;
    b.title = `${v.name} · ${KIND_LABEL[v.kind] || v.kind}\nclick: open · double-click: make main view · right-click: delete`;
    b.onclick = () => openView(v.name);
    b.ondblclick = VIEW ? null : async () => { await api('PATCH', `/api/artifacts/${S.art.meta.id}`, { main: v.name }); setStatus(`main view: ${v.name}`); refreshArtifact(); };
    b.oncontextmenu = VIEW ? null : e => {
      e.preventDefault(); e.stopPropagation();
      showMenu(e.clientX, e.clientY, [['Open', () => openView(v.name)],
        ['Make main view', async () => { await api('PATCH', `/api/artifacts/${S.art.meta.id}`, { main: v.name }); refreshArtifact(); }],
        'hr', ['Delete page', () => deleteView(v.name), 'danger']]);
    };
    bar.appendChild(b);
    if (v.name === S.view) requestAnimationFrame(() => b.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
  });
}

function showEmpty() {
  stage.hidden = true; $('#empty').hidden = false;
  viewport.classList.remove('page-mode');
}

/* ------------------------------------------------------------------ views */
async function openView(name, { tab = '', keepCamera = false } = {}) {
  await flushSave();
  S.view = name;
  S.viewInfo = S.art.views.find(v => v.name === name);
  S.tab = tab; S.viewState = null;
  setStatus('');
  $('#btn-drawio').hidden = S.viewInfo.kind !== 'drawio';
  $('#dtools').hidden = S.viewInfo.kind !== 'drawio';
  $('#texbar').hidden = !isDrawing();
  if (!isDrawing() && S.texMode) setTexMode(false);
  $('#texpane').hidden = !S.texMode; $('#tex-tools').hidden = !S.texMode; $('#rail').classList.toggle('rail-off', S.texMode);
  if (S.texMode) renderTex(); else if (isDrawing()) texStatusIdle();
  S.dtool = null; $$('#dtools button').forEach(b => b.classList.remove('active'));
  updateHash();
  $('#empty').hidden = true; stage.hidden = false;
  viewport.classList.toggle('page-mode', isPage());
  viewport.classList.toggle('board-mode', isBoard());
  $('#zoom-group').hidden = isPage();
  if (!keepCamera) viewport.scrollTop = 0;
  await renderViewContent();
  S.M = isPage() || isBoard() ? 0 : Math.round(Math.min(400, Math.max(160, 0.22 * Math.max(S.w, S.h))));
  layoutStage();
  await loadLayer();
  S.fitPending = !keepCamera && FRAME_KINDS.has(S.viewInfo.kind);   // refit once the page reports its size
  if (!keepCamera) fit();
  if (S.init && !S.init.done && S.init.view === name && !FRAME_KINDS.has(S.viewInfo.kind)) { S.init.done = true; applyInit(); }
  renderViewList();
}
function updateFooter() {
  const dir = S.art?.dir || '';
  $('#vfoot-dir').textContent = dir ? dir + '/' : '';
  $('#vfoot-view').textContent = S.view || '';
}
$('#vfoot').onclick = async () => {
  const path = $('#vfoot-dir').textContent + $('#vfoot-view').textContent;
  try { await navigator.clipboard.writeText(path); $('#vfoot-hint').textContent = 'copied'; }
  catch { $('#vfoot-hint').textContent = 'copy failed: select the text'; }
  setTimeout(() => { $('#vfoot-hint').textContent = 'click to copy'; }, 1500);
};
/* the address bar always holds exactly what you see: /e/<token>/?s=<state>#view/tab (editor) or the same with
   /v/ (viewer link). Swap e -> v to share it. */
function artPath(letter, origin = '') {
  if (!S.art) return '';
  const st = S.frameSized || !FRAME_KINDS.has(S.viewInfo?.kind) ? captureState() : (S.init?.st || {});
  const qs = Object.keys(st).length ? '?s=' + encodeURIComponent(JSON.stringify(st)) : '';
  const tok = VIEW ? BASE.split('/').pop() : S.art.token;
  return `${origin}/${letter}/${tok}/${qs}#${encodeURIComponent(S.view || '')}${S.tab ? '/' + encodeURIComponent(S.tab) : ''}`;
}
function updateHash() {
  updateFooter();
  if (!S.art || !S.view) return;
  const url = artPath(VIEW ? 'v' : 'e');
  if (url !== location.pathname + location.search + location.hash) history.replaceState(null, '', url);
}
setInterval(() => { if (S.art && !$('#viewer').hidden && (!S.init || S.init.done)) updateHash(); }, 1000);

async function loadLayer() {
  if (VIEW) { S.strokes = []; S.undo = []; S.redo = []; S.selected = null; redraw(); return; }
  try {
    const sk = await api('GET', `/a/${S.art.meta.id}/sketch/${encodeURIComponent(layerKey(S.view, S.tab))}.json?t=${Date.now()}`);
    S.strokes = sk.strokes || [];
  } catch { S.strokes = []; }
  S.undo = []; S.redo = []; S.selected = null;
  redraw();
}

/* the drawing follows tabs inside a page: save the old layer, load the new one */
async function switchTab(tab) {
  if (tab === S.tab) return;
  await flushSave();
  S.tab = tab;
  updateHash();
  await loadLayer();
  renderViewList();
  setStatus(tab ? `drawing layer: #${tab}` : 'drawing layer: page');
}

async function renderViewContent() {
  const layer = $('#viewlayer'), id = S.art.meta.id, v = S.viewInfo, url = U(`/a/${id}/${v.name}?t=${v.mtime}`);
  layer.innerHTML = ''; S.baseImage = null; S.frame = null; S.frameSized = false; S.pages = null;
  try {
    if (v.kind === 'image') {
      const img = await loadImage(url);
      S.w = img.naturalWidth; S.h = img.naturalHeight; S.baseImage = img; layer.appendChild(img);
    } else if (v.kind === 'svg') {
      const text = await (await fetch(url)).text();
      const { img, w, h } = await svgToImage(text);
      S.w = w; S.h = h; S.baseImage = img; layer.appendChild(img);
      S.pages = pageCount(text, w, h);
    } else if (v.kind === 'markdown' || v.kind === 'latex') {
      const src = await (await fetch(url)).text();
      const div = document.createElement('div');
      div.className = 'doc'; div.style.width = DOC_W + 'px';
      if (v.kind === 'markdown') { div.innerHTML = marked.parse(src); renderMathIn(div); }
      else katex.render(stripTexDoc(src), div, { displayMode: true, throwOnError: false });
      layer.appendChild(div);
      S.w = DOC_W; S.h = Math.max(400, Math.ceil(div.scrollHeight)) + 2;
    } else if (FRAME_KINDS.has(v.kind)) {
      const f = document.createElement('iframe');
      // our own pages (model player, WaveDrom editor) need same-origin to call the API; agent-written pages stay
      // in an opaque-origin sandbox
      const own = v.kind === 'sim' || v.kind === 'wavedrom' || v.kind === 'drawio';
      f.setAttribute('sandbox', own ? 'allow-scripts allow-same-origin allow-forms' : 'allow-scripts allow-forms allow-popups');
      if (own) f.setAttribute('allow', 'clipboard-write');
      const init = S.init && S.init.view === v.name && !S.init.done ? '&init=' + encodeURIComponent(JSON.stringify(S.init.st)) : '';
      f.src = U(`/view/${id}/${encodeURIComponent(v.name).replaceAll('%2F', '/')}?t=${v.mtime}`) + init + (S.tab && !S.tab.startsWith('tab-') ? '#' + encodeURIComponent(S.tab) : '');
      layer.appendChild(f);
      S.frame = f;
      if (isPage()) { S.w = pageW(); S.h = viewport.clientHeight; }
      else if (isBoard()) { S.cw = S.ch = 0; S.w = viewport.clientWidth; S.h = viewport.clientHeight; }
      else { S.w = v.kind === 'drawio' ? 900 : FRAME_W; S.h = v.kind === 'drawio' ? 600 : 900; }
    } else throw new Error(`unsupported view kind ${v.kind}`);
  } catch (e) {
    layer.innerHTML = `<div class="error">Could not render ${esc(v.name)}:\n\n${esc(e.message || e)}</div>`;
    S.w = 900; S.h = 400;
  }
}

function layoutStage() {
  Object.assign($('#viewlayer').style, { left: S.M + 'px', top: S.M + 'px', width: S.w + 'px', height: S.h + 'px' });
  stage.style.width = S.w + 2 * S.M + 'px'; stage.style.height = S.h + 2 * S.M + 'px';
  sizeCanvases(); redraw(); updatePassthrough();
}

/* messages from the bridge script inside iframe views */
window.addEventListener('message', e => {
  if (!S.frame || e.source !== S.frame.contentWindow) return;
  if (e.data?.artifacts === 'key') return handleKey({ key: String(e.data.key), ctrlKey: !!e.data.ctrl, preventDefault() {} });
  if (e.data?.artifacts === 'status') return setStatus(String(e.data.msg), !!e.data.err);
  if (e.data?.artifacts === 'tool-done') return setDtool(null, false);
  if (e.data?.artifacts === 'wheel') {
    const r = S.frame.getBoundingClientRect(), k = r.width / (S.frame.offsetWidth || 1);
    return wheelAt(r.left + e.data.x * k, r.top + e.data.y * k, e.data.dx, e.data.dy, e.data.ctrl, e.data.shift);
  }
  if (e.data?.artifacts !== 'state') return;
  const d = e.data;
  const kind = S.viewInfo.kind;
  let w = Math.round(d.w || (kind === 'drawio' ? S.w : FRAME_W)), h = Math.max(200, Math.round(d.h || S.h));
  if (isPage()) { w = pageW(); h = Math.max(h, viewport.clientHeight); }
  if (isBoard()) {
    const first = !S.cw;
    S.cw = w; S.ch = h; S.frameSized = true;
    if (first && S.fitPending) { S.fitPending = false; fit(); } else coverBoard();
  } else if (Math.abs(w - S.w) > 2 || Math.abs(h - S.h) > 2) {
    S.w = Math.min(w, 6000); S.h = Math.min(h, 30000); S.frameSized = true;
    layoutStage();
    if (S.fitPending) { S.fitPending = false; fit(); }
  }
  S.viewState = d.state || null;
  if ((d.tab || '') !== S.tab) switchTab(d.tab || '');
  if (S.init && !S.init.done && S.init.view === S.view && S.frameSized) { S.init.done = true; setTimeout(applyInit, 250); }
});

function loadImage(src) {
  return new Promise((res, rej) => {
    const img = new Image();
    img.onload = () => res(img);
    img.onerror = () => rej(new Error('image failed to load: ' + src));
    img.src = src;
  });
}

function svgToImage(svgText) {
  const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
  const svg = doc.documentElement;
  if (svg.nodeName !== 'svg') throw new Error('not an SVG document');
  const unit = s => {
    if (!s || /%$/.test(s)) return null;
    const n = parseFloat(s);
    if (isNaN(n)) return null;
    return /pt$/.test(s) ? n * 4 / 3 : /mm$/.test(s) ? n * 3.7795 : /cm$/.test(s) ? n * 37.795 : /in$/.test(s) ? n * 96 : n;
  };
  const vb = (svg.getAttribute('viewBox') || '').split(/[\s,]+/).map(Number);
  let w = unit(svg.getAttribute('width')), h = unit(svg.getAttribute('height'));
  if ((!w || !h) && vb.length === 4 && vb[2] > 0) {
    if (w && !h) h = w * vb[3] / vb[2];
    else if (h && !w) w = h * vb[2] / vb[3];
    else { w = vb[2]; h = vb[3]; }
  }
  w = Math.round(w || 1200); h = Math.round(h || 800);
  svg.setAttribute('width', w); svg.setAttribute('height', h);
  if (!svg.getAttribute('xmlns')) svg.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  const blob = new Blob([new XMLSerializer().serializeToString(svg)], { type: 'image/svg+xml' });
  return loadImage(URL.createObjectURL(blob)).then(img => ({ img, w, h }));
}


function stripTexDoc(src) {
  const m = src.match(/\\begin\{document\}([\s\S]*)\\end\{document\}/);
  return (m ? m[1] : src).trim().replace(/^\$\$|\$\$$/g, '').replace(/^\\\[|\\\]$/g, '');
}
function renderMathIn(el) {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) if (/\$/.test(walker.currentNode.nodeValue) && !walker.currentNode.parentElement.closest('code,pre')) nodes.push(walker.currentNode);
  for (const n of nodes) {
    const html = esc(n.nodeValue)
      .replace(/\$\$([\s\S]+?)\$\$/g, (_, t) => katex.renderToString(unesc(t), { displayMode: true, throwOnError: false }))
      .replace(/\$([^$\n]+?)\$/g, (_, t) => katex.renderToString(unesc(t), { throwOnError: false }));
    const span = document.createElement('span'); span.innerHTML = html; n.replaceWith(span);
  }
}
const unesc = s => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&amp;/g, '&');

/* ------------------------------------------------------------------ camera */
function applyCamera() {
  if (isBoard()) { S.tx = Math.min(0, S.tx); S.ty = Math.min(0, S.ty); }   // the board starts at the diagram origin
  stage.style.transform = isPage() ? 'none' : `translate(${S.tx}px, ${S.ty}px) scale(${S.scale})`;
  $('#zoom-val').textContent = Math.round(S.scale * 100) + '%';
  coverBoard();
}
function fit() {
  if (isPage()) { S.scale = 1; S.tx = S.ty = 0; applyCamera(); return; }
  if (isBoard()) {     // like opening a file in draw.io: 100%, or smaller if the diagram is wider than the window
    S.scale = Math.min(1, viewport.clientWidth / Math.max(1, S.cw || S.w)); S.tx = S.ty = 0; applyCamera(); return;
  }
  const r = viewport.getBoundingClientRect(), pad = 40;
  // pages fit to width (they scroll vertically); pictures fit entirely
  const byW = (r.width - pad * 2) / S.w, byH = (r.height - pad * 2) / S.h;
  S.scale = FRAME_KINDS.has(S.viewInfo?.kind) || S.viewInfo?.kind === 'markdown' ? Math.min(byW, 1.25) : Math.min(byW, byH, 2);
  S.tx = (r.width - S.w * S.scale) / 2 - S.M * S.scale;
  S.ty = Math.max(pad, (r.height - S.h * S.scale) / 2) - S.M * S.scale;
  applyCamera();
}
function zoomAt(f, cx, cy) {
  if (isPage()) return;
  const r = viewport.getBoundingClientRect();
  cx ??= r.width / 2; cy ??= r.height / 2;
  const ns = Math.min(8, Math.max(0.05, S.scale * f));
  S.tx = cx - (cx - S.tx) * ns / S.scale; S.ty = cy - (cy - S.ty) * ns / S.scale; S.scale = ns;
  applyCamera();
}
function toDoc(e) {
  const r = stage.getBoundingClientRect();
  return [(e.clientX - r.left) / S.scale - S.M, (e.clientY - r.top) / S.scale - S.M];
}

/* ------------------------------------------------------------------ drawing primitives */
function sizeCanvases() {
  const W = S.w + 2 * S.M, H = S.h + 2 * S.M;
  S.R = Math.min(Math.max(window.devicePixelRatio || 1, 1) * 1.5, 3, Math.sqrt(30e6 / (W * H)));
  for (const c of [cvC, cvL]) { c.width = Math.round(W * S.R); c.height = Math.round(H * S.R); }
}

function drawStroke(ctx, s, colorOverride) {
  const color = colorOverride || s.color;
  ctx.save();
  ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  ctx.strokeStyle = color; ctx.fillStyle = color; ctx.lineWidth = s.width;
  switch (s.tool) {
    case 'pen': {
      const p = s.points;
      if (p.length === 1) { ctx.beginPath(); ctx.arc(p[0][0], p[0][1], s.width * (0.35 + 0.9 * p[0][2]) / 2, 0, 7); ctx.fill(); break; }
      for (let i = 1; i < p.length; i++) {
        const a = p[i - 1], b = p[i];
        const m0 = i > 1 ? mid(p[i - 2], a) : a, m1 = mid(a, b);
        ctx.beginPath(); ctx.lineWidth = s.width * (0.35 + 0.9 * (a[2] + b[2]) / 2);
        ctx.moveTo(m0[0], m0[1]); ctx.quadraticCurveTo(a[0], a[1], m1[0], m1[1]);
        if (i === p.length - 1) ctx.lineTo(b[0], b[1]);
        ctx.stroke();
      }
      break;
    }
    case 'highlighter': {
      ctx.globalAlpha = colorOverride ? 1 : 0.35; ctx.lineWidth = s.width;
      ctx.beginPath(); s.points.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
      if (s.points.length === 1) ctx.lineTo(s.points[0][0] + 0.1, s.points[0][1]);
      ctx.stroke(); break;
    }
    case 'line': case 'arrow': {
      const [x1, y1] = s.from, [x2, y2] = s.to;
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      if (s.tool === 'arrow') {
        const ang = Math.atan2(y2 - y1, x2 - x1), L = Math.max(10, s.width * 4);
        ctx.beginPath(); ctx.moveTo(x2, y2);
        ctx.lineTo(x2 - L * Math.cos(ang - 0.45), y2 - L * Math.sin(ang - 0.45));
        ctx.lineTo(x2 - L * Math.cos(ang + 0.45), y2 - L * Math.sin(ang + 0.45));
        ctx.closePath(); ctx.fill();
      }
      break;
    }
    case 'rect': ctx.strokeRect(s.x, s.y, s.w, s.h); break;
    case 'ellipse':
      ctx.beginPath();
      ctx.ellipse(s.x + s.w / 2, s.y + s.h / 2, Math.abs(s.w / 2), Math.abs(s.h / 2), 0, 0, 7); ctx.stroke(); break;
    case 'text': {
      ctx.font = `600 ${s.size}px Inter, system-ui, sans-serif`; ctx.textBaseline = 'top';
      const lines = s.text.split('\n');
      if (!colorOverride) {
        ctx.lineWidth = Math.max(3, s.size / 5); ctx.strokeStyle = isLight(color) ? '#111' : '#fff';
        lines.forEach((l, i) => ctx.strokeText(l, s.x, s.y + i * s.size * 1.25));
      }
      lines.forEach((l, i) => ctx.fillText(l, s.x, s.y + i * s.size * 1.25));
      break;
    }
  }
  ctx.restore();
}
const mid = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
const isLight = c => { const n = parseInt(c.slice(1), 16); return ((n >> 16) * 299 + ((n >> 8) & 255) * 587 + (n & 255) * 114) / 1000 > 160; };

function bbox(s) {
  if (s.points) {
    const xs = s.points.map(p => p[0]), ys = s.points.map(p => p[1]), pad = s.width / 2;
    return [Math.min(...xs) - pad, Math.min(...ys) - pad, Math.max(...xs) + pad, Math.max(...ys) + pad];
  }
  if (s.from) return [Math.min(s.from[0], s.to[0]), Math.min(s.from[1], s.to[1]), Math.max(s.from[0], s.to[0]), Math.max(s.from[1], s.to[1])];
  if (s.tool === 'text') {
    ctxL.font = `600 ${s.size}px Inter, system-ui, sans-serif`;
    const lines = s.text.split('\n');
    const w = Math.max(...lines.map(l => ctxL.measureText(l).width));
    return [s.x, s.y, s.x + w, s.y + lines.length * s.size * 1.25];
  }
  return [Math.min(s.x, s.x + s.w), Math.min(s.y, s.y + s.h), Math.max(s.x, s.x + s.w), Math.max(s.y, s.y + s.h)];
}
function distSeg(px, py, [x1, y1], [x2, y2]) {
  const dx = x2 - x1, dy = y2 - y1, l = dx * dx + dy * dy;
  const t = l ? Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / l)) : 0;
  return Math.hypot(px - x1 - t * dx, py - y1 - t * dy);
}
function hit(s, x, y, tol) {
  if (s.points) {
    const p = s.points;
    if (p.length === 1) return Math.hypot(x - p[0][0], y - p[0][1]) < tol + s.width;
    for (let i = 1; i < p.length; i++) if (distSeg(x, y, p[i - 1], p[i]) < tol + s.width / 2) return true;
    return false;
  }
  if (s.from) return distSeg(x, y, s.from, s.to) < tol + s.width;
  const [x0, y0, x1, y1] = bbox(s);
  if (s.tool === 'text') return x >= x0 - tol && x <= x1 + tol && y >= y0 - tol && y <= y1 + tol;
  if (s.tool === 'ellipse') {
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, rx = (x1 - x0) / 2 || 1, ry = (y1 - y0) / 2 || 1;
    return Math.abs(Math.hypot((x - cx) / rx, (y - cy) / ry) - 1) * Math.min(rx, ry) < tol + s.width;
  }
  const c = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
  return c.some((p, i) => distSeg(x, y, p, c[(i + 1) % 4]) < tol + s.width);
}
function translateStroke(s, dx, dy) {
  if (s.points) s.points = s.points.map(([x, y, p]) => [x + dx, y + dy, p]);
  else if (s.from) { s.from = [s.from[0] + dx, s.from[1] + dy]; s.to = [s.to[0] + dx, s.to[1] + dy]; }
  else { s.x += dx; s.y += dy; }
}

function clearCtx(ctx, cv) {
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height);
  ctx.setTransform(S.R, 0, 0, S.R, S.M * S.R, S.M * S.R);
}
function redraw() {
  clearCtx(ctxC, cvC);
  for (const s of S.strokes) drawStroke(ctxC, s);
  clearCtx(ctxL, cvL);
  if (S.selected && S.strokes.includes(S.selected)) {
    const [x0, y0, x1, y1] = bbox(S.selected);
    ctxL.save(); ctxL.setLineDash([6 / S.scale, 4 / S.scale]); ctxL.strokeStyle = '#5b9cff';
    ctxL.lineWidth = 1.5 / S.scale; ctxL.strokeRect(x0 - 4, y0 - 4, x1 - x0 + 8, y1 - y0 + 8); ctxL.restore();
  }
}
function drawLive(s) {
  clearCtx(ctxL, cvL);
  if (!s) return;
  if (s.tool === 'math') {
    ctxL.save(); ctxL.setLineDash([8, 5]); ctxL.strokeStyle = '#9333ea'; ctxL.lineWidth = 2 / S.scale;
    ctxL.fillStyle = 'rgba(147,51,234,.08)'; ctxL.fillRect(s.x, s.y, s.w, s.h); ctxL.strokeRect(s.x, s.y, s.w, s.h); ctxL.restore();
  } else drawStroke(ctxL, s);
}

/* ------------------------------------------------------------------ history + save */
function snapshot() { S.undo.push(JSON.stringify(S.strokes)); if (S.undo.length > 200) S.undo.shift(); S.redo = []; }
/* Multi-page drawing pages: letter pages stacked vertically (page k spans y = k*PAGE_H ..). When ink reaches the
   bottom edge, another page is added (the server rewrites the grid SVG; strokes keep their coordinates). */
const PAGE_W = 816, PAGE_H = 1056;
function pageCount(text, w, h) {
  const m = /data-pages="(\d+)"/.exec(text.slice(0, 600));
  if (m) return +m[1];
  return w === PAGE_W && h === PAGE_H && text.includes('id="G"') ? 1 : null;
}
async function growPages(want) {
  if (!S.pages || VIEW || want <= S.pages || S.growing) return;
  S.growing = true;
  try {
    const r = await api('POST', `/api/artifacts/${S.art.meta.id}/pages`, { view: S.view, pages: want });
    const text = await (await fetch(U(`/a/${S.art.meta.id}/${S.view}?t=${Date.now()}`))).text();
    const { img, w, h } = await svgToImage(text);
    const layer = $('#viewlayer');
    layer.replaceChildren(img);
    S.baseImage = img; S.w = w; S.h = h; S.pages = r.pages;
    layoutStage();
    texStatusIdle();
    toast(`Page ${r.pages} added`);
  } catch (e) { toast(e.message, true); } finally { S.growing = false; }
}
function checkPageEdge() {
  const s = S.strokes[S.strokes.length - 1];
  if (!S.pages || !s) return;
  const bottom = bbox(s)[3];
  if (bottom > S.pages * PAGE_H - 40) growPages(Math.ceil((bottom + 40) / PAGE_H));
}

function changed() { S.dirty = true; redraw(); checkPageEdge(); setStatus('unsaved…'); clearTimeout(S.saveTimer); S.saveTimer = setTimeout(save, 900); }
function undo() { if (!S.undo.length) return; S.redo.push(JSON.stringify(S.strokes)); S.strokes = JSON.parse(S.undo.pop()); S.selected = null; changed(); }
function redo() { if (!S.redo.length) return; S.undo.push(JSON.stringify(S.strokes)); S.strokes = JSON.parse(S.redo.pop()); S.selected = null; changed(); }

function exportBox() {
  let x0 = 0, y0 = 0, x1 = isBoard() && S.cw ? Math.min(S.w, S.cw) : S.w, y1 = isBoard() && S.ch ? Math.min(S.h, S.ch) : S.h;
  for (const st of S.strokes) { const b = bbox(st); x0 = Math.min(x0, b[0] - 16); y0 = Math.min(y0, b[1] - 16); x1 = Math.max(x1, b[2] + 16); y1 = Math.max(y1, b[3] + 16); }
  x0 = Math.max(x0, -S.M); y0 = Math.max(y0, -S.M); x1 = Math.min(x1, S.w + S.M); y1 = Math.min(y1, S.h + S.M);
  return [Math.floor(x0), Math.floor(y0), Math.ceil(x1 - x0), Math.ceil(y1 - y0)];
}
function exportPNGs() {
  const [bx, by, bw, bh] = exportBox();
  const E = Math.max(1, Math.min(2, 2400 / Math.max(bw, bh)));
  const mk = () => { const c = document.createElement('canvas'); c.width = Math.round(bw * E); c.height = Math.round(bh * E); return c; };
  const sk = mk(), sctx = sk.getContext('2d');
  sctx.setTransform(E, 0, 0, E, -bx * E, -by * E);
  for (const s of S.strokes) drawStroke(sctx, s);
  const png = sk.toDataURL('image/png');
  let composite = null;
  if (S.baseImage) {  // iframe views are composited by the server from a screenshot
    try {
      const c = mk(), ctx = c.getContext('2d');
      const margin = bx < 0 || by < 0 || bx + bw > S.w || by + bh > S.h;
      ctx.fillStyle = margin ? '#f1f5f9' : '#fff'; ctx.fillRect(0, 0, c.width, c.height);
      ctx.fillStyle = '#fff'; ctx.fillRect(-bx * E, -by * E, S.w * E, S.h * E);
      ctx.drawImage(S.baseImage, -bx * E, -by * E, S.w * E, S.h * E);
      ctx.drawImage(sk, 0, 0);
      composite = c.toDataURL('image/png');
    } catch (e) { console.warn('composite failed', e); }
  }
  return { png, composite, box: [bx, by, bw, bh], scale: E };
}

async function save() {
  clearTimeout(S.saveTimer);
  if (!S.dirty || !S.art || !S.view) return;
  S.dirty = false;
  const art = S.art.meta.id, view = S.view, tab = S.tab;
  try {
    setStatus('saving…');
    const { png, composite, box, scale } = exportPNGs();
    await api('PUT', `/api/artifacts/${art}/sketch?view=${encodeURIComponent(view)}&tab=${encodeURIComponent(tab)}`,
      { width: S.w, height: S.h, strokes: S.strokes, png, composite, export_box: box, export_scale: scale, state: S.viewState });
    setStatus(`saved ${new Date().toLocaleTimeString()}` + (tab ? ` · #${tab}` : ''));
    const vi = S.art.views.find(v => v.name === view);
    const t = layerKey('', tab).slice(1);
    if (vi && !vi.tabs.includes(t)) { vi.tabs.push(t); vi.has_sketch = true; renderViewList(); }
  } catch (e) { S.dirty = true; setStatus('save failed: ' + e.message, true); }
}
async function flushSave() { if (S.dirty) await save(); }
window.addEventListener('beforeunload', e => { if (S.dirty) { save(); e.preventDefault(); } });

/* ------------------------------------------------------------------ pointer input */
let cur = null, panning = null, spaceDown = false;
function updatePassthrough() {
  // cursor tool: clicks go to the artifact (sliders, buttons, seeds); every other tool draws on top
  stage.classList.toggle('passthrough', S.tool === 'cursor');
}

function startPan(e) {
  panning = { x: e.clientX, y: e.clientY, tx: S.tx, ty: S.ty, st: viewport.scrollTop };
  try { viewport.setPointerCapture(e.pointerId); } catch {}
  viewport.classList.add('panning');
}
viewport.addEventListener('pointerdown', e => {
  if (stage.hidden || e.target.classList.contains('text-input')) return;
  if (e.pointerType === 'pen') S.penSeen = true;
  const touchPan = e.pointerType === 'touch' && S.penSeen;
  if (e.button === 1 || spaceDown || S.tool === 'hand' || touchPan || (S.tool === 'cursor' && !e.target.closest('#viewlayer'))) {
    startPan(e); return;
  }
  if (S.tool === 'cursor') return;
  if (e.button === 2) { startErase(e); return; }
  if (e.button !== 0) return;
  e.preventDefault();
  try { viewport.setPointerCapture(e.pointerId); } catch {}
  const [x, y] = toDoc(e), pr = e.pointerType === 'mouse' ? 0.5 : (e.pressure || 0.5);
  switch (S.tool) {
    case 'pen': case 'highlighter':
      cur = { tool: S.tool, color: S.color, width: S.tool === 'highlighter' ? S.width * 5 : S.width, points: [[x, y, pr]] }; break;
    case 'line': case 'arrow': cur = { tool: S.tool, color: S.color, width: S.width, from: [x, y], to: [x, y] }; break;
    case 'rect': case 'ellipse': case 'math': cur = { tool: S.tool, color: S.color, width: S.width, x, y, w: 0, h: 0 }; break;
    case 'eraser': startErase(e); return;
    case 'text': placeText(x, y); return;
    case 'select': {
      const s = [...S.strokes].reverse().find(s => hit(s, x, y, 8 / S.scale));
      S.selected = s || null; redraw();
      if (s) { snapshot(); cur = { tool: 'move', last: [x, y], moved: false }; }
      return;
    }
  }
  drawLive(cur);
});
function startErase(e) {
  snapshot(); cur = { tool: 'erase', removed: 0 };
  try { viewport.setPointerCapture(e.pointerId); } catch {}
  eraseAt(...toDoc(e));
}
function eraseAt(x, y) {
  const n = S.strokes.length;
  S.strokes = S.strokes.filter(s => !hit(s, x, y, 10 / S.scale));
  if (S.strokes.length !== n) { cur.removed += n - S.strokes.length; redraw(); }
}
viewport.addEventListener('pointermove', e => {
  if (panning && isPage()) { viewport.scrollTop = panning.st - (e.clientY - panning.y); return; }
  if (panning) { S.tx = panning.tx + e.clientX - panning.x; S.ty = panning.ty + e.clientY - panning.y; applyCamera(); return; }
  if (!cur) return;
  const evs = e.getCoalescedEvents ? e.getCoalescedEvents() : [e];
  for (const ev of (evs.length ? evs : [e])) {
    const [x, y] = toDoc(ev);
    if (cur.points) {
      const last = cur.points[cur.points.length - 1];
      if (Math.hypot(x - last[0], y - last[1]) * S.scale < 1.2) continue;
      cur.points.push([x, y, ev.pointerType === 'mouse' ? 0.5 : (ev.pressure || 0.5)]);
    } else if (cur.from) cur.to = e.shiftKey ? snap45(cur.from, [x, y]) : [x, y];
    else if (cur.tool === 'erase') { eraseAt(x, y); return; }
    else if (cur.tool === 'move') { translateStroke(S.selected, x - cur.last[0], y - cur.last[1]); cur.last = [x, y]; cur.moved = true; redraw(); return; }
    else { cur.w = x - cur.x; cur.h = y - cur.y; if (e.shiftKey) cur.h = Math.sign(cur.h || 1) * Math.abs(cur.w); }
  }
  drawLive(cur);
});
function snap45(a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1], ang = Math.round(Math.atan2(dy, dx) / (Math.PI / 4)) * Math.PI / 4, r = Math.hypot(dx, dy);
  return [a[0] + r * Math.cos(ang), a[1] + r * Math.sin(ang)];
}
const endPointer = () => {
  if (panning) { panning = null; viewport.classList.remove('panning'); return; }
  if (!cur) return;
  const s = cur; cur = null;
  if (s.tool === 'erase') { if (s.removed) changed(); else S.undo.pop(); return; }
  if (s.tool === 'move') { if (s.moved) changed(); else S.undo.pop(); return; }
  if (s.tool === 'math') { drawLive(null); mathRegion(s); return; }
  if ((s.tool === 'rect' || s.tool === 'ellipse') && Math.abs(s.w) < 2 && Math.abs(s.h) < 2) { drawLive(null); return; }
  if (s.from && Math.hypot(s.to[0] - s.from[0], s.to[1] - s.from[1]) < 2) { drawLive(null); return; }
  if (s.tool === 'rect' || s.tool === 'ellipse') { if (s.w < 0) { s.x += s.w; s.w = -s.w; } if (s.h < 0) { s.y += s.h; s.h = -s.h; } }
  s.id = 's' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
  if (s.points) s.points = s.points.map(([x, y, p]) => [+x.toFixed(1), +y.toFixed(1), +p.toFixed(2)]);
  snapshot(); S.strokes.push(s); drawLive(null); changed();
};
viewport.addEventListener('pointerup', endPointer);
viewport.addEventListener('pointercancel', endPointer);
viewport.addEventListener('contextmenu', e => { if (S.tool !== 'cursor') e.preventDefault(); });
viewport.addEventListener('auxclick', e => e.preventDefault());           // Linux middle-click paste / autoscroll
viewport.addEventListener('mousedown', e => { if (e.button === 1) e.preventDefault(); });
function wheelAt(cx, cy, dx, dy, ctrl, shift) {
  const r = viewport.getBoundingClientRect();
  if (ctrl) zoomAt(Math.exp(-dy * 0.0022), cx - r.left, cy - r.top);
  else { S.tx -= shift ? dy : dx; S.ty -= shift ? 0 : dy; applyCamera(); }
}
viewport.addEventListener('wheel', e => {
  if (stage.hidden || isPage()) return;     // pages scroll natively
  e.preventDefault();
  wheelAt(e.clientX, e.clientY, e.deltaX, e.deltaY, e.ctrlKey || e.metaKey, e.shiftKey);
}, { passive: false });

function placeText(x, y) {
  const size = Math.max(14, S.width * 6);
  const ta = document.createElement('textarea');
  ta.className = 'text-input'; ta.rows = 1;
  const r = stage.getBoundingClientRect(), vr = viewport.getBoundingClientRect();
  ta.style.left = (r.left - vr.left + (x + S.M) * S.scale) + 'px';
  ta.style.top = (r.top - vr.top + (y + S.M) * S.scale) + 'px';
  ta.style.fontSize = size * S.scale + 'px'; ta.style.color = S.color === '#ffffff' ? '#111' : S.color;
  viewport.appendChild(ta);
  setTimeout(() => ta.focus());
  const grow = () => { ta.style.height = 'auto'; ta.style.height = ta.scrollHeight + 'px'; ta.style.width = Math.max(80, ta.value.split('\n').reduce((m, l) => Math.max(m, l.length), 0) * size * S.scale * 0.6 + 20) + 'px'; };
  ta.addEventListener('input', grow); grow();
  let done = false;
  const commit = () => {
    if (done) return; done = true;
    const text = ta.value.trimEnd(); ta.remove();
    if (!text) return;
    snapshot(); S.strokes.push({ id: 's' + Date.now().toString(36), tool: 'text', color: S.color, x, y, size, text }); changed();
  };
  ta.addEventListener('keydown', ev => {
    ev.stopPropagation();
    if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); commit(); }
    if (ev.key === 'Escape') { done = true; ta.remove(); }
  });
  ta.addEventListener('blur', commit);
}

/* ------------------------------------------------------------------ toolbar */
/* draw.io insert tools: armed inside the in-place editor; clicks pass through to it (like the cursor tool) */
function setDtool(name, notify = true) {
  S.dtool = name;
  $$('#dtools button').forEach(b => b.classList.toggle('active', b.dataset.dtool === name));
  if (name) { $$('#tools button').forEach(b => b.classList.remove('active')); }
  else $$('#tools button').forEach(b => b.classList.toggle('active', b.dataset.tool === S.tool));
  if (notify && S.frame && S.viewInfo?.kind === 'drawio') S.frame.contentWindow.postMessage({ artifacts: 'drawio-tool', tool: name }, '*');
}
$$('#dtools button').forEach(b => b.onclick = () => {
  const name = S.dtool === b.dataset.dtool ? null : b.dataset.dtool;
  setTool('cursor');
  setDtool(name);
});
function setTool(t) {
  if (S.dtool) setDtool(null);
  S.tool = t;
  $$('#tools button').forEach(b => b.classList.toggle('active', b.dataset.tool === t));
  viewport.className = viewport.className.replace(/\btool-\S+/g, '').trim() + ' tool-' + t;   // keep page-mode etc.
  setWidth(S.width);
  if (t !== 'select') { S.selected = null; if (!stage.hidden) redraw(); }
  updatePassthrough();
}
$$('#tools button').forEach(b => b.onclick = () => setTool(b.dataset.tool));
for (const c of COLORS) {
  const b = document.createElement('button');
  b.style.background = c; b.title = c;
  b.onclick = () => {
    S.color = c; $$('#colors button').forEach(x => x.classList.toggle('active', x === b)); setWidth(S.width);
    if (S.selected) { snapshot(); S.selected.color = c; changed(); }
    if (S.tool === 'cursor' || S.tool === 'hand') setTool('pen');
  };
  $('#colors').appendChild(b);
}
$('#colors button').classList.add('active');
function setWidth(w) {
  S.width = Math.max(1, Math.min(24, w));
  $('#width-val').textContent = S.width;
  const d = Math.max(2, Math.min(26, S.width * (S.tool === 'highlighter' ? 3 : 1)));
  Object.assign($('#width-dot i').style, { width: d + 'px', height: d + 'px' });
  $('#width-dot').style.color = S.color === '#ffffff' ? '#e5e7eb' : S.color;
}
$('#width-dn').onclick = () => setWidth(S.width - 1);
$('#width-up').onclick = () => setWidth(S.width + 1);
$('#width-box').addEventListener('wheel', e => { e.preventDefault(); setWidth(S.width + (e.deltaY < 0 ? 1 : -1)); }, { passive: false });
$('#btn-undo').onclick = undo; $('#btn-redo').onclick = redo;
$('#btn-clear').onclick = () => { if (S.strokes.length) { snapshot(); S.strokes = []; changed(); toast('Drawing cleared · Ctrl+Z to undo'); } };
$('#btn-toggle').onclick = () => { S.sketchVisible = !S.sketchVisible; stage.classList.toggle('hide-sketch', !S.sketchVisible); };
$('#btn-zoomin').onclick = () => zoomAt(1.25); $('#btn-zoomout').onclick = () => zoomAt(0.8); $('#btn-fit').onclick = fit;
$('#btn-new').onclick = async () => {
  const title = prompt('Title for the new artifact (blank drawing canvas):', 'Sketch ' + new Date().toLocaleString());
  if (!title) return;
  const p = await api('POST', '/api/artifacts', { title, blank: true, project: realProject() });
  await openArtifact(p.meta.id);
};
let metaTimer;
const saveMeta = (what) => {
  clearTimeout(metaTimer);
  metaTimer = setTimeout(async () => {
    if (!S.art) return;
    try {
      if (what === 'readme') await api('PUT', `/api/artifacts/${S.art.meta.id}/readme`, { text: $('#art-readme').value });
      else {
        const title = $('#art-title').value.trim() || S.art.meta.title;
        await api('PATCH', `/api/artifacts/${S.art.meta.id}`, { title, description: $('#art-desc').value.trim() });
        S.art.meta.title = title; $('#crumb-title').textContent = title; document.title = title + ' · artifacts';
      }
      setStatus(what === 'readme' ? 'README saved' : 'saved');
    } catch (e) { setStatus(e.message, true); }
  }, 600);
};
$('#art-title').addEventListener('input', () => saveMeta('meta'));
$('#art-desc').addEventListener('input', () => saveMeta('meta'));
$('#art-readme').addEventListener('input', () => saveMeta('readme'));
let commentTimer;
$('#comments').addEventListener('input', () => {
  clearTimeout(commentTimer);
  commentTimer = setTimeout(async () => {
    await api('PUT', `/api/artifacts/${S.art.meta.id}/comments`, { text: $('#comments').value });
    $('#notes-dot').textContent = $('#comments').value.trim() ? '•' : '';
    setStatus('comments saved');
  }, 700);
});

const KEYS = { c: 'cursor', v: 'hand', s: 'select', p: 'pen', h: 'highlighter', e: 'eraser', l: 'line', a: 'arrow', r: 'rect', o: 'ellipse', t: 'text' };
document.addEventListener('keydown', e => { if (!$('#viewer').hidden && !e.target.closest?.('input, textarea, select, dialog')) handleKey(e); });
function handleKey(e) {
  const k = e.key.toLowerCase();
  if (VIEW) { if (e.key === ' ' && !isPage()) { spaceDown = true; viewport.classList.add('panning'); e.preventDefault(); } return; }
  if ((e.ctrlKey || e.metaKey) && k === 'z') { e.preventDefault(); e.shiftKey ? redo() : undo(); return; }
  if ((e.ctrlKey || e.metaKey) && k === 'y') { e.preventDefault(); redo(); return; }
  if ((e.ctrlKey || e.metaKey) && k === 's') { e.preventDefault(); save(); return; }
  // Ctrl +/- /0 zoom the canvas, not the browser (page views scroll natively and keep browser zoom)
  if ((e.ctrlKey || e.metaKey) && !e.altKey && ['=', '+', '-', '_', '0'].includes(e.key) && !isPage() && !stage.hidden) {
    e.preventDefault();
    if (e.key === '0') fit(); else zoomAt(e.key === '-' || e.key === '_' ? 0.8 : 1.25);
    return;
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === ' ') { spaceDown = true; viewport.classList.add('panning'); e.preventDefault(); return; }
  if (e.key === 'Escape') { togglePop(null); return setTool('cursor'); }
  if ((e.key === 'Delete' || e.key === 'Backspace') && S.selected) {
    snapshot(); S.strokes = S.strokes.filter(s => s !== S.selected); S.selected = null; changed(); return;
  }
  if (KEYS[k]) return setTool(KEYS[k]);
  if (k === 'x') return $('#btn-toggle').click();
  if (e.key === 'Backspace') return goHome(S.art?.meta.project);
  if (k === '0') return fit();
  if (k === '=' || k === '+') return zoomAt(1.25);
  if (k === '-') return zoomAt(0.8);
  if (k === '[') return setWidth(S.width - 1);
  if (k === ']') return setWidth(S.width + 1);
  if (k >= '1' && k <= String(COLORS.length)) return $$('#colors button')[+k - 1].click();
}
document.addEventListener('keyup', e => { if (e.key === ' ') { spaceDown = false; viewport.classList.remove('panning'); } });
window.addEventListener('resize', () => {
  if (stage.hidden) return;
  coverBoard();
  if (isPage() && Math.abs(pageW() - S.w) > 2) { S.w = pageW(); S.h = Math.max(S.h, viewport.clientHeight); layoutStage(); }
  applyCamera();
});

/* top-bar popovers: handwriting, notes, info */
function togglePop(id, force) {
  for (const p of $$('.pop')) p.hidden = p.id === id ? !(force ?? p.hidden) : true;
  if (id === 'pop-notes' && !$('#pop-notes').hidden) $('#comments').focus();
}
$('#btn-ink').onclick = e => { e.stopPropagation(); togglePop('pop-ink'); };
/* ------------------------------------------------------------------ handwriting <-> LaTeX (drawing / notes pages)
   "Convert page" renders the page with its ink to a PNG; the server turns it into a full document at
   tex/<view>.tex (Claude API or the Claude Code CLI). The LaTeX side shows it as a letter page, or its source. */
const isDrawing = () => S.viewInfo?.kind === 'svg' || S.viewInfo?.kind === 'image';
S.texMode = false; S.texShown = '';
function setTexMode(on) {
  S.texMode = !!on && isDrawing();
  $$('#texseg button').forEach(b => b.classList.toggle('on', (b.dataset.m === 'tex') === S.texMode));
  $('#texpane').hidden = !S.texMode;
  $('#tex-tools').hidden = !S.texMode;
  $('#rail').classList.toggle('rail-off', S.texMode);
  if (S.texMode) renderTex(); else texStatusIdle();
  updateHash();
}
$$('#texseg button').forEach(b => b.onclick = () => setTexMode(b.dataset.m === 'tex'));
$$('#tex-view button').forEach(b => b.onclick = () => {
  $$('#tex-view button').forEach(x => x.classList.toggle('on', x === b));
  $('#tex-page').hidden = b.dataset.v !== 'page'; $('#tex-src').hidden = b.dataset.v !== 'src';
});
$('#tex-copy').onclick = async () => {
  if (!S.texSrc) return toast('Nothing to copy yet');
  try { await navigator.clipboard.writeText(S.texSrc); toast('LaTeX copied'); } catch { toast('Copy failed', true); }
};
$('#tex-convert').onclick = () => convertPage();
$('#tex-addpage').onclick = () => growPages((S.pages || 1) + 1);

// one PNG per letter page (multi-page drawings), so each page reaches the model at full resolution
function pagePNGs() {
  if (!S.pages || S.pages < 2) return [pagePNG()];
  const out = [], E = 2;
  for (let k = 0; k < S.pages; k++) {
    const c = document.createElement('canvas'); c.width = PAGE_W * E; c.height = PAGE_H * E;
    const ctx = c.getContext('2d');
    ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height);
    ctx.setTransform(E, 0, 0, E, 0, -k * PAGE_H * E);
    if (S.baseImage) ctx.drawImage(S.baseImage, 0, 0, S.w, S.h);
    for (const s of S.strokes) drawStroke(ctx, s);
    out.push(c.toDataURL('image/png'));
  }
  // trailing blank pages carry nothing: drop them (keep at least one)
  const used = Math.max(1, ...S.strokes.map(s => Math.min(S.pages, Math.floor(Math.max(0, bbox(s)[3] - 1) / PAGE_H) + 1)));
  return out.slice(0, used);
}
function pagePNG() {
  const E = Math.min(2, 2200 / Math.max(S.w, S.h));
  const c = document.createElement('canvas'); c.width = Math.round(S.w * E); c.height = Math.round(S.h * E);
  const ctx = c.getContext('2d');
  ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height);
  ctx.setTransform(E, 0, 0, E, 0, 0);
  if (S.baseImage) ctx.drawImage(S.baseImage, 0, 0, S.w, S.h);
  for (const s of S.strokes) drawStroke(ctx, s);
  return c.toDataURL('image/png');
}
async function convertPage() {
  if (!S.art || !isDrawing()) return;
  if (!S.strokes.length && !confirm('There is no ink on this page yet. Convert anyway?')) return;
  try {
    await flushSave();
    const pngs = pagePNGs();
    await api('POST', `/api/artifacts/${S.art.meta.id}/latex`, { view: S.view, png: pngs[0], pngs });
    S.art.latex = { ...(S.art.latex || {}), [S.view]: { ...(S.art.latex?.[S.view] || {}), status: 'converting', error: null } };
    setTexMode(true);
  } catch (e) { toast(e.message, true); }
}

// status line + convert button in the sub-bar (shown in both handwriting and LaTeX mode)
function texStatusIdle() {
  const info = S.art?.latex?.[S.view];
  const st = $('#tex-status'), btn = $('#tex-convert');
  st.className = 'tex-status';
  if (info?.status === 'converting') { st.textContent = info.has_tex ? 'Updating from the handwriting…' : 'Converting the page…'; st.classList.add('busy'); }
  else if (info?.status === 'failed') { st.textContent = 'Conversion failed: ' + (info.error || 'no backend'); st.classList.add('err'); }
  else if (info?.has_tex) st.textContent = `tex/${info.key}.tex · ${ago(info.mtime)}${info.backend ? ' · ' + info.backend : ''}`;
  else st.textContent = 'Not converted yet';
  const many = S.pages > 1 ? `${S.pages} pages` : 'page';
  btn.textContent = info?.has_tex ? 'Update from handwriting' : `Convert ${many}`;
  $('#tex-addpage').hidden = !S.pages || !!VIEW;
  btn.disabled = info?.status === 'converting';
  return info;
}
async function renderTex() {
  const info = texStatusIdle();
  if (!info?.has_tex) {
    S.texSrc = ''; S.texShown = '';
    $('#tex-src').textContent = '';
    $('#tex-page').innerHTML = `<article class="tex-page"><div class="empty">${info?.status === 'converting' ? 'Reading your handwriting…' :
      VIEW ? 'This page has not been converted to LaTeX.' : 'Write on the page, then convert it into a LaTeX document.<br><button class="primary" id="tex-convert2">Convert page</button>'}</div></article>`;
    $('#tex-convert2')?.addEventListener('click', convertPage);
    return;
  }
  const sig = S.view + ':' + info.mtime;
  if (S.texShown === sig) return;
  const src = await (await fetch(U(`/a/${S.art.meta.id}/tex/${encodeURIComponent(info.key)}.tex?t=${info.mtime}`))).text();
  S.texSrc = src; S.texShown = sig;
  $('#tex-src').textContent = src;
  $('#tex-page').innerHTML = texToHtml(src).split('\u0001').map(h => h.trim()).filter((h, k, a) => h || a.length === 1)
    .map(h => `<article class="tex-page">${h}</article>`).join('');
}

/* enough LaTeX -> HTML for notes: sections, lists, prose, inline / display math (KaTeX), sketch boxes */
// {balanced group} starting at s[i] === '{' -> [content, index after the closing brace]
function texGroup(s, i) {
  if (s[i] !== '{') return null;
  let depth = 0;
  for (let j = i; j < s.length; j++) {
    if (s[j] === '\\') { j++; continue; }
    if (s[j] === '{') depth++;
    else if (s[j] === '}' && --depth === 0) return [s.slice(i + 1, j), j + 1];
  }
  return null;
}
// text-formatting commands, nested any depth (\textbf{a \textit{b}})
const TEX_WRAP = { textbf: ['<b>', '</b>'], textit: ['<i>', '</i>'], emph: ['<i>', '</i>'], texttt: ['<code>', '</code>'],
  underline: ['<u>', '</u>'], text: ['', ''], textrm: ['', ''], textsf: ['', ''], textnormal: ['', ''], mbox: ['', ''] };
function texCmds(t) {
  let out = '', i = 0;
  const re = /\\(textbf|textit|emph|texttt|underline|textrm|textsf|textnormal|text|mbox)\{/g;
  for (let m; (m = re.exec(t));) {
    const g = texGroup(t, m.index + m[0].length - 1);
    if (!g) break;
    const [a, b] = TEX_WRAP[m[1]];
    out += t.slice(i, m.index) + a + texCmds(g[0]) + b;
    i = re.lastIndex = g[1];
  }
  return out + t.slice(i);
}
function texToHtml(src) {
  let body = (src.match(/\\begin\{document\}([\s\S]*?)\\end\{document\}/) || [, src])[1];
  const title = (src.match(/\\title\{([^}]*)\}/) || [])[1];
  body = body.replace(/(^|[^\\])%.*$/gm, '$1').replace(/\\(newpage|clearpage|pagebreak)\b/g, '\n\n\u0001\n\n')
    .replace(/\\(maketitle|noindent|centering|medskip|bigskip|smallskip)\b/g, '');
  const keep = [];
  const stash = html => { keep.push(html); return `\u0000${keep.length - 1}\u0000`; };
  const math = (t, display) => katex.renderToString(t.replace(/\\(label|tag)\{[^}]*\}|\\(nonumber|notag)\b/g, ''), { displayMode: display, throwOnError: false });
  body = body.replace(/\\begin\{(equation|align|gather|multline|eqnarray)(\*?)\}([\s\S]+?)\\end\{\1\2\}/g, (_, env, star, t) => {
    const inner = env === 'align' || env === 'eqnarray' ? `\\begin{aligned}${t}\\end{aligned}` : env === 'gather' ? `\\begin{gathered}${t}\\end{gathered}` : t;
    return '\n\n' + stash(`<div class="disp">${math(inner, true)}</div>`) + '\n\n';
  });
  body = body.replace(/\\\[([\s\S]+?)\\\]|\$\$([\s\S]+?)\$\$/g, (_, a, b) => '\n\n' + stash(`<div class="disp">${math(a ?? b, true)}</div>`) + '\n\n');
  // figures made from the page's ink (scripts/sketchfig.py): \includegraphics[width=0.6\linewidth]{key-fig1.png}
  body = body.replace(/\\begin\{(center|figure)\}(?:\[[^\]]*\])?([\s\S]*?)\\end\{\1\}/g, (all, env, inner) => {
    const g = /\\includegraphics(?:\[([^\]]*)\])?\{([^}]+)\}/.exec(inner);
    if (!g) return all;
    const w = /width\s*=\s*([\d.]+)\\(?:line|text)width/.exec(g[1] || ''), pct = w ? Math.round(+w[1] * 100) : 80;
    const src = U(`/a/${S.art.meta.id}/tex/${encodeURIComponent(g[2].replace(/^.*\//, ''))}?t=${Date.now()}`);
    const capTex = inner.slice(g.index + g[0].length).replace(/\\caption\*?/, '').replace(/^\s*\\\\(\[[^\]]*\])?/, '');
    const cap = capTex.trim() ? `<div class="fig-cap">${inline(capTex.trim())}</div>` : '';
    return '\n\n' + stash(`<div class="fig"><img src="${src}" style="width:${pct}%" alt="">${cap}</div>`) + '\n\n';
  });
  // \fbox{...} / \fbox{\parbox{w}{...}}: brace-balanced, so nested \textit{...} inside survives
  for (let i = body.indexOf('\\fbox{'); i >= 0; i = body.indexOf('\\fbox{', i)) {
    const g = texGroup(body, i + 5);
    if (!g) break;
    let t = g[0].trim();
    if (t.startsWith('\\parbox{')) { const w = texGroup(t, 7), c = w && texGroup(t, w[1]); if (c) t = c[0]; }
    const rep = '\n\n' + stash(`<div class="sketch">${inline(t)}</div>`) + '\n\n';
    body = body.slice(0, i) + rep + body.slice(g[1]);
    i += rep.length;
  }
  function inline(t) {
    t = t.replace(/\$([^$]+?)\$|\\\(([\s\S]+?)\\\)/g, (_, a, b) => stash(math(a ?? b, false)));
    t = texCmds(esc(t));
    t = t.replace(/\\(small|footnotesize|scriptsize|large|Large|normalsize|itshape|bfseries)\b\s*/g, '').replace(/(^|[^\\])[{}]/g, '$1');
    return t.replace(/\\\\(\[[^\]]*\])?/g, '<br>').replace(/~/g, '&nbsp;').replace(/``/g, '“').replace(/''/g, '”')
      .replace(/\\([&%$#_{}])/g, '$1').replace(/---/g, '—').replace(/--/g, '–');
  }
  const html = [];
  if (title) html.push(`<h1>${inline(title)}</h1>`);
  for (const chunk of body.split(/\n\s*\n/)) {
    let c = chunk.trim();
    if (!c) continue;
    if (c === '\u0001') { html.push('\u0001'); continue; }      // page break
    c = c.replace(/\\(sub)?(sub)?section\*?\{([^}]*)\}/g, (_, a, b, t) => '\n' + stash(`<h${b ? 4 : a ? 3 : 2}>${inline(t)}</h${b ? 4 : a ? 3 : 2}>`) + '\n');
    c = c.replace(/\\begin\{(itemize|enumerate)\}/g, (_, e) => '\n' + stash(e === 'itemize' ? '<ul>' : '<ol>') + '\n')
         .replace(/\\end\{(itemize|enumerate)\}/g, (_, e) => '\n' + stash(e === 'itemize' ? '</li></ul>' : '</li></ol>') + '\n');
    let first = true;
    c = c.replace(/\\item\s*/g, () => { const s = first ? '<li>' : '</li><li>'; first = false; return stash(s); });
    // list closers that never had an item would leave a stray </li>: harmless in browsers
    const parts = c.split('\n').map(l => l.trim()).filter(Boolean);
    const allStash = parts.every(l => /^(\u0000\d+\u0000)+$/.test(l));
    const text = parts.map(l => /^(\u0000\d+\u0000)+$/.test(l) ? l : inline(l)).join(' ');
    html.push(allStash ? text : `<p>${text}</p>`);
  }
  let out = html.join('\n');
  for (let i = 0; i < 4 && out.includes('\u0000'); i++) out = out.replace(/\u0000(\d+)\u0000/g, (_, n) => keep[+n]);
  return out.replace(/<p>\s*(<(?:div|h\d|ul|ol)[\s\S]*?)<\/p>/g, '$1');
}

/* ------------------------------------------------------------------ share: viewer / editor links */
function captureState() {
  const st = { ...(S.viewState || {}) };          // what the page reports: model params + cycle, wave zoom
  if (S.texMode) st.tex = 1;
  if (isPage()) { if (viewport.scrollTop > 0) st.y = Math.round(viewport.scrollTop); }
  else st.cam = [Math.round(S.tx), Math.round(S.ty), +S.scale.toFixed(3)];
  return st;
}
function applyInit() {
  const st = S.init?.st || {};
  if (st.tex && isDrawing()) setTexMode(true);
  if (isPage() && Number.isFinite(st.y)) viewport.scrollTop = st.y;
  if (!isPage() && Array.isArray(st.cam) && st.cam.every(Number.isFinite)) {
    [S.tx, S.ty, S.scale] = st.cam; S.scale = Math.min(8, Math.max(0.05, S.scale)); applyCamera();
  }
}
const linkOrigin = () => S.links ? S.links.viewer.replace(/\/v\/.*$/, '') : location.origin;
const viewerLink = () => artPath('v', linkOrigin());
const editorLink = () => artPath('e', linkOrigin());
async function showShare() {
  try { S.links = await api('GET', `/api/artifacts/${S.art.meta.id}/links`); } catch (e) { return setStatus(e.message, true); }
  $('#link-viewer').value = viewerLink();
  $('#link-editor').value = editorLink();
  const remote = !/^http:\/\/(127\.0\.0\.1|localhost)[:/]/.test(S.links.viewer);
  $('#share-hint').innerHTML = (remote
    ? 'Anyone on your network with the viewer link can see this artifact (and re-run its model, without saving). '
    : 'These links point at localhost: only this machine can open them. Run <code>artifacts serve --lan</code> to share them. ') +
    'The two differ only in <b>/e/</b> vs <b>/v/</b>; an /e/ link edits only on this machine or a browser you signed in with ' +
    '<a href="#" id="copy-signin">your sign-in link</a> (copy, open once on the other machine, keep it private).';
  $('#copy-signin').onclick = async e => { e.preventDefault(); await navigator.clipboard.writeText(S.links.signin); toast('Sign-in link copied: keep it private'); };
}
$('#btn-share').onclick = e => { e.stopPropagation(); togglePop('pop-share'); if (!$('#pop-share').hidden) showShare(); };
const copyField = async (id, btn) => {
  if (id === 'link-viewer') $('#link-viewer').value = viewerLink();     // what you see right now
  if (id === 'link-editor') $('#link-editor').value = editorLink();
  const t = $('#' + id).value;
  try { await navigator.clipboard.writeText(t); } catch { $('#' + id).select(); document.execCommand('copy'); }
  btn.textContent = 'Copied'; setTimeout(() => { btn.textContent = 'Copy'; }, 1200);
};
$('#copy-viewer').onclick = e => copyField('link-viewer', e.currentTarget);
$('#copy-editor').onclick = e => copyField('link-editor', e.currentTarget);
$('#btn-revoke').onclick = async () => {
  if (!confirm('Revoke the viewer link for this artifact? Anyone holding it loses access; a new link is made.')) return;
  S.links = await api('POST', `/api/artifacts/${S.art.meta.id}/links/revoke`);
  S.art.token = S.links.token; S.tokenIds[S.links.token] = S.art.meta.id;
  showShare(); updateHash(); setStatus('links revoked: old /v/ and /e/ URLs for this artifact stop working');
};
$('#btn-addview').onclick = e => { e.stopPropagation(); togglePop('pop-add'); };
$$('#pop-add .addlist button').forEach(b => b.onclick = async () => {
  togglePop(null);
  const label = b.querySelector('b').textContent;
  const title = prompt(`Name for the new ${label.toLowerCase()}:`, label);
  if (!title || !S.art) return;
  try {
    const { view } = await api('POST', `/api/artifacts/${S.art.meta.id}/views`, { kind: b.dataset.kind, title });
    await refreshArtifact();
    await openView(view);
    if (b.dataset.kind === 'canvas' || b.dataset.kind === 'page' || b.dataset.kind === 'html' || b.dataset.kind === 'markdown') setTool('pen');
  } catch (err) { setStatus(err.message, true); }
});
$('#btn-notes').onclick = e => { e.stopPropagation(); togglePop('pop-notes'); };
$('#btn-info').onclick = e => { e.stopPropagation(); togglePop('pop-info'); };
document.addEventListener('pointerdown', e => { if (!e.target.closest?.('.popwrap')) togglePop(null); }, true);
window.addEventListener('blur', () => setTimeout(() => { if (document.activeElement === S.frame) togglePop(null); }, 0));   // click into the artifact

/* ------------------------------------------------------------------ draw.io editor */
$('#btn-drawio').onclick = openDrawio;
async function openDrawio() {
  const id = S.art.meta.id, view = S.view;
  const xml = await (await fetch(`/a/${id}/${view}?t=${Date.now()}`)).text();
  const origin = new URL(S.config.drawio).origin;
  const dlg = $('#drawio');
  const frame = document.createElement('iframe');
  frame.src = `${S.config.drawio}/?embed=1&proto=json&spin=1&ui=kennedy&libraries=1&saveAndExit=1&noExitBtn=0`;
  $('#drawio-body').replaceChildren(frame);
  dlg.showModal();
  const onMsg = async e => {
    if (e.origin !== origin || e.source !== frame.contentWindow) return;
    let m; try { m = JSON.parse(e.data); } catch { return; }
    if (m.event === 'init') frame.contentWindow.postMessage(JSON.stringify({ action: 'load', xml, autosave: 0, title: view }), origin);
    else if (m.event === 'save') {
      await api('PUT', `/api/artifacts/${id}/file?path=${encodeURIComponent(view)}`, { text: m.xml });
      frame.contentWindow.postMessage(JSON.stringify({ action: 'status', message: 'Saved to artifacts', modified: false }), origin);
      setStatus(`${view} saved from draw.io`);
      if (m.exit) close();
    } else if (m.event === 'exit') close();
  };
  const close = () => { window.removeEventListener('message', onMsg); dlg.close(); $('#drawio-body').replaceChildren(); refreshArtifact(); };
  window.addEventListener('message', onMsg);
}

/* ------------------------------------------------------------------ paste + drop */
async function ensureArtifact(title) {
  if (S.art) return S.art.meta.id;
  const p = await api('POST', '/api/artifacts', { title, blank: false, project: realProject() });
  history.replaceState(null, '', '#' + p.meta.id);
  await loadIndex();
  await openArtifact(p.meta.id);
  return p.meta.id;
}
const fileToDataURL = f => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f); });
async function uploadFiles(files) {
  if (!files.length) return;
  const id = await ensureArtifact('Pasted ' + new Date().toLocaleString());
  let last;
  for (const f of files) {
    try {
      last = (await api('POST', `/api/artifacts/${id}/upload`, { name: f.name, data: await fileToDataURL(f) })).view;
      setStatus(`added ${last}`);
    } catch (e) { setStatus(`${f.name}: ${e.message}`, true); }
  }
  if (last) { await refreshArtifact(); await openView(last); }
}
document.addEventListener('paste', async e => {
  if (VIEW) return;
  if (e.target.closest?.('input, textarea')) return;
  const items = [...(e.clipboardData?.items || [])];
  let files = items.filter(i => i.kind === 'file').map(i => i.getAsFile()).filter(Boolean);
  if (!files.length) files = [...(e.clipboardData?.files || [])];
  if (files.length) { e.preventDefault(); return uploadFiles(files); }
  const text = e.clipboardData?.getData('text/plain').trim() || '';
  if (text.startsWith('<svg') || text.startsWith('<?xml')) {
    e.preventDefault();
    return uploadFiles([new File([text], `pasted-${Date.now()}.svg`, { type: 'image/svg+xml' })]);
  }
});
let dragDepth = 0;
window.addEventListener('dragenter', e => { if (e.dataTransfer?.types.includes('Files')) { dragDepth++; $('#dropzone').hidden = false; } });
window.addEventListener('dragleave', () => { if (--dragDepth <= 0) { dragDepth = 0; $('#dropzone').hidden = true; } });
window.addEventListener('dragover', e => e.preventDefault());
window.addEventListener('drop', e => { e.preventDefault(); if (VIEW) return; dragDepth = 0; $('#dropzone').hidden = true; uploadFiles([...e.dataTransfer.files]); });

/* ------------------------------------------------------------------ handwriting -> LaTeX */
function renderInk() {
  const ul = $('#ink-list');
  const items = S.art?.ink || [];
  $('#ink-count').textContent = items.length || '';
  ul.innerHTML = items.length ? '' : '<li class="hint">Draw a box around handwriting with ∑ (M), or open the pad (K).</li>';
  for (const it of [...items].reverse()) {
    const li = document.createElement('li');
    const id = S.art.meta.id;
    li.innerHTML = `<img src="/a/${id}/${it.png}?t=${it.created}" alt="">
      ${it.latex ? `<div class="tex-render"></div><div class="tex-src">${esc(it.latex)}</div>`
        : `<div class="status ${it.error ? 'err' : ''}">${it.status === 'converting' ? 'converting…' : 'pending'}${it.error ? ': ' + esc(it.error) : ''}</div>
           ${it.status !== 'converting' ? '<div class="hint">No backend? Ask an agent: <code>artifacts guide latex</code></div>' : ''}`}
      <div class="row">
        ${it.latex ? '<button class="mini" data-a="copy">copy</button><button class="mini" data-a="copy$">copy $…$</button>' : ''}
        <button class="mini" data-a="edit">edit</button><button class="mini" data-a="retry">retry</button>
        <span class="spacer"></span><button class="mini" data-a="del">✕</button>
      </div>`;
    if (it.latex) katex.render(it.latex, $('.tex-render', li), { displayMode: true, throwOnError: false });
    li.onclick = async ev => {
      const a = ev.target.dataset.a; if (!a) return;
      const base = `/api/artifacts/${id}/ink/${it.id}`;
      if (a === 'copy') { await navigator.clipboard.writeText(it.latex); setStatus('LaTeX copied'); }
      if (a === 'copy$') { await navigator.clipboard.writeText(`$${it.latex}$`); setStatus('LaTeX copied'); }
      if (a === 'retry') { await api('POST', base + '/convert', {}); refreshArtifact(); }
      if (a === 'del' && confirm('Delete this capture?')) { await api('DELETE', base); refreshArtifact(); }
      if (a === 'edit') {
        const ta = document.createElement('textarea'); ta.rows = 3; ta.value = it.latex || '';
        const ok = document.createElement('button'); ok.className = 'mini'; ok.textContent = 'save';
        li.append(ta, ok); ta.focus();
        ok.onclick = async () => { await api('PUT', base, { latex: ta.value }); refreshArtifact(); };
      }
    };
    ul.appendChild(li);
  }
}
function strokesToInkPNG(strokes) {
  const boxes = strokes.map(bbox);
  const x0 = Math.min(...boxes.map(b => b[0])), y0 = Math.min(...boxes.map(b => b[1]));
  const x1 = Math.max(...boxes.map(b => b[2])), y1 = Math.max(...boxes.map(b => b[3]));
  const pad = 24, w = x1 - x0 + pad * 2, h = y1 - y0 + pad * 2;
  const k = Math.max(1, Math.min(4, 900 / Math.max(w, h)));
  const c = document.createElement('canvas'); c.width = Math.round(w * k); c.height = Math.round(h * k);
  const ctx = c.getContext('2d');
  ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height);
  ctx.setTransform(k, 0, 0, k, (pad - x0) * k, (pad - y0) * k);
  for (const s of strokes) drawStroke(ctx, s.tool === 'pen' ? { ...s, width: Math.max(s.width, 2.5) } : s, '#000');
  return c.toDataURL('image/png');
}
async function mathRegion(r) {
  if (r.w < 0) { r.x += r.w; r.w = -r.w; } if (r.h < 0) { r.y += r.h; r.h = -r.h; }
  const inside = S.strokes.filter(s => { const [a, b, c, d] = bbox(s); return a < r.x + r.w && c > r.x && b < r.y + r.h && d > r.y; });
  if (!inside.length) { setStatus('no strokes inside the box', true); return; }
  setStatus('sending handwriting for conversion…');
  await api('POST', `/api/artifacts/${S.art.meta.id}/ink`, { png: strokesToInkPNG(inside), strokes: inside, source: { view: S.view, tab: S.tab, box: [r.x, r.y, r.w, r.h] } });
  await refreshArtifact();
  togglePop('pop-ink', true);
}
const pad = { strokes: [], cur: null, erase: false };
const padCv = $('#pad-canvas'), padCtx = padCv.getContext('2d');
function openPad() { $('#mathpad').showModal(); redrawPad(); }
$('#btn-mathpad').onclick = openPad;
function padPos(e) { const r = padCv.getBoundingClientRect(); return [(e.clientX - r.left) * padCv.width / r.width, (e.clientY - r.top) * padCv.height / r.height]; }
function redrawPad() { padCtx.clearRect(0, 0, padCv.width, padCv.height); for (const s of pad.strokes) drawStroke(padCtx, s); if (pad.cur?.points) drawStroke(padCtx, pad.cur); }
padCv.addEventListener('pointerdown', e => {
  padCv.setPointerCapture(e.pointerId); e.preventDefault();
  const [x, y] = padPos(e);
  if (pad.erase || e.button === 2 || e.button === 5) { pad.cur = { erase: true }; padEraseAt(x, y); return; }
  pad.cur = { tool: 'pen', color: '#111', width: 4, points: [[x, y, e.pointerType === 'mouse' ? 0.5 : (e.pressure || 0.5)]] };
});
padCv.addEventListener('pointermove', e => {
  if (!pad.cur) return;
  const [x, y] = padPos(e);
  if (pad.cur.erase) return padEraseAt(x, y);
  pad.cur.points.push([x, y, e.pointerType === 'mouse' ? 0.5 : (e.pressure || 0.5)]); redrawPad();
});
const padUp = () => { if (pad.cur?.points) pad.strokes.push(pad.cur); pad.cur = null; redrawPad(); };
padCv.addEventListener('pointerup', padUp); padCv.addEventListener('pointercancel', padUp);
padCv.addEventListener('contextmenu', e => e.preventDefault());
function padEraseAt(x, y) { const n = pad.strokes.length; pad.strokes = pad.strokes.filter(s => !hit(s, x, y, 12)); if (n !== pad.strokes.length) redrawPad(); }
$('#pad-undo').onclick = () => { pad.strokes.pop(); redrawPad(); };
$('#pad-clear').onclick = () => { pad.strokes = []; redrawPad(); };
$('#pad-erase').onclick = () => { pad.erase = !pad.erase; $('#pad-erase').classList.toggle('active', pad.erase); };
$('#pad-convert').onclick = async () => {
  if (!pad.strokes.length) return;
  const id = await ensureArtifact('Math scratch');
  await api('POST', `/api/artifacts/${id}/ink`, { png: strokesToInkPNG(pad.strokes), strokes: pad.strokes, source: { pad: true } });
  pad.strokes = []; redrawPad(); $('#mathpad').close();
  await refreshArtifact();
  togglePop('pop-ink', true);
};
$('#mathpad').addEventListener('keydown', e => {
  if (e.key === 'Enter') { e.preventDefault(); $('#pad-convert').click(); }
  if (e.key.toLowerCase() === 'e') $('#pad-erase').click();
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') $('#pad-undo').click();
});

/* ------------------------------------------------------------------ live refresh */
async function refreshArtifact() {
  if (!S.art) return;
  const p = await api('GET', `/api/artifacts/${S.art.meta.id}`);
  const before = S.art;
  S.art = p;
  const sig = JSON.stringify(p);
  if (sig === S.lastPayload) return;
  S.lastPayload = sig;
  markSeen(p.meta.id);
  renderViewList(); renderInk();
  if (S.texMode) renderTex(); else if (isDrawing()) texStatusIdle();
  if (document.activeElement !== $('#comments')) $('#comments').value = p.comments;
  // an agent may write README.md / description too: refresh the fields unless you're typing in them
  if (!['art-title', 'art-desc', 'art-readme'].includes(document.activeElement?.id)) {
    $('#art-title').value = p.meta.title || ''; $('#art-desc').value = p.meta.description || ''; $('#art-readme').value = p.readme || '';
  }
  const oldV = before.views.find(v => v.name === S.view), newV = p.views.find(v => v.name === S.view);
  if (!newV && p.views.length) return openView(p.views[0].name);
  if (newV && oldV && newV.mtime !== oldV.mtime && (newV.kind === 'wavedrom' || newV.kind === 'drawio') && S.frame) {
    // the editor reloads its own source (and keeps unsaved edits): don't reload the page under the user
    S.viewInfo = newV;
    S.frame.contentWindow.postMessage({ artifacts: 'file-changed' }, '*');
    return;
  }
  if (newV && oldV && newV.mtime !== oldV.mtime) {
    // an agent (or the draw.io editor) changed this view: re-render, keep drawing + camera + tab
    S.viewInfo = newV;
    const [w, h] = [S.w, S.h];
    await renderViewContent();
    if (w !== S.w || h !== S.h) layoutStage();
    setStatus(`${S.view} updated`);
  }
}
async function poll() {
  try {
    const open = S.art && !$('#viewer').hidden ? S.art.meta.id : '';
    const st = await api('GET', '/api/state' + (open && !VIEW ? '?artifact=' + encodeURIComponent(open) : ''));
    if (st.version !== S.version) {
      const first = S.version === null;
      S.version = st.version;
      if (!first && !VIEW) { if (!$('#home').hidden) await loadIndex(); else S.indexStale = true; }
      if (!first && VIEW) await refreshArtifact();       // viewer links: the state is that one artifact's
    }
    if (open && !VIEW && st.artifact !== undefined && st.artifact !== S.artVersion) {
      S.artVersion = st.artifact; S.artVersionId = open;
      await refreshArtifact();     // also on the first poll after opening: catches writes made while it loaded
                                   // (no-op when the payload is unchanged)
    }
  } catch { /* server restarting */ }
  setTimeout(poll, 1200);
}

/* ------------------------------------------------------------------ start + routing
   #~project         browser, showing that project
   #id[/view[/tab]]  viewer for one artifact */
async function route() {
  const em = location.pathname.match(/^\/e\/([\w-]+)\/?$/);
  if (VIEW || em) {
    const [view, tab] = location.hash.slice(1).split('/').map(decodeURIComponent);
    const id = VIEW ? MODE.artifact : (S.tokenIds[em[1]] || (em[1] === MODE.token ? MODE.artifact : null));
    if (!id) return location.reload();
    if (id !== S.art?.meta.id) return openArtifact(id, view, tab || '');
    if (view && view !== S.view) return openView(view, { tab: tab || '' });
    if ((tab || '') !== S.tab && S.frame) S.frame.contentWindow.postMessage({ artifacts: 'hash', hash: tab || '' }, '*');
    return;
  }
  const h = decodeURIComponent(location.hash.slice(1));
  if (!h || h.startsWith('~')) return goHome(h.slice(1) || S.project);
  const [id, view, tab] = location.hash.slice(1).split('/').map(decodeURIComponent);
  if (!S.artifacts.some(a => a.id === id)) await loadIndex();
  if (!S.artifacts.some(a => a.id === id)) return goHome();
  if (id !== S.art?.meta.id) return openArtifact(id, view, tab || '');
  if (view && view !== S.view) return openView(view, { tab: tab || '' });
  if ((tab || '') !== S.tab && S.frame) S.frame.contentWindow.postMessage({ artifacts: 'hash', hash: tab || '' }, '*');
}
window.addEventListener('hashchange', route);
window.addEventListener('popstate', route);
(async () => {
  setTool('cursor'); setWidth(3);
  S.config = await api('GET', '/api/config');
  try {     // ?s=<json>: the exact state the URL was made at (model params + cycle, scroll, camera, zoom)
    const st = JSON.parse(new URLSearchParams(location.search).get('s') || 'null');
    const view = decodeURIComponent(location.hash.slice(1).split('/')[0] || '');
    if (st && typeof st === 'object' && (VIEW || MODE.token)) S.init = { view, st, done: false };
  } catch { /* ignore a mangled link */ }
  if (VIEW) { document.body.classList.add('viewer-only'); await route(); poll(); return; }
  await loadIndex();
  await route();
  poll();
})();
