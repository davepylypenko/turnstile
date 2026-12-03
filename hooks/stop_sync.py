import json, sys
sys.path.insert(0, __import__("os").path.dirname(__file__))
from _common import read_payload, delivery_dir, plugin_root, managed

def main():
    p = read_payload()
    cwd = p.get("cwd"); cwd = cwd if isinstance(cwd, str) and cwd else "."
    if not managed(cwd):
        return
    sys.path.insert(0, str(plugin_root()))
    from turnstile_cli import obligations
    delivery = delivery_dir(cwd)
    pending = obligations.load(delivery)
    items = obligations.lines(pending)
    if not items:
        return
    key = obligations.digest(pending)
    if p.get("stop_hook_active") and pending.get("blocked") == key:
        print(json.dumps({"systemMessage": "turnstile: still unsynced, not blocking again: " + "; ".join(items)}))
        return
    reports = obligations.unrecorded_reports(delivery)
    reason = "Sync obligations are pending; do them before ending the turn:\n" + "\n".join("- " + i for i in items)
    if reports:
        reason += "\nReports not recorded yet:\n" + "\n".join(
            "- record the facts of reports/%s (turnstile pass/bug), then sync Jira and the board" % r for r in reports)
    pending["blocked"] = key
    obligations.save(delivery, pending)
    print(json.dumps({"decision": "block", "reason": reason}))

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.stderr.write("turnstile: stop hook failed (%s: %s)\n" % (type(e).__name__, e))
    sys.exit(0)
