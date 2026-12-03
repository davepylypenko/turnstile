import json, re, sys
sys.path.insert(0, __import__("os").path.dirname(__file__))
from _common import read_payload, delivery_dir, plugin_root, managed

SEGMENT = re.compile(r"[;&|\n]+")
TURNSTILE = re.compile(r"(?:^|[\s/=])turnstile(?:\s+--delivery(?:\s+|=)\S+)?\s+(\S+)(?:\s+(\S+))?")
WRITES = {"pass", "bug", "threads", "jira-synced", "plan-submitted", "render-board", "board-url", "board-published", "repo", "attach"}
SUB_WRITES = {"pr": {"add", "retarget"}, "config": {"set", "unset", "apply"}}

def is_write(command: str) -> bool:
    for seg in SEGMENT.split(command or ""):
        if re.search(r"(^|\s)(-h|--help)(\s|$)", seg):
            continue
        m = TURNSTILE.search(seg)
        if not m:
            continue
        sub, arg = m.group(1), m.group(2) or ""
        if sub in WRITES or arg in SUB_WRITES.get(sub, ()):
            return True
    return False

def main():
    p = read_payload(); ti = p.get("tool_input")
    cwd = p.get("cwd"); cwd = cwd if isinstance(cwd, str) and cwd else "."
    if not isinstance(ti, dict) or not is_write(ti.get("command") or "") or not managed(cwd):
        return
    sys.path.insert(0, str(plugin_root()))
    from turnstile_cli import obligations
    items = obligations.lines(obligations.load(delivery_dir(cwd)))
    if items:
        text = "turnstile: sync obligations pending, do them before anything else:\n" + "\n".join("- " + i for i in items)
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}))

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.stderr.write("turnstile: bash sync hook failed (%s: %s)\n" % (type(e).__name__, e))
    sys.exit(0)
