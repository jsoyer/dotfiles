#!/usr/bin/env python3
"""chezmoi-autoupdate: `apply --exclude dirs` must not strand files in new dirs.

`chezmoi apply --exclude dirs` never creates directories, so a managed file
whose parent directory does not exist yet fails with
`stat <dir>: no such file or directory` (seen with
.local/share/agent-host/mise-agents.toml). The script therefore creates the
missing managed directories first, with their chezmoi modes.
"""

import hashlib
import json
import os
import re
import signal
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_chezmoi-autoupdate"
FUNC = "ensure_missing_parent_dirs"


def extract_function(text):
    m = re.search(r"^%s\(\) \{\n.*?^\}\n" % FUNC, text, re.S | re.M)
    return m.group(0) if m else None


@unittest.skipUnless(shutil.which("chezmoi") and shutil.which("bash"), "needs chezmoi + bash")
class AutoupdateDirsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="autoupd-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        src, self.home = self.tmp / "src", self.tmp / "home"
        (src / "dot_local/share/agent-host").mkdir(parents=True)
        (src / "private_dot_ssh").mkdir()
        (src / "dot_local/share/agent-host/mise-agents.toml").write_text("x\n")
        (src / "private_dot_ssh/config").write_text("y\n")
        self.home.mkdir()
        (self.tmp / "c.toml").write_text("")
        # `timeout chezmoi ...` bypasses shell functions, so wrap via PATH.
        (self.tmp / "bin").mkdir()
        wrapper = self.tmp / "bin/chezmoi"
        wrapper.write_text('#!/bin/sh\nexec %s --source %s --destination %s --config %s "$@"\n'
                           % (shutil.which("chezmoi"), src, self.home, self.tmp / "c.toml"))
        wrapper.chmod(0o755)

    def run_bash(self, body):
        return subprocess.run(["bash", "-c", body], capture_output=True, text=True, timeout=60)

    def apply_like_autoupdate(self, prelude=""):
        body = (
            "export PATH=%s:$PATH\n"
            "LOG_FILE=%s; CHEZMOI_PHASE_TIMEOUT=60\n"
            "log() { :; }; log_err() { echo \"$*\" >&2; }\n%s\n"
            "chezmoi apply --force --exclude dirs --no-tty --keep-going 2>&1\n"
        ) % (self.tmp / "bin", self.tmp / "log", prelude)
        return self.run_bash(body)

    def test_script_defines_and_calls_helper(self):
        text = SCRIPT.read_text()
        self.assertIsNotNone(extract_function(text), "helper missing")
        calls = [l for l in text.splitlines() if l.strip() == FUNC]
        self.assertTrue(calls, "helper never called before apply")
        self.assertLess(text.index("\n            " + FUNC), text.index("chezmoi apply --force --exclude dirs"))

    def test_bug_without_helper(self):
        r = self.apply_like_autoupdate()
        self.assertIn("agent-host: no such file or directory", r.stdout + r.stderr)

    def test_helper_creates_missing_dirs_with_modes(self):
        func = extract_function(SCRIPT.read_text())
        self.assertIsNotNone(func)
        r = self.apply_like_autoupdate(func + FUNC)
        self.assertNotIn("no such file", r.stdout + r.stderr)
        self.assertEqual((self.home / ".local/share/agent-host/mise-agents.toml").read_text(), "x\n")
        self.assertEqual((self.home / ".ssh").stat().st_mode & 0o777, 0o700)

    def test_helper_leaves_existing_dirs_alone(self):
        func = extract_function(SCRIPT.read_text())
        self.assertIsNotNone(func)
        ssh = self.home / ".ssh"
        ssh.mkdir(mode=0o755)
        ssh.chmod(0o755)
        self.apply_like_autoupdate(func + FUNC)
        self.assertEqual(ssh.stat().st_mode & 0o777, 0o755)


class AutoupdateInitTest(unittest.TestCase):
    """End-to-end checks of chezmoi-autoupdate config template hash & init gate."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="autoupd-init-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.state = self.tmp / "xdg-state"
        self.src = self.home / ".local/share/chezmoi"
        (self.src / ".git").mkdir(parents=True)
        (self.src / ".chezmoi.toml.tmpl").write_text("# v1\n")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls.log"
        self._install_stub(
            "git",
            'echo "git $*" >> "$CALLS_LOG"\n'
            'case "$*" in *rev-parse*) echo deadbeef;; esac\n'
            "exit 0\n",
        )
        self._install_stub(
            "chezmoi",
            'echo "chezmoi $*" >> "$CALLS_LOG"\n'
            'if [ "$1" = "init" ] && [ "${STUB_INIT_FAIL:-0}" = "1" ]; then\n'
            '  echo "init prompt failure" >&2\n'
            "  exit 1\n"
            "fi\n"
            "exit 0\n",
        )
        self._install_stub(
            "agent-alert",
            'echo "agent-alert $*" >> "$CALLS_LOG"\n'
            'echo "alert result=ok backend=telegram reason=-" >&2\n'
            "exit 0\n",
        )
        self._install_stub(
            "dotfiles-generated-config",
            'echo "dotfiles-generated-config $*" >> "$CALLS_LOG"\nexit 0\n',
        )

    def _install_stub(self, name, body):
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + body)
        p.chmod(0o755)

    def run_autoupdate(self, **extra):
        if self.calls.exists():
            self.calls.unlink()
        env = {
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "CALLS_LOG": str(self.calls),
        }
        env.update(extra)
        r = subprocess.run(
            ["bash", str(SCRIPT)],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        calls = self.calls.read_text().splitlines() if self.calls.exists() else []
        log_file = self.home / ".cache/chezmoi-autoupdate/last-run.log"
        log_text = log_file.read_text() if log_file.exists() else ""
        return r, calls, log_text

    def _sha_file(self):
        return self.state / "chezmoi-autoupdate/config-template.sha256"

    @unittest.skipUnless(shutil.which("flock"), "needs util-linux flock")
    def test_apply_descendants_do_not_keep_the_update_locked(self):
        pidfile = self.tmp / "worker.pid"
        self._install_stub(
            "chezmoi",
            'if [ "$1" = "apply" ]; then sleep 30 & echo "$!" > "$WORKER_PID"; fi\n',
        )
        result, _, _ = self.run_autoupdate(WORKER_PID=str(pidfile))
        self.assertEqual(result.returncode, 0, result.stderr)
        pid = int(pidfile.read_text())
        try:
            os.kill(pid, 0)
            lock = self.home / ".cache/chezmoi-autoupdate/autoupdate.lock"
            probe = subprocess.run(["flock", "-n", str(lock), "true"], timeout=5)
            self.assertEqual(probe.returncode, 0, "the running descendant inherited the lock")
        finally:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    @unittest.skipUnless(shutil.which("flock"), "needs util-linux flock")
    def test_an_existing_update_still_excludes_a_second_run(self):
        import fcntl

        lock = self.home / ".cache/chezmoi-autoupdate/autoupdate.lock"
        lock.parent.mkdir(parents=True)
        with lock.open("w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result, calls, log = self.run_autoupdate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [])
        self.assertIn("Skipped: another instance is running", log)

    def test_unchanged_template_skips_init(self):
        digest = hashlib.sha256((self.src / ".chezmoi.toml.tmpl").read_bytes()).hexdigest()
        sha = self._sha_file()
        sha.parent.mkdir(parents=True, exist_ok=True)
        sha.write_text(digest + "\n")

        r, calls, _ = self.run_autoupdate()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(any(c.startswith("chezmoi init") for c in calls), calls)
        self.assertTrue(any(c.startswith("chezmoi apply") for c in calls), calls)

    def test_changed_template_runs_init_no_tty_before_apply(self):
        r, calls, _ = self.run_autoupdate()
        self.assertEqual(r.returncode, 0, r.stderr)
        init_idx = next(i for i, c in enumerate(calls) if c.startswith("chezmoi init"))
        apply_idx = next(i for i, c in enumerate(calls) if c.startswith("chezmoi apply"))
        self.assertLess(init_idx, apply_idx)
        self.assertIn("--no-tty", calls[init_idx])
        self.assertIn("--promptDefaults", calls[init_idx])
        sha = self._sha_file()
        self.assertTrue(sha.is_file())
        self.assertEqual(stat.S_IMODE(sha.stat().st_mode), 0o600)
        expected = hashlib.sha256((self.src / ".chezmoi.toml.tmpl").read_bytes()).hexdigest()
        self.assertEqual(sha.read_text().strip(), expected)

        # Modify template -> init runs again and updates sha.
        (self.src / ".chezmoi.toml.tmpl").write_text("# v2\n")
        r2, calls2, _ = self.run_autoupdate()
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertTrue(any(c.startswith("chezmoi init") for c in calls2), calls2)
        expected2 = hashlib.sha256((self.src / ".chezmoi.toml.tmpl").read_bytes()).hexdigest()
        self.assertEqual(sha.read_text().strip(), expected2)

    def test_init_failure_alerts_visibly_and_continues_with_apply(self):
        r, calls, log_text = self.run_autoupdate(STUB_INIT_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(any(c.startswith("chezmoi init") for c in calls), calls)
        self.assertTrue(any(c.startswith("chezmoi apply") for c in calls), calls)
        self.assertTrue(any(c.startswith("agent-alert ") for c in calls), calls)
        self.assertIn("alert result=ok backend=telegram reason=-", log_text)
        status = json.loads((self.home / ".cache/chezmoi-autoupdate/status.json").read_text())
        self.assertEqual(status["status"], "error")
        self.assertTrue(any("init" in e for e in status["errors"]), status["errors"])
        self.assertFalse(self._sha_file().exists())


if __name__ == "__main__":
    unittest.main()
