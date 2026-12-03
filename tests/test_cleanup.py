import contextlib, io, json, os, pathlib, shutil, subprocess, tempfile, unittest
from unittest import mock
from turnstile_cli import cleanup_cmd, state, sync

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "state_min.json"

def out_of(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf): rc = fn(*a, **kw)
    return rc, buf.getvalue()

class Cleanup(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, str(self.tmp), True)
        cfg = self.tmp / "gitconfig"; cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n[init]\n\tdefaultBranch = main\n[protocol \"file\"]\n\tallow = always\n")
        env = {"GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1", "TURNSTILE_USER_CONFIG": str(self.tmp / "u.json"), "HOME": str(self.tmp)}
        patch = mock.patch.dict(os.environ, env); patch.start(); self.addCleanup(patch.stop)
        self.clones = {}
        for name in ("pdffiller-knowledge", "app"):
            bare = self.tmp / "origin" / (name + ".git"); bare.parent.mkdir(exist_ok=True)
            self.git(self.tmp, "init", "-q", "--bare", str(bare)); self.git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
            clone = self.tmp / "clones" / name; clone.parent.mkdir(exist_ok=True)
            self.git(self.tmp, "clone", "-q", str(bare), str(clone))
            (clone / "README.md").write_text(name + "\n")
            if name == "pdffiller-knowledge":
                (clone / ".gitignore").write_text(".workspace.json\n.sync.json\n.*.tmp\n")
            self.git(clone, "add", "."); self.git(clone, "commit", "-qm", "seed"); self.git(clone, "push", "-q", "origin", "main")
            self.clones[name] = clone
        self.ws = self.tmp / "ws"; self.ws.mkdir()
        (self.ws / ".turnstile").write_text("pdffiller-knowledge/delivery\n"); (self.ws / "CLAUDE.md").write_text("x\n")
        self.kn = self.ws / "pdffiller-knowledge"
        self.git(self.clones["pdffiller-knowledge"], "worktree", "add", "-q", "-b", "epic/myd-1", str(self.kn), "main")
        self.delivery = self.kn / "delivery"; self.delivery.mkdir()
        shutil.copy(FIX, self.delivery / "state.json"); (self.delivery / ".state.lock").write_text("")
        self.set_story_state("DONE", commit=False)
        (self.delivery / ".workspace.json").write_text(json.dumps({"workspace": str(self.ws), "clone_root": str(self.tmp / "clones"), "knowledge": str(self.kn), "repos": {"app": str(self.ws / "app")}}))
        self.git(self.kn, "add", "-A"); self.git(self.kn, "commit", "-qm", "delivery"); self.git(self.kn, "push", "-q", "-u", "origin", "epic/myd-1")
        sync.record(self.delivery, True, self.git(self.kn, "rev-parse", "HEAD"))
        self.app = self.ws / "app"; self.app_s1 = self.ws / "app-s1"
        self.git(self.clones["app"], "worktree", "add", "-q", "-b", "ws/myd-1", str(self.app), "main")
        self.git(self.clones["app"], "worktree", "add", "-q", "-b", "feature/s1", str(self.app_s1), "main")
        self.git(self.app_s1, "push", "-q", "-u", "origin", "feature/s1")
        (self.app_s1 / "node_modules" / "pkg").mkdir(parents=True); (self.app_s1 / "node_modules" / "pkg" / "big.bin").write_bytes(b"x" * 300000)
        (self.app_s1 / ".gitignore").write_text("node_modules\n"); self.git(self.app_s1, "add", "."); self.git(self.app_s1, "commit", "-qm", "ignore"); self.git(self.app_s1, "push", "-q")

    def git(self, cwd, *args):
        return subprocess.run(["git"] + list(args), cwd=str(cwd), capture_output=True, text=True, check=True).stdout.strip()

    def set_story_state(self, s, commit=True):
        p = self.delivery / "state.json"; d = json.loads(p.read_text()); d["stories"]["S1"]["state"] = s; p.write_text(json.dumps(d))
        if commit: self.commit_state()

    def commit_state(self):
        self.git(self.kn, "add", "-A"); self.git(self.kn, "commit", "-qm", "state"); self.git(self.kn, "push", "-q")
        sync.record(self.delivery, True, self.git(self.kn, "rev-parse", "HEAD"))

    def approve(self):
        p = self.delivery / "state.json"; d = json.loads(p.read_text())
        d["awaiting_human"].append({"id": "ah-1", "owner": "lead", "type": "cleanup", "payload": str(self.ws), "approved_at": "2026-12-03T00:00:00Z", "created_at": "x"})
        p.write_text(json.dumps(d)); self.commit_state()

    def run_cleanup(self, **kw):
        return out_of(cleanup_cmd.run, self.delivery, **kw)

    def test_dry_run_lists_worktrees_sizes_and_artefacts_and_removes_nothing(self):
        rc, out = self.run_cleanup()
        self.assertEqual(rc, 0, out)
        for needle in (str(self.app), str(self.app_s1), str(self.kn), "feature/s1", "ws/myd-1", "epic/myd-1", "node_modules", "TOTAL", "in 3 worktree(s)", "DRY RUN", "closed"):
            self.assertIn(needle, out)
        line = next(l for l in out.splitlines() if "artefact" in l and "node_modules" in l)
        self.assertRegex(line, r"\d+(\.\d)? (KB|MB)")
        self.assertTrue(self.app_s1.exists() and self.kn.exists() and self.ws.exists())

    def test_dry_run_reports_what_blocks_and_what_stays(self):
        (self.app / "new.txt").write_text("wip")
        (self.ws / "stray-clone").mkdir(); (self.ws / "stray-clone" / ".git").mkdir()
        rc, out = self.run_cleanup()
        self.assertEqual(rc, 0, out)
        self.assertIn("BLOCKS: 1 uncommitted", out); self.assertIn("KEPT %s (a clone, not a worktree)" % (self.ws / "stray-clone"), out)

    def test_yes_refuses_without_an_approved_entry(self):
        rc, out = self.run_cleanup(yes=True)
        self.assertEqual(rc, 2); self.assertIn("no approved cleanup entry", out); self.assertTrue(self.app_s1.exists())

    def test_yes_refuses_a_dirty_worktree(self):
        self.approve(); (self.app / "new.txt").write_text("wip")
        rc, out = self.run_cleanup(yes=True)
        self.assertEqual(rc, 2); self.assertIn("%s has 1 uncommitted" % self.app, out); self.assertIn("REFUSED", out); self.assertTrue(self.app.exists())

    def test_yes_refuses_unpushed_commits(self):
        self.approve(); (self.app_s1 / "a.txt").write_text("a"); self.git(self.app_s1, "add", "."); self.git(self.app_s1, "commit", "-qm", "local only")
        rc, out = self.run_cleanup(yes=True)
        self.assertEqual(rc, 2); self.assertIn("%s has 1 commit(s) on no remote" % self.app_s1, out); self.assertTrue(self.app_s1.exists())

    def test_yes_refuses_an_open_epic_unless_forced(self):
        self.approve(); self.set_story_state("IN_PROGRESS")
        rc, out = self.run_cleanup(yes=True)
        self.assertEqual(rc, 2); self.assertIn("not closed", out); self.assertTrue(self.app_s1.exists())
        rc, out = self.run_cleanup(yes=True, force_open=True)
        self.assertEqual(rc, 0, out); self.assertFalse(self.ws.exists())

    def test_yes_refuses_when_the_epic_branch_is_not_pushed(self):
        self.approve(); sync.record(self.delivery, False, None, "offline")
        rc, out = self.run_cleanup(yes=True)
        self.assertEqual(rc, 2); self.assertIn("not pushed (SYNC)", out); self.assertTrue(self.kn.exists())

    def test_yes_removes_worktrees_and_the_folder_when_every_condition_holds(self):
        self.approve()
        rc, out = self.run_cleanup(yes=True)
        self.assertEqual(rc, 0, out); self.assertIn("OK freed about", out); self.assertIn("removed workspace folder", out)
        self.assertFalse(self.ws.exists())
        for name in ("pdffiller-knowledge", "app"):
            clone = self.clones[name]
            self.assertTrue((clone / ".git").is_dir())
            self.assertEqual(self.git(clone, "worktree", "list", "--porcelain").count("worktree "), 1)
        self.assertIn("epic/myd-1", self.git(self.clones["pdffiller-knowledge"], "branch", "--list", "epic/myd-1"))
        self.assertIn("epic/myd-1", self.git(self.clones["pdffiller-knowledge"], "ls-remote", "--heads", "origin", "epic/myd-1"))

    def test_yes_keeps_the_folder_when_a_clone_sits_in_it(self):
        self.approve(); (self.ws / "stray-clone").mkdir(); (self.ws / "stray-clone" / ".git").mkdir()
        rc, out = self.run_cleanup(yes=True)
        self.assertEqual(rc, 0, out); self.assertIn("not emptied", out)
        self.assertEqual(sorted(os.listdir(str(self.ws))), ["stray-clone"]); self.assertFalse(self.app.exists())

    def test_request_opens_one_cleanup_entry_and_reuses_it(self):
        rc, out = self.run_cleanup(request_=True)
        self.assertEqual(rc, 0, out); self.assertIn("turnstile approve ah-1", out)
        rc, out = self.run_cleanup(request_=True)
        self.assertIn("turnstile approve ah-1", out)
        entries = state.load(self.delivery / "state.json").data["awaiting_human"]
        self.assertEqual([(e["type"], e["payload"]) for e in entries], [("cleanup", str(self.ws))])

    def test_request_refuses_an_open_epic(self):
        self.set_story_state("IN_PROGRESS")
        rc, out = self.run_cleanup(request_=True)
        self.assertEqual(rc, 2); self.assertIn("not closed", out)

    def test_discover_ignores_worktrees_outside_the_workspace(self):
        outside = self.tmp / "elsewhere"; self.git(self.clones["app"], "worktree", "add", "-q", "-b", "feature/out", str(outside), "main")
        trees, _ = cleanup_cmd.discover(self.ws, self.kn)
        self.assertNotIn(outside.resolve(), [t.path for t in trees])

if __name__ == "__main__":
    unittest.main()
