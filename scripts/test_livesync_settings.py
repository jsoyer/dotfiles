#!/usr/bin/env python3
"""livesync-settings: per-vault LiveSync settings.json generator and checker.

Everything runs in a temporary HOME with a sandbox PATH made of symlinked system
tools plus a fake `op` and a fake `hostname`; no real 1Password, network or user
configuration is ever touched. Every fake secret value starts with `TEST-`.
Python 3.9 compatible.
"""

import http.server
import json
import os
import threading
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_livesync-settings"
BASE = ROOT / "dot_local/share/livesync-cli/settings.base.json"

SYSTEM_TOOLS = "bash sh env cat grep sed awk date mkdir rm cp mv ln ls tr head tail cut wc python3 chmod".split()

FAKE_OP = r"""#!/bin/bash
echo "op $*" >> "$CALLS"
if [ -n "${FAKE_OP_FAIL:-}" ]; then echo "op: failure for item TEST-password" >&2; exit 1; fi
cat "$FAKE_OP_FILE"
"""

FAKE_SECRET_READ = r"""
import json, os, sys
refs = [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
with open(os.environ["CALLS"], "a") as fh:
    fh.write("secret-read %s | %s\n" % (" ".join(sys.argv[1:]), " ".join(refs)))
if os.environ.get("FAKE_OP_FAIL"):
    sys.stderr.write("secret-read: not served (reason=unconfigured)\n")
    sys.exit(3)
with open(os.environ["FAKE_OP_FILE"]) as fh:
    values = {e["label"]: e["value"] for e in json.load(fh)}
out = {}
for ref in refs:
    field = ref.rsplit("/", 1)[1]
    out[ref] = {"ok": True, "value": values[field]} if field in values else {"ok": False, "reason": "not-found"}
print(json.dumps(out))
"""

PASSWORD = "TEST-couch-password"
PASSPHRASE = "TEST-e2ee-passphrase"
USER = "TEST-user"
SECRETS = (PASSWORD, PASSPHRASE, USER)

FIELDS = [
    {"label": "uri", "value": "https://couch.example.invalid:5984"},
    {"label": "user", "value": USER},
    {"label": "password", "value": PASSWORD},
    {"label": "dbname", "value": "vault-noxys"},
    {"label": "passphrase", "value": PASSPHRASE},
]
OBJECT = {f["label"]: f["value"] for f in FIELDS}


def fields_without(name, items=FIELDS):
    return [f for f in items if f["label"] != name]


class Box:
    def __init__(self, tmp):
        self.root = Path(tmp)
        self.home = self.root / "home"
        self.tools = self.root / "tools"
        self.tools.mkdir()
        self.home.mkdir()
        self.calls = self.root / "calls"
        self.calls.write_text("")
        self.opfile = self.root / "op.json"
        self.opfile.write_text(json.dumps(FIELDS))
        for name in SYSTEM_TOOLS:
            found = shutil.which(name)
            if found:
                os.symlink(found, self.tools / name)
        self.exe(self.tools / "op", FAKE_OP)
        # Deliberately not executable: the script must run it through python3.
        self.secret_read = self.root / "secret-read"
        self.secret_read.write_text(FAKE_SECRET_READ)
        self.exe(
            self.tools / "hostname",
            '#!/bin/sh\nprintf "%s\\n" "${FAKE_HOSTNAME-testhost}"\nexit "${FAKE_HOSTNAME_RC:-0}"\n',
        )
        self.share = self.home / ".local/share/livesync-cli"
        self.share.mkdir(parents=True)
        shutil.copy(BASE, self.share / "settings.base.json")
        self.state = self.home / ".local/state/livesync-cli"
        self.cfg = self.home / ".config/livesync-cli"

    @staticmethod
    def exe(path, body):
        path.write_text(body)
        path.chmod(0o755)

    def settings(self, instance="noxys"):
        return self.cfg / instance / "settings.json"

    def base_set(self, **values):
        path = self.share / "settings.base.json"
        data = json.loads(path.read_text())
        data.update(values)
        path.write_text(json.dumps(data))

    def env(self, **extra):
        env = {
            "HOME": str(self.home),
            "PATH": str(self.tools),
            "CALLS": str(self.calls),
            "FAKE_OP_FILE": str(self.opfile),
            "SECRET_READ_BIN": str(self.secret_read),
            "TMPDIR": str(self.root),
        }
        env.update(extra)
        return env

    def popen(self, *args, stdin=None, remote=False, **extra):
        args = list(args)
        if args and args[0] == "render" and not remote and "--no-remote-tweaks" not in args:
            args.append("--no-remote-tweaks")  # tests of the other behaviours stay offline
        return subprocess.Popen(
            [sys.executable, str(SCRIPT)] + args,
            env=self.env(**extra),
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )

    def run(self, *args, stdin=None, remote=False, **extra):
        p = self.popen(*args, stdin=stdin, remote=remote, **extra)
        out, err = p.communicate(stdin)
        return p.returncode, out, err

    def render_stdin(self, payload, instance="noxys", remote=False):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return self.run("render", "--instance", instance, "--from-stdin", stdin=text, remote=remote)


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = Box(self._tmp.name)

    def assert_no_secret(self, *streams):
        for s in streams:
            for secret in SECRETS:
                self.assertNotIn(secret, s)

    # ------------------------------------------------------------- base model
    def test_base_has_exactly_the_eight_common_keys(self):
        data = json.loads(BASE.read_text())
        self.assertEqual(
            sorted(data),
            sorted(
                [
                    "encrypt",
                    "usePathObfuscation",
                    "useDynamicIterationCount",
                    "E2EEAlgorithm",
                    "customChunkSize",
                    "hashAlg",
                    "idDerivationVersion",
                    "idDerivationKey",
                ]
            ),
        )
        self.assertIs(data["encrypt"], True)
        self.assertEqual(data["idDerivationKey"], "")

    def test_base_has_no_secret_nor_metadata_key(self):
        for key in json.loads(BASE.read_text()):
            self.assertFalse(key.startswith("_"), key)
            self.assertFalse(key.startswith("couchDB_"), key)
            self.assertNotIn(key, ("passphrase", "deviceAndVaultName"))

    # ----------------------------------------------------------------- render
    def test_render_stdin_list_format_merges_everything(self):
        rc, out, err = self.box.render_stdin(FIELDS)
        self.assertEqual(rc, 0, err)
        data = json.loads(self.box.settings().read_text())
        for key, value in json.loads(BASE.read_text()).items():
            self.assertEqual(data[key], value)
        self.assertEqual(data["couchDB_URI"], OBJECT["uri"])
        self.assertEqual(data["couchDB_USER"], USER)
        self.assertEqual(data["couchDB_PASSWORD"], PASSWORD)
        self.assertEqual(data["couchDB_DBNAME"], "vault-noxys")
        self.assertEqual(data["passphrase"], PASSPHRASE)
        self.assertEqual(data["deviceAndVaultName"], "testhost-noxys-cli")
        self.assertIs(data["isConfigured"], True)
        self.assertIs(data["usePluginSync"], False)
        self.assert_no_secret(out, err)

    def test_render_stdin_secret_read_item_format(self):
        rc, out, err = self.box.render_stdin({"fields": FIELDS})
        self.assertEqual(rc, 0, err)
        data = json.loads(self.box.settings().read_text())
        self.assertEqual(data["couchDB_PASSWORD"], PASSWORD)

    def test_render_stdin_object_format(self):
        rc, out, err = self.box.render_stdin(OBJECT, instance="jsoyer")
        self.assertEqual(rc, 0, err)
        data = json.loads(self.box.settings("jsoyer").read_text())
        self.assertEqual(data["couchDB_PASSWORD"], PASSWORD)
        self.assertEqual(data["deviceAndVaultName"], "testhost-jsoyer-cli")

    REFS = "op://Infra/LiveSync-%s/%s"

    def test_render_from_op_reads_infra_through_secret_read_without_op(self):
        rc, out, err = self.box.run("render", "--instance", "noxys", "--from-op")
        self.assertEqual(rc, 0, err)
        calls = self.box.calls.read_text()
        self.assertIn("secret-read --batch | " + " ".join(
            self.REFS % ("Noxys", f) for f in ("uri", "user", "password", "dbname", "passphrase")), calls)
        self.assertNotIn("op item get", calls)
        self.assertNotIn("Private", calls)
        self.assert_no_secret(calls, out, err)
        self.assertEqual(
            json.loads(self.box.settings().read_text())["couchDB_PASSWORD"], PASSWORD
        )

    def test_render_from_op_reference_override_and_op_uri_rejected(self):
        rc, _, err = self.box.run(
            "render", "--instance", "noxys", "--from-op", "LiveSync-Custom"
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("op://Infra/LiveSync-Custom/uri", self.box.calls.read_text())
        self.box.calls.write_text("")
        rc, out, err = self.box.run(
            "render", "--instance", "noxys", "--from-op", "op://Private/LiveSync-Noxys"
        )
        self.assertEqual(rc, 2)
        self.assertEqual(
            self.box.calls.read_text(),
            "",
            "secret-read must not be called for an op:// reference",
        )

    def test_render_from_op_missing_field_is_code_1_naming_the_field(self):
        self.box.opfile.write_text(json.dumps(fields_without("dbname")))
        rc, out, err = self.box.run("render", "--instance", "noxys", "--from-op")
        self.assertEqual(rc, 1)
        self.assertIn("dbname", err)
        self.assert_no_secret(out, err)

    def test_render_from_op_failure_is_code_1_and_keeps_old_file(self):
        self.box.render_stdin(FIELDS)
        before = self.box.settings().read_text()
        rc, out, err = self.box.run(
            "render", "--instance", "noxys", "--from-op", FAKE_OP_FAIL="1"
        )
        self.assertEqual(rc, 1)
        self.assert_no_secret(out, err)
        self.assertEqual(self.box.settings().read_text(), before)

    def test_invalid_instance_name_is_code_2(self):
        for bad in ("Noxys", "-noxys", "no_xys", "a" * 33, "", "../x", "x/y"):
            rc, _, _ = self.box.render_stdin(FIELDS, instance=bad)
            self.assertEqual(rc, 2, repr(bad))
        self.assertFalse(self.box.cfg.exists())

    def test_missing_field_is_code_1_and_names_the_field_only(self):
        for name in ("uri", "user", "password", "dbname"):
            rc, out, err = self.box.render_stdin(fields_without(name))
            self.assertEqual(rc, 1, name)
            self.assertIn(name, err)
            self.assert_no_secret(out, err)
        self.assertFalse(self.box.settings().exists())

    def test_empty_passphrase_with_encrypt_is_code_1(self):
        items = [dict(f, value="") if f["label"] == "passphrase" else f for f in FIELDS]
        rc, out, err = self.box.render_stdin(items)
        self.assertEqual(rc, 1)
        self.assertIn("passphrase", err)
        self.assert_no_secret(out, err)
        rc, _, err = self.box.render_stdin(fields_without("passphrase"))
        self.assertEqual(rc, 1)

    def test_uri_must_be_http_or_https(self):
        items = [
            dict(f, value="ftp://couch.example.invalid") if f["label"] == "uri" else f
            for f in FIELDS
        ]
        rc, out, err = self.box.render_stdin(items)
        self.assertEqual(rc, 1)
        self.assertIn("uri", err)
        self.assertNotIn("ftp://", err + out)

    def test_garbage_stdin_is_code_1_without_echo(self):
        rc, out, err = self.box.render_stdin("{not json TEST-garbage")
        self.assertEqual(rc, 1)
        self.assertNotIn("TEST-garbage", out + err)

    # ------------------------------------------------------------ publication
    def test_publication_modes_and_backup(self):
        self.assertEqual(self.box.render_stdin(FIELDS)[0], 0)
        self.assertEqual(stat.S_IMODE(self.box.settings().stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.box.settings().parent.stat().st_mode), 0o700)
        first = self.box.settings().read_text()
        newer = dict(OBJECT, dbname="vault-two")
        self.assertEqual(self.box.render_stdin(newer)[0], 0)
        bak = self.box.settings().with_name("settings.json.bak")
        self.assertEqual(bak.read_text(), first)
        self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)
        self.assertEqual(
            json.loads(self.box.settings().read_text())["couchDB_DBNAME"], "vault-two"
        )
        leftovers = [p.name for p in self.box.settings().parent.iterdir()]
        self.assertEqual(sorted(leftovers), ["settings.json", "settings.json.bak"])

    @unittest.skipIf(os.geteuid() == 0, "directory permissions do not bind root")
    def test_write_failure_leaves_old_file_intact(self):
        self.assertEqual(self.box.render_stdin(FIELDS)[0], 0)
        before = self.box.settings().read_text()
        parent = self.box.settings().parent
        parent.chmod(0o500)
        try:
            rc, out, err = self.box.render_stdin(dict(OBJECT, dbname="vault-two"))
        finally:
            parent.chmod(0o700)
        self.assertEqual(rc, 1)
        self.assert_no_secret(out, err)
        self.assertEqual(self.box.settings().read_text(), before)

    def test_concurrent_renders_are_serialised_by_the_lock(self):
        import fcntl

        self.box.state.mkdir(parents=True, mode=0o700)
        lock = open(str(self.box.state / "settings.lock"), "a+")
        fcntl.flock(lock, fcntl.LOCK_EX)
        p = self.box.popen(
            "render", "--instance", "noxys", "--from-stdin", stdin=json.dumps(OBJECT)
        )
        p.stdin.write(json.dumps(OBJECT))
        p.stdin.close()
        time.sleep(1.0)
        self.assertIsNone(p.poll(), "render must wait for settings.lock")
        self.assertFalse(self.box.settings().exists())
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
        p.stdout.read()
        err = p.stderr.read()
        self.assertEqual(p.wait(timeout=20), 0, err)
        self.assertTrue(self.box.settings().exists())

    def test_two_parallel_renders_both_succeed_and_leave_valid_json(self):
        procs = []
        for name in ("one", "two"):
            p = self.box.popen("render", "--instance", "noxys", "--from-stdin", stdin="")
            p.stdin.write(json.dumps(dict(OBJECT, dbname="vault-" + name)))
            p.stdin.close()
            procs.append(p)
        for p in procs:
            p.stdout.read(), p.stderr.read()
            self.assertEqual(p.wait(timeout=20), 0)
        self.assertIn(
            json.loads(self.box.settings().read_text())["couchDB_DBNAME"],
            ("vault-one", "vault-two"),
        )
        parent = self.box.settings().parent
        names = sorted(q.name for q in parent.iterdir())
        self.assertIn("settings.json", names)
        self.assertTrue(set(names) <= {"settings.json", "settings.json.bak"}, names)
        bak = parent / "settings.json.bak"
        if bak.exists():
            json.loads(bak.read_text())
            self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)

    # ------------------------------------------------------------------ check
    def test_check_reports_redacted_uri(self):
        # render rejects userinfo URIs, so write the settings file directly.
        self.assertEqual(self.box.render_stdin(FIELDS)[0], 0)
        data = json.loads(self.box.settings().read_text())
        data["couchDB_URI"] = "https://user:pw@couch.example.invalid:5984/x"
        self.box.settings().write_text(json.dumps(data))
        os.chmod(str(self.box.settings()), 0o600)
        rc, out, err = self.box.run("check", "--instance", "noxys")
        self.assertEqual(rc, 0, err)
        lines = out.splitlines()
        self.assertEqual(
            lines,
            [
                "settings=0600",
                "uri=https://couch.example.invalid:5984",
                "dbname=vault-noxys",
                "encrypt=true",
                "passphrase=set",
            ],
        )
        self.assertNotIn("pw", out.replace("passphrase", ""))
        self.assert_no_secret(out, err)

    def test_check_missing_and_bad_mode(self):
        rc, out, _ = self.box.run("check", "--instance", "noxys")
        self.assertEqual(rc, 0)
        self.assertEqual(out.splitlines()[0], "settings=missing")
        self.assertEqual(self.box.render_stdin(FIELDS)[0], 0)
        self.box.settings().chmod(0o644)
        rc, out, _ = self.box.run("check", "--instance", "noxys")
        self.assertEqual(rc, 0)
        self.assertEqual(out.splitlines()[0], "settings=bad")
        self.assertEqual(self.box.run("check", "--instance", "Bad")[0], 2)

    def test_check_flags_missing_passphrase(self):
        self.assertEqual(self.box.render_stdin(FIELDS)[0], 0)
        data = json.loads(self.box.settings().read_text())
        data["passphrase"] = ""
        self.box.settings().write_text(json.dumps(data))
        os.chmod(str(self.box.settings()), 0o600)
        rc, out, _ = self.box.run("check", "--instance", "noxys")
        self.assertIn("passphrase=missing", out.splitlines())


    # ------------------------------------------------------- review hardening
    def test_symlinked_settings_json_is_refused_and_target_untouched(self):
        outside = self.box.root / "outside.json"
        outside.write_text('{"keep": "TEST-outside"}')
        d = self.box.cfg / "noxys"
        d.mkdir(parents=True, mode=0o700)
        os.symlink(str(outside), str(d / "settings.json"))
        rc, out, err = self.box.render_stdin(FIELDS)
        self.assertEqual(rc, 1)
        self.assertEqual(outside.read_text(), '{"keep": "TEST-outside"}')
        self.assertTrue((d / "settings.json").is_symlink())
        self.assertFalse((d / "settings.json.bak").exists())
        self.assert_no_secret(out, err)

    def test_hostname_with_invalid_characters_never_reaches_device_name(self):
        for bad in ("evil host", "bad\x01name", "-lead", "a" * 70):
            rc, out, err = self.box.run(
                "render", "--instance", "noxys", "--from-stdin",
                stdin=json.dumps(OBJECT), FAKE_HOSTNAME=bad,
            )
            if rc == 0:
                name = json.loads(self.box.settings().read_text())["deviceAndVaultName"]
                self.assertRegex(name, r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}-noxys-cli$")
                self.assertNotIn(bad, name)
            else:
                self.assertEqual(rc, 1)
                self.assertIn("invalid hostname", err)

    def test_failing_hostname_command_is_not_trusted(self):
        rc, out, err = self.box.run(
            "render", "--instance", "noxys", "--from-stdin",
            stdin=json.dumps(OBJECT), FAKE_HOSTNAME="faildomain", FAKE_HOSTNAME_RC="1",
        )
        if rc == 0:
            name = json.loads(self.box.settings().read_text())["deviceAndVaultName"]
            self.assertNotIn("faildomain", name)
            self.assertRegex(name, r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}-noxys-cli$")
        else:
            self.assertEqual(rc, 1)

    def test_bad_uri_shapes_are_code_1_naming_only_uri(self):
        for bad in ("https://@/", "http://:80", "https://h:99999", "https://u:p@h",
                    "https://TEST-u:TEST-p@h:5984", "http://h:notaport"):
            items = [dict(f, value=bad) if f["label"] == "uri" else f for f in FIELDS]
            rc, out, err = self.box.render_stdin(items)
            self.assertEqual(rc, 1, bad)
            self.assertIn("uri", err)
            for frag in ("TEST-", "99999", "notaport", "u:p"):
                self.assertNotIn(frag, out + err, bad)
        self.assertFalse(self.box.settings().exists())

    def test_cleartext_http_only_on_loopback_or_tailnet(self):
        for ok in ("http://127.0.0.1:5984", "http://localhost:5984", "http://[::1]:5984",
                   "http://couch.tail1234.ts.net:5984", "http://100.64.0.1", "http://100.127.255.254:5984",
                   "https://couch.example.invalid"):
            items = [dict(f, value=ok) if f["label"] == "uri" else f for f in FIELDS]
            self.assertEqual(self.box.render_stdin(items)[0], 0, ok)
        for bad in ("http://couch.example.invalid", "http://192.168.1.5", "http://100.128.0.1",
                    "http://100.63.255.255", "http://evil.ts.net.example.com", "http://10.0.0.1:5984"):
            items = [dict(f, value=bad) if f["label"] == "uri" else f for f in FIELDS]
            rc, out, err = self.box.render_stdin(items)
            self.assertEqual(rc, 2, bad)
            self.assertIn("https", err)

    def test_uri_user_dbname_are_stripped_but_secrets_are_not(self):
        payload = dict(OBJECT, uri="  https://couch.example.invalid:5984  ",
                       user="  " + USER + "\n", dbname=" vault-noxys ",
                       password=" " + PASSWORD + " ")
        self.assertEqual(self.box.render_stdin(payload)[0], 0)
        data = json.loads(self.box.settings().read_text())
        self.assertEqual(data["couchDB_URI"], "https://couch.example.invalid:5984")
        self.assertEqual(data["couchDB_USER"], USER)
        self.assertEqual(data["couchDB_DBNAME"], "vault-noxys")
        self.assertEqual(data["couchDB_PASSWORD"], " " + PASSWORD + " ")

    def test_lock_file_is_0600(self):
        self.assertEqual(self.box.render_stdin(FIELDS)[0], 0)
        lock = self.box.state / "settings.lock"
        self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)

    def test_symlinked_instance_dir_is_refused(self):
        elsewhere = self.box.root / "elsewhere"
        elsewhere.mkdir()
        self.box.cfg.mkdir(parents=True, mode=0o700)
        os.symlink(str(elsewhere), str(self.box.cfg / "noxys"))
        rc, out, err = self.box.render_stdin(FIELDS)
        self.assertEqual(rc, 1)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assert_no_secret(out, err)

    def test_instance_path_that_is_a_file_is_refused(self):
        self.box.cfg.mkdir(parents=True, mode=0o700)
        (self.box.cfg / "noxys").write_text("x")
        self.assertEqual(self.box.render_stdin(FIELDS)[0], 1)

    def test_invalid_utf8_on_stdin_is_a_clean_failure(self):
        p = subprocess.run(
            [sys.executable, str(SCRIPT), "render", "--instance", "noxys", "--from-stdin"],
            env=self.box.env(), input=b"\xff\xfe TEST-raw \x80",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.assertEqual(p.returncode, 1)
        text = (p.stdout + p.stderr).decode("utf-8", "replace")
        self.assertNotIn("Traceback", text)
        self.assertNotIn("TEST-raw", text)

    def test_missing_or_invalid_base_file_is_code_1(self):
        base = self.box.share / "settings.base.json"
        base.write_text("{not json")
        rc, out, err = self.box.render_stdin(FIELDS)
        self.assertEqual(rc, 1)
        self.assertIn("settings.base.json", err)
        base.unlink()
        rc, out, err = self.box.render_stdin(FIELDS)
        self.assertEqual(rc, 1)
        self.assertFalse(self.box.settings().exists())
        self.assert_no_secret(out, err)

    def test_from_op_and_from_stdin_together_is_code_2(self):
        rc, _, _ = self.box.run(
            "render", "--instance", "noxys", "--from-op", "--from-stdin",
            stdin=json.dumps(OBJECT),
        )
        self.assertEqual(rc, 2)
        self.assertEqual(self.box.calls.read_text(), "")
        self.assertFalse(self.box.settings().exists())

    def test_check_on_symlinked_settings_is_bad(self):
        self.assertEqual(self.box.render_stdin(FIELDS)[0], 0)
        real = self.box.root / "real.json"
        real.write_text(self.box.settings().read_text())
        os.chmod(str(real), 0o600)
        self.box.settings().unlink()
        os.symlink(str(real), str(self.box.settings()))
        rc, out, _ = self.box.run("check", "--instance", "noxys")
        self.assertEqual(rc, 0)
        self.assertEqual(out.splitlines()[0], "settings=bad")

    # ----------------------------------------------------------------- source
    def test_script_is_python39_safe_and_compiles(self):
        text = SCRIPT.read_text()
        self.assertIn("from __future__ import annotations", text)
        self.assertIsNone(re.search(r"^\s*match\s", text, re.M))
        subprocess.check_call([sys.executable, "-m", "py_compile", str(SCRIPT)])

    def test_script_never_sources_secrets_on_argv(self):
        text = SCRIPT.read_text()
        self.assertIn("--batch", text)  # references on stdin, values on stdout
        self.assertNotIn("--reveal", text)
        self.assertNotIn("op item get", text)
        self.assertNotIn("Private", text)


class _Couch(http.server.BaseHTTPRequestHandler):
    status = 200
    body = b"{}"
    requests = []
    agents = []

    def do_GET(self):
        type(self).requests.append((self.path, self.headers.get("Authorization")))
        type(self).agents.append(self.headers.get("User-Agent"))
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(type(self).body)

    def log_message(self, *a):
        pass


class RemoteTweaksTest(unittest.TestCase):
    PATH = "/vault-noxys/_local/obsydian_livesync_milestone"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = Box(self._tmp.name)
        self.handler = type("H", (_Couch,), {"requests": [], "status": 200, "body": b"{}"})
        self.server = http.server.HTTPServer(("127.0.0.1", 0), self.handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.uri = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.fields = [dict(f, value=self.uri) if f["label"] == "uri" else f for f in FIELDS]

    def serve(self, preferred=None, status=200, doc=None):
        if doc is None:
            doc = {"tweak_values": {"PREFERRED": preferred}} if preferred is not None else {}
        self.handler.status = status
        self.handler.body = json.dumps(doc).encode()

    def render(self, *more):
        return self.box.run("render", "--instance", "noxys", "--from-stdin", *more,
                            stdin=json.dumps(self.fields), remote=True)

    def settings(self):
        return json.loads(self.box.settings().read_text())

    def test_requests_send_an_explicit_user_agent(self):
        # Cloudflare's bot rules block the default "Python-urllib/x" agent (error 1010).
        _Couch.agents[:] = []
        self.serve({})
        rc, _, err = self.render()
        self.assertEqual(rc, 0, err)
        self.assertTrue(_Couch.agents, "no request seen")
        for ua in _Couch.agents:
            self.assertTrue(ua and ua.startswith("livesync-settings/"), ua)

    def test_preferred_values_are_adopted_whitelist_only(self):
        self.serve({"chunkSplitterVersion": "v3-rabin-karp", "hashAlg": "sha1", "customChunkSize": 50,
                    "minimumChunkSize": 20, "encrypt": True, "E2EEAlgorithm": "v2", "tweakModified": 123, "evil": "x",
                    "couchDB_PASSWORD": "TEST-injected"})
        rc, out, err = self.render()
        self.assertEqual(rc, 0, err)
        s = self.settings()
        self.assertEqual((s["chunkSplitterVersion"], s["hashAlg"], s["customChunkSize"], s["minimumChunkSize"]),
                         ("v3-rabin-karp", "sha1", 50, 20))
        self.assertNotIn("tweakModified", s)
        self.assertNotIn("evil", s)
        self.assertEqual(s["couchDB_PASSWORD"], PASSWORD)
        path, auth = self.handler.requests[0]
        self.assertEqual(path, self.PATH)
        import base64
        self.assertEqual(auth, "Basic " + base64.b64encode(("%s:%s" % (USER, PASSWORD)).encode()).decode())
        self.assertNotIn(PASSWORD, out + err)

    def test_every_upstream_compatibility_key_is_adopted(self):
        # upstream TweakCompatibilityRules: any key left at a different value blocks the fetch
        server = {"longLineThreshold": 250, "enableCompression": True, "useEden": True,
                  "enableChunkSplitterV2": True, "maxChunksInEden": 12, "maxTotalLengthInEden": 2048,
                  "maxAgeInEden": 20, "usePluginSyncV2": True, "useSegmenter": True}
        self.serve(server)
        rc, _, err = self.render()
        self.assertEqual(rc, 0, err)
        s = self.settings()
        for key, value in server.items():
            self.assertEqual(s[key], value, key)

    def test_invalid_compatibility_values_are_refused(self):
        for bad in ({"usePluginSyncV2": "yes"}, {"maxChunksInEden": -1}, {"longLineThreshold": True}):
            self.serve(bad)
            rc, _, err = self.render()
            self.assertEqual(rc, 4, (bad, err))

    def test_daemon_keeps_syncing_after_the_initial_replication(self):
        # upstream daemon: liveSync and syncOnStart both false -> "No sync will occur"
        self.serve({})
        rc, _, err = self.render()
        self.assertEqual(rc, 0, err)
        s = self.settings()
        self.assertIs(s.get("liveSync"), True)
        self.assertIs(s.get("syncOnStart"), True)

    def test_partial_preferred_leaves_other_keys_as_the_model(self):
        self.serve({"hashAlg": "sha1"})
        rc, _, err = self.render()
        self.assertEqual(rc, 0, err)
        s = self.settings()
        self.assertEqual(s["hashAlg"], "sha1")
        self.assertEqual(s["customChunkSize"], 0)
        self.assertEqual(s["E2EEAlgorithm"], "v2")

    def test_404_warns_and_keeps_values(self):
        self.serve(status=404)
        rc, _, err = self.render()
        self.assertEqual(rc, 0, err)
        self.assertIn("warning", err.lower())
        self.assertEqual(self.settings()["hashAlg"], "xxhash64")

    def test_missing_tweak_values_or_preferred_warns_and_keeps_values(self):
        for doc in ({}, {"tweak_values": {}}, {"tweak_values": {"OTHER": {"hashAlg": "sha1"}}}):
            self.serve(doc=doc)
            rc, _, err = self.render()
            self.assertEqual(rc, 0, err)
            self.assertIn("warning", err.lower())
            self.assertEqual(self.settings()["hashAlg"], "xxhash64")

    def test_auth_failure_fails_closed_and_keeps_existing_file(self):
        self.box.run("render", "--instance", "noxys", "--from-stdin", stdin=json.dumps(self.fields))
        before = self.box.settings().read_text()
        self.serve(status=401)
        rc, out, err = self.render()
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.box.settings().read_text(), before)
        self.assertNotIn(PASSWORD, out + err)
        self.assertNotIn(USER, out + err)

    def test_unreachable_server_fails_closed_without_credentials_in_stderr(self):
        self.server.shutdown()
        rc, out, err = self.render()
        self.assertNotEqual(rc, 0)
        self.assertFalse(self.box.settings().exists())
        self.assertNotIn(PASSWORD, out + err)
        self.assertNotIn(USER, out + err)

    def existing_then(self, preferred):
        self.box.run("render", "--instance", "noxys", "--from-stdin", stdin=json.dumps(self.fields))
        before = self.box.settings().read_text()
        self.serve(preferred)
        rc, out, err = self.render()
        return before, rc, out, err

    def test_structural_change_on_existing_file_is_code_4_without_write(self):
        for key, value in (("hashAlg", "sha1"), ("useDynamicIterationCount", True),
                           ("idDerivationVersion", 1), ("handleFilenameCaseSensitive", True),
                           ("pathNormalizationVersion", 1)):
            before, rc, out, err = self.existing_then({key: value})
            self.assertEqual(rc, 4, (key, err))
            self.assertIn(key, err)
            self.assertIn("reinitialised", err)
            self.assertEqual(self.box.settings().read_text(), before)

    def test_security_downgrades_are_code_4_and_never_written(self):
        self.box.base_set(encryptInternalMetadata=True)  # the model asks for it: the server cannot undo it
        for key, value in (("encrypt", False), ("usePathObfuscation", True),
                           ("encryptInternalMetadata", False), ("E2EEAlgorithm", "v1"),
                           ("E2EEAlgorithm", "none"), ("encrypt", "yes")):
            self.box.settings().parent.mkdir(parents=True, exist_ok=True)
            before, rc, out, err = self.existing_then({key: value, "hashAlg": "xxhash64"})
            self.assertEqual(rc, 4, (key, value, err))
            self.assertIn(key, err)
            self.assertEqual(self.box.settings().read_text(), before)
        # same refusal on a first render: nothing is written at all
        self.box.settings().unlink()
        self.serve({"encrypt": False})
        rc, _, err = self.render()
        self.assertEqual(rc, 4, err)
        self.assertFalse(self.box.settings().exists())

    def fields_with_obfuscation(self, value):
        base = [e for e in self.fields if e.get("label") != "path_obfuscation"]
        return base + [{"label": "path_obfuscation", "value": value}]

    def test_declared_path_obfuscation_matches_server_and_is_written(self):
        # 1Password (trusted) declares the vault obfuscated: the server must agree.
        self.fields = self.fields_with_obfuscation("true")
        self.serve({"usePathObfuscation": True})
        rc, _, err = self.render()
        self.assertEqual(rc, 0, err)
        self.assertIs(self.settings()["usePathObfuscation"], True)

    def test_declared_path_obfuscation_still_refuses_a_different_server_value(self):
        self.fields = self.fields_with_obfuscation("true")
        self.serve({"usePathObfuscation": False})
        rc, _, err = self.render()
        self.assertEqual(rc, 4, err)
        self.assertIn("usePathObfuscation", err)
        self.assertFalse(self.box.settings().exists())

    def test_declared_path_obfuscation_without_remote_tweaks_is_still_written(self):
        self.fields = self.fields_with_obfuscation("TRUE")
        rc, _, err = self.render("--no-remote-tweaks")
        self.assertEqual(rc, 0, err)
        self.assertIs(self.settings()["usePathObfuscation"], True)

    def test_invalid_path_obfuscation_value_is_a_usage_error(self):
        for value in ("yes", "1", "", 7):
            self.fields = self.fields_with_obfuscation(value)
            self.serve({})
            rc, _, err = self.render()
            self.assertEqual(rc, 2, (value, err))
            self.assertIn("path_obfuscation", err)
            self.assertFalse(self.box.settings().exists())

    def test_encryption_model_with_encrypt_true_and_server_encrypt_true_is_fine(self):
        self.serve({"encrypt": True, "encryptInternalMetadata": True, "E2EEAlgorithm": "v2",
                    "usePathObfuscation": False})
        self.box.base_set(encryptInternalMetadata=True)
        rc, _, err = self.render()
        self.assertEqual(rc, 0, err)
        s = self.settings()
        self.assertTrue(s["encrypt"])
        self.assertEqual(s["passphrase"], PASSPHRASE)

    def test_bad_types_or_values_are_code_4(self):
        for key, value in (("customChunkSize", "50"), ("customChunkSize", -1), ("customChunkSize", True),
                           ("minimumChunkSize", 10 ** 9), ("hashAlg", "../x"), ("hashAlg", 5),
                           ("chunkSplitterVersion", "v3; rm"), ("useDynamicIterationCount", "true"),
                           ("idDerivationVersion", 1.5), ("doNotUseFixedRevisionForChunks", 1)):
            self.serve({key: value})
            rc, _, err = self.render()
            self.assertEqual(rc, 4, (key, value, err))
            self.assertIn(key, err)
            self.assertFalse(self.box.settings().exists(), key)

    def test_first_render_may_set_structural_keys_and_same_values_are_fine(self):
        self.serve({"idDerivationVersion": 1, "hashAlg": "sha1"})
        rc, _, err = self.render()  # no existing file: nothing to protect
        self.assertEqual(rc, 0, err)
        rc, _, err = self.render()  # same values again
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.settings()["idDerivationVersion"], 1)

    def test_no_remote_tweaks_still_guards_an_existing_pre_d27_file(self):
        self.serve({})
        self.assertEqual(self.render()[0], 0)
        old = self.settings()
        old.pop("hashAlg")  # a file written before D27 lacks the structural keys
        self.box.settings().write_text(json.dumps(old))
        before = self.box.settings().read_text()
        rc, _, err = self.render("--no-remote-tweaks")
        self.assertEqual(rc, 4, err)
        self.assertIn("reinitialised", err)
        self.assertEqual(self.box.settings().read_text(), before)

    def test_env_proxy_never_sees_the_request(self):
        class Proxy(_Couch):
            requests = []
        Proxy.status, Proxy.body = 200, b"{}"
        srv = http.server.HTTPServer(("127.0.0.1", 0), Proxy)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.serve({"hashAlg": "xxhash64"})
        port = srv.server_address[1]
        rc, _, err = self.box.run(
            "render", "--instance", "noxys", "--from-stdin", stdin=json.dumps(self.fields), remote=True,
            http_proxy="http://127.0.0.1:%d" % port, HTTP_PROXY="http://127.0.0.1:%d" % port,
            no_proxy="", NO_PROXY="")
        self.assertEqual(rc, 0, err)
        self.assertEqual(Proxy.requests, [])
        self.assertTrue(self.handler.requests)

    def test_flag_skips_the_network_call(self):
        self.serve({"hashAlg": "sha1"})
        rc, _, err = self.render("--no-remote-tweaks")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.handler.requests, [])
        self.assertEqual(self.settings()["hashAlg"], "xxhash64")

    def test_from_op_also_adopts(self):
        self.serve({"hashAlg": "sha1"})
        self.box.opfile.write_text(json.dumps(self.fields))
        rc, _, err = self.box.run("render", "--instance", "noxys", "--from-op", remote=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.settings()["hashAlg"], "sha1")

    def test_redirect_is_not_followed(self):
        self.serve({"hashAlg": "sha1"}, status=302)
        rc, out, err = self.render()
        self.assertNotEqual(rc, 0)
        self.assertNotIn(PASSWORD, out + err)


if __name__ == "__main__":
    unittest.main()
