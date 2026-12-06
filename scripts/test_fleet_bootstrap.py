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

    def test_connect_backend_points_to_the_connect_token_not_op_signin(self):
        self.config("OP_BACKEND=connect\nOP_CONNECT_HOST=connect.invalid\n")
        cause, nxt = preflight(self.env)
        self.assertIn("--install-token connect", nxt)
        self.assertIn("secret-read --status", nxt)
        self.assertNotIn("op signin", nxt)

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

    def test_connect_backend_next_is_the_token_check(self):
        rc, out, err = self.boot(
            ["omv1", "--user", "fleetsvc", "--apply"],
            op=self.reader_forbidden,
            preflight=lambda: (
                "the 1Password Connect server is auth",
                bootstrap.CONNECT_NEXT,
            ),
        )
        self.assertEqual(rc, 2)
        self.assertIn("secret-read --install-token connect", err)
        self.assertNotIn("op signin", err)

    def test_missing_and_malformed_are_listed_per_master_without_the_value(self):
        def op(args):
            if args[2].endswith("-diabolo"):
                raise OSError("secret read failed")
            return GARBAGE

        rc, out, err = self.boot(["omv1", "--user", "fleetsvc"], op=op, preflight=lambda: None)
        self.assertEqual(rc, 0)
        self.assertRegex(err, r"master diabolo: no public key readable .*\(missing\)")
        self.assertRegex(
            err,
            r"master penelope: the stored value is not an ssh-ed25519 public key \(malformed\)",
        )
        self.assertIn("public-key-penelope", err)
        self.assertNotIn("TOPSECRETMATERIAL", out + err)
        self.assertNotIn("op signin", err)

    def test_apply_applies_nothing_when_any_master_key_is_unreadable(self):
        asked = []

        def op(args):
            if args[2].endswith("-diabolo"):
                return GOOD
            return GARBAGE

        rc, out, err = self.boot(
            ["omv1", "--user", "fleetsvc", "--apply"],
            op=op,
            preflight=lambda: None,
            confirm=lambda alias: asked.append(alias) or True,
        )
        self.assertEqual(rc, 2)
        self.assertIn("penelope: malformed", err)
        self.assertNotIn("TOPSECRETMATERIAL", out + err)
        self.assertEqual(asked, [])
        self.assertFalse([c for c in self.calls() if c.startswith("scp")])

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


if __name__ == "__main__":
    unittest.main()
