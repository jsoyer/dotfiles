#!/usr/bin/env python3
"""No chezmoi script may fail or block `chezmoi apply` / `update` / autoupdate.

Every script in .chezmoiscripts runs the script guard as its first command
(.chezmoitemplates/script-guard.sh, .ps1 twin): any failure becomes one warning
line + exit 0, a failed run_once_/run_onchange_ script is recorded and rerun by
.chezmoiscripts/99-retry until it succeeds, and the guard's arrival does not
rerun scripts whose body already ran. Static checks cover every script; the
behaviour tests source the real guard, and the end-to-end tests drive a real
`chezmoi apply` when chezmoi is installed. Python 3.9, stdlib only.
"""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".chezmoiscripts"
GUARD_SH = ROOT / ".chezmoitemplates/script-guard.sh"
GUARD_PS1 = ROOT / ".chezmoitemplates/script-guard.ps1"
RUNNER_SH = SCRIPTS / "99-retry/run_after_retry-failed-scripts.sh.tmpl"
RUNNER_PS1 = SCRIPTS / "99-retry/run_after_retry-failed-scripts.ps1.tmpl"
# Templates rendered as the whole body of run_onchange_04-install-linux-packages.
CHEZMOI = shutil.which("chezmoi") or ""
PWSH = shutil.which("pwsh") or ""
LAYERED = ["install-layered-linux", "install-layered-alpine", "install-layered-freebsd"]

# Handled by their own self-healing design (exit 0 everywhere, run_after_ + stamp).
EXEMPT = {
    "run_after_install-fleet-agent.sh.tmpl",
    "run_after_generate-secrets.sh.tmpl",
}

SH_GUARD = (
    '[ -r "{{ .chezmoi.sourceDir }}/.chezmoitemplates/script-guard.sh" ] && '
    '. "{{ .chezmoi.sourceDir }}/.chezmoitemplates/script-guard.sh" && '
    "guard_start '%s'"
)
PS1_GUARD = (
    ". '{{ .chezmoi.sourceDir }}/.chezmoitemplates/script-guard.ps1'; "
    "trap { Exit-DotfilesScript 1 \"$_\" }; Start-DotfilesGuard '%s' $PSCommandPath"
)
OWN_EXIT_TRAP = re.compile(r"^\s*trap\s+.*\s(EXIT|0|INT|TERM)\s*$")
# `exec prog` replaces the shell and loses the guard's trap; `exec >log` is fine.
EXEC_PROGRAM = re.compile(r"^\s*exec\s+(?![0-9]*[<>]|&>)\S")
# In PowerShell a bare `exit N` bypasses the trap: use Exit-DotfilesScript N.
PS1_EXIT_NONZERO = re.compile(r"^\s*exit\s+(?!0\b)\S", re.I)


def scripts():
    return sorted(p for p in SCRIPTS.rglob("*.tmpl") if p.name not in EXEMPT)


class StaticGuard(unittest.TestCase):
    def test_every_shell_script_starts_with_the_guard(self):
        for path in scripts():
            if not path.name.endswith(".sh.tmpl"):
                continue
            lines = path.read_text().splitlines()
            i = next((n for n, line in enumerate(lines) if line.startswith("#!")), None)
            self.assertIsNotNone(i, path)
            self.assertEqual(lines[i + 1], SH_GUARD % path.name[: -len(".tmpl")], path)

    def test_layered_package_templates_start_with_the_guard(self):
        for name in LAYERED:
            lines = (ROOT / ".chezmoitemplates" / name).read_text().splitlines()
            i = next(n for n, line in enumerate(lines) if line.startswith("#!"))
            self.assertEqual(
                lines[i + 1],
                SH_GUARD % "run_onchange_04-install-linux-packages.sh",
                name,
            )

    def test_every_powershell_script_has_the_guard_before_any_code(self):
        for path in scripts():
            if not path.name.endswith(".ps1.tmpl"):
                continue
            lines = path.read_text().splitlines()
            guard = PS1_GUARD % path.name[: -len(".tmpl")]
            self.assertIn(guard, lines, path)
            code = [
                n
                for n, line in enumerate(lines)
                if line.strip() and not line.lstrip().startswith(("#", "{{", "param("))
            ]
            self.assertEqual(lines[code[0]], guard, path)

    def test_no_script_sets_its_own_exit_trap(self):
        for path in scripts() + [ROOT / ".chezmoitemplates" / n for n in LAYERED]:
            for line in path.read_text().splitlines():
                self.assertIsNone(
                    OWN_EXIT_TRAP.match(line),
                    "%s: %s (use guard_on_exit)" % (path, line),
                )

    def test_no_shell_script_execs_another_program(self):
        for path in scripts() + [ROOT / ".chezmoitemplates" / n for n in LAYERED]:
            if path.name.endswith(".ps1.tmpl"):
                continue
            for line in path.read_text().splitlines():
                self.assertIsNone(EXEC_PROGRAM.match(line), "%s: %s" % (path, line))

    def test_exec_pattern(self):
        for line in ("exec foo", "  exec \"$@\"", "exec sudo -v"):
            self.assertIsNotNone(EXEC_PROGRAM.match(line), line)
        for line in ("exec >log 2>&1", "exec 3>&1", "exec 2>/dev/null", "exec &>x"):
            self.assertIsNone(EXEC_PROGRAM.match(line), line)

    def test_no_powershell_script_exits_non_zero_past_the_trap(self):
        for path in scripts():
            if not path.name.endswith(".ps1.tmpl"):
                continue
            lines = path.read_text().splitlines()
            for n, line in enumerate(lines):
                # Unreachable: under $ErrorActionPreference = 'Stop' the
                # Write-Error just before it already throws into the trap.
                # (Rewriting it would rerun the Scoop upgrade on every host.)
                if (
                    "$ErrorActionPreference = 'Stop'" in lines
                    and n
                    and lines[n - 1].lstrip().startswith("Write-Error ")
                ):
                    continue
                self.assertIsNone(
                    PS1_EXIT_NONZERO.match(line),
                    "%s: %s (use Exit-DotfilesScript N or throw)" % (path, line),
                )

    def test_script_names_are_unique(self):
        names = [p.name for p in scripts()]
        self.assertEqual(len(names), len(set(names)))

    def test_guards_are_plain_files_not_templates(self):
        # .chezmoitemplates/ is parsed as templates: a delimiter would break every apply.
        for path in (GUARD_SH, GUARD_PS1):
            self.assertNotIn("{{", path.read_text(), path)

    def test_retry_runs_last_after_every_other_script(self):
        last_dir = sorted(p.name for p in SCRIPTS.iterdir() if p.is_dir())[-1]
        self.assertEqual(last_dir, RUNNER_SH.parent.name)
        for runner in (RUNNER_SH, RUNNER_PS1):
            self.assertTrue(runner.name.startswith("run_after_"), runner)

    def test_guard_matches_every_include_it_strips(self):
        # The migration check removes exactly the include line: keep the patterns in step.
        self.assertIn(
            '/^(\\[ -r ".*\\/\\.chezmoitemplates\\/script-guard\\.sh" \\] && )?'
            '\\. ".*\\/\\.chezmoitemplates\\/script-guard\\.sh" && guard_start /',
            GUARD_SH.read_text(),
        )
        self.assertIn("script-guard\\.ps1''; ", GUARD_PS1.read_text())


def _env(home, **extra):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CHEZMOI", "DOTFILES_GUARD"))
    }
    env.update(HOME=str(home), XDG_STATE_HOME=str(home / "state"))
    env.update(extra)
    return env


@unittest.skipIf(os.name == "nt", "POSIX shells (Windows runs the .ps1 scripts)")
class GuardBehaviour(unittest.TestCase):
    """Source the real guard in small scripts (bash and POSIX sh)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pending = self.root / "state/dotfiles/pending-scripts"

    def script(
        self, name, body, shell="/usr/bin/env bash", newline=True, guard=str(GUARD_SH)
    ):
        text = "#!%s\n[ -r \"%s\" ] && . \"%s\" && guard_start '%s'\n%s" % (
            shell,
            guard,
            guard,
            name,
            body,
        )
        text = text if newline else text.rstrip("\n")
        path = self.root / name
        path.write_text(text)
        path.chmod(0o700)
        return path

    def run_script(self, path, **env):
        interp = "sh" if path.read_text().startswith("#!/bin/sh") else "bash"
        return subprocess.run(
            [interp, str(path)],
            env=_env(self.root, **env),
            capture_output=True,
            text=True,
            timeout=30,
        )

    def warnings(self, res):
        return [line for line in res.stderr.splitlines() if line.startswith("Warning:")]

    def test_failure_is_one_warning_exit_0_and_a_retry_record(self):
        for body in (
            "set -e\nfalse\necho unreachable\n",
            "exit 3\n",
            'set -u\necho "$UNSET_VAR"\n',
        ):
            path = self.script("run_onchange_x.sh", body)
            res = self.run_script(path)
            self.assertEqual(res.returncode, 0, body)
            self.assertEqual(len(self.warnings(res)), 1, res.stderr)
            self.assertIn("run_onchange_x.sh failed", res.stderr)
            self.assertNotIn("unreachable", res.stdout)
            self.assertEqual(
                (self.pending / "run_onchange_x.sh").read_text(), path.read_text()
            )
            self.assertTrue(
                (self.pending / "run_onchange_x.sh.apply").read_text().strip().isdigit()
            )

    def test_success_clears_an_earlier_record(self):
        self.pending.mkdir(parents=True)
        (self.pending / "run_once_x.sh").write_text("old")
        (self.pending / "run_once_x.sh.apply").write_text("1\n")
        res = self.run_script(self.script("run_once_x.sh", "echo ok\n"))
        self.assertEqual((res.returncode, res.stderr), (0, ""))
        self.assertEqual(list(self.pending.iterdir()), [])

    def test_every_apply_scripts_warn_without_a_record(self):
        for name in ("run_always_x.sh", "run_after_x.sh", "run_before_x.sh"):
            res = self.run_script(self.script(name, "exit 1\n"))
            self.assertEqual(res.returncode, 0)
            self.assertEqual(len(self.warnings(res)), 1)
            self.assertFalse((self.pending / name).exists())

    def test_cleanups_run_on_success_and_failure(self):
        for body in ("echo ok\n", "exit 1\n"):
            mark = self.root / "cleaned"
            res = self.run_script(
                self.script(
                    "run_once_c.sh", "guard_on_exit 'touch \"%s\"'\n%s" % (mark, body)
                )
            )
            self.assertEqual(res.returncode, 0)
            self.assertTrue(mark.exists(), body)
            mark.unlink()

    def test_posix_sh(self):
        path = self.script("run_onchange_p.sh", "false\nexit $?\n", shell="/bin/sh")
        res = self.run_script(path)
        self.assertEqual((res.returncode, len(self.warnings(res))), (0, 1))
        self.assertTrue((self.pending / "run_onchange_p.sh").exists())

    def stub_chezmoi(self, bucket, key, out):
        stub = self.root / "chezmoi"
        stub.write_text(
            '#!/bin/sh\necho "$*" >> "%s/chezmoi.log"\n'
            'case "$*" in *"--bucket=%s --key=%s"*) echo \'%s\' ;; esac\n'
            % (self.root, bucket, key, out)
        )
        stub.chmod(0o755)
        return stub

    def state_env(self, stub, **extra):
        cfg = self.root / "cfg"
        cfg.mkdir(exist_ok=True)
        (cfg / "chezmoistate.boltdb").write_text("state")
        env = dict(CHEZMOI_EXECUTABLE=str(stub), CHEZMOI_CONFIG_FILE=str(cfg / "chezmoi.toml"))
        env.update(extra)
        return env

    def unguarded_hash(self, path):
        text = "".join(
            line for line in path.read_text().splitlines(True) if "guard_start" not in line
        )
        return hashlib.sha256(text.encode()).hexdigest()

    def test_run_once_already_run_before_the_guard_is_skipped(self):
        for newline in (True, False):
            mark = self.root / "ran"
            path = self.script(
                "run_once_m.sh", 'touch "%s"\necho done' % mark, newline=newline
            )
            stub = self.stub_chezmoi(
                "scriptState", self.unguarded_hash(path), '{"name":"x"}'
            )
            res = self.run_script(path, **self.state_env(stub))
            self.assertEqual(
                (res.returncode, res.stdout, res.stderr), (0, "", ""), newline
            )
            self.assertFalse(mark.exists(), newline)
            # Reads a copy: the running apply holds the lock of the real file.
            log = (self.root / "chezmoi.log").read_text()
            self.assertRegex(log, r"^state get --persistent-state \S+ --bucket=scriptState")
            self.assertNotIn(str(self.root / "cfg"), log)
            # A retry, or a body that never ran, runs normally.
            self.run_script(path, **self.state_env(stub, DOTFILES_GUARD_RETRY="1"))
            self.assertTrue(mark.exists())
            mark.unlink()
            stub = self.stub_chezmoi("scriptState", "0" * 64, '{"name":"x"}')
            self.run_script(path, **self.state_env(stub))
            self.assertTrue(mark.exists())
            mark.unlink()

    def test_run_onchange_is_checked_against_its_target_entry(self):
        mark = self.root / "ran"
        path = self.script("run_onchange_after_update-x.sh", 'touch "%s"\n' % mark)
        target = "/dest/.chezmoiscripts/04-update/update-x.sh"
        where = dict(
            CHEZMOI_DEST_DIR="/dest",
            CHEZMOI_SOURCE_FILE=".chezmoiscripts/04-update/run_onchange_after_update-x.sh.tmpl",
        )
        entry = '{"type":"script","contentsSHA256": "%s"}'
        stub = self.stub_chezmoi("entryState", target, entry % self.unguarded_hash(path))
        res = self.run_script(path, **self.state_env(stub, **where))
        self.assertEqual((res.returncode, res.stderr), (0, ""))
        self.assertFalse(mark.exists())
        self.assertIn("--bucket=entryState --key=%s" % target, (self.root / "chezmoi.log").read_text())
        # The target last ran other content (or scriptState only knows it): run.
        for stub in (
            self.stub_chezmoi("entryState", target, entry % ("0" * 64)),
            self.stub_chezmoi("scriptState", self.unguarded_hash(path), '{"name":"x"}'),
        ):
            self.run_script(path, **self.state_env(stub, **where))
            self.assertTrue(mark.exists())
            mark.unlink()

    def test_interrupts_keep_their_status(self):
        for sig, code in (("INT", 130), ("TERM", 143)):
            path = self.script("run_onchange_i.sh", "kill -%s $$\nsleep 1\necho after\n" % sig)
            res = self.run_script(path)
            self.assertEqual(res.returncode, code, res.stderr)
            self.assertNotIn("after", res.stdout)
            self.assertIn("run_onchange_i.sh interrupted (exit %d)" % code, res.stderr)
            self.assertTrue((self.pending / "run_onchange_i.sh").exists())

    def test_missing_guard_runs_the_script_unguarded(self):
        for shell in ("/usr/bin/env bash", "/bin/sh"):
            path = self.script(
                "run_once_g.sh", "echo body\nexit 4\n", shell=shell, guard="/nonexistent/g.sh"
            )
            res = self.run_script(path)
            self.assertEqual((res.returncode, res.stdout), (4, "body\n"), shell)

    def test_state_lookup_leaves_no_temp_copy(self):
        tmpdir = self.root / "tmp"
        tmpdir.mkdir()
        path = self.script("run_once_t.sh", "true\n")
        for known in (self.unguarded_hash(path), "0" * 64):
            stub = self.stub_chezmoi("scriptState", known, '{"name":"x"}')
            self.run_script(path, TMPDIR=str(tmpdir), **self.state_env(stub))
            self.assertEqual(list(tmpdir.iterdir()), [])

    def test_records_are_private(self):
        self.run_script(self.script("run_once_p.sh", "exit 1\n"))
        for d in (self.pending, self.pending.parent):
            self.assertEqual(d.stat().st_mode & 0o777, 0o700, d)
        self.assertEqual((self.pending / "run_once_p.sh").stat().st_mode & 0o777, 0o600)

    def test_retry_schedule_survives_retries_and_resets_on_success_or_new_run(self):
        self.pending.mkdir(parents=True)
        attempts = self.pending / "run_once_b.sh.retry"
        attempts.write_text("2\n")
        self.run_script(self.script("run_once_b.sh", "exit 1\n"), DOTFILES_GUARD_RETRY="1")
        self.assertTrue(attempts.exists())
        self.run_script(self.script("run_once_b.sh", "exit 1\n"))
        self.assertFalse(attempts.exists())
        attempts.write_text("2\n")
        self.run_script(self.script("run_once_b.sh", "true\n"), DOTFILES_GUARD_RETRY="1")
        self.assertFalse(attempts.exists())

    def test_every_apply_scripts_never_ask_chezmoi(self):
        stub = self.stub_chezmoi("scriptState", "x", "y")
        self.run_script(
            self.script("run_always_n.sh", "true\n"), CHEZMOI_EXECUTABLE=str(stub)
        )
        self.assertFalse((self.root / "chezmoi.log").exists())


@unittest.skipIf(os.name == "nt", "POSIX shells (Windows runs the .ps1 scripts)")
@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi needed for end-to-end applies")
class EndToEnd(unittest.TestCase):
    """Real `chezmoi apply` runs against a throwaway source, state and home."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.src = self.root / "src"
        self.home.mkdir()
        (self.src / ".chezmoitemplates").mkdir(parents=True)
        shutil.copy(GUARD_SH, self.src / ".chezmoitemplates/script-guard.sh")
        (self.src / ".chezmoiscripts/99-retry").mkdir(parents=True)
        shutil.copy(RUNNER_SH, self.src / ".chezmoiscripts/99-retry" / RUNNER_SH.name)
        (self.src / ".chezmoiscripts/02-install").mkdir()
        self.config = self.root / "config/chezmoi.toml"
        self.config.parent.mkdir()
        self.config.write_text("")
        self.count = self.root / "count"
        self.flag = self.root / "ok"
        self.pending = self.home / ".local/state/dotfiles/pending-scripts"

    def write(self, name, body, guard=True):
        path = self.src / ".chezmoiscripts/02-install" / name
        head = "#!/usr/bin/env bash\n" + (
            (SH_GUARD % name[: -len(".tmpl")]) + "\n" if guard else ""
        )
        path.write_text(head + body)
        return path

    def flaky(self, guard=True, extra=""):
        return self.write(
            "run_onchange_flaky.sh.tmpl",
            "set -e\necho x >> %s%s\n[ -e %s ]\necho flaky-ok\n"
            % (self.count, extra, self.flag),
            guard,
        )

    def apply(self, stdin="", **extra):
        extra.setdefault("DOTFILES_RETRY_INTERVAL", "0")
        env = _env(self.home, **extra)
        env.pop("XDG_STATE_HOME")
        res = subprocess.run(
            [
                "chezmoi",
                "apply",
                "--no-tty",
                "--force",
                "--source",
                str(self.src),
                "--destination",
                str(self.home),
                "--config",
                str(self.config),
            ],
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        return res

    def chezmoi_state(self, *args):
        subprocess.run(
            ["chezmoi", "state", *args, "--config", str(self.config)],
            env=_env(self.home),
            check=True,
            capture_output=True,
            timeout=60,
        )

    def counting(self, name, guard=True, extra=""):
        return self.write(name, "echo x >> %s%s\n" % (self.count, extra), guard)

    def test_run_onchange_guard_arrival_reruns_nothing_without_script_state(self):
        # chezmoi decides run_onchange_ from entryState (target path), not
        # scriptState: drop scriptState to prove the guard reads entryState.
        name = "run_onchange_after_03-update-x.sh.tmpl"
        self.counting(name, guard=False)
        self.apply()
        self.chezmoi_state("delete-bucket", "--bucket=scriptState")
        self.counting(name)
        self.apply()
        self.assertEqual(self.runs(), 1)
        self.counting(name, extra="\necho v2 >/dev/null")
        self.apply()
        self.assertEqual(self.runs(), 2)

    def test_run_onchange_reruns_when_its_target_last_ran_other_content(self):
        name = "run_onchange_flip.sh.tmpl"
        self.counting(name, guard=False)  # content A
        self.apply()
        self.counting(name, guard=False, extra="\necho B >/dev/null")
        self.apply()
        self.counting(name)  # A again, now guarded: scriptState knows A, the target ran B
        self.apply()
        self.assertEqual(self.runs(), 3)

    def test_run_once_guard_arrival_reruns_nothing(self):
        name = "run_once_install-x.sh.tmpl"
        self.counting(name, guard=False)
        self.apply()
        self.counting(name)
        self.apply()
        self.assertEqual(self.runs(), 1)

    def test_retries_back_off_then_give_up_until_a_new_version(self):
        self.flaky()
        self.apply()
        self.apply(DOTFILES_RETRY_INTERVAL="21600")  # first retry: next apply
        self.assertEqual(self.runs(), 2)
        self.apply(DOTFILES_RETRY_INTERVAL="21600")  # retried less than 6 h ago
        self.assertEqual(self.runs(), 2)
        retry = self.pending / "run_onchange_flaky.sh.retry"
        self.assertEqual(retry.stat().st_mode & 0o777, 0o600)
        first, last = (int(n) for n in retry.read_text().split())
        retry.write_text("%d %d\n" % (first - 15 * 86400, last - 7 * 3600))
        res = self.apply(DOTFILES_RETRY_INTERVAL="21600")
        self.assertEqual(self.runs(), 2)
        self.assertIn("kept failing for 15 days, no longer retried", res.stderr)
        self.flaky(extra="\necho v2 >/dev/null")  # a new version: fresh schedule
        self.apply(DOTFILES_RETRY_INTERVAL="21600")
        self.assertEqual(self.runs(), 3)
        self.assertFalse(retry.exists())
        self.apply(DOTFILES_RETRY_INTERVAL="21600")
        self.assertEqual(self.runs(), 4)

    def test_no_retry_starts_past_the_apply_budget(self):
        self.flaky()
        self.apply()
        res = self.apply(DOTFILES_RETRY_BUDGET="0")
        self.assertIn("time budget of 0s used, run_onchange_flaky.sh left", res.stdout)
        self.assertEqual(self.runs(), 1)
        self.assertTrue((self.pending / "run_onchange_flaky.sh").exists())

    def test_record_is_dropped_when_the_script_no_longer_renders_here(self):
        path = self.flaky()
        self.apply()
        path.write_text("{{ if false }}" + path.read_text() + "{{ end }}")
        res = self.apply()
        self.assertIn("no longer applies to this host", res.stdout)
        self.assertEqual(self.runs(), 1)
        self.assertEqual(list(self.pending.iterdir()), [])

    def path_without_setsid(self):
        """A PATH holding everything on PATH but setsid (as on macOS, FreeBSD)."""
        bindir = self.root / "no-setsid-bin"
        bindir.mkdir()
        for folder in os.environ.get("PATH", "").split(os.pathsep):
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                link = bindir / name
                src = os.path.join(folder, name)
                if name == "setsid" or os.path.lexists(str(link)):
                    continue
                if os.path.isfile(src) and os.access(src, os.X_OK):
                    os.symlink(src, str(link))
        return str(bindir)

    def own_group_without_setsid(self):
        # The runner is #!/bin/sh. Without setsid it needs job control for a
        # process group of its own; dash has none without a terminal, so a
        # descendant can outlive the timeout there (it no longer holds the
        # apply: the output goes through files).
        return not os.path.realpath("/bin/sh").endswith("dash")

    def assert_gone(self, pidfile, what, must=True):
        pid = int(pidfile.read_text())
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.1)
        os.kill(pid, 9)
        if must:
            self.fail("%s survived the timeout" % what)

    def bounded_in_time_and_reads_no_stdin(self, **extra):
        self.write(
            "run_onchange_slow.sh.tmpl",
            "echo x >> %s\n"
            'if read -r line; then echo "stdin:$line"; else echo stdin-eof; fi\n'
            "[ -e %s ] || exit 1\nsleep 300 &\necho $! > %s\nsleep 30\n"
            % (self.count, self.flag, self.root / "child"),
        )
        self.apply()
        self.flag.touch()
        res = self.apply(stdin="secret\n", DOTFILES_RETRY_TIMEOUT="2", **extra)
        self.assertIn("stdin-eof", res.stdout)
        self.assertNotIn("stdin:secret", res.stdout)
        self.assertIn("timed out after 2s", res.stderr)
        self.assertTrue((self.pending / "run_onchange_slow.sh").exists())
        # The whole process group goes: no orphaned child (brew, curl...).
        return self.root / "child"

    def test_retry_is_bounded_in_time_and_reads_no_stdin(self):
        self.assert_gone(self.bounded_in_time_and_reads_no_stdin(), "child")

    def test_retry_is_bounded_in_time_without_setsid(self):
        child = self.bounded_in_time_and_reads_no_stdin(PATH=self.path_without_setsid())
        self.assert_gone(child, "child", must=self.own_group_without_setsid())

    def stuck_descendant(self, **extra):
        # A grandchild that ignores TERM and keeps the output pipe open must not
        # hang the apply: chezmoi waits for EOF on the script's stdout.
        self.write(
            "run_onchange_stuck.sh.tmpl",
            "[ -e %s ] || exit 1\n"
            "sh -c 'trap \"\" TERM; echo $$ > %s; sleep 300; sleep 300' &\n"
            "sleep 300\n" % (self.flag, self.root / "stuck"),
        )
        self.apply()
        self.flag.touch()
        began = time.monotonic()
        res = self.apply(DOTFILES_RETRY_TIMEOUT="2", **extra)
        elapsed = time.monotonic() - began
        self.assertIn("timed out after 2s", res.stderr)
        self.assertLess(elapsed, 2 + 5 + 15, "apply waited for the stuck descendant")
        return self.root / "stuck"

    def test_timeout_kills_a_descendant_that_ignores_term_and_holds_stdout(self):
        self.assert_gone(self.stuck_descendant(), "descendant ignoring TERM")

    def test_timeout_without_setsid_never_waits_for_a_descendant(self):
        stuck = self.stuck_descendant(PATH=self.path_without_setsid())
        self.assert_gone(
            stuck, "descendant ignoring TERM", must=self.own_group_without_setsid()
        )

    def runs(self):
        return len(self.count.read_text().splitlines()) if self.count.exists() else 0

    def test_failure_never_blocks_and_is_retried_until_it_succeeds(self):
        self.flaky()
        later = self.write("run_onchange_later.sh.tmpl", "echo later-ran\n")
        res = (
            self.apply()
        )  # fails: warning, later scripts still run, no retry in the same apply
        self.assertIn("Warning: run_onchange_flaky.sh failed", res.stderr)
        self.assertIn("later-ran", res.stdout)
        self.assertEqual(self.runs(), 1)
        self.assertTrue((self.pending / "run_onchange_flaky.sh").exists())
        later.unlink()
        self.apply()  # retried, fails again
        self.assertEqual(self.runs(), 2)
        self.assertTrue((self.pending / "run_onchange_flaky.sh").exists())
        self.flag.touch()
        res = self.apply()  # retried, succeeds, record cleared
        self.assertIn("flaky-ok", res.stdout)
        self.assertEqual(self.runs(), 3)
        self.assertFalse((self.pending / "run_onchange_flaky.sh").exists())
        self.apply()  # done: nothing reruns
        self.assertEqual(self.runs(), 3)

    def test_content_change_reruns_and_supersedes_the_record(self):
        self.flaky()
        self.apply()
        self.flag.touch()
        self.flaky(extra="\necho v2 >/dev/null")
        self.apply()  # chezmoi runs the new version (success), the runner finds nothing
        self.assertEqual(self.runs(), 2)
        self.assertEqual(list(self.pending.iterdir()), [])

    def test_adding_the_guard_does_not_rerun_a_script_that_already_ran(self):
        self.flag.touch()
        self.flaky(guard=False)
        self.apply()
        self.assertEqual(self.runs(), 1)
        self.flaky(guard=True)
        self.apply()
        self.assertEqual(self.runs(), 1)
        self.flaky(guard=True, extra="\necho changed >/dev/null")
        self.apply()
        self.assertEqual(self.runs(), 2)

    def test_record_of_a_script_removed_from_the_source_is_dropped(self):
        path = self.flaky()
        self.apply()
        path.unlink()
        res = self.apply()
        self.assertIn("no longer in the source", res.stdout)
        self.assertEqual(self.runs(), 1)
        self.assertEqual(list(self.pending.iterdir()), [])


@unittest.skipUnless(shutil.which("pwsh"), "pwsh needed for the PowerShell guard")
class PowerShellGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pending = self.root / "dotfiles/pending-scripts"

    def run_ps1(self, name, body, **env):
        path = self.root / name
        guard = PS1_GUARD.replace(
            "{{ .chezmoi.sourceDir }}/.chezmoitemplates/script-guard.ps1",
            str(GUARD_PS1),
        )
        path.write_bytes(
            (
                "$ErrorActionPreference = 'Stop'\nSet-StrictMode -Version Latest\n"
                + guard % name
                + "\n"
                + body
            ).encode()
        )
        return subprocess.run(
            ["pwsh", "-NoLogo", "-NoProfile", "-File", str(path)],
            env=_env(self.root, LOCALAPPDATA=str(self.root), **env),
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_terminating_error_and_explicit_failure_warn_and_exit_0(self):
        for body in (
            "throw 'boom'\n",
            "Exit-DotfilesScript 2 'no scoop'\n",
            "Get-Item /nonexistent\n",
        ):
            res = self.run_ps1("run_onchange_w.ps1", body)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(
                len(
                    [ln for ln in res.stderr.splitlines() if ln.startswith("Warning:")]
                ),
                1,
                res.stderr,
            )
            self.assertTrue((self.pending / "run_onchange_w.ps1").exists())

    def test_success_clears_the_record(self):
        self.run_ps1("run_once_s.ps1", "throw 'x'\n")
        res = self.run_ps1("run_once_s.ps1", "Write-Host fine\n")
        self.assertEqual((res.returncode, res.stderr), (0, ""))
        self.assertFalse((self.pending / "run_once_s.ps1").exists())

    def ps1_stub(self, bucket, key, out):
        """A real chezmoi state file holding one entry (works on every OS)."""
        cfg = self.root / "cfg"
        cfg.mkdir(exist_ok=True)
        state = cfg / "chezmoistate.boltdb"
        if state.exists():
            state.unlink()
        subprocess.run(
            [
                CHEZMOI,
                "state",
                "set",
                "--persistent-state",
                str(state),
                "--bucket=" + bucket,
                "--key=" + key,
                "--value=" + out,
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return dict(CHEZMOI_EXECUTABLE=CHEZMOI, CHEZMOI_CONFIG_FILE=str(cfg / "chezmoi.toml"))

    def diagnose(self, res, body):
        dump = subprocess.run(
            [CHEZMOI, "state", "dump", "--persistent-state", str(self.root / "cfg/chezmoistate.boltdb")],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return "expected hash %s\nguard stderr:\n%s\nstate dump:\n%s%s" % (
            self.body_hash(body),
            res.stderr,
            dump.stdout,
            dump.stderr,
        )

    def body_hash(self, body):
        unguarded = "$ErrorActionPreference = 'Stop'\nSet-StrictMode -Version Latest\n" + body
        return hashlib.sha256(unguarded.encode()).hexdigest()

    @unittest.skipUnless(CHEZMOI, "chezmoi needed for its state file")
    def test_body_already_run_before_the_guard_is_skipped(self):
        # run_once_: chezmoi's scriptState, keyed by the content hash.
        mark = self.root / "ran"
        body = "New-Item -ItemType File -Path '%s' | Out-Null\n" % mark
        env = self.ps1_stub("scriptState", self.body_hash(body), '{"name":"x"}')
        res = self.run_ps1("run_once_m.ps1", body, DOTFILES_GUARD_DEBUG="1", **env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(mark.exists(), self.diagnose(res, body))
        self.run_ps1("run_once_m.ps1", body, DOTFILES_GUARD_RETRY="1", **env)
        self.assertTrue(mark.exists())

    @unittest.skipUnless(CHEZMOI, "chezmoi needed for its state file")
    def test_run_onchange_is_checked_against_its_target_entry(self):
        mark = self.root / "ran"
        body = "New-Item -ItemType File -Path '%s' | Out-Null\n" % mark
        where = dict(
            CHEZMOI_DEST_DIR="/dest",
            CHEZMOI_SOURCE_FILE=".chezmoiscripts/04-update/run_onchange_update-m.ps1.tmpl",
        )
        target = "/dest/.chezmoiscripts/04-update/update-m.ps1"
        entry = '{"type":"script","contentsSHA256": "%s"}'
        env = self.ps1_stub("entryState", target, entry % self.body_hash(body))
        res = self.run_ps1("run_onchange_update-m.ps1", body, DOTFILES_GUARD_DEBUG="1", **env, **where)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(mark.exists(), self.diagnose(res, body))
        env = self.ps1_stub("entryState", target, entry % ("0" * 64))
        self.run_ps1("run_onchange_update-m.ps1", body, **env, **where)
        self.assertTrue(mark.exists())

def _ps1_alive(pid):
    res = subprocess.run(
        [
            PWSH,
            "-NoLogo",
            "-NoProfile",
            "-Command",
            "if (Get-Process -Id %d -ErrorAction SilentlyContinue) { 'alive' }" % pid,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return "alive" in res.stdout


def _ps1_kill(pid):
    subprocess.run(
        [PWSH, "-NoLogo", "-NoProfile", "-Command", "Stop-Process -Id %d -Force" % pid],
        capture_output=True,
        timeout=60,
    )


@unittest.skipUnless(PWSH and CHEZMOI, "pwsh and chezmoi needed for PowerShell applies")
class PowerShellEndToEnd(unittest.TestCase):
    """Real `chezmoi apply` of guarded .ps1 scripts and the .ps1 retry runner.

    On Windows chezmoi runs them with its default .ps1 interpreter (Windows
    PowerShell 5.1, as on the fleet); elsewhere with pwsh, the runner's
    Windows-only gate removed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.src = self.root / "src"
        self.home.mkdir()
        (self.src / ".chezmoitemplates").mkdir(parents=True)
        shutil.copy(GUARD_PS1, self.src / ".chezmoitemplates/script-guard.ps1")
        (self.src / ".chezmoiscripts/99-retry").mkdir(parents=True)
        runner = RUNNER_PS1.read_text()
        if os.name != "nt":
            lines = runner.splitlines(True)
            self.assertIn('eq .chezmoi.os "windows"', lines[0])
            self.assertIn("end", lines[-1])
            runner = "".join(lines[1:-1])
        (self.src / ".chezmoiscripts/99-retry" / RUNNER_PS1.name).write_bytes(runner.encode())
        (self.src / ".chezmoiscripts/02-install").mkdir()
        self.config = self.root / "config/chezmoi.toml"
        self.config.parent.mkdir()
        self.config.write_text(
            "" if os.name == "nt"
            else '[interpreters.ps1]\n    command = "pwsh"\n    args = ["-NoLogo", "-NoProfile"]\n'
        )
        self.count = self.root / "count"
        self.flag = self.root / "ok"
        self.pending = self.root / "appdata/dotfiles/pending-scripts"

    def write(self, name, body):
        guard = PS1_GUARD % name[: -len(".tmpl")]
        text = "$ErrorActionPreference = 'Stop'\n" + guard + "\n" + body
        path = self.src / ".chezmoiscripts/02-install" / name
        path.write_bytes(text.encode())
        return path

    def apply(self, **extra):
        env = _env(self.home, LOCALAPPDATA=str(self.root / "appdata"), **extra)
        env.pop("XDG_STATE_HOME")
        env.setdefault("DOTFILES_RETRY_INTERVAL", "0")
        return subprocess.run(
            [
                CHEZMOI,
                "apply",
                "--no-tty",
                "--force",
                "--source",
                str(self.src),
                "--destination",
                str(self.home),
                "--config",
                str(self.config),
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
        )

    def runs(self):
        return len(self.count.read_text().split()) if self.count.exists() else 0

    def test_failure_warns_and_is_retried_on_a_later_apply(self):
        self.write(
            "run_onchange_flaky.ps1.tmpl",
            "Add-Content -LiteralPath '%s' -Value x\n"
            "if (-not (Test-Path -LiteralPath '%s')) { throw 'not yet' }\n"
            "Write-Output flaky-ok\n" % (self.count, self.flag),
        )
        res = self.apply()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Warning: run_onchange_flaky.ps1 failed", res.stderr)
        self.assertEqual(self.runs(), 1, "retried during the apply that recorded it")
        self.assertTrue((self.pending / "run_onchange_flaky.ps1").exists())
        self.flag.touch()
        res = self.apply()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.runs(), 2)
        self.assertIn("flaky-ok", res.stdout)
        self.assertFalse((self.pending / "run_onchange_flaky.ps1").exists())

    def test_adding_the_guard_reruns_nothing_that_already_ran(self):
        # The fleet upgrade path, with chezmoi's real entryState key and hash
        # on this OS: an unguarded run_onchange_ ran; adding the guard line
        # must not rerun it (no fleet-wide Scoop upgrade).
        name = "run_onchange_after_04-update-x.ps1.tmpl"
        body = "Add-Content -LiteralPath '%s' -Value x\n" % self.count
        path = self.src / ".chezmoiscripts/02-install" / name
        path.write_bytes(("$ErrorActionPreference = 'Stop'\n" + body).encode())
        res = self.apply()
        self.assertEqual((res.returncode, self.runs()), (0, 1), res.stderr)
        self.write(name, body)
        res = self.apply(DOTFILES_GUARD_DEBUG="1")
        dump = subprocess.run(
            [CHEZMOI, "state", "dump", "--config", str(self.config)],
            env=_env(self.home),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            self.runs(), 1, "guard reran it:\n%s\nstate:\n%s" % (res.stderr, dump.stdout)
        )
        self.write(name, body + "Write-Output v2\n")
        self.apply()
        self.assertEqual(self.runs(), 2)

    def test_retry_timeout_kills_the_process_tree(self):
        self.write(
            "run_onchange_slow.ps1.tmpl",
            "if (-not (Test-Path -LiteralPath '%s')) { throw 'not yet' }\n"
            "$exe = (Get-Process -Id $PID).Path\n"
            "$c = Start-Process -FilePath $exe -NoNewWindow -PassThru"
            " -ArgumentList @('-NoLogo', '-NoProfile', '-Command', 'Start-Sleep 300')\n"
            "Set-Content -LiteralPath '%s' -Value $c.Id\n"
            "Start-Sleep 300\n" % (self.flag, self.root / "child"),
        )
        self.apply()
        self.flag.touch()
        began = time.monotonic()
        res = self.apply(DOTFILES_RETRY_TIMEOUT="2")
        elapsed = time.monotonic() - began
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("timed out after 2s", res.stderr)
        self.assertLess(elapsed, 60, "apply waited past the retry bound")
        self.assertTrue((self.pending / "run_onchange_slow.ps1").exists())
        child = int(self.root.joinpath("child").read_text().strip())
        for _ in range(20):
            if not _ps1_alive(child):
                break
            time.sleep(0.5)
        else:
            _ps1_kill(child)
            self.fail("child of the timed-out script survived")


if __name__ == "__main__":
    unittest.main()
