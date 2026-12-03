import json
import shlex
import subprocess
import tempfile
from datetime import timedelta
from pathlib import Path

from test_yoyo import CliTestCase, yoyo


def _init_git_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    run = lambda *cmd: subprocess.run(cmd, cwd=repo, check=True, capture_output=True)
    run("git", "init", "-q", "-b", "main")
    run("git", "config", "user.email", "test@example.com")
    run("git", "config", "user.name", "Test")
    target = repo / "app.py"
    target.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    run("git", "add", "app.py")
    run("git", "commit", "-q", "-m", "init")
    target.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    return repo


class SubscriptionGuardTests(CliTestCase):
    def _review_config(self, tmp: str) -> Path:
        script = Path(tmp) / "reviewer.py"
        script.write_text("import sys\nsys.stdin.read()\nprint('LGTM — no Blocker/High defects.')\n", encoding="utf-8")
        cmd = shlex.split(f"python3 {shlex.quote(str(script))}")
        agents = {
            "r1": {"command": cmd, "read_only_args": ["--ro"]},
            "r2": {"command": cmd, "read_only_args": ["--ro"]},
        }
        config = Path(tmp) / "agents.json"
        config.write_text(json.dumps({"agents": agents}), encoding="utf-8")
        return config

    # --- (a) Per-role effort defaults & --effort flag wiring ----------------

    def test_default_effort_by_role_for_claude_codex_agy_muse(self):
        expectations = [
            ("opinion", "medium"),
            ("review", "medium"),
            ("worker", "high"),
        ]
        for role, expected in expectations:
            with self.subTest(agent="claude", role=role):
                code, stdout, stderr = self.run_cli(["ask", "claude", "--role", role, "--dry-run", "--json", "check"])
                self.assertEqual(code, 0, stderr)
                cmd = json.loads(stdout)["command"]
                self.assertEqual(cmd[cmd.index("--effort") + 1], expected)

            with self.subTest(agent="codex", role=role):
                code, stdout, stderr = self.run_cli(["ask", "codex", "--role", role, "--dry-run", "--json", "check"])
                self.assertEqual(code, 0, stderr)
                cmd = json.loads(stdout)["command"]
                self.assertIn("-c", cmd)
                self.assertIn(f"model_reasoning_effort={expected}", cmd)

            with self.subTest(agent="agy", role=role):
                code, stdout, stderr = self.run_cli(["ask", "agy", "--role", role, "--dry-run", "--json", "check"])
                self.assertEqual(code, 0, stderr)
                cmd = json.loads(stdout)["command"]
                self.assertEqual(cmd[cmd.index("--effort") + 1], expected)

            with self.subTest(agent="muse", role=role):
                code, stdout, stderr = self.run_cli(["ask", "muse", "--role", role, "--dry-run", "--json", "check"])
                self.assertEqual(code, 0, stderr)
                cmd = json.loads(stdout)["command"]
                self.assertEqual(cmd[cmd.index("--reasoning-effort") + 1], expected)

    def test_explicit_effort_override_and_inherit(self):
        for agent, flag, fmt in [
            ("claude", "--effort", lambda lvl: lvl),
            ("codex", "-c", lambda lvl: f"model_reasoning_effort={lvl}"),
            ("agy", "--effort", lambda lvl: lvl),
            ("muse", "--reasoning-effort", lambda lvl: lvl),
        ]:
            with self.subTest(agent=agent, mode="explicit"):
                code, stdout, stderr = self.run_cli(
                    ["ask", agent, "--role", "review", "--effort", "xhigh", "--dry-run", "--json", "check"]
                )
                self.assertEqual(code, 0, stderr)
                cmd = json.loads(stdout)["command"]
                self.assertIn(flag, cmd)
                self.assertIn(fmt("xhigh"), cmd)

            with self.subTest(agent=agent, mode="inherit"):
                code, stdout, stderr = self.run_cli(
                    ["ask", agent, "--role", "worker", "--effort", "inherit", "--dry-run", "--json", "check"]
                )
                self.assertEqual(code, 0, stderr)
                cmd = json.loads(stdout)["command"]
                self.assertNotIn("--effort", cmd)
                self.assertNotIn("--reasoning-effort", cmd)
                self.assertFalse(any(part.startswith("model_reasoning_effort=") for part in cmd))

    def test_ask_omitted_role_defaults_to_opinion_medium_effort(self):
        code, stdout, stderr = self.run_cli(["ask", "codex", "--dry-run", "--json", "second opinion please"])
        self.assertEqual(code, 0, stderr)
        cmd = json.loads(stdout)["command"]
        self.assertIn("model_reasoning_effort=medium", cmd)

    def test_review_command_defaults_effort_medium_and_honors_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_git_repo(Path(tmp))
            code, stdout, stderr = self.run_cli(
                ["review", "--cwd", str(repo), "--agents", "codex,claude", "--dry-run", "--json"]
            )
            self.assertEqual(code, 0, stderr)
            # dry-run prints one JSON object per reviewer; parse them sequentially.
            decoder = json.JSONDecoder()
            payloads = []
            idx = 0
            text = stdout.strip()
            while idx < len(text):
                obj, next_idx = decoder.raw_decode(text, idx)
                payloads.append(obj)
                idx = next_idx
                while idx < len(text) and text[idx].isspace():
                    idx += 1
            by_agent = {item["agent"]: item["command"] for item in payloads}
            self.assertIn("model_reasoning_effort=medium", by_agent["codex"])
            self.assertEqual(by_agent["claude"][by_agent["claude"].index("--effort") + 1], "medium")

            code, stdout, stderr = self.run_cli(
                ["review", "--cwd", str(repo), "--agents", "claude", "--effort", "low", "--dry-run", "--json"]
            )
            self.assertEqual(code, 0, stderr)
            cmd = json.loads(stdout)["command"]
            self.assertEqual(cmd[cmd.index("--effort") + 1], "low")

    # --- (b) Lean read-only invocations (--disable-slash-commands) ----------

    def test_read_only_passes_disable_slash_commands_to_claude_and_agy(self):
        for agent in ("claude", "agy"):
            with self.subTest(agent=agent, read_only=True):
                code, stdout, stderr = self.run_cli(
                    ["ask", agent, "--role", "review", "--read-only", "--dry-run", "--json", "review this"]
                )
                self.assertEqual(code, 0, stderr)
                cmd = json.loads(stdout)["command"]
                self.assertIn("--disable-slash-commands", cmd)

            with self.subTest(agent=agent, read_only=False):
                code, stdout, stderr = self.run_cli(
                    ["ask", agent, "--role", "worker", "--dry-run", "--json", "edit this"]
                )
                self.assertEqual(code, 0, stderr)
                cmd = json.loads(stdout)["command"]
                self.assertNotIn("--disable-slash-commands", cmd)

            with self.subTest(agent=agent, raw_read_only=True):
                code, stdout, stderr = self.run_cli(
                    ["ask", agent, "--raw", "--read-only", "--dry-run", "--json", "/custom-cmd"]
                )
                self.assertEqual(code, 0, stderr)
                cmd = json.loads(stdout)["command"]
                self.assertNotIn("--disable-slash-commands", cmd)

    # --- (c) Review-storm circuit breaker -----------------------------------

    def test_review_circuit_breaker_blocks_third_ask_review_and_allows_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_git_repo(Path(tmp))
            config = self._review_config(tmp)
            state = Path(tmp) / "state"
            env = {"YOYO_STATE_DIR": str(state), "YOYO_CONFIG": str(config)}

            for attempt in (1, 2):
                code, stdout, stderr = self.run_cli(
                    ["ask", "r1", "--role", "review", "--read-only", "--cwd", str(repo), f"review pass {attempt}"],
                    env=env,
                )
                self.assertEqual(code, 0, stderr)
                self.assertIn("LGTM", stdout)

            # Run #3 on the same (cwd, HEAD) within 60m must refuse with exit code 2.
            code, stdout, stderr = self.run_cli(
                ["ask", "r1", "--role", "review", "--read-only", "--cwd", str(repo), "review pass 3"],
                env=env,
            )
            self.assertEqual(code, 2)
            self.assertEqual(
                stderr.strip(),
                "yoyo: review cap reached (2 reviews on this repo/HEAD in the last 60m). "
                "Fix blockers and ship, or pass --force.",
            )

            # --force bypasses the cap.
            code, stdout, stderr = self.run_cli(
                ["ask", "r1", "--role", "review", "--read-only", "--cwd", str(repo), "--force", "review pass 3 forced"],
                env=env,
            )
            self.assertEqual(code, 0, stderr)
            self.assertIn("LGTM", stdout)

            # Non-review roles on the same repo/HEAD are unaffected.
            code, stdout, stderr = self.run_cli(
                ["ask", "r1", "--role", "opinion", "--read-only", "--cwd", str(repo), "quick opinion"],
                env=env,
            )
            self.assertEqual(code, 0, stderr)

            # Committing a new HEAD resets the review budget.
            subprocess.run(["git", "commit", "-q", "-am", "fix blocker"], cwd=repo, check=True)
            code, stdout, stderr = self.run_cli(
                ["ask", "r1", "--role", "review", "--read-only", "--cwd", str(repo), "review new HEAD"],
                env=env,
            )
            self.assertEqual(code, 0, stderr)

    def test_review_circuit_breaker_on_review_subcommand_and_window_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_git_repo(Path(tmp))
            config = self._review_config(tmp)
            state = Path(tmp) / "state"
            env = {"YOYO_STATE_DIR": str(state), "YOYO_CONFIG": str(config)}

            # Multi-agent `yoyo review --agents r1,r2` counts as 1 review run, not 2.
            for _ in (1, 2):
                code, _, stderr = self.run_cli(
                    ["review", "--cwd", str(repo), "--agents", "r1,r2", "--synthesizer", "r1"],
                    env=env,
                )
                self.assertEqual(code, 0, stderr)

            # 3rd `yoyo review` on the same HEAD is blocked.
            code, _, stderr = self.run_cli(
                ["review", "--cwd", str(repo), "--agents", "r1"],
                env=env,
            )
            self.assertEqual(code, 2)
            self.assertEqual(
                stderr.strip(),
                "yoyo: review cap reached (2 reviews on this repo/HEAD in the last 60m). "
                "Fix blockers and ship, or pass --force.",
            )

            # `--force` overrides on `yoyo review`.
            code, _, stderr = self.run_cli(
                ["review", "--cwd", str(repo), "--agents", "r1", "--force"],
                env=env,
            )
            self.assertEqual(code, 0, stderr)

            # Aging out all existing review records (>60m ago) restores budget.
            stale_ts = yoyo.iso_utc(yoyo.utc_now() - timedelta(minutes=65))
            for meta_path in (state / "runs").glob("*/meta.json"):
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                meta["started_at"] = stale_ts
                meta_path.write_text(json.dumps(meta), encoding="utf-8")

            code, _, stderr = self.run_cli(
                ["review", "--cwd", str(repo), "--agents", "r1"],
                env=env,
            )
            self.assertEqual(code, 0, stderr)

    def test_review_circuit_breaker_background_does_not_self_block_and_refuses_third(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_git_repo(Path(tmp))
            config = self._review_config(tmp)
            state = Path(tmp) / "state"
            env = {"YOYO_STATE_DIR": str(state), "YOYO_CONFIG": str(config)}

            for attempt in (1, 2):
                code, stdout, stderr = self.run_cli(
                    ["ask", "r1", "--role", "review", "--read-only", "--cwd", str(repo), "--background", f"bg {attempt}"],
                    env=env,
                )
                self.assertEqual(code, 0, stderr)
                run_id = stdout.strip()
                code, out, err = self.run_cli(["wait", run_id, "--timeout", "15", "--poll", "0.05"], env=env)
                self.assertEqual(code, 0, err)
                self.assertIn("LGTM", out)

            # 3rd background review fails fast in foreground before detaching.
            code, stdout, stderr = self.run_cli(
                ["ask", "r1", "--role", "review", "--read-only", "--cwd", str(repo), "--background", "bg 3"],
                env=env,
            )
            self.assertEqual(code, 2)
            self.assertEqual(stdout.strip(), "")
            self.assertEqual(
                stderr.strip(),
                "yoyo: review cap reached (2 reviews on this repo/HEAD in the last 60m). "
                "Fix blockers and ship, or pass --force.",
            )

    # --- (d) Tighter ROLE_PROMPTS["review"] ---------------------------------

    def test_review_role_prompt_enforces_blocker_high_cap_and_clean_reply(self):
        prompt = yoyo.ROLE_PROMPTS["review"]
        self.assertIn("at most 5 findings", prompt)
        for keyword in ("Blocker", "High", "correctness", "runtime", "security", "concurrency", "data-loss"):
            self.assertIn(keyword, prompt)
        self.assertIn("file:line", prompt)
        self.assertIn("concrete failure mechanism", prompt)
        self.assertIn("NEVER flag style nits", prompt)
        self.assertIn("markdown/doc polish", prompt)
        self.assertIn("speculative abstractions", prompt)
        self.assertIn("LGTM — no Blocker/High defects.", prompt)

        code, stdout, stderr = self.run_cli(["ask", "claude", "--role", "review", "--read-only", "--dry-run", "audit"])
        self.assertEqual(code, 0, stderr)
        self.assertIn("LGTM — no Blocker/High defects.", stdout)
        self.assertIn("at most 5 findings", stdout)
