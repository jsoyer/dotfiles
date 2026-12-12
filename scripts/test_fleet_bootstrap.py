#!/usr/bin/env python3
"""`fleet bootstrap`: 1Password cause classes (not-signed-in / missing / malformed).

Nothing here calls a real `op`, a real secret-read config or a host: `op` is a stub on PATH,
secret-read (the real script) runs against a temp config/state dir, and the bootstrap
harness fakes ssh/scp/keyscan like test_fleet_appliances.py.
"""

import io
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dot_local/share/fleet/lib"))
sys.path.insert(0, str(ROOT / "scripts"))

import bootstrap  # noqa: E402
import test_fleet_appliances as appliances  # noqa: E402
from orchestrate import run_capped  # noqa: E402

SECRET_READ = str(ROOT / "dot_local/bin/executable_secret-read")
GOOD = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGoodKey comment"
GARBAGE = "ssh-rsa TOPSECRETMATERIAL123 comment"


def preflight(env):
    return bootstrap.op_preflight(env, lambda cmd, timeout: run_capped(cmd, timeout, env=env))


class Sandbox(unittest.TestCase):
    """Real secret-read + stub op, all under a temp dir."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        for d in ("home", "bin", "state", "cfg"):
            (self.tmp / d).mkdir()
        self.env = {
            "PATH": "%s:%s" % (self.tmp / "bin", os.environ["PATH"]),
            "HOME": str(self.tmp / "home"),
            "XDG_CONFIG_HOME": str(self.tmp / "cfg"),
            "XDG_DATA_HOME": str(self.tmp / "cfg"),
            "XDG_STATE_HOME": str(self.tmp / "state"),
            "XDG_CACHE_HOME": str(self.tmp / "cfg"),
            "SECRET_READ_CONFIG": str(self.tmp / "cfg" / "config"),
            "SECRET_READ_STATE_DIR": str(self.tmp / "state"),
            "SECRET_READ_TESTING": "1",
        }

        wrapper = self.tmp / "bin" / "secret-read"  # the source file is not +x (chezmoi name)
        wrapper.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, SECRET_READ))
        wrapper.chmod(0o755)
        self.env["FLEET_SECRET_READ"] = str(wrapper)

    def config(self, body):
        path = self.tmp / "cfg" / "config"
        path.write_text(body)
        path.chmod(0o600)

    def stub_op(self, body):
        path = self.tmp / "bin" / "op"
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)


class PreflightBackends(Sandbox):
    def test_status_parser_keeps_only_known_tokens(self):
        st = bootstrap.parse_status(
            "backend=cloud\ncloud=<script>\nsession=terminal\nlast=KEY=abc\nfoo=bar\n"
        )
        self.assertEqual(st, {"backend": "cloud", "session": "terminal"})

    def test_unconfigured_secret_read(self):
        cause, nxt = preflight(self.env)
        self.assertIn("not configured", cause)
        self.assertEqual(nxt, "secret-read --status")

    def test_cloud_desktop_terminal_whoami_failure_is_not_signed_in(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=desktop\n")
        self.env["SECRET_READ_SESSION"] = "terminal"
        self.stub_op(
            'echo "[ERROR] not signed in" >&2; echo "second line TOPSECRETMATERIAL" >&2; exit 1'
        )
        cause, nxt = preflight(self.env)
        self.assertEqual(nxt, "eval $(op signin)")
        self.assertIn("not signed in", cause)
        self.assertNotIn("TOPSECRETMATERIAL", cause)  # first line only

    def test_cloud_desktop_terminal_whoami_ok(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=desktop\n")
        self.env["SECRET_READ_SESSION"] = "terminal"
        self.stub_op("exit 0")
        self.assertIsNone(preflight(self.env))

    def test_whoami_runs_without_connect_and_with_biometrics_off(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=desktop\n")
        self.env["SECRET_READ_SESSION"] = "terminal"
        self.env["OP_CONNECT_TOKEN"] = "leak"
        self.stub_op(
            'echo "bio=$OP_BIOMETRIC_UNLOCK_ENABLED conn=${OP_CONNECT_TOKEN:-none}" > "%s"'
            % (self.tmp / "seen")
        )
        preflight(self.env)
        self.assertEqual((self.tmp / "seen").read_text().strip(), "bio=false conn=none")

    def test_no_session_cannot_sign_in(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=desktop\n")
        self.env["SECRET_READ_SESSION"] = "none"
        cause, nxt = preflight(self.env)
        self.assertEqual(nxt, "eval $(op signin)")

    def test_cloud_without_mode_is_unusable(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=none\n")
        self.assertIsNotNone(preflight(self.env))

    def test_service_account_without_token(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=service-account\n")
        cause, nxt = preflight(self.env)
        self.assertEqual(nxt, "secret-read --install-token service-account")

    def test_connect_backend_with_invalid_host_points_to_status(self):
        self.config("OP_BACKEND=connect\nOP_CONNECT_HOST=connect.invalid\n")
        cause, nxt = preflight(self.env)
        self.assertIn("host or token", cause)
        self.assertEqual(nxt, "secret-read --status")

    def test_service_account_with_token_skips_whoami_and_never_blocks(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=service-account\n")
        tok = self.tmp / "cfg" / "service-account-token"
        tok.write_text("ops_faketoken\n")
        tok.chmod(0o600)
        self.env["SECRET_READ_SESSION"] = "terminal"
        self.stub_op("echo whoami-ran > '%s'; exit 1" % (self.tmp / "seen"))  # a bare whoami would fail
        self.assertIsNone(preflight(self.env))
        self.assertFalse((self.tmp / "seen").exists())

    def test_cloud_none_never_runs_whoami(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=none\n")
        self.env["SECRET_READ_SESSION"] = "terminal"
        self.stub_op("echo whoami-ran > '%s'; exit 0" % (self.tmp / "seen"))
        self.assertIsNotNone(preflight(self.env))
        self.assertFalse((self.tmp / "seen").exists())

    def test_whoami_env_drops_service_account_token_too(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=desktop\n")
        self.env["SECRET_READ_SESSION"] = "terminal"
        self.env["OP_SERVICE_ACCOUNT_TOKEN"] = "leak"
        self.stub_op('echo "sa=${OP_SERVICE_ACCOUNT_TOKEN:-none}" > "%s"' % (self.tmp / "seen"))
        preflight(self.env)
        self.assertEqual((self.tmp / "seen").read_text().strip(), "sa=none")

    def test_fleet_op_double_whoami_env_is_scrubbed(self):
        env = dict(self.env)
        env.pop("FLEET_SECRET_READ")
        env["FLEET_OP"] = str(self.tmp / "bin" / "op")
        env["OP_CONNECT_TOKEN"] = "leak"
        env["OP_SERVICE_ACCOUNT_TOKEN"] = "leak"
        self.stub_op('echo "${OP_CONNECT_TOKEN:-none} ${OP_SERVICE_ACCOUNT_TOKEN:-none}" > "%s"'
                     % (self.tmp / "seen"))
        preflight(env)
        self.assertEqual((self.tmp / "seen").read_text().strip(), "none none")

    def test_auto_backend_hint_follows_status_not_connect(self):
        self.config("OP_BACKEND=auto\nOP_CLOUD_MODE=desktop\n")  # no Connect host at all
        self.env["SECRET_READ_SESSION"] = "terminal"
        self.stub_op("echo locked >&2; exit 1")
        cause, nxt = preflight(self.env)
        self.assertEqual(nxt, "eval $(op signin)")
        self.assertNotIn("connect", nxt)

    def test_auto_backend_service_account_token_missing_hint(self):
        self.config("OP_BACKEND=auto\nOP_CLOUD_MODE=service-account\n")
        self.assertEqual(preflight(self.env)[1], "secret-read --install-token service-account")

    def test_auto_backend_nothing_configured_is_status_not_connect_enroll(self):
        self.config("OP_BACKEND=auto\nOP_CLOUD_MODE=none\n")
        cause, nxt = preflight(self.env)
        self.assertEqual(nxt, "secret-read --status")

    def fake_status(self, connect):
        fake = self.tmp / "fake-secret-read"
        fake.write_text("#!/bin/sh\nprintf 'backend=auto\\nconnect=%s\\ncloud=none\\nsession=terminal\\n'\n"
                        % connect)
        fake.chmod(0o755)
        return {"PATH": "/usr/bin:/bin", "HOME": str(self.tmp / "home"), "FLEET_SECRET_READ": str(fake)}

    def test_auto_backend_connect_unreachable_points_to_the_https_endpoint(self):
        cause, nxt = preflight(self.fake_status("unreachable"))
        self.assertIn("probe failed", cause)
        self.assertIn("check the Connect HTTPS endpoint", nxt)
        self.assertNotIn("token", nxt)

    def test_auto_backend_connect_auth_failure_points_to_the_connect_token_check(self):
        cause, nxt = preflight(self.fake_status("auth"))
        self.assertIn("HTTP 401 or 403", cause)
        self.assertIn("verify the Connect token and its vault access", nxt)

    def test_bad_permissions_config_is_not_configured(self):
        self.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=desktop\n")
        (self.tmp / "cfg" / "config").chmod(0o666)
        cause, nxt = preflight(self.env)
        self.assertIn("not configured", cause)
        self.assertEqual(nxt, "secret-read --status")

    def test_fleet_secret_read_override_is_the_status_source(self):
        fake = self.tmp / "fake-secret-read"
        fake.write_text("#!/bin/sh\necho \"$@\" > '%s'\n"
                        "printf 'backend=connect\\nconnect=ok\\ncloud=none\\nsession=none\\n'\n"
                        % (self.tmp / "argv"))
        fake.chmod(0o755)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.tmp / "home"), "FLEET_SECRET_READ": str(fake)}
        self.assertIsNone(preflight(env))
        self.assertEqual((self.tmp / "argv").read_text().strip(), "--status")

    def test_fleet_op_double_whoami(self):
        self.stub_op("exit 1")
        env = dict(self.env)
        env.pop("FLEET_SECRET_READ")
        env["FLEET_OP"] = str(self.tmp / "bin" / "op")
        self.assertEqual(preflight(env)[1], "eval $(op signin)")
        self.stub_op("exit 0")
        self.assertIsNone(preflight(env))


class ClassifyMasters(unittest.TestCase):
    def test_mixed_classes(self):
        def op(args):
            field = args[2]
            if field.endswith("-a"):
                return GOOD + "\n"
            if field.endswith("-b"):
                raise OSError("secret read failed")
            if field.endswith("-c"):
                return ""
            return GARBAGE

        rows = bootstrap.classify_masters(["a", "b", "c", "d"], op)
        self.assertEqual(
            [(m, c) for m, c, _ in rows],
            [("a", "ok"), ("b", "missing"), ("c", "missing"), ("d", "malformed")],
        )
        self.assertIn("fleet-master-a", rows[0][2])
        self.assertTrue(all(line is None for _, _, line in rows[1:]))

    def test_not_signed_in_reads_nothing(self):
        def op(args):
            raise AssertionError("no key may be read when 1Password is unusable")

        rows = bootstrap.classify_masters(["a", "b"], op, signed_in=False)
        self.assertEqual([c for _, c, _ in rows], ["not-signed-in", "not-signed-in"])

    def test_authorized_lines_compat(self):
        lines, missing = bootstrap.authorized_lines(
            ["a", "b"], {}, lambda a: GOOD if a[2].endswith("-a") else GARBAGE
        )
        self.assertEqual(len(lines), 1)
        self.assertEqual(missing, ["b"])


class BootstrapCauses(appliances.BootstrapBase):
    def boot(self, argv, confirm=None, op=None, preflight=None):
        out, err = io.StringIO(), io.StringIO()
        rc = bootstrap.main(argv, env=dict(self.env), confirm=confirm, op=op or self.op, out=out, err=err,
                            agent_path=str(self.agent), preflight=preflight)
        return rc, out.getvalue(), err.getvalue()

    @staticmethod
    def signed_out():
        return ("`op whoami` failed: not signed in", "eval $(op signin)")

    @staticmethod
    def reader_forbidden(args):
        raise AssertionError("op read must not run when 1Password is not signed in")

    def test_not_signed_in_dry_run_warns_and_names_host_and_next(self):
        rc, out, err = self.boot(
            ["omv1", "--user", "fleetsvc"], op=self.reader_forbidden, preflight=self.signed_out
        )
        self.assertEqual(rc, 0)
        self.assertIn("omv1", err)
        self.assertIn("eval $(op signin)", err)
        self.assertIn("not usable on", err)
        self.assertIn(bootstrap.platform.node(), err)
        for text in (out, err):
            self.assertNotIn("no usable public key", text)
            self.assertNotIn("missing", text)
        self.assertIn("DRY RUN", out)

    def test_not_signed_in_apply_stops_before_any_ssh_work(self):
        asked = []
        rc, out, err = self.boot(
            ["omv1", "--user", "fleetsvc", "--apply"],
            op=self.reader_forbidden,
            preflight=self.signed_out,
            confirm=lambda alias: asked.append(alias) or True,
        )
        self.assertEqual(rc, 2)
        self.assertIn(
            "fleet bootstrap: cannot read the master public keys for omv1", err
        )
        self.assertIn("Next: eval $(op signin)", err)
        self.assertEqual(self.calls(), [])
        self.assertEqual(asked, [])

    def test_apply_stops_before_ssh_if_the_connect_probe_fails(self):
        rc, out, err = self.boot(
            ["omv1", "--user", "fleetsvc", "--apply"],
            op=self.reader_forbidden,
            preflight=lambda: bootstrap.op_preflight(
                {"FLEET_SECRET_READ": "secret-read"},
                lambda cmd, timeout: (0, "backend=connect\nconnect=unreachable\n", ""),
            ),
        )
        self.assertEqual(rc, 2)
        self.assertIn("check the Connect HTTPS endpoint", err)
        self.assertEqual(self.calls(), [])

    def test_missing_and_malformed_are_listed_per_master_without_the_value(self):
        def op(args):
            if args[2].endswith("-REDACTED-HOST"):
                raise OSError("secret read failed")
            return GARBAGE

        rc, out, err = self.boot(["omv1", "--user", "fleetsvc"], op=op, preflight=lambda: None)
        self.assertEqual(rc, 0)
        self.assertRegex(err, r"master REDACTED-HOST: no public key readable .*\(missing\)")
        self.assertRegex(
            err,
            r"master other-master: the stored value is not an ssh-ed25519 public key \(malformed\)",
        )
        self.assertIn("public-key-REDACTED-HOST", err)
        self.assertIn("public-key-other-master", err)
        self.assertNotIn("TOPSECRETMATERIAL", out + err)
        self.assertNotIn("op signin", err)

    def test_apply_applies_nothing_when_any_master_key_is_unreadable(self):
        asked = []

        def op(args):
            if args[2].endswith("-REDACTED-HOST"):
                return GOOD
            return GARBAGE

        rc, out, err = self.boot(
            ["omv1", "--user", "fleetsvc", "--apply"],
            op=op,
            preflight=lambda: None,
            confirm=lambda alias: asked.append(alias) or True,
        )
        self.assertEqual(rc, 2)
        self.assertIn("other-master: malformed", err)
        self.assertNotIn("TOPSECRETMATERIAL", out + err)
        self.assertEqual(asked, [])
        self.assertFalse([c for c in self.calls() if c.startswith("scp")])

    def real_main(self, argv, config, session, op_body, extra_env=None):
        sb = Sandbox()
        sb.setUp()
        self.addCleanup(sb._tmp.cleanup)
        if config is not None:
            sb.config(config)
        sb.stub_op(op_body)
        e = dict(self.env)
        e.update(sb.env)
        e["SECRET_READ_SESSION"] = session
        e.update(extra_env or {})
        out, err = io.StringIO(), io.StringIO()
        # the production reader (notify.default_op_runner) hands its child process the process env
        with mock.patch.dict(os.environ, e):
            rc = bootstrap.main(argv, env=e, out=out, err=err, agent_path=str(self.agent))
        return rc, out.getvalue(), err.getvalue()

    def test_locked_app_hint_when_the_probe_was_skipped(self):
        rc, out, err = self.real_main(["omv1", "--user", "fleetsvc"],
                                      "OP_BACKEND=cloud\nOP_CLOUD_MODE=desktop\n", "gui", "exit 1")
        self.assertEqual(rc, 0)
        self.assertIn("public key of master REDACTED-HOST: could not tell a missing key from a locked 1Password app (missing). "
                      "Next: unlock the 1Password app and rerun; if it is unlocked, check the item "
                      "op://Infra/Fleet/public-key-REDACTED-HOST", err)

    def test_plain_missing_when_the_probe_ran_and_said_signed_in(self):
        rc, out, err = self.real_main(["omv1", "--user", "fleetsvc"],
                                      "OP_BACKEND=cloud\nOP_CLOUD_MODE=desktop\n", "terminal",
                                      '[ "$1" = whoami ] && exit 0; exit 1')
        self.assertEqual(rc, 0)
        self.assertRegex(err, r"master REDACTED-HOST: no public key readable .*\(missing\)")
        self.assertNotIn("locked", err)

    def test_secret_read_missing_from_path(self):
        e = {"FLEET_SECRET_READ": str(self.tmp / "no-such-secret-read")}
        rc, out, err = self.real_main(["omv1", "--user", "fleetsvc"], None, "none", "exit 1", e)
        self.assertEqual(rc, 0)
        self.assertIn("omv1", err)
        self.assertIn("not usable on", err)
        self.assertIn("Next: secret-read --status", err)
        self.assertNotIn("(missing)", err)
        self.assertNotIn("public key readable", err)
        self.assertIn("DRY RUN", out)

    def test_secret_read_missing_apply_does_no_ssh_work(self):
        e = {"FLEET_SECRET_READ": str(self.tmp / "no-such-secret-read")}
        rc, out, err = self.real_main(["omv1", "--user", "fleetsvc", "--apply"], None, "none", "exit 1", e)
        self.assertEqual(rc, 2)
        self.assertIn("Next: secret-read --status", err)
        self.assertEqual(self.calls(), [])

    def test_unconfigured_config_gets_its_own_verdict_not_missing_keys(self):
        rc, out, err = self.real_main(["omv1", "--user", "fleetsvc"], None, "terminal", "exit 0")
        self.assertEqual(rc, 0)
        self.assertIn("not configured", err)
        self.assertIn("Next: secret-read --status", err)
        self.assertNotIn("(missing)", err)

    def test_fleet_secret_read_override_serves_status_and_key_reads(self):
        fake = self.tmp / "fake-secret-read"
        fake.write_text('#!/bin/sh\necho "$*" >> "$FAKE_LOG"\n'
                        'case "$1" in --status) printf "backend=connect\\nconnect=ok\\ncloud=none\\n";;\n'
                        '*) echo "%s";; esac\n' % GOOD)
        fake.chmod(0o755)
        e = {"FLEET_SECRET_READ": str(fake), "PATH": "/usr/bin:/bin", "FAKE_LOG": str(self.log)}
        rc, out, err = self.real_main(["omv1", "--user", "fleetsvc"], None, "none", "exit 1", e)
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        logged = self.log.read_text()
        self.assertIn("--status", logged)
        self.assertIn("op://Infra/Fleet/public-key-REDACTED-HOST", logged)
        self.assertNotIn("WARNING", out)

    def test_dry_run_warning_has_the_tool_prefix(self):
        rc, out, err = self.boot(["omv1", "--user", "fleetsvc"], op=lambda a: GARBAGE,
                                 preflight=lambda: None)
        self.assertIn("fleet bootstrap: WARNING: no usable public key", out)

    def test_default_reader_runs_the_real_preflight_through_secret_read(self):
        sb = Sandbox()
        sb.setUp()
        self.addCleanup(sb._tmp.cleanup)
        sb.config("OP_BACKEND=cloud\nOP_CLOUD_MODE=desktop\n")
        sb.stub_op("echo 'locked' >&2; exit 1")
        e = dict(self.env)
        e.update(sb.env)
        e["SECRET_READ_SESSION"] = "terminal"
        e["HOME"] = self.env["HOME"]
        out, err = io.StringIO(), io.StringIO()
        rc = bootstrap.main(
            ["omv1", "--user", "fleetsvc", "--apply"], env=e, out=out, err=err, agent_path=str(self.agent)
        )
        self.assertEqual(rc, 2)
        self.assertIn("Next: eval $(op signin)", err.getvalue())
        self.assertIn("locked", err.getvalue())
        self.assertEqual(self.calls(), [])


class SshCauses(appliances.BootstrapBase):
    """An ssh that fails on its own (rc 255) is not "program not found on the target"."""

    KH = Path("/nonexistent/known_hosts")

    def resolve(self, rc, out="", err=""):
        def run(cmd, timeout):
            return rc, out, err
        return bootstrap.resolve_remote_paths(run, {}, self.KH, "pi@REDACTED-HOST", ["omv-upgrade"], {})

    def test_rc255_is_an_ssh_failure_with_cause_and_next(self):
        with self.assertRaises(bootstrap.BootstrapError) as cm:
            self.resolve(255, "", "Host key verification failed.\n")
        msg = str(cm.exception)
        self.assertIn("ssh to pi@REDACTED-HOST failed (rc 255): Host key verification failed.", msg)
        self.assertIn("Next: reproduce with `ssh -o BatchMode=yes", msg)
        self.assertIn("pi@REDACTED-HOST true", msg)
        self.assertNotIn("not found", msg)
        self.assertNotIn("fleet bootstrap:", msg)
        self.assertNotIn("\n", msg)

    def test_cause_ending_with_a_period_gives_one_period_before_next(self):
        with self.assertRaises(bootstrap.BootstrapError) as cm:
            self.resolve(255, "", "pi@REDACTED-HOST: Permission denied (publickey,password).\n")
        msg = str(cm.exception)
        self.assertIn("Permission denied (publickey,password). Next:", msg)
        self.assertNotIn("..", msg)

    def test_next_command_does_not_name_the_run_scratch_known_hosts(self):
        # the scratch known_hosts is deleted when the run ends: a Next command naming it cannot be rerun
        with self.assertRaises(bootstrap.BootstrapError) as cm:
            self.resolve(255, "", "Permission denied (publickey).\n")
        msg = str(cm.exception)
        self.assertNotIn(str(self.KH), msg)
        self.assertNotIn("UserKnownHostsFile", msg)
        self.assertIn("`ssh -o BatchMode=yes pi@REDACTED-HOST true`", msg)

    def test_stderr_cause_is_one_sanitized_capped_line(self):
        evil = "\x1b[31mdenied\x07 " + "x" * 300 + "\nsecond line SECRET"
        with self.assertRaises(bootstrap.BootstrapError) as cm:
            self.resolve(255, "", evil)
        msg = str(cm.exception)
        self.assertNotIn("\x1b", msg)
        self.assertNotIn("\x07", msg)
        self.assertNotIn("SECRET", msg)
        self.assertNotIn("\n", msg)
        self.assertLess(len(msg), 500)

    def test_rc255_without_stderr_still_says_ssh_failed(self):
        with self.assertRaises(bootstrap.BootstrapError) as cm:
            self.resolve(255)
        self.assertIn("ssh to pi@REDACTED-HOST failed (rc 255): no ssh output", str(cm.exception))

    def test_missing_program_keeps_not_found_and_gets_next(self):
        for rc, out in ((1, ""), (0, ""), (0, "relative/omv-upgrade\n")):
            with self.assertRaises(bootstrap.BootstrapError, msg=(rc, out)) as cm:
                self.resolve(rc, out)
            msg = str(cm.exception)
            self.assertIn("omv-upgrade not found on the target (command -v)", msg)
            self.assertIn("Next: install it there, or pass --path omv-upgrade=/abs/path", msg)

    def test_other_nonzero_rc_reports_the_status_and_first_stderr_line(self):
        with self.assertRaises(bootstrap.BootstrapError) as cm:
            self.resolve(127, "", "sh: 1: command: not found\nmore")
        msg = str(cm.exception)
        self.assertIn("command -v omv-upgrade on the target failed (rc 127): sh: 1: command: not found", msg)
        self.assertIn("Next:", msg)
        self.assertNotIn("more", msg)

    def test_found_program_still_resolves(self):
        self.assertEqual(self.resolve(0, "/usr/sbin/omv-upgrade\n"), {"omv-upgrade": "/usr/sbin/omv-upgrade"})

    def test_verify_step_rc255_is_an_ssh_failure(self):
        def run(cmd, timeout):
            return 255, "", "Permission denied (publickey).\n"
        with self.assertRaises(bootstrap.BootstrapError) as cm:
            bootstrap.verify_trusted(run, {}, self.KH, "pi@h", ["/usr/sbin/x"])
        self.assertIn("ssh to pi@h failed (rc 255): Permission denied (publickey).", str(cm.exception))

    def test_main_prints_the_ssh_failure_once_with_a_single_prefix(self):
        script = self.tmp / "ssh-fail"
        script.write_text("#!/usr/bin/env bash\necho 'Host key verification failed.' >&2\nexit 255\n")
        script.chmod(0o755)
        rc, out, err = self.boot(["omv1", "--user", "pi"], env={"FLEET_SSH": str(script)})
        self.assertEqual(rc, 2)
        self.assertIn("fleet bootstrap: ssh to pi@omv1 failed (rc 255): Host key verification failed.", err)
        self.assertNotIn("fleet bootstrap: fleet bootstrap:", err)
        self.assertNotIn("not found on the target", err)


class NonStandardPort(appliances.BootstrapBase):
    """A host whose sshd listens off 22 (ssh -G says so): scan, scratch known_hosts and pin follow it."""

    def use_port(self, port):
        wrapper = self.tmp / "ssh-g"
        wrapper.write_text('#!/usr/bin/env bash\nif [ "$1" = -G ]; then echo "port %d"; exit 0; fi\n'
                           'exec %s "$@"\n' % (port, self.fakes["ssh"]))
        wrapper.chmod(0o755)
        scan = self.tmp / "keyscan-port"
        scan.write_text('#!/usr/bin/env bash\necho "keyscan $*" >> "$FAKE_LOG"\n'
                        'case " $* " in *" -p %d "*) ;; *) exit 1 ;; esac\n'
                        'echo "${@: -1} ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeHostKeyForTests"\n' % port)
        scan.chmod(0o755)
        return {"FLEET_SSH": str(wrapper), "FLEET_SSH_KEYSCAN": str(scan)}

    def test_scan_and_pin_use_the_ssh_config_port(self):
        env = self.use_port(42719)
        rc, out, err = self.boot(["omv1", "--user", "fleetsvc", "--apply"], confirm=lambda a: True, env=env)
        self.assertEqual(rc, 0, err)
        self.assertTrue(any(c.startswith("keyscan") and "-p 42719" in c for c in self.calls()))
        self.assertIn("[omv1]:42719 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeHostKeyForTests",
                      self.known_hosts.read_text())

    def test_dry_run_shows_the_port(self):
        rc, out, err = self.boot(["omv1", "--user", "fleetsvc"], env=self.use_port(42719))
        self.assertEqual(rc, 0, err)
        self.assertIn("port 42719", out)
        self.assertIn("[omv1]:42719 ssh-ed25519", out)

    def test_port_22_is_unchanged(self):
        rc, out, err = self.boot(["omv1", "--user", "fleetsvc", "--apply"], confirm=lambda a: True)
        self.assertEqual(rc, 0, err)
        self.assertFalse(any(c.startswith("keyscan") and " -p " in c for c in self.calls()))
        self.assertNotIn("port ", out.split("host key to pin")[0])
        self.assertIn("omv1 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeHostKeyForTests",
                      self.known_hosts.read_text())
        self.assertNotIn("[omv1]", self.known_hosts.read_text())


class SudoRsTarget(appliances.BootstrapBase):
    """sudo-rs has no `requiretty`: its visudo rejects `Defaults:u !requiretty`."""

    @staticmethod
    def fragment(out):
        return out.split("--- sudoers fragment", 1)[1].split("--- visudo", 1)[0].split("\n", 1)[1]

    def sha_in_script(self, out):
        import re
        import hashlib
        frag = self.fragment(out).strip("\n") + "\n"
        frag = frag[frag.index("#"):]
        self.assertIn(hashlib.sha256(frag.encode()).hexdigest(), out)

    def test_cargo_visudo_path_means_sudo_rs_no_requiretty(self):
        rc, out, err = self.boot(["omv1", "--user", "ubuntu"], env={
            "FAKE_CANON": "/usr/sbin/visudo=/usr/lib/cargo/bin/visudo"})
        self.assertEqual(rc, 0, err)
        self.assertNotIn("requiretty", self.fragment(out))
        self.assertIn("sudoers variant: sudo-rs", out)
        self.assertIn("NOPASSWD:", self.fragment(out))
        self.sha_in_script(out)

    def test_version_banner_naming_sudo_rs_is_detected(self):
        rc, out, err = self.boot(["omv1", "--user", "ubuntu"], env={"FAKE_VISUDO_VERSION": "visudo-rs 0.2.3 (sudo-rs)"})
        self.assertEqual(rc, 0, err)
        self.assertNotIn("requiretty", out.split("--- visudo", 1)[0].split("--- sudoers fragment", 1)[1])
        self.sha_in_script(out)

    def test_classic_sudo_keeps_the_line(self):
        rc, out, err = self.boot(["omv1", "--user", "ubuntu"], env={"FAKE_VISUDO_VERSION": "Sudo version 1.9.15"})
        self.assertEqual(rc, 0, err)
        self.assertIn("Defaults:ubuntu !requiretty", self.fragment(out))
        self.assertIn("sudoers variant: classic sudo", out)
        self.sha_in_script(out)

    def test_other_lines_identical_between_variants(self):
        paths = {"omv-upgrade": "/usr/sbin/omv-upgrade", "systemctl": "/usr/bin/systemctl"}
        classic = bootstrap.render_sudoers("omv", "u", paths).splitlines()
        rs = bootstrap.render_sudoers("omv", "u", paths, sudo_rs=True).splitlines()
        self.assertEqual([ln for ln in classic if "requiretty" not in ln], rs)

    def test_probe_is_read_only(self):
        self.boot(["omv1", "--user", "ubuntu"])
        probes = [c for c in self.calls() if c.startswith("ssh ") and c.endswith("--version")]
        self.assertEqual(len(probes), 1)
        self.assertNotIn(" sudo ", probes[0])


class ApplyScriptCleanup(unittest.TestCase):
    STAGES = ("/usr/local/libexec/.fleet-agent.new", "/usr/local/libexec/.fleet-apt-upgrade.new",
              "/etc/sudoers.d/.fleet-agent.new")

    def script(self, kind="omv"):
        paths = {"visudo": "/usr/sbin/visudo", "rw": "/usr/local/bin/rw", "ro": "/usr/local/bin/ro"}
        return bootstrap.apply_script(kind, ["m1"], paths, "a" * 64, "b" * 64, "c" * 64 if kind == "apt" else None)

    def test_cleanup_runs_at_start_and_on_exit_for_every_kind(self):
        for kind in ("omv", "pikvm", "apt"):
            script = self.script(kind)
            self.assertIn("set -eu", script)
            self.assertIn("cleanup() { $SUDO rm -f -- %s" % " ".join(self.STAGES), script, kind)
            lines = script.splitlines()
            self.assertEqual(lines.count("cleanup"), 1, kind)                       # at start
            self.assertLess(lines.index("cleanup"), next(i for i, ln in enumerate(lines) if "install -o root" in ln))
            self.assertTrue(any(ln.startswith("trap ") and "EXIT" in ln for ln in lines), kind)

    def test_cleanup_precedes_ro_restore_on_pikvm(self):
        script = self.script("pikvm")
        self.assertLess(script.index("trap - EXIT; cleanup;"), script.index('$SUDO "$RO"'))

    def test_failed_visudo_removes_staged_files_and_keeps_live_ones(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fake = root / "bin"
            fake.mkdir()
            log = root / "log"
            for name, body in (("sudo", 'shift; exec "$@"\n'),
                               ("visudo", "exit 1\n"),
                               ("install", 'for a; do :; done; echo staged > "$a"\n'),
                               ("sha256sum", 'echo "$SHA  $1"\n'),
                               ("rm", 'echo "rm $*" >> "%s"\n/bin/rm "$@"\n' % log)):
                (fake / name).write_text("#!/bin/sh\n" + body)
                (fake / name).chmod(0o755)
            script = root / "apply.sh"
            text = self.script("omv")
            text = text.replace(self.STAGES[0], str(root / ".fleet-agent.new"))
            text = text.replace(self.STAGES[2], str(root / ".sudoers.new"))
            text = text.replace("/usr/local/libexec/.fleet-apt-upgrade.new", str(root / ".apt.new"))
            text = text.replace("/usr/sbin/visudo", str(fake / "visudo"))
            text = text.replace("install -d -o root -g root -m 0755 /usr/local/libexec", "true")
            (root / "fleet-agent").write_text("x")
            (root / "fleet-sudoers").write_text("x")
            script.write_text(text)
            env = {"PATH": "%s:%s" % (fake, os.environ["PATH"]), "SHA": "a" * 64, "HOME": str(root)}
            # sha256sum fake answers the agent sha first, sudoers sha second: make it per-file
            (fake / "sha256sum").write_text('#!/bin/sh\ncase "$1" in *fleet-agent*) echo "%s  $1";; *) echo "%s  $1";; esac\n'
                                           % ("a" * 64, "b" * 64))
            (root / "live").write_text("live")
            proc = subprocess.run(["sh", str(script)], env=env, cwd=str(root), capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse((root / ".fleet-agent.new").exists(), proc.stderr)
            self.assertFalse((root / ".sudoers.new").exists(), proc.stderr)
            self.assertIn("rm -f --", log.read_text())
            self.assertEqual((root / "live").read_text(), "live")
            self.assertFalse((root / ".ssh" / "authorized_keys").exists())


if __name__ == "__main__":
    unittest.main()
