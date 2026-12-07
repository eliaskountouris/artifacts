"""Shared workspace logic for the artifacts server and CLI.

Everything is plain files so agents can read it with ordinary file tools:

    $ARTIFACTS_WORKSPACE (default: <repo>/workspace)
      events.jsonl                       append-only log of user actions -> `artifacts inbox`
      projects/<project>/                one directory per project (may be a symlink into a repo)
        project.json                     {name, title, description, repo, created}
        <id>/                            one artifact; ids are unique across all projects
            artifact.json                  {id, title, description, project, tags, main, created, updated}
          README.md                      optional longer description (what, why, keywords); searched, not a view
          <views>                        index.html, arch.drawio, mac.sim.py, handshake.wave.json, *.svg, *.png, *.md
        src/                             anything else (generators, data); not listed as views
        pastes/paste-*.png               pasted screenshots (also views)
        sketch/<layer>.json              drawing layer: strokes in artifact pixel coordinates
        sketch/<layer>.png               strokes only (transparent)
        sketch/<layer>.composite.png     view + strokes flattened ("what the user saw")
        sim/<view>.last.json             last model run from the viewer (params + trace)
        ink/ink-NNN.{png,json,tex}       handwriting captures + LaTeX
        comments.md                      notes typed in the sidebar
        FEEDBACK.md                      digest of all of the above -> `artifacts feedback ID`

A drawing layer is per view, and per tab inside a view: <layer> = <view> or <view>#<tab> with "/" -> "__".
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORKSPACE = Path(os.environ.get("ARTIFACTS_WORKSPACE", REPO / "workspace")).resolve()
PROJECTS = WORKSPACE / "projects"
LEGACY = WORKSPACE / "artifacts"                 # pre-project layout, migrated by ensure_layout()
DEFAULT_PROJECT = "scratch"
EVENTS = WORKSPACE / "events.jsonl"
SHARES = WORKSPACE / "shares.json"              # viewer-link tokens -> artifact id
TRASH = WORKSPACE / ".trash"                    # deleted views / artifacts / projects, restorable
EDITOR_KEY = WORKSPACE / ".editor-key"          # secret for editor links used from other machines
PORT = int(os.environ.get("ARTIFACTS_PORT", 8765))

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
COMPOUND = {".wave.json": "wavedrom", ".sim.py": "sim", ".drawio.svg": "svg", ".drawio.xml": "drawio"}
SIMPLE = {".svg": "svg", ".html": "html", ".htm": "html", ".drawio": "drawio", ".md": "markdown", ".tex": "latex"}
FRAME_KINDS = {"html", "drawio", "sim", "wavedrom"}          # rendered in an iframe; composites made by server screenshot
SHOT_KINDS = FRAME_KINDS | {"markdown", "latex"}             # composites made by server screenshot (docs: static/doc.html)
HIDDEN = {"artifact.json", "FEEDBACK.md", "comments.md", "README.md"}   # README.md: description for people + search
UPLOAD_KINDS = {"image", "svg", "html", "drawio", "wavedrom", "markdown", "latex"}   # never .py over HTTP


def now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def atomic_write(path, data) -> None:
    """Write via temp file + rename so a concurrent reader never sees a half-written file."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data.encode() if isinstance(data, str) else data)
    os.replace(tmp, path)


def slugify(s: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s.strip().lower()).strip("-")
    return s[:60] or "artifact"


def view_kind(name: str) -> str | None:
    low = name.lower()
    for ext, kind in COMPOUND.items():
        if low.endswith(ext):
            return kind
    ext = Path(low).suffix
    if ext in IMAGE_EXT:
        return "image"
    return SIMPLE.get(ext)


def safe_join(base: Path, rel: str) -> Path:
    base = base.resolve()
    p = (base / rel).resolve()
    if p != base and base not in p.parents:
        raise ValueError(f"path escapes artifact: {rel}")
    return p


ID_RE = r"[a-z0-9][a-z0-9-]*"


def check_id(x: str, what="artifact id") -> str:
    if not re.fullmatch(ID_RE, x or ""):
        raise ValueError(f"bad {what}: {x!r}")
    return x


def art_dir(aid: str) -> Path:
    """Directory of an artifact, whichever project holds it."""
    check_id(aid)
    if PROJECTS.exists():
        for pd in sorted(PROJECTS.iterdir()):
            if (pd / aid / "artifact.json").exists():
                return pd / aid
    raise FileNotFoundError(f"no such artifact: {aid}")


def project_of(aid: str) -> str:
    return art_dir(aid).parent.name


def log_event(aid: str, kind: str, **kw) -> None:
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    try:
        proj = project_of(aid)
    except (FileNotFoundError, ValueError):
        proj = None
    with EVENTS.open("a") as f:
        f.write(json.dumps({"time": now(), "project": proj, "artifact": aid, "type": kind,
                            **{k: v for k, v in kw.items() if v is not None}}) + "\n")


def detect_project(cwd: str | None = None) -> str | None:
    """Name of the git repo the caller works in (None inside the artifacts repo itself)."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True,
                             text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    if not top or Path(top).resolve() == REPO:
        return None
    return Path(top).name


# ---------------------------------------------------------------- artifacts
def read_meta(aid: str) -> dict:
    d = art_dir(aid)
    p = d / "artifact.json"
    meta = json.loads(p.read_text()) if p.exists() else {}
    meta["project"] = d.parent.name          # the directory it lives in is the truth
    meta.setdefault("id", aid)
    meta.setdefault("title", aid)
    return meta


def write_meta(aid: str, meta: dict) -> None:
    meta["updated"] = now()
    atomic_write(art_dir(aid) / "artifact.json", json.dumps(meta, indent=2) + "\n")


BLANK_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
             '<rect width="100%" height="100%" fill="#ffffff"/></svg>\n')


PAGE_W, PAGE_H, MAX_PAGES = 816, 1056, 60


def notes_svg(pages: int = 1) -> str:
    """A drawing page: US Letter (8.5 x 11 in at 96 px/in = 816 x 1056) with a light 24 px grid, so sketches and
    handwriting keep proportions and convert cleanly to LaTeX. Multi-page: pages stack vertically (page k spans
    y = k*1056 .. (k+1)*1056), with a dashed break line between them. The viewer adds a page when ink reaches
    the bottom edge."""
    pages = max(1, min(MAX_PAGES, int(pages)))
    H = PAGE_H * pages
    breaks = "".join(
        f'<path d="M0 {k * PAGE_H}H{PAGE_W}" stroke="#94a3b8" stroke-width="1.5" stroke-dasharray="8 6"/>'
        f'<text x="{PAGE_W - 12}" y="{k * PAGE_H + 18}" text-anchor="end" font-family="sans-serif" font-size="12" '
        f'fill="#94a3b8">page {k + 1}</text>' for k in range(1, pages))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{PAGE_W}" height="{H}" viewBox="0 0 {PAGE_W} {H}" '
            f'data-artifacts-page="letter" data-pages="{pages}">'
            '<defs><pattern id="g" width="24" height="24" patternUnits="userSpaceOnUse">'
            '<path d="M24 0H0V24" fill="none" stroke="#edf1f6" stroke-width="1"/></pattern>'
            '<pattern id="G" width="96" height="96" patternUnits="userSpaceOnUse">'
            '<rect width="96" height="96" fill="url(#g)"/><path d="M96 0H0V96" fill="none" stroke="#e1e7ef" stroke-width="1"/>'
            f'</pattern></defs><rect width="{PAGE_W}" height="{H}" fill="#ffffff"/><rect width="{PAGE_W}" height="{H}" fill="url(#G)"/>'
            f'{breaks}</svg>\n')


def page_count(text: str) -> int | None:
    """Pages of a grid drawing page (made by notes_svg, including the older single-page ones), else None."""
    m = re.search(r'data-pages="(\d+)"', text[:600])
    if m:
        return int(m.group(1))
    if re.match(r'<svg[^>]*width="816" height="1056"', text) and 'id="G"' in text:
        return 1
    return None


def set_pages(aid: str, view: str, pages: int) -> int:
    """Grow (never shrink) a grid drawing page to `pages` letter pages."""
    p = safe_join(art_dir(aid), view)
    have = page_count(p.read_text(errors="replace"))
    if have is None:
        raise ValueError("not a grid drawing page")
    pages = max(have, min(MAX_PAGES, int(pages)))
    if pages != have:
        atomic_write(p, notes_svg(pages))
        log_event(aid, "pages", view=view, pages=pages)
    return pages


def create_artifact(title, description="", tags=None, blank=False, project=None) -> str:
    pdir = ensure_project(project or DEFAULT_PROJECT)
    base = slugify(title)
    aid, n = base, 2
    while artifact_exists(aid):
        aid, n = f"{base}-{n}", n + 1
    d = pdir / aid
    (d / "src").mkdir(parents=True)
    meta = {"id": aid, "title": title, "description": description, "project": pdir.name,
            "tags": list(tags or []), "main": None, "created": now()}
    if blank:
        (d / "page.svg").write_text(notes_svg())
        meta["main"] = "page.svg"
    meta["updated"] = meta["created"]
    atomic_write(d / "artifact.json", json.dumps(meta, indent=2) + "\n")
    log_event(aid, "created", title=title)
    return aid


def artifact_exists(aid: str) -> bool:
    try:
        art_dir(aid)
        return True
    except FileNotFoundError:
        return False


def move_artifact(aid: str, project: str) -> Path:
    """Move an artifact (with its drawings) to another project."""
    src = art_dir(aid)
    dst_dir = ensure_project(project)
    if src.parent.resolve() == dst_dir.resolve():
        return src
    dst = dst_dir / aid
    if dst.exists():
        raise ValueError(f"{dst} already exists")
    shutil.move(str(src), str(dst))
    meta = read_meta(aid)
    meta["project"] = dst_dir.name
    write_meta(aid, meta)
    log_event(aid, "moved", project=dst_dir.name)
    return dst


# ---------------------------------------------------------------- projects
def project_dir(name: str) -> Path:
    return PROJECTS / check_id(name, "project name")


def ensure_project(name: str, title: str | None = None, description: str = "", repo: str | None = None,
                   link: str | None = None) -> Path:
    """Create the project if needed. `link` = keep its artifacts in that directory (e.g. <repo>/artifacts)
    through a symlink, so they can be versioned with the repo."""
    name = slugify(name) if not re.fullmatch(ID_RE, name or "") else name
    d = project_dir(name)
    if not d.exists():
        PROJECTS.mkdir(parents=True, exist_ok=True)
        if link:
            target = Path(link).expanduser().resolve()
            target.mkdir(parents=True, exist_ok=True)
            d.symlink_to(target, target_is_directory=True)
        else:
            d.mkdir()
    pj = d / "project.json"
    if not pj.exists() or title or description or repo:
        meta = read_project(name) if pj.exists() else {"name": name, "title": title or name, "created": now()}
        if title:
            meta["title"] = title
        if description:
            meta["description"] = description
        if repo:
            meta["repo"] = str(Path(repo).expanduser().resolve())
        atomic_write(pj, json.dumps(meta, indent=2) + "\n")
    return d


def read_project(name: str) -> dict:
    p = project_dir(name) / "project.json"
    meta = json.loads(p.read_text()) if p.exists() else {}
    meta.setdefault("name", name)
    meta.setdefault("title", name)
    return meta


def list_projects() -> list[dict]:
    if not PROJECTS.exists():
        return []
    out = []
    for d in PROJECTS.iterdir():
        if not d.is_dir() or not re.fullmatch(ID_RE, d.name):
            continue
        m = read_project(d.name)
        arts = [a for a in d.iterdir() if (a / "artifact.json").exists()]
        m["count"] = len(arts)
        m["dir"] = str(d.resolve())
        m["linked"] = d.is_symlink()
        m["mtime"] = max([d.stat().st_mtime] + [shallow_sig(a)[0] for a in arts])
        out.append(m)
    out.sort(key=lambda m: m["mtime"], reverse=True)
    return out


def ensure_layout() -> None:
    """Create the workspace; move artifacts from the old flat layout into projects (nothing is deleted)."""
    PROJECTS.mkdir(parents=True, exist_ok=True)
    if not LEGACY.is_dir():
        return
    for d in sorted(LEGACY.iterdir()):
        if not (d / "artifact.json").exists():
            continue
        meta = json.loads((d / "artifact.json").read_text())
        proj = meta.get("project") or DEFAULT_PROJECT
        if not re.fullmatch(ID_RE, proj):
            proj = slugify(proj)
        dst = ensure_project(proj) / d.name
        if dst.exists() or artifact_exists(d.name):
            print(f"artifacts: not migrating {d} (id already used)", file=sys.stderr)
            continue
        shutil.move(str(d), str(dst))
        meta["project"] = proj
        atomic_write(dst / "artifact.json", json.dumps(meta, indent=2) + "\n")
    try:
        LEGACY.rmdir()
    except OSError:
        pass


def tree_mtime(d: Path) -> float:
    best = d.stat().st_mtime
    for root, _dirs, files in os.walk(d, followlinks=True):     # projects may be symlinks into repos
        if "/sketch/.cache" in root:
            continue
        for f in files:
            try:
                best = max(best, os.stat(os.path.join(root, f)).st_mtime)
            except OSError:
                pass
    return best


def shallow_sig(d: Path) -> tuple[float, int]:
    """(newest mtime, entry count) over an artifact's top level, its subdirectories themselves and sketch/.
    Catches new/rewritten views, atomic writes anywhere one level down (they rename into the folder) and drawings,
    without walking big trees (rtl/, src/, sim/ ...). Used for card "updated" times and the index version."""
    best, n = d.stat().st_mtime, 0
    try:
        with os.scandir(d) as it:
            for e in it:
                n += 1
                try:
                    best = max(best, e.stat().st_mtime)
                except OSError:
                    pass
    except OSError:
        return best, 0
    sk = d / "sketch"
    if sk.is_dir():
        with os.scandir(sk) as it:
            for e in it:
                n += 1
                try:
                    best = max(best, e.stat().st_mtime)
                except OSError:
                    pass
    return best, n


_summary_cache: dict[str, tuple] = {}
_summary_lock = threading.Lock()


def _summary(pd: Path, d: Path) -> dict:
    """One artifact's card data, cached until its shallow signature changes."""
    sig = shallow_sig(d)
    key = str(d)
    with _summary_lock:
        hit = _summary_cache.get(key)
        if hit and hit[0] == sig and hit[1]["project"] == pd.name:
            return hit[1]
    m = read_meta(d.name)
    m["project"] = pd.name          # the directory is the truth
    m["mtime"] = sig[0]
    views = list_views(d.name)
    m["views"] = [{"name": v["name"], "kind": v["kind"], "has_sketch": v["has_sketch"]} for v in views]
    m["thumb"] = thumbnail(d, views)
    readme = read_text(d / "README.md", 20000)
    m["readme_line"] = next((l.lstrip("#").strip() for l in readme.splitlines() if l.strip()), "")
    m["_search"] = " ".join([m.get("title", ""), m.get("description", ""), " ".join(m.get("tags") or []), d.name, pd.name,
                             " ".join(v["name"] for v in views), readme, read_text(d / "comments.md", 5000)]).lower()
    with _summary_lock:
        _summary_cache[key] = (sig, m)
    return m


def _artifact_dirs(project: str | None = None):
    if not PROJECTS.exists():
        return
    seen = set()
    for pd in sorted(PROJECTS.iterdir()):
        if not pd.is_dir() or (project and pd.name != project):
            continue
        for d in pd.iterdir():
            if d.is_dir() and d.name not in seen and (d / "artifact.json").exists():
                seen.add(d.name)
                yield pd, d


def list_artifacts(project: str | None = None, search_text: bool = False) -> list[dict]:
    """Card data for every artifact, newest first. `search` (full text) only when search_text=True."""
    out = []
    for pd, d in _artifact_dirs(project):
        m = dict(_summary(pd, d))
        txt = m.pop("_search")
        if search_text:
            m["search"] = txt
        out.append(m)
    out.sort(key=lambda m: m["mtime"], reverse=True)
    return out


def index_version() -> str:
    """Changes when any artifact card would change (or one is added, moved or removed). Cheap: no deep walks,
    and nothing outside projects/ (browser profile, logs, trash) counts."""
    if not PROJECTS.exists():
        return "0"
    best, n = PROJECTS.stat().st_mtime, 0
    for pd in PROJECTS.iterdir():
        try:
            best = max(best, pd.stat().st_mtime)
        except OSError:
            continue
        if not pd.is_dir():
            continue
        for d in pd.iterdir():
            if d.is_dir():
                t, k = shallow_sig(d)
                best, n = max(best, t), n + k + 1
    return f"{best:.3f}-{n}"


def read_text(p: Path, limit: int) -> str:
    try:
        return p.read_text(errors="replace")[:limit]
    except OSError:
        return ""


def search_artifacts(query: str, project: str | None = None) -> list[dict]:
    """All words must appear somewhere in title, description, tags, id, view names, README.md or notes."""
    words = query.lower().split()
    return [m for m in list_artifacts(project, search_text=True) if all(w in m["search"] for w in words)]


def thumbnail(d: Path, views: list[dict]) -> str | None:
    """A picture for the artifact's card: the main view if it is a picture, else the newest composite of the
    user's drawings, else any picture view."""
    sk = d / "sketch"
    if views:
        main_comp = sk / f"{layer_key(views[0]['name'])}.composite.png"
        if main_comp.exists():
            return f"sketch/{main_comp.name}"
        if views[0]["kind"] in ("image", "svg"):
            return views[0]["name"]
    comps = sorted(sk.glob("*.composite.png"), key=lambda p: p.stat().st_mtime, reverse=True) if sk.exists() else []
    if comps:
        return f"sketch/{comps[0].name}"
    pics = [v["name"] for v in views if v["kind"] in ("image", "svg")]
    return pics[0] if pics else None


def list_views(aid: str) -> list[dict]:
    d = art_dir(aid)
    names = [p.name for p in sorted(d.iterdir())
             if p.is_file() and not p.name.startswith(".") and p.name not in HIDDEN and view_kind(p.name)]
    if (d / "pastes").exists():
        names += [f"pastes/{p.name}" for p in sorted((d / "pastes").iterdir()) if p.is_file() and view_kind(p.name)]
    main = read_meta(aid).get("main")
    if main in names:
        names.remove(main)
        names.insert(0, main)
    out = []
    for v in names:
        layers = sketch_layers(aid, v)
        out.append({"name": v, "kind": view_kind(v), "mtime": (d / v).stat().st_mtime,
                    "has_sketch": bool(layers), "tabs": layers})
    return out


# ---------------------------------------------------------------- trash (delete = move here; restorable)
def _trash_entry(kind: str, name: str, **info) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}-{kind}-{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:60]}"
    e, k = TRASH / base, 1
    while e.exists():
        k += 1
        e = TRASH / f"{base}-{k}"
    e.mkdir(parents=True)
    atomic_write(e / "trash.json", json.dumps({"kind": kind, "name": name, "deleted": now(), **info}, indent=2) + "\n")
    return e


def view_files(aid: str, view: str) -> list[str]:
    """The view file plus what belongs only to it: its drawing layers and its LaTeX conversion."""
    d = art_dir(aid)
    safe_join(d, view)
    out = [view] if (d / view).is_file() else []
    k = layer_key(view)
    sk = d / "sketch"
    if sk.is_dir():
        for f in sorted(sk.iterdir()):
            if f.name.startswith((k + ".", k + "#")):
                out.append(f"sketch/{f.name}")
    tk = re.sub(r"\.[A-Za-z0-9]+$", "", k)
    tx = d / "tex"
    if tx.is_dir() and view_kind(view) in ("svg", "image"):
        for f in sorted(tx.iterdir()):
            if f.stem == tk or re.fullmatch(re.escape(tk) + r"-(p|fig)\d+", f.stem):
                out.append(f"tex/{f.name}")
    return out


def trash_view(aid: str, view: str) -> str:
    d = art_dir(aid)
    files = view_files(aid, view)
    if not files or files[0] != view:
        raise FileNotFoundError(f"no view {view} in {aid}")
    meta = read_meta(aid)
    e = _trash_entry("view", view, artifact=aid, files=files, main=meta.get("main") == view)
    for rel in files:
        dst = e / "files" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(d / rel), str(dst))
    if meta.get("main") == view:
        meta.pop("main")
        write_meta(aid, meta)
    log_event(aid, "view-deleted", view=view)
    return e.name


def trash_artifact(aid: str) -> str:
    d = art_dir(aid)
    proj = d.parent.name
    log_event(aid, "deleted")
    e = _trash_entry("artifact", aid, artifact=aid, project=proj, title=read_meta(aid).get("title"))
    shutil.move(str(d), str(e / aid))
    return e.name


def trash_project(name: str) -> str:
    d = project_dir(name)
    if not d.is_dir():
        raise FileNotFoundError(f"no project {name}")
    arts = [a.name for a in d.iterdir() if (a / "artifact.json").exists()]
    e = _trash_entry("project", name, project=name, artifacts=arts, linked=str(d.resolve()) if d.is_symlink() else None)
    shutil.move(str(d), str(e / name))         # a linked project moves only its symlink; the repo keeps the files
    return e.name


def list_trash() -> list[dict]:
    out = []
    if TRASH.is_dir():
        for e in sorted(TRASH.iterdir(), reverse=True):
            try:
                info = json.loads((e / "trash.json").read_text())
            except (OSError, ValueError):
                continue
            out.append({"entry": e.name, **info})
    return out


def restore(entry: str) -> dict:
    e = TRASH / check_id(entry, "trash entry")
    info = json.loads((e / "trash.json").read_text())
    kind = info["kind"]
    if kind == "view":
        d = art_dir(info["artifact"])           # the artifact must still exist (restore it first)
        clash = [r for r in info["files"] if (d / r).exists()]
        if clash:
            raise ValueError(f"{info['artifact']} already has {clash[0]}")
        for rel in info["files"]:
            dst = d / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(e / "files" / rel), str(dst))
        if info.get("main"):
            meta = read_meta(info["artifact"])
            meta["main"] = info["name"]
            write_meta(info["artifact"], meta)
        log_event(info["artifact"], "view-restored", view=info["name"])
    elif kind == "artifact":
        aid = info["artifact"]
        if artifact_exists(aid):
            raise ValueError(f"artifact {aid} already exists")
        dst_dir = ensure_project(info["project"])
        shutil.move(str(e / aid), str(dst_dir / aid))
        log_event(aid, "restored")
    elif kind == "project":
        dst = project_dir(info["name"])
        if dst.exists() or dst.is_symlink():
            raise ValueError(f"project {info['name']} already exists")
        PROJECTS.mkdir(parents=True, exist_ok=True)
        shutil.move(str(e / info["name"]), str(dst))
    else:
        raise ValueError(f"unknown trash kind {kind}")
    shutil.rmtree(e)
    return info


# ---------------------------------------------------------------- drawing layers
def latex_items(aid: str) -> dict:
    """Whole-page LaTeX conversions of drawing / notes pages: tex/<view key>.{png,json,tex} -> {view: status}."""
    out = {}
    for j in sorted((art_dir(aid) / "tex").glob("*.json")):
        try:
            info = json.loads(j.read_text())
        except (OSError, ValueError):
            continue
        tex = j.with_suffix(".tex")
        out[info.get("view") or j.stem] = {"key": j.stem, "status": info.get("status"), "error": info.get("error"),
                                           "backend": info.get("backend"), "updated": info.get("updated"),
                                           "has_tex": tex.exists(), "mtime": tex.stat().st_mtime if tex.exists() else None}
    return out


def layer_key(view: str, tab: str = "") -> str:
    tab = re.sub(r"[^A-Za-z0-9_.-]+", "-", tab or "").strip("-")[:60]
    return view.replace("/", "__") + (f"#{tab}" if tab else "")


def sketch_paths(aid: str, view: str, tab: str = "") -> dict[str, Path]:
    d = art_dir(aid) / "sketch"
    k = layer_key(view, tab)
    return {"json": d / f"{k}.json", "png": d / f"{k}.png", "composite": d / f"{k}.composite.png"}


def drawn_layers(aid: str | None = None, view: str | None = None) -> list[dict]:
    """Every drawing layer with ink, newest first: what an agent should look at. aid=None searches all artifacts."""
    out = []
    for m in ([read_meta(aid)] if aid else list_artifacts()):
        d = art_dir(m["id"])
        for j in (d / "sketch").glob("*.json") if (d / "sketch").exists() else []:
            try:
                data = json.loads(j.read_text())
            except (OSError, ValueError):
                continue
            strokes = data.get("strokes") or []
            v = data.get("view") or j.stem.split("#")[0].replace("__", "/")
            if not strokes or (view and v != view):
                continue
            comp, png = j.with_suffix(".composite.png"), j.with_suffix(".png")
            out.append({"artifact": m["id"], "title": m.get("title"), "project": m.get("project"), "dir": str(d),
                        "view": v, "tab": data.get("tab") or "", "kind": view_kind(v), "updated": data.get("updated"),
                        "mtime": j.stat().st_mtime, "strokes": len(strokes),
                        "image": str(comp if comp.exists() else png), "composite": comp.exists(),
                        "stale": comp.exists() and comp.stat().st_mtime + 1 < j.stat().st_mtime,
                        "notes": [s["text"] for s in strokes if s.get("tool") == "text" and s.get("text")],
                        "state": data.get("state")})
    return sorted(out, key=lambda x: -x["mtime"])


def sketch_layers(aid: str, view: str) -> list[str]:
    """Tabs of `view` that have drawings ('' = the view without a tab)."""
    d = art_dir(aid) / "sketch"
    if not d.exists():
        return []
    base = view.replace("/", "__")
    tabs = []
    for p in d.glob(f"{glob_escape(base)}*.json"):
        stem = p.name[:-5]
        if stem == base:
            tabs.append("")
        elif stem.startswith(base + "#"):
            tabs.append(stem[len(base) + 1:])
    return sorted(tabs)


def glob_escape(s: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", s)


# ---------------------------------------------------------------- screenshots (iframe views)
_shot_lock = threading.Lock()


def view_url(aid: str, view: str, tab: str = "", port: int | None = None, frame: int | None = None,
             zoom: str | None = None) -> str:
    from urllib.parse import quote
    q = "?shot=1" + (f"&frame={frame}" if frame is not None else "") + (f"&zoom={quote(str(zoom))}" if zoom else "")
    return f"http://127.0.0.1:{port or PORT}/view/{aid}/{quote(view)}{q}" + (f"#{tab}" if tab else "")


def screenshot(url: str, out: Path, width: int, height: int, timeout: int = 60) -> Path:
    """Headless Firefox screenshot of `url` at width x height (captures exactly the window)."""
    ff = shutil.which("firefox")
    if not ff:
        raise RuntimeError("firefox not found (needed for HTML / draw.io / model snapshots)")
    prof = WORKSPACE / ".firefox-profile"
    prof.mkdir(parents=True, exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.tmp.png")
    with _shot_lock:
        r = subprocess.run([ff, "--headless", "--no-remote", "--profile", str(prof),
                            "--window-size", f"{int(width)},{int(height)}", "--screenshot", str(tmp), url],
                           capture_output=True, text=True, timeout=timeout)
    if not tmp.exists():
        raise RuntimeError(f"screenshot failed: {r.stderr[-400:]}")
    os.replace(tmp, out)
    return out


def compose(base_png: Path | None, overlay_png: Path, out: Path, box, scale: float, view_w: int, view_h: int):
    """Flatten: grey margin + white view area + base screenshot + transparent strokes overlay."""
    from PIL import Image
    bx, by, bw, bh = box
    W, H = round(bw * scale), round(bh * scale)
    margin = bx < 0 or by < 0 or bx + bw > view_w or by + bh > view_h
    canvas = Image.new("RGB", (W, H), (241, 245, 249) if margin else (255, 255, 255))
    vx, vy = round(-bx * scale), round(-by * scale)
    canvas.paste((255, 255, 255), (vx, vy, vx + round(view_w * scale), vy + round(view_h * scale)))
    if base_png and base_png.exists():
        base = Image.open(base_png).convert("RGB").resize((round(view_w * scale), round(view_h * scale)))
        canvas.paste(base, (vx, vy))
    ov = Image.open(overlay_png).convert("RGBA")
    if ov.size != (W, H):
        ov = ov.resize((W, H))
    canvas.paste(ov, (0, 0), ov)
    tmp = out.with_name(f".{out.name}.tmp.png")
    canvas.save(tmp)
    os.replace(tmp, out)


def make_frame_composite(aid: str, view: str, tab: str, port: int) -> Path | None:
    """For iframe views: screenshot the view (cached by mtime/size/tab/frame) and flatten the strokes onto it."""
    sp = sketch_paths(aid, view, tab)
    data = json.loads(sp["json"].read_text())
    if not data.get("strokes"):
        sp["composite"].unlink(missing_ok=True)
        return None
    w, h = int(data["width"]), int(data["height"])
    frame = (data.get("state") or {}).get("frame")
    zoom = (data.get("state") or {}).get("zoom")
    src = art_dir(aid) / view
    cache = art_dir(aid) / "sketch" / ".cache"
    key = f"{layer_key(view, tab)}.{int(src.stat().st_mtime)}.{w}x{h}.{frame}.{zoom}.png"
    base = cache / key
    if not base.exists():
        for old in cache.glob(f"{glob_escape(layer_key(view, tab))}.*.png") if cache.exists() else []:
            old.unlink(missing_ok=True)
        screenshot(view_url(aid, view, tab, port, frame, zoom), base, w, h)
    compose(base, sp["png"], sp["composite"], data.get("export_box") or [0, 0, w, h],
            float(data.get("export_scale") or 1), w, h)
    return sp["composite"]


# ---------------------------------------------------------------- links: viewer (read-only, one artifact) / editor
_share_lock = threading.Lock()


def _shares() -> dict:
    try:
        return json.loads(SHARES.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def share_token(aid: str, create: bool = True) -> str | None:
    """The viewer-link token for an artifact (made on first use). Anyone with it can view that one artifact."""
    art_dir(aid)
    with _share_lock:
        shares = _shares()
        for tok, info in shares.items():
            if info.get("artifact") == aid:
                return tok
        if not create:
            return None
        tok = secrets.token_urlsafe(18)
        shares[tok] = {"artifact": aid, "created": now()}
        WORKSPACE.mkdir(parents=True, exist_ok=True)
        atomic_write(SHARES, json.dumps(shares, indent=2) + "\n")
        return tok


def revoke_share(aid: str) -> None:
    with _share_lock:
        shares = {t: i for t, i in _shares().items() if i.get("artifact") != aid}
        atomic_write(SHARES, json.dumps(shares, indent=2) + "\n")


def resolve_share(token: str) -> str | None:
    info = _shares().get(token or "")
    if not info:
        return None
    try:
        art_dir(info["artifact"])
        return info["artifact"]
    except (FileNotFoundError, ValueError):
        return None


def editor_key() -> str:
    if not EDITOR_KEY.exists():
        WORKSPACE.mkdir(parents=True, exist_ok=True)
        atomic_write(EDITOR_KEY, secrets.token_urlsafe(24))
        os.chmod(EDITOR_KEY, 0o600)
    return EDITOR_KEY.read_text().strip()


def base_url(port: int | None = None) -> str:
    """Where links point: $ARTIFACTS_PUBLIC_URL, else what the running server recorded (`serve --lan` records its
    network address), else localhost."""
    if os.environ.get("ARTIFACTS_PUBLIC_URL"):
        return os.environ["ARTIFACTS_PUBLIC_URL"].rstrip("/")
    try:
        return json.loads((WORKSPACE / ".server.json").read_text())["public_url"].rstrip("/")
    except (OSError, ValueError, KeyError):
        return f"http://127.0.0.1:{port or PORT}"


def links(aid: str, port: int | None = None) -> dict:
    b = base_url(port)
    tok = share_token(aid)
    # identical but for e/v: swap the letter to share. Editing needs this machine or a signed-in browser (signin).
    return {"token": tok, "viewer": f"{b}/v/{tok}/", "editor": f"{b}/e/{tok}/", "signin": f"{b}/key/{editor_key()}"}


# files a viewer link never serves: the owner's drawings, notes, handwriting, runs and agent digests
PRIVATE_PREFIXES = ("sketch/", "ink/", "sim/")
PRIVATE_FILES = {"comments.md", "FEEDBACK.md", "artifact.json"}


def viewer_may_read(rel: str) -> bool:
    rel = rel.lstrip("/")
    return not (rel.startswith(PRIVATE_PREFIXES) or rel in PRIVATE_FILES or "/." in "/" + rel)


# ---------------------------------------------------------------- new views from the viewer's "+" menu
_HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{ color-scheme: light dark; --ink: light-dark(#14161a, #e8eaed); --dim: light-dark(#6b7280, #9aa0a6);
  --bg: light-dark(#ffffff, #16181d); --rule: light-dark(#e5e7eb, #30343b); }}
body {{ margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.55 Inter, system-ui, sans-serif; }}
main {{ max-width: 980px; margin: 0 auto; padding: 40px 32px 64px; }}
h1 {{ font-size: 28px; margin: 0 0 6px; letter-spacing: -.01em; }}
.lede {{ color: var(--dim); margin: 0 0 28px; }}
</style>
</head>
<body>
<main>
  <h1>{title}</h1>
  <p class="lede">Empty page. Draw on it, or ask an agent to fill it in (see `artifacts guide`).</p>
</main>
</body>
</html>
"""
_DRAWIO = ('<mxfile host="artifacts"><diagram id="page-1" name="Page-1"><mxGraphModel grid="1" gridSize="10" '
           'page="0"><root><mxCell id="0"/><mxCell id="1" parent="0"/></root></mxGraphModel></diagram></mxfile>\n')
_WAVE = """{{ "signal": [
  {{ "name": "clk",   "wave": "p......." }},
  {{ "name": "valid", "wave": "0.1..0.." }},
  {{ "name": "ready", "wave": "1...0.1." }},
  {{ "name": "data",  "wave": "x.34.x..", "data": ["d0", "d1"] }}
],
  "head": {{ "text": "{title}", "tick": 0 }}
}}
"""
NEW_VIEW_KINDS = {     # kind -> (extension, template); never Python (models come from agents / the CLI)
    "page": (".svg", lambda t: notes_svg()),
    "canvas": (".svg", lambda t: BLANK_SVG.format(w=1600, h=1000)),
    "drawio": (".drawio", lambda t: _DRAWIO),
    "wavedrom": (".wave.json", lambda t: _WAVE.format(title=t.replace('"', "'"))),
    "html": (".html", lambda t: _HTML_PAGE.format(title=t.replace("<", "&lt;").replace("{", "(").replace("}", ")"))),
    "markdown": (".md", lambda t: f"# {t}\n\n"),
}


def new_view(aid: str, kind: str, title: str) -> str:
    if kind not in NEW_VIEW_KINDS:
        raise ValueError(f"can't create a {kind!r} view here")
    ext, tmpl = NEW_VIEW_KINDS[kind]
    d = art_dir(aid)
    base = slugify(title or kind)
    name, n = base + ext, 2
    while (d / name).exists():
        name, n = f"{base}-{n}{ext}", n + 1
    atomic_write(d / name, tmpl(title or base))
    meta = read_meta(aid)
    if not meta.get("main"):
        meta["main"] = name
        write_meta(aid, meta)
    log_event(aid, "new-view", file=name, view_kind=kind)
    return name


# ---------------------------------------------------------------- models (*.sim.py)
def model_sources(aid: str, view: str, limit: int = 400_000) -> list[dict]:
    """The Python behind a model view, read-only: the view file itself, and when it is a link-model shim, the
    model module it imports and that module's test file (the test basis)."""
    d = art_dir(aid)
    p = safe_join(d, view)
    out = [{"name": p.name, "path": str(p), "role": "view", "text": p.read_text(errors="replace")[:limit]}]
    text = out[0]["text"]
    m_dir = re.search(r"sys\.path\.insert\(\s*0\s*,\s*(['\"])(.+?)\1\s*\)", text)
    m_mod = re.search(r"^from\s+([A-Za-z_]\w*)\s+import\s+\w+", text, re.M)
    if m_mod and m_mod.group(1) != "artsim":
        root = Path(m_dir.group(2)) if m_dir else p.parent
        for name, role in ((f"{m_mod.group(1)}.py", "model"), (f"test_{m_mod.group(1)}.py", "tests")):
            f = root / name
            if f.is_file() and f.suffix == ".py":
                out.append({"name": name, "path": str(f), "role": role, "text": f.read_text(errors="replace")[:limit]})
    if len(out) > 1:                    # the model first: that's what people want to read
        out = out[1:] + out[:1]
    rtl = art_dir(aid) / "rtl"          # RTL elaborated by `artifacts rtl`, read-only next to the model
    if rtl.is_dir():
        for f in sorted(list(rtl.glob("*.sv")) + list(rtl.glob("*.v")) + list(rtl.glob("*.svh"))):
            out.append({"name": f.name, "path": str(f), "role": "rtl", "text": f.read_text(errors="replace")[:limit]})
    return out



def run_model(aid: str, view: str, args: list[str], timeout: int = 120) -> str:
    """Run an artifact's model script. Its own directory and scripts/ (artsim) are on the import path."""
    script = safe_join(art_dir(aid), view)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO / "scripts"), str(script.parent), env.get("PYTHONPATH", "")])
    r = subprocess.run([sys.executable, str(script), *args], cwd=script.parent, env=env,
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout)[-3000:] or f"exit {r.returncode}")
    return r.stdout


# ---------------------------------------------------------------- generated waveforms
def model_digest(aid: str, view: str) -> str:
    """sha256 over the model's sources (shim + model + artsim + trace2wave): changes when behaviour may change."""
    h = hashlib.sha256()
    for f in model_sources(aid, view, limit=10**9):
        h.update(f["name"].encode() + b"\0" + f["text"].encode() + b"\0")
    for lib in ("artsim.py", "trace2wave.py"):
        h.update((REPO / "scripts" / lib).read_bytes())
    return h.hexdigest()[:16]


def wave_signal_digest(w: dict) -> str:
    return hashlib.sha256(json.dumps(w.get("signal"), sort_keys=True).encode()).hexdigest()[:16]


def generate_wave(aid: str, view: str, params: dict | None = None, start: int = 0, end: int | None = None,
                  signals=None, stages: bool = True, cycles: int | None = None) -> dict:
    """Run the model and turn its trace into WaveDrom JSON with provenance (scripts/trace2wave.py)."""
    sys.path.insert(0, str(REPO / "scripts"))
    import trace2wave
    args = ["--params", json.dumps(params or {})]
    if cycles:
        args += ["--cycles", str(int(cycles))]
    trace = json.loads(run_model(aid, view, args))
    w = trace2wave.wavedrom(trace, start, end, signals, stages,
                            source={"view": view, "digest": model_digest(aid, view), "signals": signals,
                                    "stages": stages, "run_cycles": cycles, "requested": [start, end]})
    w["artsim"]["signal_digest"] = wave_signal_digest(w)
    return w


def write_wave(aid: str, view: str, name: str | None = None, **kw) -> Path:
    w = generate_wave(aid, view, **kw)
    name = name or f"{Path(view).name.removesuffix('.sim.py')}.wave.json"
    if not name.endswith(".wave.json"):
        name += ".wave.json"
    p = safe_join(art_dir(aid), name)
    atomic_write(p, json.dumps(w, indent=1, ensure_ascii=False) + "\n")
    log_event(aid, "wave-generated", view=name, model=view, params=w["artsim"]["params"])
    return p


def wave_status(aid: str, p: Path) -> dict | None:
    """Provenance of a generated .wave.json and whether it still matches: ok | edited | stale (cheap check)."""
    try:
        w = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    prov = w.get("artsim") if isinstance(w, dict) else None
    if not prov:
        return None
    st = dict(prov)
    if wave_signal_digest(w) != prov.get("signal_digest"):
        st["status"] = "edited"
    else:
        try:
            st["status"] = "ok" if model_digest(aid, prov["view"]) == prov.get("digest") else "stale"
        except (OSError, KeyError, ValueError):
            st["status"] = "stale"
    return st


def check_waves(aid: str) -> list[dict]:
    """Regenerate every generated waveform of an artifact and compare it to the file (the strict check)."""
    out = []
    for p in sorted(art_dir(aid).glob("*.wave.json")):
        st = wave_status(aid, p)
        if not st:
            out.append({"file": p.name, "status": "hand-written"})
            continue
        try:
            a, b = st.get("requested") or st["cycles"]
            fresh = generate_wave(aid, st["view"], st.get("params"), a, b, st.get("signals"),
                                  st.get("stages", True), st.get("run_cycles"))
            same = fresh["signal"] == json.loads(p.read_text())["signal"]
            out.append({"file": p.name, "status": "ok" if same else ("edited" if st["status"] == "edited" else "stale")})
        except Exception as e:  # noqa: BLE001
            out.append({"file": p.name, "status": "error", "error": str(e)[-400:]})
    return out


# ---------------------------------------------------------------- ink
def ink_items(aid: str) -> list[dict]:
    d = art_dir(aid) / "ink"
    if not d.exists():
        return []
    out = []
    for png in sorted(d.glob("ink-*.png")):
        tex, meta = d / f"{png.stem}.tex", d / f"{png.stem}.json"
        info = json.loads(meta.read_text()) if meta.exists() else {}
        out.append({"id": png.stem, "png": f"ink/{png.name}",
                    "latex": tex.read_text().strip() if tex.exists() else None,
                    "status": "done" if tex.exists() else info.get("status", "pending"),
                    "error": info.get("error"), "source": info.get("source"), "created": info.get("created")})
    return out


def next_ink_id(aid: str) -> str:
    d = art_dir(aid) / "ink"
    d.mkdir(exist_ok=True)
    nums = [int(m.group(1)) for p in d.glob("ink-*.png") if (m := re.match(r"ink-(\d+)", p.stem))]
    return f"ink-{(max(nums) + 1) if nums else 1:03d}"


# ---------------------------------------------------------------- feedback digest
def write_feedback(aid: str) -> Path:
    d = art_dir(aid)
    meta = read_meta(aid)
    L = [f"# Feedback digest: {meta.get('title')}", "",
         f"_Auto-generated {now()} by artifacts. Rewritten on every user save; do not edit._",
         f"Artifact dir: `{d}` (paths below are relative to it)", ""]
    c = d / "comments.md"
    if c.exists() and c.read_text().strip():
        L += ["## User comments (comments.md)", "", c.read_text().strip(), ""]

    L += ["## Drawings", ""]
    any_layer = False
    for v in list_views(aid):
        for tab in v["tabs"]:
            sp = sketch_paths(aid, v["name"], tab)
            data = json.loads(sp["json"].read_text())
            strokes = data.get("strokes", [])
            if not strokes:
                continue
            any_layer = True
            counts: dict[str, int] = {}
            for s in strokes:
                counts[s.get("tool", "?")] = counts.get(s.get("tool", "?"), 0) + 1
            where = f"`{v['name']}`" + (f" tab `#{tab}`" if tab else "")
            L.append(f"### {where} ({v['kind']}, {data.get('width')}x{data.get('height')} px, updated {data.get('updated')})")
            L.append("- strokes: " + ", ".join(f"{n} {k}" for k, n in sorted(counts.items())))
            if data.get("state"):
                L.append(f"- view state when drawn: `{json.dumps(data['state'])}`")
            if sp["composite"].exists():
                L.append(f"- **view + drawing (read this image):** `sketch/{sp['composite'].name}`")
            elif v["kind"] in SHOT_KINDS:
                L.append("- composite is being rendered (or failed; is firefox installed?); overlay below")
            box = data.get("export_box")
            if box and (box[0] < 0 or box[1] < 0 or box[0] + box[2] > data["width"] or box[1] + box[3] > data["height"]):
                L.append(f"- images include margin notes: PNG top-left = artifact ({box[0]}, {box[1]}), {box[2]}x{box[3]} "
                         f"at {data.get('export_scale') or 1:g}x (grey = outside the view)")
            L.append(f"- strokes only: `sketch/{sp['png'].name}`; vectors: `sketch/{sp['json'].name}`")
            for s in strokes:
                if s.get("tool") == "text" and s.get("text"):
                    L.append(f"- text note at (x={s['x']:.0f}, y={s['y']:.0f}): \"{s['text']}\"")
                elif s.get("tool") == "arrow":
                    (x1, y1), (x2, y2) = s["from"], s["to"]
                    L.append(f"- arrow ({x1:.0f},{y1:.0f}) -> ({x2:.0f},{y2:.0f})")
            if v["kind"] == "drawio":
                L.append(f"- diagram source as text: `python3 {REPO}/scripts/drawio.py dump {d / v['name']}`")
            L.append("")
    if not any_layer:
        L += ["_none_", ""]

    tex = latex_items(aid)
    if tex:
        L += ["## LaTeX of drawing pages (Handwriting | LaTeX switch)", ""]
        for v, t in tex.items():
            L.append(f"- `{v}` -> `tex/{t['key']}.tex` ({t['status']}" + (f": {t['error']}" if t.get("error") else "") +
                     f"); the page image it read: `tex/{t['key']}.png`")
        L.append("")

    sims = sorted((d / "sim").glob("*.last.json")) if (d / "sim").exists() else []
    if sims:
        L += ["## Model runs from the viewer", ""]
        for p in sims:
            try:
                run = json.loads(p.read_text())
            except json.JSONDecodeError:
                continue
            s = run.get("trace", {}).get("summary", {})
            L.append(f"- `{run.get('view')}` params {json.dumps(run.get('params'))}: "
                     f"{run.get('trace', {}).get('meta', {}).get('cycles')} cycles, {s.get('checks')} checks, "
                     f"{s.get('failures')} failed" + (f"; first failure: {s['first_failure']}" if s.get("first_failure") else ""))
        L.append("")

    pastes = [v["name"] for v in list_views(aid) if v["name"].startswith("pastes/")]
    L += ["## Pasted images", ""] + ([f"- `{p}`" for p in pastes] or ["_none_"]) + [""]
    inks = ink_items(aid)
    L += ["## Handwriting -> LaTeX", ""]
    for it in inks:
        L.append(f"- `{it['png']}` -> `{it['latex']}`" if it["latex"]
                 else f"- `{it['png']}` -> **PENDING** (transcribe: `artifacts set-latex {aid} {it['id']} '...'`)")
    if not inks:
        L.append("_none_")
    L.append("")
    out = d / "FEEDBACK.md"
    atomic_write(out, "\n".join(L))
    return out


def read_events(since=None, artifact=None, limit=50, project=None) -> list[dict]:
    if not EVENTS.exists():
        return []
    evs, owner = [], {}
    for line in EVENTS.read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (since and e["time"] <= since) or (artifact and e.get("artifact") != artifact):
            continue
        if not e.get("project"):                 # events from before projects existed
            aid = e.get("artifact")
            if aid not in owner:
                try:
                    owner[aid] = project_of(aid)
                except (FileNotFoundError, ValueError):
                    owner[aid] = None
            e["project"] = owner[aid]
        if project and e["project"] != project:
            continue
        evs.append(e)
    return evs[-limit:]


def server_up(port: int | None = None) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port or PORT}/api/state", timeout=1) as r:
            return r.status == 200
    except OSError:
        return False


def wait(seconds: float):
    time.sleep(seconds)
