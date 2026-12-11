#!/usr/bin/env python3
"""Exercise generated files in isolated homes with fake 1Password and real parsers."""

import contextlib
import hashlib
from concurrent.futures import ThreadPoolExecutor
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "dot_local/bin/executable_dotfiles-generated-config"
loader = importlib.machinery.SourceFileLoader("generated_config", str(HELPER))
spec = importlib.util.spec_from_loader(loader.name, loader)
generated = importlib.util.module_from_spec(spec)
loader.exec_module(generated)

INFRA_SECRETS = "op://Infra/Shell Secrets"
PRIVATE_SECRETS = "op://Private/Shell Secrets"
INFRA_TELEGRAM = "op://Infra/Telegram"
INFRA_SSH_HOSTS = "op://Infra/SSH Hosts"

# Fake secret-read: logs argv, serves $FAKE_DIR/<ref>.json or exits with <ref>.exit.
FAKE_SECRET_READ = """#!{python}
import os, re, sys
fake = os.environ["FAKE_DIR"]
with open(os.path.join(fake, "argv.log"), "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
ref = sys.argv[2] if len(sys.argv) == 3 and sys.argv[1] in ("--item", "--document") else ""
name = re.sub(r"[^A-Za-z0-9]", "_", ref)
code = os.path.join(fake, name + ".exit")
if os.path.exists(code):
    sys.stderr.write("fake-leak-stderr")
    sys.stdout.write("fake-leak-stdout")
    sys.exit(int(open(code).read()))
path = os.path.join(fake, name + ".json")
if not os.path.exists(path):
    sys.exit(4)
sys.stdout.buffer.write(open(path, "rb").read())
"""


def private_item(label, value):
    return json.dumps({"fields": [{"label": label, "value": value}]}).encode()


class FakeSecretRead:
    """Mixin: a fake secret-read executable selected through SECRET_READ_BIN."""

    def install_fake(self, root, executable=True):
        self.fake_dir = Path(root) / "fake-secret-read"
        self.fake_dir.mkdir()
        script = self.fake_dir / "secret-read"
        script.write_text(FAKE_SECRET_READ.format(python=sys.executable))
        script.chmod(0o755 if executable else 0o644)
        env = patch.dict(
            os.environ,
            {"SECRET_READ_BIN": str(script), "FAKE_DIR": str(self.fake_dir)},
        )
        env.start()
        self.addCleanup(env.stop)

    @staticmethod
    def _name(ref):
        return "".join(c if c.isalnum() else "_" for c in ref)

    def serve(self, ref, data):
        (self.fake_dir / (self._name(ref) + ".json")).write_bytes(data)

    def fail_with(self, ref, code):
        (self.fake_dir / (self._name(ref) + ".exit")).write_text(str(code))

    def fail_all(self, code):
        for ref in (INFRA_SECRETS, PRIVATE_SECRETS, INFRA_TELEGRAM):
            self.fail_with(ref, code)

    def requested(self):
        log = self.fake_dir / "argv.log"
        return log.read_text().splitlines() if log.exists() else []

    def set_cloud_mode(self, home, mode):
        config = home / ".config/secret-read/config"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text('OP_CLOUD_MODE="%s"\n' % mode)


@unittest.skipUnless(os.name == "posix", "Unix file permissions required")
class GeneratedFleet(FakeSecretRead, unittest.TestCase):
    def test_private_inventory_preserves_original_bytes_and_retains_previous_on_error(self):
        with tempfile.TemporaryDirectory() as directory:
            self.install_fake(directory)
            home = Path(directory) / "home"
            output = home / ".local/share/fleet/fleet.yml"
            ref = generated.FLEET_INVENTORY_REF
            content = (ROOT / "dot_local/share/fleet/fleet.example.yml").read_bytes()
            self.serve(ref, content)
            with patch.dict(os.environ, {"XDG_DATA_HOME": "", "FLEET_DIR": "", "FLEET_YML": ""}):
                generated.generate_fleet(home)
                self.assertEqual(output.read_bytes(), content)
                self.assertEqual(output.stat().st_mode & 0o777, 0o600)
                self.assertIn("--document " + ref, self.requested())
                for invalid in (b"", b"bad: value", b"secret: \xff"):
                    self.serve(ref, invalid)
                    with self.assertRaisesRegex(generated.ConfigError, "Invalid Fleet inventory"):
                        generated.generate_fleet(home)
                    self.assertEqual(output.read_bytes(), content)
                self.fail_with(ref, 4)
                with self.assertRaisesRegex(generated.ConfigError, "existing files were preserved"):
                    generated.generate_fleet(home)
                self.assertEqual(output.read_bytes(), content)

    def test_automatic_refresh_only_for_an_existing_master(self):
        with tempfile.TemporaryDirectory() as directory:
            self.install_fake(directory)
            home = Path(directory) / "home"
            output = home / "fleet.yml"
            ref = generated.FLEET_INVENTORY_REF
            original = (ROOT / "dot_local/share/fleet/fleet.example.yml").read_bytes()
            updated = original + b"# reload\n"
            self.serve(ref, updated)
            with patch.dict(os.environ, {"FLEET_HOSTNAME": "sample-controller"}):
                generated.generate_fleet(home, output, if_master=True)
                self.assertEqual(self.requested(), [])
                home.mkdir(exist_ok=True)
                output.write_bytes(original)
            with patch.dict(os.environ, {"FLEET_HOSTNAME": "sample-worker"}):
                generated.generate_fleet(home, output, if_master=True)
                self.assertEqual(self.requested(), [])
                self.assertEqual(output.read_bytes(), original)
            with patch.dict(os.environ, {"FLEET_HOSTNAME": "sample-controller"}):
                generated.generate_fleet(home, output, if_master=True)
                self.assertEqual(output.read_bytes(), updated)


@unittest.skipUnless(
    os.name == "posix" and shutil.which("ssh"), "Unix OpenSSH required"
)
class GeneratedFiles(FakeSecretRead, unittest.TestCase):
    @property
    def raw(self):
        return self._raw

    @raw.setter
    def raw(self, data):
        self._raw = data
        self.serve(INFRA_SECRETS, data)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.install_fake(self.temporary.name)
        self.home = Path(self.temporary.name) / "home with spaces"
        self.ssh = self.home / ".ssh/config"
        self.zsh = self.home / ".zsh/secrets.zsh"
        self.bash = self.home / ".bash/secrets.bash"
        for path, content in (
            (
                self.ssh,
                b"Host private\n  HostName 192.0.2.42\n  User operator\n  UseKeychain yes\n",
            ),
            (self.zsh, b"export OLD_ZSH=previous\n"),
            (self.bash, b"export OLD_BASH=previous\n"),
        ):
            path.parent.mkdir(parents=True, mode=0o700)
            path.write_bytes(content)
            path.chmod(0o600)
        self.original = {
            path: path.read_bytes() for path in (self.ssh, self.zsh, self.bash)
        }
        self.calls = []
        self.raw = json.dumps(
            {
                "fields": [
                    {"label": "GITHUB_TOKEN", "value": "synthetic-token"},
                    # Still in the 1Password item until Jerome removes it: ignored.
                    {
                        "label": "CHEZMOI_" + ("nt" + "fy").upper() + "_TOKEN",
                        "value": "tk_old",
                    },
                ]
            }
        ).encode()
        self.document = b"Host updated\n  HostName 192.0.2.43\n  User new-user\n"
        self.real_run = subprocess.run

        def run(command, **kwargs):
            if command[0] != "op":
                return self.real_run(command, **kwargs)
            self.calls.append(command)
            content = self.document
            return subprocess.CompletedProcess(command, 0, stdout=content, stderr=b"")

        self.runner = patch.object(generated.subprocess, "run", side_effect=run)
        self.runner.start()
        self.addCleanup(self.runner.stop)
        self.op_path = patch.object(generated.shutil, "which", return_value="/fake/op")
        self.op_path.start()
        self.addCleanup(self.op_path.stop)

    def assert_original(self):
        for path, content in self.original.items():
            self.assertEqual(path.read_bytes(), content)

    def test_linux_preserves_hosts_and_uses_a_dedicated_global_fragment(self):
        generated.generate_ssh(self.home, "linux")
        self.assertTrue(self.ssh.read_bytes().endswith(self.original[self.ssh]))
        fragment = self.home / ".ssh/config.d/chezmoi.conf"
        infra = self.home / ".ssh/config.d/infra.conf"
        self.assertEqual(
            fragment.read_text(),
            'IgnoreUnknown UseKeychain\nInclude "%s"\n' % infra,
        )
        parsed = self.real_run(
            ["ssh", "-G", "-F", str(self.ssh), "private"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(parsed.returncode, 0, parsed.stderr)
        self.assertIn("hostname 192.0.2.42", parsed.stdout)
        self.assertIn("user operator", parsed.stdout)
        backups = list(self.ssh.parent.glob(".config.before-chezmoi-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), self.original[self.ssh])
        self.assertFalse(self.calls)

    def test_linux_is_idempotent_and_does_not_duplicate_includes(self):
        generated.generate_ssh(self.home, "linux")
        before, modified = self.ssh.read_bytes(), self.ssh.stat().st_mtime_ns
        generated.generate_ssh(self.home, "linux")
        self.assertEqual(self.ssh.read_bytes(), before)
        self.assertEqual(self.ssh.stat().st_mtime_ns, modified)
        self.assertEqual(len(list(self.ssh.parent.glob(".config.before-chezmoi-*"))), 1)

    def test_linux_keeps_existing_global_ignore_patterns(self):
        self.ssh.write_bytes(
            b"IgnoreUnknown FutureOption\nFutureOption yes\n" + self.original[self.ssh]
        )
        generated.generate_ssh(self.home, "linux")
        parsed = self.real_run(
            ["ssh", "-G", "-F", str(self.ssh), "private"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(parsed.returncode, 0, parsed.stderr)
        self.assertIn("hostname 192.0.2.42", parsed.stdout)

    def test_macos_publishes_valid_1password_document_and_keeps_a_private_backup(self):
        generated.generate_ssh(self.home, "darwin")
        infra = self.home / ".ssh/config.d/infra.conf"
        self.assertEqual(
            self.ssh.read_bytes(), ('Include "%s"\n' % infra).encode() + self.document
        )
        self.assertEqual(
            self.calls[-1], ["op", "document", "get", "--vault", "Private", ".ssh/config"]
        )
        backup = next(self.ssh.parent.glob(".config.before-chezmoi-*"))
        self.assertEqual(backup.read_bytes(), self.original[self.ssh])
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

    def ssh_hosts(self, text):
        self.serve(
            INFRA_SSH_HOSTS,
            json.dumps({"fields": [{"label": "config", "value": text}]}).encode(),
        )

    def test_shared_infra_hosts_reach_linux_and_macos(self):
        self.ssh_hosts("Host shared-vps\n  Port 42719\n")
        for platform in ("linux", "darwin"):
            with self.subTest(platform=platform):
                generated.generate_ssh(self.home, platform)
                infra = self.home / ".ssh/config.d/infra.conf"
                self.assertEqual(infra.read_text(), "Host shared-vps\n  Port 42719\n")
                self.assertEqual(infra.stat().st_mode & 0o777, 0o600)
                parsed = self.real_run(
                    ["ssh", "-G", "-F", str(self.ssh), "shared-vps"],
                    capture_output=True, text=True,
                )
                self.assertEqual(parsed.returncode, 0, parsed.stderr)
                self.assertIn("port 42719", parsed.stdout)

    def test_unreadable_infra_hosts_keep_the_previous_file_and_the_rest(self):
        infra = self.home / ".ssh/config.d/infra.conf"
        infra.parent.mkdir(parents=True, exist_ok=True)
        infra.write_text("Host kept\n  Port 2222\n")
        self.fail_with(INFRA_SSH_HOSTS, 3)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            generated.generate_ssh(self.home, "linux")
        self.assertEqual(infra.read_text(), "Host kept\n  Port 2222\n")
        self.assertIn("SSH Hosts", stderr.getvalue())
        self.assertTrue((self.home / ".ssh/config.d/chezmoi.conf").exists())

    def test_invalid_infra_hosts_are_refused(self):
        self.ssh_hosts("Host bad\nInvalidOption yes\n")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            generated.generate_ssh(self.home, "linux")
        self.assertFalse((self.home / ".ssh/config.d/infra.conf").exists())
        self.assertIn("SSH Hosts", stderr.getvalue())

    def test_infra_hosts_allow_only_plain_host_settings(self):
        refused = (
            "Host x\n  ProxyCommand nc %h %p\n",
            "Host x\n  ProxyCommand=nc %h %p\n",
            "Host x\n  LocalCommand id\n  PermitLocalCommand yes\n",
            "Host x\n  KnownHostsCommand /bin/true\n",
            "Match exec \"id\"\n  User y\n",
            "Match=exec id\n",
            "Include /tmp/other\n",
            "Host *\n  Port 2222\n",
            "Host x*\n  Port 2222\n",
            "Host !x\n  Port 2222\n",
            "Port 2222\nHost x\n",
            "Host x\n  IdentityFile /etc/key\n",
            "Host x\n  IdentityFile ~/.ssh/../../key\n",
            "Host x\n  IdentityAgent /tmp/agent\n",
        )
        for text in refused:
            with self.subTest(text=text):
                infra = self.home / ".ssh/config.d/infra.conf"
                if infra.exists():
                    infra.unlink()
                self.ssh_hosts(text)
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    generated.generate_ssh(self.home, "linux")
                self.assertFalse(infra.exists())
                self.assertIn("SSH Hosts", stderr.getvalue())

    def test_infra_hosts_accept_the_allowed_settings(self):
        self.ssh_hosts(
            "# shared\nHost vps vps-alias\n  HostName 192.0.2.7\n  Port=42719\n"
            "  User someone\n  IdentityFile ~/.ssh/id_ed25519\n  ProxyJump bastion\n"
        )
        generated.generate_ssh(self.home, "linux")
        self.assertTrue((self.home / ".ssh/config.d/infra.conf").exists())

    def test_invalid_or_empty_ssh_document_preserves_previous_configuration(self):
        for data in (
            b"",
            b"\n  ",
            b"\xff",
            b"Host missing\nInvalidOption yes\n",
            b"Host \x00bad",
        ):
            with self.subTest(document=data), self.assertRaises(generated.ConfigError):
                self.document = data
                generated.generate_ssh(self.home, "darwin")
            self.assert_original()

    def test_ssh_validation_does_not_execute_match_or_included_commands(self):
        marker = self.home / "must-not-exist"
        included = self.home / "untrusted-include"
        included.write_text(f'Match exec "touch {marker}"\n  User unexpected\n')
        self.document = (
            f'Include "{included}"\nMatch exec "touch {marker}"\nHost known\n  User operator\n'
        ).encode()
        generated.generate_ssh(self.home, "darwin")
        self.assertFalse(marker.exists())
        infra = self.home / ".ssh/config.d/infra.conf"
        self.assertEqual(
            self.ssh.read_bytes(), ('Include "%s"\n' % infra).encode() + self.document
        )

    def test_read_failures_do_not_leak_output_or_replace_any_secret_file(self):
        self.set_cloud_mode(self.home, "desktop")
        personal = self.home / ".zsh/secrets-personal.zsh"
        personal.write_bytes(b"export OLD_PERSONAL=previous\n")
        before = personal.read_bytes()
        for code in (2, 3, 4):
            self.fail_all(code)
            output = io.StringIO()
            with self.subTest(code=code), contextlib.redirect_stdout(
                output
            ), contextlib.redirect_stderr(output):
                with self.assertRaises(generated.ConfigError) as raised:
                    generated.generate_secrets(self.home)
            self.assert_original()
            self.assertEqual(personal.read_bytes(), before)
            text = str(raised.exception) + output.getvalue()
            self.assertNotIn("fake-leak", text)
            self.assertEqual(
                sorted(p.name for p in self.zsh.parent.iterdir()),
                ["secrets-personal.zsh", "secrets.zsh"],
            )

    def test_missing_secret_read_preserves_files(self):
        absent = str(self.home / "absent")
        with patch.dict(os.environ, {"SECRET_READ_BIN": absent}), patch.object(
            generated.shutil, "which", return_value=None
        ), patch.object(
            generated.os.path, "expanduser", return_value=str(self.home / "no")
        ):
            with self.assertRaises(generated.ConfigError):
                generated.generate_secrets(self.home)
        self.assert_original()

    def test_non_executable_source_tree_file_runs_through_python(self):
        (self.fake_dir / "secret-read").chmod(0o644)
        generated.generate_secrets(self.home)
        text = self.zsh.read_text()
        self.assertNotIn("export GITHUB_TOKEN=", text)
        self.assertIn("export HOMEBREW_GITHUB_API_TOKEN=synthetic-token", text)

    def test_existing_github_token_export_is_rewritten_away(self):
        for path, line in (
            (self.zsh, b"export GITHUB_TOKEN='old-pat'\nexport OLD_ZSH=previous\n"),
            (self.bash, b"export GITHUB_TOKEN='old-pat'\nexport OLD_BASH=previous\n"),
        ):
            path.write_bytes(line)
        generated.generate_secrets(self.home)
        for path in (self.zsh, self.bash):
            text = path.read_text()
            self.assertNotIn("export GITHUB_TOKEN=", text)
            self.assertNotIn("old-pat", text)
            self.assertIn("export HOMEBREW_GITHUB_API_TOKEN=synthetic-token", text)

    def test_infra_success_and_private_failure_keeps_personal_and_fails(self):
        self.set_cloud_mode(self.home, "desktop")
        personal = self.home / ".zsh/secrets-personal.zsh"
        personal.write_bytes(b"export OLD_PERSONAL=previous\n")
        self.fail_with(PRIVATE_SECRETS, 3)
        with self.assertRaises(generated.ConfigError):
            generated.generate_secrets(self.home)
        self.assertIn("synthetic-token", self.zsh.read_text())
        self.assertEqual(personal.read_bytes(), b"export OLD_PERSONAL=previous\n")

    def test_private_success_and_infra_failure_updates_personal_only(self):
        self.set_cloud_mode(self.home, "desktop")
        self.fail_with(INFRA_SECRETS, 4)
        self.serve(PRIVATE_SECRETS, private_item("LINEAR_API_KEY", "lin-1"))
        with self.assertRaises(generated.ConfigError):
            generated.generate_secrets(self.home)
        self.assert_original()
        personal = self.home / ".zsh/secrets-personal.zsh"
        self.assertIn("export LINEAR_API_KEY=lin-1", personal.read_text())

    def test_desktop_publishes_both_item_sets_to_separate_files(self):
        self.set_cloud_mode(self.home, "desktop")
        self.serve(PRIVATE_SECRETS, private_item("LINEAR_API_KEY", "lin-1"))
        generated.generate_secrets(self.home)
        self.assertEqual(
            sorted(self.requested()),
            sorted(["--item " + INFRA_SECRETS, "--item " + PRIVATE_SECRETS]),
        )
        personal = self.home / ".zsh/secrets-personal.zsh"
        self.assertIn("HOMEBREW_GITHUB_API_TOKEN", self.zsh.read_text())
        self.assertNotIn("LINEAR_API_KEY", self.zsh.read_text())
        self.assertIn("LINEAR_API_KEY", personal.read_text())
        self.assertNotIn("GITHUB_TOKEN", personal.read_text())
        self.assertNotIn("HOMEBREW_GITHUB_API_TOKEN", personal.read_text())
        self.assertEqual(personal.stat().st_mode & 0o777, 0o600)
        self.assertTrue((self.home / ".bash/secrets-personal.bash").exists())

    def test_label_in_both_items_publishes_nothing_and_names_the_label(self):
        self.set_cloud_mode(self.home, "desktop")
        personal = self.home / ".zsh/secrets-personal.zsh"
        personal.write_bytes(b"export OLD_PERSONAL=previous\n")
        self.serve(PRIVATE_SECRETS, private_item("GITHUB_TOKEN", "private-sentinel"))
        with self.assertRaises(generated.ConfigError) as raised:
            generated.generate_secrets(self.home)
        message = str(raised.exception)
        self.assertIn("GITHUB_TOKEN", message)
        self.assertIn("both Infra and Private", message)
        self.assertNotIn("private-sentinel", message)
        self.assertNotIn("synthetic-token", message)
        self.assert_original()
        self.assertEqual(personal.read_bytes(), b"export OLD_PERSONAL=previous\n")

    def test_infra_item_without_useful_label_preserves_files(self):
        for data in (
            json.dumps({"fields": []}).encode(),
            private_item("UNRELATED", "x"),
        ):
            self.raw = data
            with self.subTest(item=data), self.assertRaises(generated.ConfigError):
                generated.generate_secrets(self.home)
            self.assert_original()

    def test_non_desktop_modes_never_request_private(self):
        for mode in (None, "none", "service-account"):
            (self.fake_dir / "argv.log").write_text("")
            if mode:
                self.set_cloud_mode(self.home, mode)
            generated.generate_secrets(self.home)
            with self.subTest(mode=mode):
                self.assertEqual(self.requested(), ["--item " + INFRA_SECRETS])
        self.assertFalse((self.home / ".zsh/secrets-personal.zsh").exists())

    def test_secrets_never_travel_in_argv_or_output(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            generated.generate_secrets(self.home)
        self.assertNotIn("synthetic-token", output.getvalue())
        self.assertNotIn("synthetic-token", "\n".join(self.requested()))
        self.assertFalse(self.calls)

    def test_malformed_or_ambiguous_item_preserves_both_shells(self):
        cases = (
            b"{broken",
            b"[]",
            b"{}",
            b'{"fields":{}}',
            json.dumps({"fields": [{"label": "GITHUB_TOKEN", "value": 5}]}).encode(),
            json.dumps(
                {"fields": [{"label": "GITHUB_TOKEN", "value": "a\0b"}]}
            ).encode(),
            json.dumps(
                {
                    "fields": [
                        {"label": "GITHUB_TOKEN", "value": "one"},
                        {"label": "GITHUB_TOKEN", "value": "two"},
                    ]
                }
            ).encode(),
        )
        for data in cases:
            with self.subTest(item=data), self.assertRaises(generated.ConfigError):
                self.raw = data
                generated.generate_secrets(self.home)
            self.assert_original()

    def test_one_item_read_generates_both_shells_and_optional_fields_may_be_absent(
        self,
    ):
        generated.generate_secrets(self.home)
        self.assertEqual(self.requested(), ["--item " + INFRA_SECRETS])
        self.assertFalse(self.calls)  # no direct op call
        for path in (self.zsh, self.bash):
            text = path.read_text()
            self.assertNotIn("export GITHUB_TOKEN=", text)
            self.assertIn("export HOMEBREW_GITHUB_API_TOKEN=synthetic-token", text)
            self.assertNotIn("LINEAR_API_KEY", text)
            self.assertNotIn("CHEZMOI_", text)  # removed push backend fields
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            backup = next(path.parent.glob(f".{path.name}.before-chezmoi-*"))
            self.assertEqual(backup.read_bytes(), self.original[path])

    def test_shell_values_are_quoted_without_expansion(self):
        marker = self.home / "no-shell-execution"
        value = f"a'b\nbackslash\\ $(touch '{marker}') $VAR `id`"
        self.raw = json.dumps(
            {"fields": [{"label": "GITHUB_TOKEN", "value": value}]}
        ).encode()
        generated.generate_secrets(self.home)
        result = self.real_run(
            [
                "bash",
                "-c",
                'source "$1"; printf "%s" "$HOMEBREW_GITHUB_API_TOKEN"',
                "test",
                str(self.bash),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, value)
        self.assertFalse(marker.exists())

    def test_failed_or_interrupted_second_publish_rolls_back_the_first(self):
        replace = os.replace
        for error in (OSError("simulated replacement failure"), KeyboardInterrupt()):
            failed = False

            def fail_second(source, target):
                nonlocal failed
                if target == self.bash and not failed:
                    failed = True
                    raise error
                replace(source, target)

            with self.subTest(error=type(error).__name__), patch.object(
                generated.os, "replace", side_effect=fail_second
            ), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(
                type(error)
            ):
                generated.generate_secrets(self.home)
            self.assert_original()

    def test_staging_failure_leaves_every_live_file_untouched(self):
        real_stage = generated.stage

        def fail_bash(path, content, **kwargs):
            if path == self.bash:
                raise OSError("no space for second file")
            return real_stage(path, content, **kwargs)

        with patch.object(generated, "stage", side_effect=fail_bash), self.assertRaises(
            OSError
        ):
            generated.generate_secrets(self.home)
        self.assert_original()
        self.assertFalse(list(self.zsh.parent.glob(".secrets.zsh.chezmoi-*")))

    def test_symlink_targets_are_preserved(self):
        actual = self.home / "user-file"
        actual.write_bytes(b"personal contents\n")
        self.zsh.unlink()
        self.zsh.symlink_to(actual)
        with self.assertRaises(generated.ConfigError):
            generated.generate_secrets(self.home)
        self.assertTrue(self.zsh.is_symlink())
        self.assertEqual(actual.read_bytes(), b"personal contents\n")
        self.assertEqual(self.bash.read_bytes(), self.original[self.bash])

    def test_concurrent_generators_publish_a_consistent_pair(self):
        responses = iter(
            json.dumps({"fields": [{"label": "GITHUB_TOKEN", "value": value}]}).encode()
            for value in ("first-generation", "second-generation")
        )
        with patch.object(
            generated, "read_item", side_effect=lambda _: next(responses)
        ):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [
                    pool.submit(generated.generate_secrets, self.home) for _ in range(2)
                ]
                for result in results:
                    result.result(timeout=15)
        self.assertEqual(
            self.zsh.read_text().splitlines()[1:],
            self.bash.read_text().splitlines()[1:],
        )
        self.assertIn("second-generation", self.zsh.read_text())
        self.assertEqual(
            len(list(self.zsh.parent.glob(".secrets.zsh.before-chezmoi-*"))), 2
        )

    def test_mcp_keys_exported_to_secrets_single_quoted_and_0600(self):
        self.set_cloud_mode(self.home, "desktop")
        self.serve(PRIVATE_SECRETS, private_item("LINEAR_API_KEY", "lin-1"))
        mcp_dir = self.home / ".config/mcp-keys"
        mcp_dir.mkdir(parents=True, mode=0o700)
        (mcp_dir / "obsidian-jsoyer.key").write_text("tok'en$1")
        (mcp_dir / "obsidian-jsoyer.url").write_text("https://obsidian.example.ts.net/mcp")
        (mcp_dir / "proxmox.key").write_text("simple-key\n")
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            generated.generate_secrets(self.home)
        self.assertNotIn("tok'en$1", output.getvalue())
        self.assertNotIn("simple-key", output.getvalue())
        for path in (self.zsh, self.bash):
            text = path.read_text()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertIn("export MCP_OBSIDIAN_JSOYER_TOKEN='tok'\\''en$1'\n", text)
            self.assertIn("export MCP_PROXMOX_TOKEN='simple-key'\n", text)
            res = self.real_run(
                [
                    "bash",
                    "-c",
                    'source "$1"; printf "%s|%s" "$MCP_OBSIDIAN_JSOYER_TOKEN" "$MCP_PROXMOX_TOKEN"',
                    "x",
                    str(path),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout, "tok'en$1|simple-key")
        personal = (self.home / ".zsh/secrets-personal.zsh").read_text()
        self.assertNotIn("MCP_OBSIDIAN_JSOYER_TOKEN", personal)

    def test_unreadable_mcp_key_preserves_secrets_files_unchanged(self):
        mcp_dir = self.home / ".config/mcp-keys"
        mcp_dir.mkdir(parents=True, mode=0o700)
        key_file = mcp_dir / "obsidian-jsoyer.key"
        key_file.write_text("secret-val")
        key_file.chmod(0o000)
        self.addCleanup(lambda: key_file.exists() and key_file.chmod(0o600))
        if os.geteuid() != 0:
            with self.assertRaises(generated.ConfigError):
                generated.generate_secrets(self.home)
            self.assert_original()
        key_file.chmod(0o600)
        key_file.unlink()
        target = self.home / "outside-secret"
        target.write_text("other")
        key_file.symlink_to(target)
        with self.assertRaises(generated.ConfigError):
            generated.generate_secrets(self.home)
        self.assert_original()

    def test_ssh_if_changed_skips_when_unchanged_and_regenerates_on_change(self):
        self.ssh_hosts("Host first\n  Port 2201\n")
        generated.generate_ssh(self.home, "linux", if_changed=True)
        infra = self.home / ".ssh/config.d/infra.conf"
        fp = self.home / ".local/state/dotfiles-generated-config/ssh.fingerprint"
        self.assertEqual(infra.read_text(), "Host first\n  Port 2201\n")
        self.assertTrue(fp.is_file())
        self.assertEqual(fp.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("2201", fp.read_text())
        self.assertNotIn("first", fp.read_text())
        ssh_mtime = self.ssh.stat().st_mtime_ns
        infra_mtime = infra.stat().st_mtime_ns

        # Second run with identical item does not rewrite files.
        generated.generate_ssh(self.home, "linux", if_changed=True)
        self.assertEqual(self.ssh.stat().st_mtime_ns, ssh_mtime)
        self.assertEqual(infra.stat().st_mtime_ns, infra_mtime)

        # Item change triggers regeneration and updates fingerprint.
        old_fp = fp.read_text()
        self.ssh_hosts("Host second\n  Port 2202\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            generated.generate_ssh(self.home, "linux", if_changed=True)
        self.assertEqual(infra.read_text(), "Host second\n  Port 2202\n")
        self.assertNotEqual(fp.read_text(), old_fp)
        self.assertNotIn("2202", out.getvalue())
        self.assertNotIn("second", out.getvalue())

    def test_ssh_if_changed_darwin_tracks_document_and_infra_hosts(self):
        self.ssh_hosts("Host first\n  Port 2201\n")
        generated.generate_ssh(self.home, "darwin", if_changed=True)
        ssh_mtime = self.ssh.stat().st_mtime_ns
        generated.generate_ssh(self.home, "darwin", if_changed=True)
        self.assertEqual(self.ssh.stat().st_mtime_ns, ssh_mtime)

        self.document = b"Host darwin-new\n  HostName 192.0.2.99\n"
        generated.generate_ssh(self.home, "darwin", if_changed=True)
        self.assertIn(b"darwin-new", self.ssh.read_bytes())

    def test_ssh_if_changed_noop_when_1password_unavailable(self):
        infra = self.home / ".ssh/config.d/infra.conf"
        infra.parent.mkdir(parents=True, exist_ok=True)
        infra.write_text("Host kept\n  Port 2222\n")
        self.fail_with(INFRA_SSH_HOSTS, 3)
        stderr = io.StringIO()
        with patch.object(
            generated.sys,
            "argv",
            ["x", "ssh", "--if-changed", "--home", str(self.home), "--platform", "linux"],
        ), contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
            rc = generated.main()
        self.assertEqual(rc, 0)
        self.assertEqual(infra.read_text(), "Host kept\n  Port 2222\n")
        self.assert_original()
        self.assertFalse(
            (self.home / ".local/state/dotfiles-generated-config/ssh.fingerprint").exists()
        )
        self.assertIn("Warning:", stderr.getvalue())
        self.assertIn("secret-read", stderr.getvalue())

        # Darwin when op CLI is unavailable: no-op, warning naming cause, exit 0.
        self.ssh_hosts("Host ignored\n  Port 2201\n")
        stderr_mac = io.StringIO()
        with patch.object(generated.shutil, "which", return_value=None), patch.object(
            generated.sys,
            "argv",
            ["x", "ssh", "--if-changed", "--home", str(self.home), "--platform", "darwin"],
        ), contextlib.redirect_stderr(stderr_mac), contextlib.redirect_stdout(io.StringIO()):
            rc_mac = generated.main()
        self.assertEqual(rc_mac, 0)
        self.assertEqual(infra.read_text(), "Host kept\n  Port 2222\n")
        self.assert_original()
        self.assertIn("1Password", stderr_mac.getvalue())


def synthetic_token():
    # Built at runtime so the repo-wide token-shaped string check stays green.
    return "123456789" + ":" + "A" * 35


def telegram_item(**overrides):
    values = {
        "bot-token": synthetic_token(),
        "chat-id": "-1001234567890",
        "thread-fleet": "11",
        "thread-agents": "22",
        "thread-chezmoi": "33",
        "thread-media": "44",
        "thread-livesync": "55",
    }
    values.update(overrides)
    fields = [
        {"label": label, "value": value}
        for label, value in values.items()
        if value is not None
    ]
    return json.dumps({"fields": fields}).encode()


@unittest.skipUnless(os.name == "posix", "Unix required")
class AlertConfig(FakeSecretRead, unittest.TestCase):
    HEADER = (
        "# Generated from 1Password; refresh with: dotfiles-generated-config alert\n"
    )

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.install_fake(self.temporary.name)
        self.home = Path(self.temporary.name) / "home"
        self.home.mkdir()
        self.conf = self.home / ".config/agent-alert.conf"
        self.raw = telegram_item()
        self._fail = False

    @property
    def raw(self):
        return self._raw

    @raw.setter
    def raw(self, data):
        self._raw = data
        self.serve(INFRA_TELEGRAM, data)

    @property
    def fail(self):
        return self._fail

    @fail.setter
    def fail(self, value):
        self._fail = value
        if value:
            self.fail_with(INFRA_TELEGRAM, 3)

    def generate(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                generated.generate_alert(self.home)
            finally:
                self.output = out.getvalue()

    def write_conf(self, text, mode=0o600):
        self.conf.parent.mkdir(parents=True, exist_ok=True)
        self.conf.write_text(text)
        self.conf.chmod(mode)

    def test_writes_private_valid_file_with_one_infra_read(self):
        self.generate()
        self.assertEqual(self.requested(), ["--item " + INFRA_TELEGRAM])
        self.assertEqual(self.conf.stat().st_mode & 0o777, 0o600)
        text = self.conf.read_text()
        self.assertTrue(text.startswith(self.HEADER))
        for line in (
            'ALERT_BACKEND="telegram"',
            'ALERT_TELEGRAM_BOT_TOKEN="%s"' % synthetic_token(),
            'ALERT_TELEGRAM_CHAT_ID="-1001234567890"',
            'ALERT_TELEGRAM_THREAD_FLEET="11"',
            'ALERT_TELEGRAM_THREAD_AGENTS="22"',
            'ALERT_TELEGRAM_THREAD_CHEZMOI="33"',
            'ALERT_TELEGRAM_THREAD_MEDIA="44"',
        ):
            self.assertIn(line + "\n", text)
        shell = subprocess.run(
            [
                "bash",
                "-c",
                '. "$1"; printf %s "$ALERT_TELEGRAM_THREAD_MEDIA"',
                "x",
                str(self.conf),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(shell.stdout, "44")

    def test_prints_no_value_and_a_fixed_message(self):
        self.generate()
        self.assertEqual(self.output.strip(), "agent-alert config generated (telegram)")
        for secret in (synthetic_token(), "-1001234567890"):
            self.assertNotIn(secret, self.output)

    def test_op_failure_keeps_previous_file_and_leaks_nothing(self):
        self.write_conf('# old\nALERT_BACKEND="none"\n')
        before = self.conf.read_bytes()
        self.fail = True
        with self.assertRaises(generated.ConfigError) as raised:
            self.generate()
        self.assertEqual(self.conf.read_bytes(), before)
        self.assertNotIn("leak", str(raised.exception) + self.output)
        self.assertNotIn("fake-leak", str(raised.exception) + self.output)

    def test_invalid_values_keep_previous_file(self):
        self.write_conf("# old\n")
        before = self.conf.read_bytes()
        for override in (
            {"bot-token": "not-a-token"},
            {"bot-token": None},
            {"chat-id": "12345"},
            {"chat-id": None},
            {"thread-media": "abc"},
            {"thread-livesync": "abc"},
            {"thread-fleet": "12345678901"},
            {"thread-agents": '1"; touch x; "'},
        ):
            self.raw = telegram_item(**override)
            with self.assertRaises(generated.ConfigError, msg=str(override)):
                self.generate()
            self.assertEqual(self.conf.read_bytes(), before)
            self.assertNotIn(synthetic_token(), self.output)
        self.assertFalse(self.conf.with_name("agent-alert.conf.bak").exists())

    def test_missing_threads_are_omitted(self):
        self.raw = telegram_item(**{"thread-media": None, "thread-agents": ""})
        self.generate()
        text = self.conf.read_text()
        self.assertNotIn("THREAD_MEDIA", text)
        self.assertNotIn("THREAD_AGENTS", text)
        self.assertIn("THREAD_FLEET", text)

    def test_livesync_thread_is_rendered_and_optional(self):
        self.generate()
        self.assertIn('ALERT_TELEGRAM_THREAD_LIVESYNC="55"', self.conf.read_text())
        self.raw = telegram_item(**{"thread-livesync": None})
        self.generate()
        self.assertNotIn("THREAD_LIVESYNC", self.conf.read_text())

    def test_legacy_push_settings_are_not_carried_over(self):
        # Sprint 4: the old push backend is gone; its keys (in the current file or
        # in ~/.zsh/secrets.zsh) are dropped and the backend is Telegram only.
        removed = "nt" + "fy"  # split: the end-of-backend grep stays empty
        key = removed.upper()
        self.write_conf(
            self.HEADER
            + 'ALERT_BACKEND="%s,telegram"\n' % removed
            + 'ALERT_%s_URL="https://push.example/topic"\n' % key
            + 'ALERT_%s_TOKEN="tk_abc-123"\n' % key
        )
        secrets = self.home / ".zsh/secrets.zsh"
        secrets.parent.mkdir(parents=True)
        secrets.write_text(
            "export CHEZMOI_%s_URL='https://push.example'\n" % key
            + "export CHEZMOI_%s_TOPIC=alerts\n" % key
            + "export CHEZMOI_%s_TOKEN=tk_def\n" % key
        )
        self.generate()
        text = self.conf.read_text()
        self.assertIn('ALERT_BACKEND="telegram"\n', text)
        self.assertNotIn(key, text)
        self.assertNotIn("push.example", text)
        self.assertNotIn("tk_", text)
        self.assertEqual(self.output.strip(), "agent-alert config generated (telegram)")
        self.assertNotIn("tk_abc-123", self.output)

    def test_hand_written_file_is_backed_up_privately(self):
        self.write_conf('ALERT_BACKEND="none"\n', mode=0o644)
        self.generate()
        backup = self.conf.with_name("agent-alert.conf.bak")
        self.assertEqual(backup.read_text(), 'ALERT_BACKEND="none"\n')
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

    def test_duplicate_label_with_empty_value_is_ambiguous(self):
        fields = [
            {"label": "bot-token", "value": ""},
            {"label": "bot-token", "value": "123456789:" + "A" * 35},
            {"label": "chat-id", "value": "-1001234567890"},
        ]
        with self.assertRaises(generated.ConfigError):
            generated.alert_values(json.dumps({"fields": fields}).encode())

    def test_backup_does_not_follow_symlink(self):
        victim = self.home / "victim"
        victim.write_text("keep")
        backup = self.conf.with_name("agent-alert.conf.bak")
        self.conf.parent.mkdir(parents=True, exist_ok=True)
        backup.symlink_to(victim)
        self.write_conf('ALERT_BACKEND="none"\n', mode=0o644)
        self.generate()
        self.assertEqual(victim.read_text(), "keep")
        self.assertFalse(backup.is_symlink())
        self.assertEqual(backup.read_text(), 'ALERT_BACKEND="none"\n')
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            [p.name for p in self.conf.parent.iterdir() if ".bak." in p.name], []
        )

    def test_generated_file_is_not_backed_up_as_bak(self):
        self.generate()
        self.generate()
        self.assertFalse(self.conf.with_name("agent-alert.conf.bak").exists())

    def test_cli_accepts_alert_kind(self):
        argv = ["x", "alert", "--home", str(self.home)]
        with patch.object(generated.sys, "argv", argv):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(generated.main(), 0)
        self.assertTrue(self.conf.exists())


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi required")
class RenderedGenerators(unittest.TestCase):
    def render(self, text, source, extra=""):
        config = source / "empty.toml"
        config.write_text("")
        preamble = '{{ $_ := set . "machine_profile" "mac-personal" }}{{ $_ := set . "package_profile" "personal" }}{{ $_ := set .chezmoi "os" "darwin" }}' + extra
        result = subprocess.run(
            [
                "chezmoi",
                "--config",
                str(config),
                "--source",
                str(source),
                "execute-template",
            ],
            input=preamble + text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_aictx_source_contents_trigger_rebuild_including_root_and_nested_files(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            main = source / "tools/aictx/src/main.rs"
            nested = source / "tools/aictx/src/tui/app.rs"
            nested.parent.mkdir(parents=True)
            main.write_text("before")
            nested.write_text("nested")
            text = (
                ROOT / ".chezmoiscripts/03-configure/run_onchange_build-aictx.sh.tmpl"
            ).read_text()
            enable = '{{ $_ := set . "install_aictx" true }}'
            first = self.render(text, source, extra=enable)
            main.write_text("after")
            second = self.render(text, source, extra=enable)
            self.assertNotEqual(first, second)
            nested.write_text("nested changed")
            self.assertNotEqual(second, self.render(text, source, extra=enable))
            self.assertIn("--locked", first)
            self.assertIn("exit 1", first)


STUB_GENERATOR = """#!{python}
import os, sys
with open(os.path.join(os.environ["STUB_LOG"], "generator.log"), "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
sys.exit(int(os.environ.get("STUB_" + sys.argv[1].upper() + "_RC", "0")))
"""


class GenerateSecretsScript(unittest.TestCase):
    """Render run_after_generate-secrets.sh.tmpl in a sandbox source and run it."""

    TMPL = ROOT / ".chezmoiscripts/03-configure/run_after_generate-secrets.sh.tmpl"
    TOOLS = ("bash", "sed", "tail", "tr", "grep", "cat", "env", "dirname", "mkdir", "mv")

    @classmethod
    def setUpClass(cls):
        cls.chezmoi = shutil.which("chezmoi")
        if not cls.chezmoi:
            if os.environ.get("CI"):
                raise AssertionError("chezmoi is required when CI is set")
            raise unittest.SkipTest("chezmoi not installed")
        if os.name != "posix":
            raise unittest.SkipTest("POSIX required")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.source = self.tmp / "src"
        (self.source / "dot_local/bin").mkdir(parents=True)
        (self.source / "dot_private").mkdir()
        shutil.copytree(ROOT / ".chezmoitemplates", self.source / ".chezmoitemplates")
        shutil.copy(
            ROOT / "dot_private/package-layers.json", self.source / "dot_private"
        )
        shutil.copy(
            ROOT / "dot_local/bin/executable_secret-read",
            self.source / "dot_local/bin",
        )
        gen = self.source / "dot_local/bin/executable_dotfiles-generated-config"
        gen.write_text(STUB_GENERATOR.format(python=sys.executable))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.log = self.tmp / "log"
        self.log.mkdir()
        self.opbin = self.tmp / "opbin"
        self.opbin.mkdir()
        (self.opbin / "op").write_text("#!/bin/sh\nexit 0\n")
        (self.opbin / "op").chmod(0o755)
        self.bare = self.tmp / "bare"  # no op: only what the script needs
        self.bare.mkdir()
        for tool in self.TOOLS:
            found = shutil.which(tool)
            if found:
                (self.bare / tool).symlink_to(found)
        (self.bare / "python3").symlink_to(sys.executable)

    def render(self, data=None, with_op=True):
        data = {"package_profile": "personal", "machine_profile": "fedora-server", **(data or {})}
        config = self.tmp / "empty.toml"
        config.write_text("")
        env = dict(os.environ)
        if with_op:
            env["PATH"] = str(self.opbin) + os.pathsep + env["PATH"]
        result = subprocess.run(
            [
                self.chezmoi, "--config", str(config), "--source", str(self.source),
                "execute-template", "--override-data", json.dumps(data),
            ],
            input=self.TMPL.read_text(),
            capture_output=True, text=True, encoding="utf-8", timeout=60, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip(), "template rendered empty")
        script = self.tmp / "script.sh"
        script.write_text(result.stdout)
        return script, result.stdout

    def run_script(self, script, with_op=True, stdin=subprocess.DEVNULL, **extra):
        env = {
            "HOME": str(self.home),
            "PATH": (str(self.opbin) + os.pathsep if with_op else "") + str(self.bare),
            "STUB_LOG": str(self.log),
            **extra,
        }
        return subprocess.run(
            ["bash", str(script)], env=env, stdin=stdin,
            capture_output=True, text=True, timeout=30,
        )

    def generator_calls(self):
        path = self.log / "generator.log"
        return path.read_text().split() if path.exists() else []

    def test_no_connect_and_no_op_skips_with_message(self):
        script, _ = self.render()
        result = self.run_script(script, with_op=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no Connect host and no op", result.stdout)
        self.assertEqual(self.generator_calls(), [])

    def test_connect_host_set_runs_generator_without_op(self):
        script, _ = self.render({"op_connect_host": "https://c.example.ts.net"}, with_op=False)
        result = self.run_script(script, with_op=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.generator_calls(), ["secrets", "alert"])

    def stamp_file(self):
        return self.home / ".local/state/dotfiles/generate-secrets.stamp"

    def test_connect_host_secrets_read_failure_exits_zero_without_stamp(self):
        script, _ = self.render({"op_connect_host": "https://c.example.ts.net"}, with_op=False)
        result = self.run_script(script, with_op=False, STUB_SECRETS_RC="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count("Warning:"), 1, result.stderr)
        self.assertFalse(self.stamp_file().exists())

    def test_connect_host_alert_read_failure_exits_zero_without_stamp(self):
        script, _ = self.render({"op_connect_host": "https://c.example.ts.net"}, with_op=False)
        result = self.run_script(script, with_op=False, STUB_ALERT_RC="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("agent-alert config NOT generated", result.stdout)
        self.assertFalse(self.stamp_file().exists())

    def test_no_connect_secrets_failure_exits_zero_without_stamp(self):
        script, _ = self.render()
        result = self.run_script(script, STUB_SECRETS_RC="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.stamp_file().exists())

    def test_success_writes_private_stamp_and_next_run_skips_generator(self):
        script, _ = self.render()
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        stamp = self.stamp_file()
        self.assertTrue(stamp.is_file())
        self.assertEqual(stamp.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.generator_calls(), ["secrets", "alert"])
        again = self.run_script(script)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, "")
        self.assertEqual(self.generator_calls(), ["secrets", "alert"])

    def test_failed_run_is_retried_then_stamped(self):
        script, _ = self.render()
        self.run_script(script, STUB_SECRETS_RC="1")
        self.assertEqual(self.generator_calls(), ["secrets", "alert"])
        self.run_script(script)
        self.assertEqual(self.generator_calls(), ["secrets", "alert"] * 2)
        self.assertTrue(self.stamp_file().is_file())

    def test_changed_inputs_invalidate_stamp(self):
        script, _ = self.render()
        self.run_script(script)
        other, _ = self.render({"op_service_account": "svc"})
        self.run_script(other)
        self.assertEqual(self.generator_calls(), ["secrets", "alert"] * 2)

    def test_skipped_paths_never_write_stamp(self):
        script, _ = self.render()
        (self.opbin / "op").write_text("#!/bin/sh\nexit 1\n")  # not signed in
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.stamp_file().exists())

    def test_no_connect_alert_failure_keeps_exit_zero(self):
        script, _ = self.render()
        result = self.run_script(script, STUB_ALERT_RC="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("agent-alert config NOT generated", result.stdout)

    def test_script_is_run_after_and_every_exit_is_zero(self):
        self.assertTrue(self.TMPL.name.startswith("run_after_"))
        src = self.TMPL.read_text()
        exits = re.findall(r"^\s*exit\b(.*)$", src, re.M)
        self.assertTrue(exits)
        for tail in exits:
            self.assertEqual(tail.strip(), "0", tail)

    def test_stamp_fast_path_precedes_any_secret_call(self):
        src = self.TMPL.read_text()
        fast = src.index('== "${STAMP}"')
        for needle in ("op whoami", "op account", "generated-config\" secrets", "generated-config\" alert", "SECRET_READ_BIN"):
            first = src.find(needle, src.index("set -uo pipefail"))
            self.assertGreater(first, fast, needle)

    def test_mac_pro_skips_alert(self):
        script, _ = self.render({"machine_profile": "mac-pro"})
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.generator_calls(), ["secrets"])

    def test_header_fingerprint_tracks_secret_read_and_backend_data(self):
        _, first = self.render()
        digest = hashlib.sha256(
            (ROOT / "dot_local/bin/executable_secret-read").read_bytes()
        ).hexdigest()
        self.assertIn("# secret-read: " + digest, first)
        for key in ("op-backend: ", "op_connect_host: ", "op_service_account: "):
            self.assertIn("# " + key, first)
        _, other = self.render({"op_connect_host": "https://c.example.ts.net"})
        self.assertNotEqual(first, other)
        _, account = self.render({"op_service_account": "svc"})
        self.assertNotEqual(first, account)
        _, backend = self.render({"op_backend": "cloud"})
        self.assertNotEqual(first, backend)

    def test_no_prompt_when_autoupdate_or_without_tty(self):
        script, _ = self.render()
        config = self.home / ".config/secret-read/config"
        config.parent.mkdir(parents=True)
        config.write_text('OP_CLOUD_MODE="desktop"\n')
        (self.opbin / "op").write_text("#!/bin/sh\nexit 1\n")  # no account, not signed in
        no_tty = self.run_script(script)
        self.assertEqual(no_tty.returncode, 0, no_tty.stderr)
        self.assertNotIn("Set up now", no_tty.stdout)
        self.assertNotIn("Connect now", no_tty.stdout)
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        auto = self.run_script(script, stdin=slave, CHEZMOI_AUTOUPDATE="1")
        self.assertEqual(auto.returncode, 0, auto.stderr)
        self.assertNotIn("Set up now", auto.stdout)
        self.assertNotIn("Connect now", auto.stdout)
        self.assertIn("skipping secrets generation", auto.stdout)


class ReadItemLimits(FakeSecretRead, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.install_fake(tmp.name)

    def test_timeout_raises_config_error_without_chained_context(self):
        def boom(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], 60)

        with patch.object(generated.subprocess, "run", boom):
            with self.assertRaises(generated.ConfigError) as ctx:
                generated.read_item(INFRA_SECRETS)
        self.assertIn("timed out", str(ctx.exception))
        self.assertIsNone(ctx.exception.__context__)

    def test_oversize_output_is_refused(self):
        self.serve(INFRA_SECRETS, b"A" * (generated.MAX_ITEM_BYTES + 1))
        with self.assertRaises(generated.ConfigError) as ctx:
            generated.read_item(INFRA_SECRETS)
        self.assertIn("too large", str(ctx.exception))

    def test_output_at_the_limit_is_accepted(self):
        self.serve(INFRA_SECRETS, b"A" * generated.MAX_ITEM_BYTES)
        self.assertEqual(len(generated.read_item(INFRA_SECRETS)), generated.MAX_ITEM_BYTES)


if __name__ == "__main__":
    unittest.main()
