import os, pathlib, shutil, subprocess
from typing import List, Optional
from . import paths, rules, state as st_mod, sync, workspace
from .errors import TurnstileError

ARTEFACTS = ("node_modules", "vendor", "dist", ".turbo", "coverage")
ARTEFACT_DEPTH = 3

def _git(cwd: pathlib.Path, *args: str) -> str:
    r = subprocess.run(["git"] + list(args), cwd=str(cwd), capture_output=True, text=True)
    if r.returncode != 0:
        raise TurnstileError("git %s failed in %s: %s" % (" ".join(args), cwd, (r.stderr or r.stdout).strip()[:200]))
    return r.stdout.strip()

def size_of(path: pathlib.Path) -> int:
    total = 0
    for root, dirs, files in os.walk(str(path), followlinks=False):
        for name in dirs + files:
            try:
                st = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            total += getattr(st, "st_blocks", 0) * 512 or st.st_size
    return total

def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit) if unit != "B" else "%d B" % n
        n /= 1024
    return "%d B" % n

def _artefacts(wt: pathlib.Path) -> List[tuple]:
    found = []
    base_depth = len(wt.parts)
    for root, dirs, _ in os.walk(str(wt)):
        here = pathlib.Path(root)
        keep = []
        for d in dirs:
            if d == ".git":
                continue
            if d in ARTEFACTS:
                found.append((here / d, size_of(here / d)))
            elif len(here.parts) - base_depth < ARTEFACT_DEPTH - 1:
                keep.append(d)
        dirs[:] = keep
    return found

class Tree:
    def __init__(self, path: pathlib.Path, source: pathlib.Path, branch: str, knowledge: bool):
        self.path, self.source, self.branch, self.knowledge = path, source, branch, knowledge
        self.size = 0
        self.artefacts: List[tuple] = []
        self.dirty: List[str] = []
        self.unpushed = 0

def _source_of(wt: pathlib.Path) -> pathlib.Path:
    common = pathlib.Path(_git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    return common.parent if common.name == ".git" else common

def _inside(path: pathlib.Path, root: pathlib.Path) -> bool:
    return root in path.parents

def discover(ws: pathlib.Path, knowledge: Optional[pathlib.Path]):
    ws = ws.resolve()
    found = {}; kept = []; sources = set()
    for child in sorted(ws.iterdir()):
        if child.name in workspace.OWN_ENTRIES:
            continue
        git = child / ".git"
        if git.is_file():
            try:
                src = _source_of(child)
            except TurnstileError as e:
                kept.append((child, "not a usable worktree: %s" % e)); continue
            sources.add(src); found[child.resolve()] = src
        elif git.is_dir():
            kept.append((child, "a clone, not a worktree"))
        else:
            kept.append((child, "not a git worktree"))
    for src in sorted(sources):
        for line in _git(src, "worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree "):
                p = pathlib.Path(line[9:]).resolve()
                if p != src.resolve() and _inside(p, ws) and p not in found and p.is_dir():
                    found[p] = src
    trees = []
    for p, src in sorted(found.items()):
        try:
            branch = _git(p, "branch", "--show-current") or "(detached)"
        except TurnstileError:
            branch = "(unknown)"
        t = Tree(p, src, branch, knowledge is not None and p == knowledge.resolve())
        t.size = size_of(p)
        t.artefacts = _artefacts(p)
        t.dirty = [l for l in _git(p, "status", "--porcelain").splitlines() if l.strip()]
        t.unpushed = int(_git(p, "rev-list", "--count", "HEAD", "--not", "--remotes") or 0)
        trees.append(t)
    return trees, kept

def _locate(delivery: pathlib.Path):
    rec = workspace.load(delivery) or {}
    knowledge = pathlib.Path(rec["knowledge"]) if rec.get("knowledge") else pathlib.Path(_git(delivery, "rev-parse", "--show-toplevel"))
    if rec.get("workspace"):
        return pathlib.Path(rec["workspace"]).resolve(), knowledge
    for d in [delivery.resolve()] + list(delivery.resolve().parents):
        if (d / paths.MARKER).exists():
            return d, knowledge
    raise TurnstileError("no workspace found: %s/.workspace.json is absent and no %s marker sits above the delivery dir" % (delivery, paths.MARKER))

def _own_entries(ws: pathlib.Path):
    return [ws / n for n in sorted(workspace.OWN_ENTRIES) if os.path.lexists(str(ws / n))]

def _epic_closed(data: dict) -> bool:
    stories = data.get("stories") or {}
    return bool(stories) and all(s.get("state") == "DONE" for s in stories.values())

def _approved_entry(data: dict, ws: pathlib.Path) -> Optional[dict]:
    e = rules.latest_entry(data.get("awaiting_human"), "cleanup", "payload", str(ws))
    return e if e and e.get("approved_at") else None

def request(delivery, ws: pathlib.Path, force_open: bool, no_push: bool, io=None) -> int:
    from .pass_cmd import IO, _side_effects, _open_entry
    io = io or IO()
    with st_mod.locked(delivery):
        st = st_mod.load(pathlib.Path(delivery) / "state.json")
        if not force_open and not _epic_closed(st.data):
            raise TurnstileError("the epic is not closed (every story must be DONE); use --force-open to request a cleanup of an open epic")
        e = rules.latest_entry(st.data.get("awaiting_human"), "cleanup", "payload", str(ws))
        if e is None:
            e = _open_entry(st.data, "cleanup", payload=str(ws))
            _side_effects(delivery, st, ["cleanup requested for %s, approval %s" % (ws, e["id"])], io, False, no_push)
    print("APPROVAL: the lead types: ! TURNSTILE_LEAD=1 turnstile approve %s" % e["id"] + (" (already approved)" if e.get("approved_at") else ""))
    return 0

def _report(trees: List[Tree], kept, ws: pathlib.Path) -> int:
    total = 0
    print("WORKSPACE %s" % ws)
    for t in trees:
        total += t.size
        flags = (" [knowledge worktree: its epic branch stays on origin]" if t.knowledge else "")
        print("  %9s  worktree %s  (%s, clone %s)%s" % (human(t.size), t.path, t.branch, t.source, flags))
        for p, s in t.artefacts:
            print("  %9s    artefact %s" % (human(s), p))
        if t.dirty:
            print("             BLOCKS: %d uncommitted path(s): %s" % (len(t.dirty), "; ".join(t.dirty[:5])))
        if t.unpushed:
            print("             BLOCKS: %d commit(s) on no remote" % t.unpushed)
    for p in _own_entries(ws):
        s = size_of(p) if p.is_dir() else (p.lstat().st_size if p.exists() or p.is_symlink() else 0)
        total += s
        print("  %9s  workspace file %s" % (human(s), p))
    for p, why in kept:
        print("             KEPT %s (%s)" % (p, why))
    print("TOTAL %s in %d worktree(s)" % (human(total), len(trees)))
    return total

def run(delivery, yes: bool = False, request_: bool = False, force_open: bool = False, no_push: bool = False, io=None) -> int:
    delivery = pathlib.Path(delivery)
    try:
        ws, knowledge = _locate(delivery)
        if not ws.is_dir():
            raise TurnstileError("workspace %s does not exist on this machine" % ws)
        if request_:
            return request(delivery, ws, force_open, no_push, io)
        data = st_mod.load(delivery / "state.json").data
        trees, kept = discover(ws, knowledge)
        _report(trees, kept, ws)
        closed = _epic_closed(data)
        print("EPIC: %s" % ("closed (every story DONE)" if closed else "open"))
        if not yes:
            print("DRY RUN: nothing removed. Next: turnstile cleanup --request, the lead approves, then turnstile cleanup --yes")
            return 0
        return _perform(delivery, ws, data, trees, closed, force_open)
    except TurnstileError as e:
        print("MISSING %s" % e); return 2

def _perform(delivery, ws: pathlib.Path, data: dict, trees: List[Tree], closed: bool, force_open: bool) -> int:
    problems = []
    if not closed and not force_open:
        problems.append("the epic is not closed (every story DONE), or pass --force-open")
    for t in trees:
        if not _inside(t.path, ws):
            problems.append("%s is outside the workspace" % t.path)
        if t.dirty:
            problems.append("%s has %d uncommitted path(s)" % (t.path, len(t.dirty)))
        if t.unpushed:
            problems.append("%s has %d commit(s) on no remote" % (t.path, t.unpushed))
    rec = sync.load(delivery)
    kn = next((t for t in trees if t.knowledge), None)
    if not rec or rec.get("pushed") is not True:
        problems.append("the epic branch is not pushed (SYNC): run turnstile sync")
    elif kn is not None and rec.get("head") != _git(kn.path, "rev-parse", "HEAD"):
        problems.append("the epic branch head changed since the last recorded push: run turnstile sync")
    if _approved_entry(data, ws) is None:
        problems.append("no approved cleanup entry for %s: turnstile cleanup --request, then the lead approves it" % ws)
    if problems:
        for p in problems:
            print("MISSING " + p)
        print("REFUSED: nothing removed"); return 2
    before = sum(t.size for t in trees)
    ordered = [t for t in trees if not t.knowledge] + [t for t in trees if t.knowledge]
    sources = []
    for t in ordered:
        _git(t.source, "worktree", "remove", "--force", str(t.path))
        if t.source not in sources:
            sources.append(t.source)
        print("removed worktree %s" % t.path)
    for s in sources:
        _git(s, "worktree", "prune")
    for p in _own_entries(ws):
        shutil.rmtree(str(p)) if p.is_dir() and not p.is_symlink() else p.unlink()
    left = sorted(os.listdir(str(ws)))
    if left:
        print("KEPT %s: not emptied, left in place: %s" % (ws, ", ".join(left)))
    else:
        ws.rmdir(); print("removed workspace folder %s" % ws)
        reg = paths.load_registry()
        reg["epics"] = {k: v for k, v in reg["epics"].items() if pathlib.Path(v.get("workspace") or "/").resolve() != ws}
        paths.save_registry(reg)
    print("OK freed about %s" % human(before))
    return 0
