import glob, os, re, subprocess, unittest

try:
    import yaml
except ImportError:  # CI installs PyYAML; skip locally if missing
    yaml = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipIf(yaml is None, "PyYAML not installed")
class WorkflowSafety(unittest.TestCase):
    """Catch the classic workflow mistakes before they reach GitHub."""

    def workflows(self):
        for p in sorted(glob.glob(os.path.join(ROOT, ".github", "workflows", "*.yml"))):
            with open(p, encoding="utf-8") as fh:
                raw = fh.read()
            yield os.path.basename(p), yaml.safe_load(raw), raw

    def test_yaml_parses_and_run_blocks_are_valid_bash(self):
        for name, w, _ in self.workflows():
            for jname, job in w["jobs"].items():
                for s in job["steps"]:
                    if "run" in s:
                        script = s["run"].replace("${{", "$(( 0 ))#").replace("}}", "")
                        r = subprocess.run(["bash", "-n"], input=script, capture_output=True, text=True)
                        self.assertEqual(r.returncode, 0, f"{name}/{jname}/{s.get('name')}: {r.stderr[:200]}")

    def test_third_party_actions_are_pinned_to_a_commit_sha(self):
        for name, _w, raw in self.workflows():
            for m in re.finditer(r"uses:\s*([\w./-]+)@(\S+)", raw):
                self.assertRegex(m.group(2), r"^[0-9a-f]{40}$", f"{name}: {m.group(1)} is not pinned to a SHA")

    def test_every_job_has_a_timeout_and_every_workflow_declares_permissions(self):
        for name, w, _ in self.workflows():
            self.assertIn("permissions", w, name)
            for jname, job in w["jobs"].items():
                self.assertIn("timeout-minutes", job, f"{name}/{jname}")

    def test_data_writing_workflows_share_one_concurrency_group(self):
        groups = {n: w.get("concurrency", {}).get("group") for n, w, _ in self.workflows() if n in ("collect.yml", "optimize.yml", "ai-probe.yml")}
        self.assertEqual(set(groups.values()), {"collect"}, groups)

    def test_data_writing_workflows_check_out_the_latest_main_not_the_queued_trigger_commit(self):
        for name, w, _ in self.workflows():
            if name in ("collect.yml", "optimize.yml", "ai-probe.yml"):
                co = [s for s in w["jobs"][next(iter(w["jobs"]))]["steps"] if str(s.get("uses", "")).startswith("actions/checkout")][0]
                self.assertIn("default_branch", str(co["with"].get("ref", "")), f"{name}: a run queued behind another one would build on stale data")

    def test_unit_test_failures_never_block_the_scheduled_data_runs(self):
        # a red test once stopped data collection for two days; CI is the gate for code, the audit is the gate for the site
        for name, w, _ in self.workflows():
            if name in ("collect.yml", "optimize.yml"):
                step = [s for s in w["jobs"][next(iter(w["jobs"]))]["steps"] if "unittest" in str(s.get("run", ""))][0]
                self.assertTrue(step.get("continue-on-error"), name)

    def test_commit_steps_stage_everything_the_build_writes(self):
        for name, _w, raw in self.workflows():
            if "Commit data" in raw:
                self.assertIn("git add -A docs CHANGELOG.md", raw, name)
                self.assertIn("--autostash", raw, name)
                self.assertIn("for attempt in 1 2 3", raw, name)  # pushes are retried (races with other runs)
                self.assertIn("git rebase --abort", raw, name)


if __name__ == "__main__":
    unittest.main()
