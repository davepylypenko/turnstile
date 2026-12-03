import pathlib, shutil, tempfile, unittest
from tests.test_hooks import hook, FIX

class AgentBackground(unittest.TestCase):
    def setUp(self):
        self.ws = pathlib.Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, str(self.ws), True)
        d = self.ws / "delivery"; d.mkdir(); shutil.copy(FIX, d / "state.json"); (self.ws / ".turnstile").write_text("delivery\n")

    def bash(self, cmd, background=False, role=None, env=None):
        ti = {"command": cmd}
        if background: ti["run_in_background"] = True
        payload = {"tool_name": "Bash", "tool_input": ti, "cwd": str(self.ws)}
        if role: payload["agent_type"] = "turnstile:" + role
        return hook("guard_bash.py", payload, self.ws, env)

    def test_subagent_roles_cannot_background(self):
        for role in ("implementer", "gate-runner", "tester", "deployer"):
            r = self.bash("gh pr checks 5 --watch", background=True, role=role)
            self.assertEqual(r.returncode, 2, role); self.assertIn("agent-background", r.stderr); self.assertIn("600000", r.stderr)
        r = self.bash("gh run watch 1 --exit-status", background=True, env={"TURNSTILE_ROLE": "reviewer"})
        self.assertEqual(r.returncode, 2); self.assertIn("agent-background", r.stderr)

    def test_subagent_foreground_and_orchestrator_background_pass(self):
        self.assertEqual(self.bash("gh pr checks 5 --watch", role="implementer").returncode, 0)
        r = self.bash("gh pr checks 5 --watch", background=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_cleanup_yes_is_the_orchestrators_only(self):
        for cmd in ("turnstile cleanup --yes", "turnstile cleanup --force-open --yes", "turnstile --delivery /x cleanup --yes"):
            r = self.bash(cmd, role="implementer"); self.assertEqual(r.returncode, 2, cmd); self.assertIn("cleanup-yes", r.stderr)
            self.assertEqual(self.bash(cmd).returncode, 0, cmd)
        for cmd in ("turnstile cleanup", "turnstile cleanup --request"):
            self.assertEqual(self.bash(cmd, role="implementer").returncode, 0, cmd)

if __name__ == "__main__":
    unittest.main()
