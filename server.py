#!/usr/bin/env python3
"""artifacts server: viewer for agent-made artifacts (HTML pages, draw.io, Python models, WaveDrom...) with a
drawing layer on top. Python stdlib only (+ Pillow for composites of HTML/draw.io/model views).

    ./server.py [--port 8765]        then open http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hmac
import html
import json
import mimetypes
import os
import queue
import re
import sys
import threading
import traceback
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import artlib as A  # noqa: E402
import hw2latex  # noqa: E402
import sketchfig  # noqa: E402

STATIC = A.REPO / "static"
VENDOR = STATIC / "vendor"
MAX_BODY = 80 * 1024 * 1024
PORT = A.PORT

# Served from static/vendor/ when present (./vendor.sh), else redirected to the CDN.
CDN = {
    "marked.min.js": "https://cdn.jsdelivr.net/npm/marked@15/marked.min.js",
    "katex.min.js": "https://cdn.jsdelivr.net/npm/katex@0.16/dist/katex.min.js",
    "katex.min.css": "https://cdn.jsdelivr.net/npm/katex@0.16/dist/katex.min.css",
    "wavedrom.min.js": "https://cdn.jsdelivr.net/npm/wavedrom@3/wavedrom.min.js",
    "wavedrom-skin.js": "https://cdn.jsdelivr.net/npm/wavedrom@3/skins/default.js",
    "drawio-viewer.min.js": "https://viewer.diagrams.net/js/viewer-static.min.js",
}
DRAWIO_EDITOR = os.environ.get("ARTIFACTS_DRAWIO_URL", "https://embed.diagrams.net")

for ext in (".tex", ".yaml", ".yml", ".py", ".drawio", ".csv"):
    mimetypes.add_type("text/plain", ext)
mimetypes.add_type("text/markdown", ".md")
mimetypes.add_type("text/javascript", ".js")

BRIDGE = (STATIC / "bridge.js").read_text()


def init_state(q) -> dict | None:
    """?init=<json>: the view state a shared link was made at (model params + cycle, wave zoom...)."""
    try:
        v = json.loads(q.get("init") or "null")
        return v if isinstance(v, dict) and len(q["init"]) < 8000 else None
    except (ValueError, KeyError):
        return None


def _msg_page(title, body):
    return (f"<!DOCTYPE html><meta charset=utf-8><title>{title}</title><body style=\"font:15px/1.5 system-ui,sans-serif;"
            f"max-width:520px;margin:15vh auto;color:#14161a\"><h2 style=\"font-weight:600\">{title}</h2><p>{body}</p>")


NO_EDITOR_PAGE = _msg_page("Editor link needed", "This artifacts server only opens the editor for its owner. "
                           "Ask them for a viewer link (to look) or an editor link (to edit).")
NO_SHARE_PAGE = _msg_page("Link not found", "This viewer link doesn't exist any more: the owner may have revoked it.")


def decode_data_url(s: str) -> bytes:
    m = re.match(r"data:[^;,]*(;base64)?,(.*)$", s, re.S)
    if not m:
        raise ValueError("expected a data: URL")
    return base64.b64decode(m.group(2)) if m.group(1) else unquote(m.group(2)).encode()


def inject_bridge(doc: str, extra: str = "") -> str:
    tag = f"<script>{BRIDGE}</script>{extra}"
    m = re.search(r"<head[^>]*>", doc, re.I)
    if m:
        return doc[:m.end()] + tag + doc[m.end():]
    m = re.search(r"<html[^>]*>", doc, re.I)
    if m:
        return doc[:m.end()] + "<head>" + tag + "</head>" + doc[m.end():]
    return tag + doc


# ---------------------------------------------------------------- composites (background)
_jobs: "queue.Queue[tuple]" = queue.Queue()
_pending: set = set()
_pending_lock = threading.Lock()


def _composite_worker():
    while True:
        job = _jobs.get()
        with _pending_lock:
            _pending.discard(job)
        aid, view, tab = job
        try:
            A.make_frame_composite(aid, view, tab, PORT)
            A.log_event(aid, "composite", view=view, tab=tab or None)
        except Exception as e:  # noqa: BLE001
            print(f"composite failed for {aid}/{view}#{tab}: {e}", file=sys.stderr)
        A.write_feedback(aid)


def queue_composite(aid, view, tab):
    job = (aid, view, tab)
    with _pending_lock:
        if job in _pending:
            return
        _pending.add(job)
    _jobs.put(job)


API_INDEX = {
    "about": "artifacts viewer API. Agents: prefer the `artifacts` CLI (same operations, better errors). Writes need "
             "the header `X-Artifacts: 1`. Errors are JSON {error}. 400 bad input, 403 no access, 404 not found.",
    "endpoints": {
        "GET /api/projects": "projects", "POST /api/projects": "create {name, title?, description?}",
        "PATCH /api/projects/<name>": "rename {title?, description?}", "DELETE /api/projects/<name>": "to trash",
        "GET /api/artifacts?project=": "artifacts", "POST /api/artifacts": "create {title, description?, tags?, project?}",
        "GET /api/artifacts/<id>": "metadata, views, comments, ink",
        "PATCH /api/artifacts/<id>": "{title?, description?, main?, tags?, project?, pinned?, archived?}",
        "DELETE /api/artifacts/<id>": "to trash", "DELETE /api/artifacts/<id>/views?view=": "one view to trash",
        "POST /api/artifacts/<id>/views": "new view {kind, title}", "PUT /api/artifacts/<id>/file?path=": "write a text view {text}",
        "PUT /api/artifacts/<id>/sketch?view=&tab=": "save a drawing layer", "POST /api/artifacts/<id>/sim/run?view=": "run a model {params}",
        "POST /api/artifacts/<id>/sim/wave?view=": "write a generated waveform", "GET /api/artifacts/<id>/links": "share links",
        "PUT /api/artifacts/<id>/readme": "{text}", "PUT /api/artifacts/<id>/comments": "{text}",
        "GET /api/trash": "deleted items", "POST /api/trash/<entry>/restore": "restore",
        "GET /api/events?since=&artifact=&project=&limit=": "recent user actions",
        "GET /api/search?q=&project=": "ids of artifacts whose text contains every word",
        "GET /api/state?artifact=": "{version (index), artifact (deep version of one artifact)}",
        "GET /a/<id>/<path>": "raw file", "GET /view/<id>/<view>": "rendered view",
    },
}


class H(BaseHTTPRequestHandler):
    server_version = "artifacts/0.2"

    def log_message(self, fmt, *args):
        if "/api/state" not in str(args[0] if args else ""):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def send(self, code=200, body=b"", ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def err(self, code, msg):
        self.send(code, {"error": msg})

    def body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def send_file(self, p: Path, headers=None):
        if not p.is_file():
            return self.err(404, f"not found: {p.name}")
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("image/svg+xml", "application/json"):
            ctype += "; charset=utf-8"
        self.send(200, p.read_bytes(), ctype, headers)

    # ---------------------------------------------------------------- access
    # Editor (the whole app, all writes): this machine through a loopback Host, or anyone holding the editor key
    # cookie (set by an editor link /e/<key>). Viewer links /v/<token>/...: one artifact, read-only, nothing
    # private. /static and /vendor are public code.
    def is_local(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1") and host in ("127.0.0.1", "localhost", "[::1]")

    def has_editor_cookie(self) -> bool:
        c = SimpleCookie(self.headers.get("Cookie") or "")
        return "artifacts_key" in c and hmac.compare_digest(c["artifacts_key"].value.encode(), A.editor_key().encode())

    def route(self, method):
        u = urlparse(self.path)
        path, q = unquote(u.path), {k: v[-1] for k, v in parse_qs(u.query).items()}
        try:
            if method not in ("GET", "HEAD") and self.headers.get("X-Artifacts") != "1":
                return self.err(403, "writes need the header `X-Artifacts: 1` (blocks cross-site requests); GET /api lists endpoints")
            m = re.fullmatch(r"/v/([A-Za-z0-9_-]{8,})(/.*)?", u.path)
            if m:
                return self.route_viewer(method, m.group(1), unquote(m.group(2) or ""), q)
            if method in ("GET", "HEAD") and path.startswith(("/static/", "/vendor/")):
                return self.dispatch(method, path, q)
            m = re.fullmatch(r"/key/([A-Za-z0-9_-]+)", u.path)       # sign a browser in as editor (sets a cookie)
            if m and method == "GET":
                if not hmac.compare_digest(m.group(1).encode(), A.editor_key().encode()):
                    return self.err(403, "invalid editor key")
                return self.send(302, b"", headers={"Location": "/", "Set-Cookie":
                                 f"artifacts_key={A.editor_key()}; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000"})
            if not (self.is_local() or self.has_editor_cookie()):
                return self.send(403, NO_EDITOR_PAGE, "text/html; charset=utf-8")
            # editor URL for one artifact: /e/<token>/?s=<state>#view/tab, identical to its viewer URL but for e/v.
            # The token only names the artifact; editing rights come from the checks above.
            m = re.fullmatch(r"/e/([A-Za-z0-9_-]{8,})(/.*)?", u.path)
            if m and method in ("GET", "HEAD"):
                aid = A.resolve_share(m.group(1))
                if not aid:
                    return self.send(404, NO_SHARE_PAGE, "text/html; charset=utf-8")
                if not m.group(2):
                    return self.send(302, b"", headers={"Location": f"/e/{m.group(1)}/" + (f"?{u.query}" if u.query else "")})
                if m.group(2) not in ("/", "/index.html"):
                    return self.err(404, "editor APIs live at the root")
                mode = json.dumps({"mode": "edit", "artifact": aid, "token": m.group(1)}).replace("</", "<\\/")
                page = (STATIC / "index.html").read_text().replace(
                    "<script src=\"/static/app.js\">", f"<script>window.ARTIFACTS_MODE={mode};</script>\n<script src=\"/static/app.js\">")
                return self.send(200, page, "text/html; charset=utf-8")
            return self.dispatch(method, path, q)
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            return self.err(400, str(e))
        except FileNotFoundError as e:
            return self.err(404, str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self.err(500, f"{type(e).__name__}: {e}")

    do_GET = lambda self: self.route("GET")  # noqa: E731
    do_HEAD = lambda self: self.route("HEAD")  # noqa: E731
    do_POST = lambda self: self.route("POST")  # noqa: E731
    do_PUT = lambda self: self.route("PUT")  # noqa: E731
    do_PATCH = lambda self: self.route("PATCH")  # noqa: E731
    do_DELETE = lambda self: self.route("DELETE")  # noqa: E731

    # ---------------------------------------------------------------- viewer links
    def route_viewer(self, method, token, rest, q):
        aid = A.resolve_share(token)
        if not aid:
            return self.send(404, NO_SHARE_PAGE, "text/html; charset=utf-8")
        base = f"/v/{token}"

        def mine(other):
            if other != aid:
                raise PermissionError("this link only opens one artifact")
            return aid
        try:
            if method in ("GET", "HEAD"):
                if rest == "":
                    return self.send(302, b"", headers={"Location": base + "/"})
                if rest in ("/", "/index.html"):
                    mode = json.dumps({"mode": "view", "artifact": aid, "base": base}).replace("</", "<\\/")
                    page = (STATIC / "index.html").read_text().replace(
                        "<script src=\"/static/app.js\">", f"<script>window.ARTIFACTS_MODE={mode};</script>\n<script src=\"/static/app.js\">")
                    return self.send(200, page, "text/html; charset=utf-8")
                if rest == "/api/config":
                    return self.send(200, {"mode": "view", "artifact": aid, "base": base})
                if rest == "/api/state":
                    return self.send(200, {"version": f"{A.tree_mtime(A.art_dir(aid)):.3f}"})
                m = re.fullmatch(r"/api/artifacts/([^/]+)", rest)
                if m:
                    return self.send(200, self.viewer_payload(mine(m.group(1))))
                m = re.fullmatch(r"/api/artifacts/([^/]+)/sim/describe", rest)
                if m:
                    return self.send(200, A.run_model(mine(m.group(1)), q["view"], ["--describe"], timeout=30))
                m = re.fullmatch(r"/(a|view)/([^/]+)/(.+)", rest)
                if m:
                    mine(m.group(2))
                    if not A.viewer_may_read(m.group(3)):
                        return self.err(404, "not shared")
                    if m.group(1) == "a":
                        return self.send_file(A.safe_join(A.art_dir(aid), m.group(3)))
                    return self.serve_view(aid, m.group(3), q, base=base, readonly=True)
            elif method == "POST":
                m = re.fullmatch(r"/api/artifacts/([^/]+)/sim/run", rest)
                if m:
                    return self.sim_run(mine(m.group(1)), q["view"], self.body(), persist=False)
            return self.err(404, "not available through a viewer link")
        except PermissionError as e:
            return self.err(403, str(e))

    def viewer_payload(self, aid):
        meta = A.read_meta(aid)
        views = [{"name": v["name"], "kind": v["kind"], "mtime": v["mtime"], "has_sketch": False, "tabs": []}
                 for v in A.list_views(aid)]
        return {"meta": {k: meta.get(k) for k in ("id", "title", "description", "main", "project")},
                "views": views, "ink": [], "comments": "", "latex": A.latex_items(aid), "readme": A.read_text(A.art_dir(aid) / "README.md", 200_000),
                "dir": ""}

    # ---------------------------------------------------------------- routing
    def dispatch(self, method, path, q):
        if method in ("GET", "HEAD"):
            if path in ("/", "/index.html"):
                return self.send_file(STATIC / "index.html")
            if path.startswith("/static/"):
                return self.send_file(A.safe_join(STATIC, path[8:]))
            if path.startswith("/vendor/"):
                name = path[8:]
                local = A.safe_join(VENDOR, name)
                if local.is_file():
                    return self.send_file(local, {"Access-Control-Allow-Origin": "*"})
                if name in CDN:
                    return self.send(302, b"", headers={"Location": CDN[name]})
                return self.err(404, name)
            if path == "/api/state":
                # index: any card changed (cheap, shallow); artifact: deep version of the one open in the viewer
                st = {"version": A.index_version()}
                if q.get("artifact"):
                    try:
                        st["artifact"] = f"{A.tree_mtime(A.art_dir(q['artifact'])):.3f}"
                    except (FileNotFoundError, ValueError):
                        st["artifact"] = None
                return self.send(200, st)
            if path == "/api/search":                 # full text (README, notes ...): ids of matching artifacts
                return self.send(200, [m["id"] for m in A.search_artifacts(q.get("q", ""), q.get("project"))])
            if path == "/api/config":
                return self.send(200, {"drawio": DRAWIO_EDITOR, "workspace": str(A.WORKSPACE)})
            if path == "/api/projects":
                return self.send(200, A.list_projects())
            if path == "/api/artifacts":
                return self.send(200, A.list_artifacts(q.get("project")))
            if path == "/api/events":
                return self.send(200, A.read_events(q.get("since"), q.get("artifact"), int(q.get("limit", 50)),
                                                    q.get("project")))
            if path == "/api":
                return self.send(200, API_INDEX)
            if path == "/api/trash":
                return self.send(200, A.list_trash())
            if path == "/api/hw-backends":
                return self.send(200, {"order": hw2latex.default_order(), "available": hw2latex.available()})
            m = re.fullmatch(r"/api/artifacts/([^/]+)", path)
            if m:
                return self.send(200, self.payload(m.group(1)))
            m = re.fullmatch(r"/a/([^/]+)/(.+)", path)
            if m:
                return self.send_file(A.safe_join(A.art_dir(m.group(1)), m.group(2)))
            m = re.fullmatch(r"/view/([^/]+)/(.+)", path)
            if m:
                return self.serve_view(m.group(1), m.group(2), q)
            m = re.fullmatch(r"/api/artifacts/([^/]+)/sim/describe", path)
            if m:
                out = A.run_model(m.group(1), q["view"], ["--describe"], timeout=30)
                return self.send(200, out)
            m = re.fullmatch(r"/api/artifacts/([^/]+)/links", path)
            if m:
                return self.send(200, A.links(m.group(1), PORT))
            return self.err(404, path)

        m = re.fullmatch(r"/api/trash/([^/]+)/restore", path)
        if m and method == "POST":
            return self.send(200, A.restore(m.group(1)))
        m = re.fullmatch(r"/api/projects/([^/]+)", path)
        if m and method == "DELETE":               # moves to workspace/.trash (restorable)
            return self.send(200, {"trash": A.trash_project(m.group(1))})
        if m and method == "PATCH":
            b, pj = self.body(), A.project_dir(m.group(1)) / "project.json"
            if not pj.parent.is_dir():
                raise FileNotFoundError(f"no project {m.group(1)}")
            meta = A.read_project(m.group(1))
            for k in ("title", "description"):
                if isinstance(b.get(k), str):
                    meta[k] = b[k].strip() or meta.get(k)
            A.atomic_write(pj, json.dumps(meta, indent=2) + "\n")
            return self.send(200, A.read_project(m.group(1)))
        if method == "POST" and path == "/api/projects":
            b = self.body()
            name = A.slugify(b.get("name") or b.get("title") or "")
            if (A.PROJECTS / name).exists():
                raise ValueError(f"project {name} already exists")
            A.ensure_project(name, title=b.get("title") or None, description=b.get("description", ""))
            return self.send(201, A.read_project(name))

        if method == "POST" and path == "/api/artifacts":
            b = self.body()
            aid = A.create_artifact(b.get("title") or "untitled", b.get("description", ""), b.get("tags"),
                                    blank=bool(b.get("blank", True)), project=b.get("project"))
            return self.send(201, self.payload(aid))

        m = re.fullmatch(r"/api/artifacts/([^/]+)(?:/(.*))?", path)
        if not m:
            return self.err(404, path)
        aid, sub = m.group(1), m.group(2) or ""
        d = A.art_dir(aid)
        if not (d / "artifact.json").exists():
            raise FileNotFoundError(f"no artifact {aid}")

        if method == "DELETE" and sub == "":         # moves to workspace/.trash (restorable)
            return self.send(200, {"trash": A.trash_artifact(aid)})
        if method == "DELETE" and sub == "views":
            return self.send(200, {"trash": A.trash_view(aid, q["view"])})
        if method == "PATCH" and sub == "":
            b = self.body()
            if b.get("project") and b["project"] != A.project_of(aid):
                A.move_artifact(aid, b["project"])
            meta = A.read_meta(aid)
            for k in ("title", "description", "main"):
                if k in b:
                    meta[k] = b[k]
            if "tags" in b:
                if not isinstance(b["tags"], list):
                    raise ValueError("tags must be a list")
                meta["tags"] = sorted({A.slugify(str(t)) for t in b["tags"] if str(t).strip()})[:30]
            for k in ("pinned", "archived"):       # organisation flags; archiving hides, never deletes
                if k in b:
                    meta[k] = bool(b[k])
            A.write_meta(aid, meta)
            return self.send(200, self.payload(aid))
        if method == "PUT" and sub == "sketch":
            return self.save_sketch(aid, q["view"], q.get("tab", ""), self.body())
        if method == "POST" and sub == "latex":
            return self.page_latex(aid, self.body())
        if method == "POST" and sub == "pages":       # grow a grid drawing page (ink reached the bottom)
            b = self.body()
            return self.send(200, {"pages": A.set_pages(aid, b["view"], int(b["pages"]))})
        if method == "POST" and sub == "views":
            b = self.body()
            return self.send(201, {"view": A.new_view(aid, b.get("kind", ""), (b.get("title") or "").strip())})
        if method == "POST" and sub == "upload":
            return self.upload(aid, self.body())
        if method == "PUT" and sub == "file":
            return self.save_text_file(aid, q["path"], self.body())
        if method == "POST" and sub == "sim/run":
            return self.sim_run(aid, q["view"], self.body())
        if method == "POST" and sub == "sim/wave":     # deterministic WaveDrom file from a fresh model run
            b = self.body()
            try:
                p = A.write_wave(aid, q["view"], b.get("name"), params=b.get("params") or {}, start=int(b.get("start") or 0),
                                 end=int(b["end"]) if b.get("end") is not None else None, signals=b.get("signals"),
                                 cycles=int(b["cycles"]) if b.get("cycles") else None)
            except RuntimeError as e:
                return self.err(422, str(e))
            return self.send(201, {"view": p.name})
        if method == "POST" and sub == "links/revoke":
            A.revoke_share(aid)
            A.log_event(aid, "viewer-link-revoked")
            return self.send(200, A.links(aid, PORT))
        if method == "PUT" and sub == "readme":
            A.atomic_write(d / "README.md", self.body().get("text", ""))
            A.log_event(aid, "readme")
            return self.send(200, {"ok": True})
        if method == "PUT" and sub == "comments":
            A.atomic_write(d / "comments.md", self.body().get("text", ""))
            A.log_event(aid, "comments")
            A.write_feedback(aid)
            return self.send(200, {"ok": True})
        if method == "POST" and sub == "ink":
            return self.new_ink(aid, self.body())
        m2 = re.fullmatch(r"ink/(ink-\d+)(/convert)?", sub)
        if m2:
            iid = m2.group(1)
            if method == "POST" and m2.group(2):
                self.start_convert(aid, iid, self.body().get("backends"))
                return self.send(202, {"ok": True})
            if method == "PUT":
                A.atomic_write(d / "ink" / f"{iid}.tex", self.body()["latex"].strip() + "\n")
                A.log_event(aid, "ink-edited", ink=iid)
                A.write_feedback(aid)
                return self.send(200, {"ok": True})
            if method == "DELETE":
                for ext in ("png", "json", "tex"):
                    (d / "ink" / f"{iid}.{ext}").unlink(missing_ok=True)
                A.write_feedback(aid)
                return self.send(200, {"ok": True})
        return self.err(404, path)

    # ---------------------------------------------------------------- views in iframes
    def serve_view(self, aid, rel, q, base="", readonly=False):
        d = A.art_dir(aid)
        p = A.safe_join(d, rel)
        kind = A.view_kind(rel)
        # sandboxed frames have an opaque origin ("null"): let them fetch their own sibling files
        cors = {"Access-Control-Allow-Origin": "null"}
        if kind == "html":
            return self.send(200, inject_bridge(p.read_text(errors="replace")), "text/html; charset=utf-8", cors)
        if kind == "drawio":
            return self.send(200, self.drawio_page(aid, rel, p, q, base, readonly), "text/html; charset=utf-8")
        if kind == "sim":
            return self.send(200, self.player_page(aid, rel, q, base, readonly), "text/html; charset=utf-8")
        if kind == "wavedrom":
            return self.send(200, self.wave_page(aid, rel, p, q, base, readonly), "text/html; charset=utf-8")
        if kind in ("markdown", "latex") and q.get("shot") == "1":   # laid out like the viewer, for composites
            cfg_js = json.dumps({"kind": kind, "text": p.read_text(errors="replace")}).replace("</", "<\\/")
            return self.send(200, (STATIC / "doc.html").read_text().replace("/*CONFIG*/", f"window.ARTIFACTS_CONFIG={cfg_js};"),
                             "text/html; charset=utf-8")
        return self.send_file(p, cors)

    def drawio_page(self, aid, view, p: Path, q, base="", readonly=False) -> str:
        """In-place draw.io editor (mxGraph from the draw.io viewer bundle). Source inlined for screenshots."""
        cfg = {"artifact": aid, "view": view, "text": p.read_text(errors="replace"), "shot": q.get("shot") == "1",
               "base": base, "readonly": readonly, "init": init_state(q)}
        page = (STATIC / "drawio.html").read_text()
        cfg_js = json.dumps(cfg).replace("</", "<\\/")
        return inject_bridge(page.replace("/*CONFIG*/", f"window.ARTIFACTS_CONFIG={cfg_js};"))

    def player_page(self, aid, view, q, base="", readonly=False) -> str:
        cfg = {"artifact": aid, "view": view, "frame": int(q["frame"]) if q.get("frame", "").isdigit() else None,
               "shot": q.get("shot") == "1", "base": base, "readonly": readonly, "init": init_state(q)}
        rtl_dir = A.art_dir(aid) / "rtl"
        cfg["rtl"] = sorted(p.name for p in rtl_dir.glob("*.json")) if rtl_dir.is_dir() else []
        try:
            cfg["source"] = A.model_sources(aid, view)
            if readonly:                  # don't reveal where things live on the owner's disk
                for f in cfg["source"]:
                    f["path"] = f["name"]
        except OSError as e:
            cfg["source"] = [{"name": view, "path": "", "role": "view", "text": f"# could not read source: {e}"}]
        if cfg["shot"]:  # screenshots can't wait for fetches: inline the last run
            last = A.art_dir(aid) / "sim" / f"{A.layer_key(view)}.last.json"
            if last.exists():
                cfg["last"] = json.loads(last.read_text())
        page = (STATIC / "player.html").read_text()
        cfg_js = json.dumps(cfg).replace("</", "<\\/")
        return inject_bridge(page.replace("/*CONFIG*/", f"window.ARTIFACTS_CONFIG={cfg_js};"))

    def wave_page(self, aid, view, p: Path, q, base="", readonly=False) -> str:
        """WaveDrom editor: rendered timing diagram + editable source. The source is inlined so screenshots
        render without a fetch."""
        cfg = {"artifact": aid, "view": view, "text": p.read_text(errors="replace"), "shot": q.get("shot") == "1",
               "zoom": q.get("zoom"), "base": base, "readonly": readonly, "init": init_state(q),
               "generated": A.wave_status(aid, p)}
        page = (STATIC / "wave.html").read_text()
        cfg_js = json.dumps(cfg).replace("</", "<\\/")
        return inject_bridge(page.replace("/*CONFIG*/", f"window.ARTIFACTS_CONFIG={cfg_js};"))

    # ---------------------------------------------------------------- handlers
    def payload(self, aid):
        d = A.art_dir(aid)
        if not (d / "artifact.json").exists():
            raise FileNotFoundError(f"no artifact {aid}")
        c = d / "comments.md"
        return {"meta": A.read_meta(aid), "token": A.share_token(aid), "views": A.list_views(aid), "ink": A.ink_items(aid),
                "latex": A.latex_items(aid),
                "comments": c.read_text() if c.exists() else "", "readme": A.read_text(d / "README.md", 200_000),
                "dir": str(d)}

    def save_sketch(self, aid, view, tab, b):
        A.safe_join(A.art_dir(aid), view)
        sp = A.sketch_paths(aid, view, tab)
        sp["json"].parent.mkdir(exist_ok=True)
        doc = {"view": view, "tab": tab, "width": b.get("width"), "height": b.get("height"), "updated": A.now(),
               "coords": "artifact pixels; origin = view top-left; negative or beyond width/height = margin notes",
               "state": b.get("state"), "export_box": b.get("export_box"), "export_scale": b.get("export_scale"),
               "strokes": b.get("strokes", [])}
        A.atomic_write(sp["json"], json.dumps(doc, indent=1))
        if b.get("png"):
            A.atomic_write(sp["png"], decode_data_url(b["png"]))
        if b.get("composite"):
            A.atomic_write(sp["composite"], decode_data_url(b["composite"]))
        elif A.view_kind(view) in A.SHOT_KINDS and doc["strokes"]:
            queue_composite(aid, view, tab)
        else:
            sp["composite"].unlink(missing_ok=True)
        A.log_event(aid, "sketch", view=view, tab=tab or None, strokes=len(doc["strokes"]))
        A.write_feedback(aid)
        return self.send(200, {"ok": True})

    def upload(self, aid, b):
        d = A.art_dir(aid)
        data = decode_data_url(b["data"])
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", b.get("name") or "")
        mime = re.match(r"data:([^;,]*)", b["data"]).group(1) if b["data"].startswith("data:") else ""
        if not name or name.startswith("image"):  # clipboard images arrive as image.png
            ext = mimetypes.guess_extension(mime) or ".png"
            name = f"paste-{dt.datetime.now():%Y%m%d-%H%M%S}{'.jpg' if ext == '.jpe' else ext}"
        kind = A.view_kind(name)
        if kind not in A.UPLOAD_KINDS:
            raise ValueError(f"unsupported file type: {name}")
        target_dir = d / "pastes" if kind == "image" else d
        target_dir.mkdir(exist_ok=True)
        target = target_dir / name
        stem, suf, n = target.stem, target.suffix, 2
        while target.exists():
            target, n = target_dir / f"{stem}-{n}{suf}", n + 1
        target.write_bytes(data)
        rel = str(target.relative_to(d))
        meta = A.read_meta(aid)
        if not meta.get("main"):
            meta["main"] = rel
            A.write_meta(aid, meta)
        A.log_event(aid, "paste" if kind == "image" else "upload", file=rel)
        A.write_feedback(aid)
        return self.send(201, {"view": rel})

    def save_text_file(self, aid, rel, b):
        """Used by the draw.io editor and the WaveDrom editor to write their file back."""
        kind = A.view_kind(rel)
        if kind not in ("drawio", "wavedrom"):
            raise ValueError("only .drawio and .wave.json files can be written here")
        A.atomic_write(A.safe_join(A.art_dir(aid), rel), b["text"])
        A.log_event(aid, "edit", file=rel, via=f"{kind}-editor")
        A.write_feedback(aid)
        return self.send(200, {"ok": True})

    def sim_run(self, aid, view, b, persist=True):
        if A.view_kind(view) != "sim":
            raise ValueError("not a model view")
        args = ["--params", json.dumps(b.get("params") or {})]
        if b.get("cycles"):
            args += ["--cycles", str(int(b["cycles"]))]
        try:
            trace = json.loads(A.run_model(aid, view, args))
        except RuntimeError as e:
            return self.err(422, str(e))
        if not persist:                     # viewer-link runs: play with the model, change nothing
            return self.send(200, trace)
        simdir = A.art_dir(aid) / "sim"
        simdir.mkdir(exist_ok=True)
        A.atomic_write(simdir / f"{A.layer_key(view)}.last.json",
                       json.dumps({"view": view, "time": A.now(), "params": trace["meta"]["params"], "trace": trace}))
        A.log_event(aid, "sim-run", view=view, params=trace["meta"]["params"],
                    failures=trace["summary"]["failures"])
        return self.send(200, trace)

    def page_latex(self, aid, b):
        """Convert a whole drawing / notes page (PNG rendered by the viewer: page + ink) into tex/<view>.tex."""
        view = b["view"]
        if A.view_kind(view) not in ("svg", "image"):
            raise ValueError("LaTeX conversion is for drawing / notes pages")
        d = A.art_dir(aid) / "tex"
        d.mkdir(exist_ok=True)
        key = re.sub(r"\.[A-Za-z0-9]+$", "", A.layer_key(view))     # notes.svg -> tex/notes.tex
        png, meta_p = d / f"{key}.png", d / f"{key}.json"
        shots = b.get("pngs") or [b["png"]]                           # one image per letter page
        for old in d.glob(f"{key}-p*.png"):                           # our own renders of an earlier conversion
            old.unlink()
        pngs = []
        for k, data in enumerate(shots[:A.MAX_PAGES]):
            f = png if k == 0 else d / f"{key}-p{k + 1}.png"
            f.write_bytes(decode_data_url(data))
            pngs.append(f)

        def setinfo(**kw):
            info = json.loads(meta_p.read_text()) if meta_p.exists() else {"view": view}
            info.update(kw, updated=A.now())
            A.atomic_write(meta_p, json.dumps(info))

        def run():
            tex, used, notes = hw2latex.convert_page(pngs if len(pngs) > 1 else png, b.get("backends"))
            if tex:
                try:                                     # drawings -> figures cropped from the real ink
                    sk = A.sketch_paths(aid, view)["json"]
                    strokes = json.loads(sk.read_text()).get("strokes", []) if sk.exists() else []
                    tex, figs = sketchfig.apply(tex, strokes, d, key)
                except Exception as e:  # noqa: BLE001 - never lose the transcription over a figure
                    notes.append(f"figures: {e}")
                A.atomic_write(d / f"{key}.tex", tex + "\n")
                setinfo(status="done", backend=used, error=None)
                A.log_event(aid, "latex-page", view=view, tex=f"tex/{key}.tex", backend=used)
            else:
                setinfo(status="failed", error="; ".join(notes) or "no backend")
            A.write_feedback(aid)

        setinfo(status="converting", error=None)
        threading.Thread(target=run, daemon=True).start()
        return self.send(202, {"key": key})

    def new_ink(self, aid, b):
        d = A.art_dir(aid)
        iid = A.next_ink_id(aid)
        (d / "ink" / f"{iid}.png").write_bytes(decode_data_url(b["png"]))
        A.atomic_write(d / "ink" / f"{iid}.json", json.dumps(
            {"created": A.now(), "status": "pending", "source": b.get("source"), "strokes": b.get("strokes", [])}))
        A.log_event(aid, "ink", ink=iid, png=f"ink/{iid}.png")
        A.write_feedback(aid)
        if b.get("convert", True):
            self.start_convert(aid, iid, b.get("backends"))
        return self.send(201, {"id": iid})

    def start_convert(self, aid, iid, backends=None):
        d = A.art_dir(aid) / "ink"
        meta_p = d / f"{iid}.json"

        def setinfo(**kw):
            info = json.loads(meta_p.read_text()) if meta_p.exists() else {}
            info.update(kw)
            A.atomic_write(meta_p, json.dumps(info))

        def run():
            setinfo(status="converting", error=None)
            tex, used, notes = hw2latex.convert(d / f"{iid}.png", backends)
            if tex:
                A.atomic_write(d / f"{iid}.tex", tex + "\n")
                setinfo(status="done", backend=used, error=None)
                A.log_event(aid, "ink-converted", ink=iid, backend=used)
            else:
                setinfo(status="pending", error="; ".join(notes) or "no backend")
            A.write_feedback(aid)

        (d / f"{iid}.tex").unlink(missing_ok=True)
        threading.Thread(target=run, daemon=True).start()


def lan_ip() -> str:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))        # no packet is sent: this only picks the outgoing interface
        return s.getsockname()[0]
    except OSError:
        return socket.gethostname()
    finally:
        s.close()


def main():
    global PORT
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=A.PORT)
    ap.add_argument("--lan", action="store_true", help="listen on the network so viewer / editor links work for others")
    a = ap.parse_args()
    PORT = a.port
    if a.lan:
        a.host = "0.0.0.0"
        os.environ.setdefault("ARTIFACTS_PUBLIC_URL", f"http://{lan_ip()}:{a.port}")
    A.ensure_layout()
    A.atomic_write(A.WORKSPACE / ".server.json", json.dumps(
        {"public_url": os.environ.get("ARTIFACTS_PUBLIC_URL", f"http://127.0.0.1:{a.port}"), "port": a.port, "lan": a.lan}))
    threading.Thread(target=_composite_worker, daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.port), H)
    print(f"artifacts: http://{a.host}:{a.port}   workspace: {A.WORKSPACE}", flush=True)
    if a.lan:
        print(f"  on the network as {A.base_url(a.port)}: viewer links open one artifact read-only; the editor needs\n"
              f"  this machine or an editor link (artifacts link ID --editor)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
