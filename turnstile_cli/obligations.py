import hashlib, json, pathlib
from typing import List, Optional
from . import members, state as st_mod

PENDING = ".sync-pending.json"
NEW_ARTIFACT = "new artifact (capabilities: db, user), then: turnstile board-url <url>"

def _path(delivery) -> pathlib.Path:
    return pathlib.Path(delivery) / PENDING

def load(delivery) -> dict:
    try:
        data = json.loads(_path(delivery).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}

def save(delivery, data: dict) -> None:
    p = _path(delivery)
    if not data.get("board") and not data.get("jira"):
        if p.exists():
            p.unlink()
        return
    st_mod.write_atomic(p, json.dumps(data, indent=2, sort_keys=True) + "\n")

def file_sha(path) -> Optional[str]:
    try:
        return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
    except OSError:
        return None

def record(delivery, data: dict, owe: bool = True) -> None:
    delivery = pathlib.Path(delivery)
    pending = load(delivery)
    path = delivery / members.board_file(data, delivery)
    sha = file_sha(path)
    if sha and (owe or pending.get("board")):
        pending["board"] = {"path": str(path), "url": members.board_url_of(data, delivery) or "", "sha256": sha}
    save(delivery, pending)

def add_jira(delivery, pr_id: str, pr: dict) -> None:
    pending = load(delivery)
    item = {"ticket": pr.get("ticket"), "status": (pr.get("jira") or {}).get("status"), "pr": pr_id}
    pending["jira"] = [j for j in pending.get("jira") or [] if j.get("pr") != pr_id] + [item]
    save(delivery, pending)

def remove_jira(delivery, pr_id: str) -> None:
    pending = load(delivery)
    pending["jira"] = [j for j in pending.get("jira") or [] if j.get("pr") != pr_id]
    save(delivery, pending)

def _same(a, b) -> bool:
    try:
        return pathlib.Path(a).expanduser().resolve() == pathlib.Path(b).expanduser().resolve()
    except (OSError, RuntimeError, ValueError, TypeError):
        return False

def board_published(delivery, file_path: Optional[str] = None, url: Optional[str] = None, force: bool = False) -> bool:
    pending = load(delivery); board = pending.get("board")
    if not board:
        return False
    matches = bool(file_path) and _same(file_path, board.get("path")) or bool(url) and url == board.get("url")
    if not (force or matches):
        return False
    if not force and file_sha(board.get("path")) != board.get("sha256"):
        return False
    pending.pop("board")
    save(delivery, pending)
    return True

def digest(pending: dict) -> str:
    return st_mod.digest(json.dumps({"board": pending.get("board"), "jira": pending.get("jira") or []}, sort_keys=True))

def lines(pending: dict) -> List[str]:
    out = []
    board = pending.get("board")
    if board:
        out.append("publish %s → %s" % (board.get("path"), board.get("url") or NEW_ARTIFACT))
    for j in pending.get("jira") or []:
        out.append('transition %s → %s via transitionJiraIssue, then turnstile jira-synced %s "%s"' % (j.get("ticket"), j.get("status"), j.get("pr"), j.get("status")))
    return out

def unrecorded_reports(delivery) -> List[str]:
    delivery = pathlib.Path(delivery)
    marks = [(delivery / n).stat().st_mtime for n in ("state.json", "ledger.md") if (delivery / n).exists()]
    if not marks or not (delivery / "reports").is_dir():
        return []
    last = max(marks)
    return sorted(p.name for p in (delivery / "reports").glob("*.md") if p.stat().st_mtime > last)

def board_published_cmd(delivery) -> int:
    print("OK board marked published" if board_published(delivery, force=True) else "OK no board obligation pending")
    return 0
