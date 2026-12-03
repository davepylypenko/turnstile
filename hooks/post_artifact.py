import sys
sys.path.insert(0, __import__("os").path.dirname(__file__))
from _common import read_payload, delivery_dir, plugin_root, managed

def failed(response) -> bool:
    return isinstance(response, dict) and bool(response.get("is_error") or response.get("error"))

def main():
    p = read_payload(); ti = p.get("tool_input")
    cwd = p.get("cwd"); cwd = cwd if isinstance(cwd, str) and cwd else "."
    if not isinstance(ti, dict) or failed(p.get("tool_response")) or not managed(cwd):
        return
    sys.path.insert(0, str(plugin_root()))
    from turnstile_cli import obligations
    file_path = ti.get("file_path") if isinstance(ti.get("file_path"), str) else None
    url = ti.get("url") if isinstance(ti.get("url"), str) else None
    obligations.board_published(delivery_dir(cwd), file_path, url)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.stderr.write("turnstile: artifact hook failed (%s: %s)\n" % (type(e).__name__, e))
    sys.exit(0)
