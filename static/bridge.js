/* Injected into every iframe view by the artifacts server. Reports the page's size, its current tab and any
   view state to the viewer so drawings stay attached to the right tab. Harmless outside the viewer. */
(function () {
  var de = document.documentElement;
  if (!de.hasAttribute('data-theme')) de.setAttribute('data-theme', 'light');
  if (window.parent === window) return;
  function tab() {
    var h = decodeURIComponent(location.hash.slice(1));
    if (h) return h;
    var t = document.querySelector('[role=tab][aria-selected=true]');
    if (t) return 'tab-' + (t.id || t.textContent.trim()).slice(0, 40);
    return '';
  }
  var last = '';
  function post() {
    var b = document.body, sz = window.__artifactsSize, w = 0, h = 0;
    if (sz) { w = sz.w; h = sz.h; }
    else if (b) {
      var cs = getComputedStyle(b);
      h = Math.ceil(b.scrollHeight + parseFloat(cs.marginTop) + parseFloat(cs.marginBottom));
      var m = document.querySelector('meta[name="artifacts:width"]');
      w = m ? +m.content : 0;
    }
    var msg = { artifacts: 'state', w: w, h: h, tab: tab(), state: window.__artifactsState || null };
    var s = JSON.stringify(msg);
    if (s !== last) { last = s; parent.postMessage(msg, '*'); }
  }
  addEventListener('load', post);
  addEventListener('hashchange', post);
  addEventListener('click', function () { setTimeout(post, 60); }, true);
  setInterval(post, 600);
  // tool shortcuts typed while focus is inside the page still reach the viewer (unless the page used the key)
  addEventListener('keydown', function (e) {
    var t = e.target;
    // pages the viewer zooms (draw.io): Ctrl +/- /0 zoom the canvas instead of the browser
    if ((e.ctrlKey || e.metaKey) && !e.altKey && window.__artifactsForwardWheel && ['=', '+', '-', '_', '0'].indexOf(e.key) >= 0) {
      e.preventDefault();
      parent.postMessage({ artifacts: 'key', key: e.key, ctrl: true }, '*');
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || e.key === ' ') return;
    if (t && t.closest && t.closest('input,textarea,select,[contenteditable],[contenteditable=true]')) return;
    if (e.key.length !== 1 && e.key !== 'Escape') return;
    setTimeout(function () { if (!e.defaultPrevented) parent.postMessage({ artifacts: 'key', key: e.key }, '*'); }, 0);
  });
  // pages that don't scroll themselves (the draw.io editor) let the viewer pan / zoom them
  addEventListener('wheel', function (e) {
    if (!window.__artifactsForwardWheel) return;
    e.preventDefault();
    var k = e.deltaMode === 1 ? 16 : 1;
    parent.postMessage({ artifacts: 'wheel', x: e.clientX, y: e.clientY, dx: e.deltaX * k, dy: e.deltaY * k,
      ctrl: e.ctrlKey || e.metaKey, shift: e.shiftKey }, '*');
  }, { passive: false });
  addEventListener('message', function (e) {
    if (e.source !== parent || !e.data) return;
    if (e.data.artifacts === 'hash' && location.hash.slice(1) !== e.data.hash) location.hash = e.data.hash;
  });
})();
