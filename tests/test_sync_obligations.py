import contextlib, io as _io, json, os, pathlib, shutil, tempfile, time, unittest
from turnstile_cli import state
from turnstile_cli import obligations, pass_cmd, sync
from tests.test_hooks import hook
from tests.test_pass import FakeIO, opts, run_capture, READY_OPTS, H, LINK, FIX

class BoardIO(FakeIO):
    render_boards = pass_cmd.IO.render_boards

PENDING_JIRA = {"ticket": "MYD-1", "status": "On Review", "pr": "jsfiller#1"}

class Recorded(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp()) / "delivery"; self.d.mkdir(); sync.record(self.d, True, "aaaaaaaa11111111")
        shutil.copy(FIX, self.d / "state.json")
        (self.d / "reports").mkdir(); (self.d / "reports" / "R.md").write_text("ok")
        self.io = BoardIO(heads={"jsfiller#1": H, "docs-platform#2": "bbbbbbbb22222222"})

    def to_human(self):
        self.assertEqual(pass_cmd.run(self.d, "pr", "jsfiller#1", "READY", opts(**READY_OPTS), self.io), 0)
        data = json.loads((self.d / "state.json").read_text()); data["stories"]["S1"]["state"] = "DONE"
        (self.d / "state.json").write_text(json.dumps(data))
        rc, out = run_capture(self.d, "pr", "jsfiller#1", "ON_HUMAN_REVIEW", opts(head=H, slack=LINK, reviewers="isachivka"), self.io)
        self.assertEqual(rc, 0); return out

    def test_a_pass_that_prints_board_and_jira_records_both(self):
        out = self.to_human()
        self.assertIn("JIRA: ", out); self.assertIn("BOARD: publish", out)
        pending = obligations.load(self.d)
        self.assertEqual(pending["board"]["path"], str(self.d / "boards" / "leadlogin.html"))
        self.assertEqual(pending["board"]["sha256"], obligations.file_sha(self.d / "boards" / "leadlogin.html"))
        self.assertEqual(pending["jira"], [{"ticket": "MYD-10", "status": "On Review", "pr": "jsfiller#1"}])
        self.assertIn(".sync-pending.json", (self.d / ".gitignore").read_text().splitlines())

    def test_jira_synced_removes_the_matching_item(self):
        self.to_human()
        with contextlib.redirect_stdout(_io.StringIO()):
            self.assertEqual(pass_cmd.jira_synced(self.d, "jsfiller#1", "On Review", self.io), 0)
        pending = obligations.load(self.d)
        self.assertEqual(pending["jira"], []); self.assertIn("board", pending)

    def test_board_clears_only_on_the_recorded_sha(self):
        self.to_human()
        board = self.d / "boards" / "leadlogin.html"; original = board.read_text()
        board.write_text(original + "<!-- rerendered -->")
        self.assertFalse(obligations.board_published(self.d, str(board)))
        self.assertIn("board", obligations.load(self.d))
        board.write_text(original)
        self.assertFalse(obligations.board_published(self.d, str(self.d / "other.html")))
        self.assertTrue(obligations.board_published(self.d, str(board)))
        self.assertNotIn("board", obligations.load(self.d))

    def test_a_brief_does_not_create_a_board_obligation(self):
        self.assertEqual(obligations.load(self.d), {})
        pass_cmd._side_effects(self.d, state.load(self.d / "state.json"), ["brief x for y"], self.io, False, owe_sync=False)
        self.assertEqual(obligations.load(self.d), {})

class Hooks(unittest.TestCase):
    def setUp(self):
        self.ws = pathlib.Path(tempfile.mkdtemp()); self.d = self.ws / "delivery"; self.d.mkdir()
        shutil.copy(FIX, self.d / "state.json"); (self.ws / ".turnstile").write_text("delivery\n")
        (self.d / "board.html").write_text("<html>")
        self.board = {"path": str(self.d / "board.html"), "url": "https://claude.ai/artifact/x", "sha256": obligations.file_sha(self.d / "board.html")}
        self.pending = {"board": self.board, "jira": [PENDING_JIRA]}
        obligations.save(self.d, self.pending)

    def stop(self, **extra):
        return hook("stop_sync.py", dict({"hook_event_name": "Stop", "cwd": str(self.ws)}, **extra), self.ws)

    def test_stop_blocks_with_the_exact_reason(self):
        r = self.stop(); self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout); self.assertEqual(out["decision"], "block")
        self.assertIn("- publish %s → https://claude.ai/artifact/x" % self.board["path"], out["reason"])
        self.assertIn('- transition MYD-1 → On Review via transitionJiraIssue, then turnstile jira-synced jsfiller#1 "On Review"', out["reason"])

    def test_stop_does_not_loop_on_an_unchanged_pending_set(self):
        self.assertEqual(json.loads(self.stop().stdout)["decision"], "block")
        r = self.stop(stop_hook_active=True); out = json.loads(r.stdout)
        self.assertNotIn("decision", out); self.assertIn("publish", out["systemMessage"]); self.assertIn("MYD-1", out["systemMessage"])
        changed = dict(self.pending, jira=[PENDING_JIRA, dict(PENDING_JIRA, ticket="MYD-2", pr="docs-platform#2")])
        obligations.save(self.d, dict(changed, blocked=obligations.load(self.d)["blocked"]))
        self.assertEqual(json.loads(self.stop(stop_hook_active=True).stdout)["decision"], "block")

    def test_stop_lists_unrecorded_reports_but_they_alone_do_not_block(self):
        obligations.save(self.d, {})
        self.assertEqual(self.stop().stdout, "")
        obligations.save(self.d, self.pending)
        (self.d / "reports").mkdir(exist_ok=True)
        future = time.time() + 60; (self.d / "reports" / "T-1.md").write_text("x"); os.utime(self.d / "reports" / "T-1.md", (future, future))
        self.assertIn("record the facts of reports/T-1.md (turnstile pass/bug), then sync Jira and the board", json.loads(self.stop().stdout)["reason"])

    def test_stop_is_silent_outside_a_workspace_and_with_nothing_pending(self):
        other = pathlib.Path(tempfile.mkdtemp())
        r = hook("stop_sync.py", {"cwd": str(other)}, other); self.assertEqual((r.returncode, r.stdout), (0, ""))
        obligations.save(self.d, {})
        r = self.stop(); self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_artifact_hook_clears_the_board_on_a_matching_sha_only(self):
        payload = {"tool_name": "Artifact", "tool_input": {"file_path": self.board["path"]}, "tool_response": {}, "cwd": str(self.ws)}
        (self.d / "board.html").write_text("<html>newer")
        hook("post_artifact.py", payload, self.ws); self.assertIn("board", obligations.load(self.d))
        (self.d / "board.html").write_text("<html>")
        hook("post_artifact.py", dict(payload, tool_response={"is_error": True}), self.ws); self.assertIn("board", obligations.load(self.d))
        hook("post_artifact.py", dict(payload, tool_input={"url": self.board["url"]}), self.ws)
        self.assertNotIn("board", obligations.load(self.d)); self.assertEqual(len(obligations.load(self.d)["jira"]), 1)

    def bash(self, command):
        return hook("post_bash_sync.py", {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.ws)}, self.ws)

    def test_bash_hook_is_silent_on_read_only_commands(self):
        for cmd in ("turnstile status", "turnstile status --brief", "turnstile reconcile --json", "turnstile config list", "turnstile bug --help",
                    "turnstile pass --help", "turnstile brief implementer T-1", "ls delivery", "turnstile pr add --help"):
            r = self.bash(cmd); self.assertEqual((r.returncode, r.stdout), (0, ""), cmd)

    def test_bash_hook_lists_the_pending_items_after_a_write_command(self):
        for cmd in ("turnstile pass pr jsfiller#1 READY --head abc", "cd x && /Users/me/.local/bin/turnstile jira-synced jsfiller#1 \"On Review\"",
                    "turnstile bug add --story S1 --title t --source tester", "turnstile pr add jsfiller#1 --story S1 --ticket MYD-1", "turnstile config set a=b"):
            r = self.bash(cmd); ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("transition MYD-1 → On Review", ctx, cmd)
        obligations.save(self.d, {})
        self.assertEqual(self.bash("turnstile pass pr jsfiller#1 READY").stdout, "")

if __name__ == "__main__":
    unittest.main()
