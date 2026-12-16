#!/usr/bin/env python3
"""op_backend data (chezmoi) and the secret-read config rendered from it.

Covers: per-profile defaults, host data wins, invalid value fails, the rendered
~/.config/secret-read/config (all profiles, 0600), the init questions, and the
SSH guard for OP_BIOMETRIC_UNLOCK_ENABLED in the 00-env shells.
Python 3.9 / stdlib only. Skips cleanly when chezmoi is absent.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHEZMOI = shutil.which("chezmoi")
CONFIG_TMPL = ROOT / "dot_config/secret-read/private_config.tmpl"
TOML_TMPL = ROOT / ".chezmoi.toml.tmpl"
IGNORE = ROOT / ".chezmoiignore.tmpl"
ZSH_ENV = ROOT / "dot_zsh/00-env.zsh.tmpl"
BASH_ENV = ROOT / "dot_bash/00-env.bash.tmpl"

AUTO = [
    "mac-personal",
    "fedora-desktop",
    "ubuntu-desktop",
    "arch-desktop",
    "omarchy",
    "windows",
]
CONNECT = [
    "toolbox",
    "fedora-atomic",
    "rpi",
    "debian",
    "debian-server",
    "ubuntu-server",
    "fedora-server",
    "arch-server",
    "arch-container",
    "alpine",
    "freebsd",
]
DESKTOP_MODE = [
    "mac-personal",
    "mac-pro",
    "fedora-desktop",
    "ubuntu-desktop",
    "arch-desktop",
    "omarchy",
]
UNIX_PROFILES = [p for p in AUTO + CONNECT + ["mac-pro"] if p != "windows"]
HOST = "https://connect.example.ts.net"


def _load_secret_read():
    path = ROOT / "dot_local/bin/executable_secret-read"
    loader = importlib.machinery.SourceFileLoader("secret_read_under_test", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class OpBackend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not CHEZMOI:
            # Local runs without chezmoi skip; CI installs chezmoi first, so a
            # missing binary there is a failure, never a silent skip.
            if os.environ.get("CI"):
                raise AssertionError("chezmoi is required when CI is set")
            raise unittest.SkipTest("chezmoi not installed")
        cls.tmp = tempfile.mkdtemp(prefix="op-backend-")
        cls.cfg = os.path.join(cls.tmp, "chezmoi.toml")
        Path(cls.cfg).write_text("")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def render_text(self, text, data=None):
        cmd = [
            CHEZMOI,
            "execute-template",
            "--source",
            str(ROOT),
            "--config",
            self.cfg,
            "--destination",
            os.path.join(self.tmp, "dest"),
            "--override-data",
            json.dumps(data or {}),
        ]
        return subprocess.run(
            cmd, input=text, capture_output=True, text=True, timeout=60
        )

    def ok(self, text, data=None):
        r = self.render_text(text, data)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def default(self, profile):
        return self.ok(
            '{{ includeTemplate "op-backend-default" (dict "machine_profile" "%s") }}'
            % profile
        )

    def effective(self, data):
        return self.ok('{{ includeTemplate "op-backend" . }}', data)

    def config(self, profile, **extra):
        data = {"machine_profile": profile, "package_profile": "base"}
        data.update(extra)
        out = self.ok(CONFIG_TMPL.read_text(), data)
        pairs = [
            ln.split("=", 1) for ln in out.splitlines() if ln and not ln.startswith("#")
        ]
        return out, dict(pairs)

    # defaults
    def test_defaults_per_profile(self):
        for p in AUTO:
            self.assertEqual(self.default(p), "auto", p)
        for p in CONNECT:
            self.assertEqual(self.default(p), "connect", p)
        self.assertEqual(self.default("mac-pro"), "cloud")
        self.assertEqual(self.default("some-unknown-profile"), "connect")

    def test_alias_profile_normalised(self):
        self.assertEqual(self.default("rpi/debian"), "connect")

    # override wins
    def test_host_data_wins(self):
        self.assertEqual(
            self.effective({"machine_profile": "rpi", "op_backend": "auto"}), "auto"
        )
        self.assertEqual(
            self.effective(
                {"machine_profile": "mac-personal", "op_backend": "connect"}
            ),
            "connect",
        )
        self.assertEqual(self.effective({"machine_profile": "rpi"}), "connect")

    def test_invalid_value_fails(self):
        r = self.render_text(
            '{{ includeTemplate "op-backend" . }}',
            {"machine_profile": "rpi", "op_backend": "bogus"},
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("op_backend", r.stderr)

    # rendered file
    def test_mac_pro_ignores_connect_and_service_account(self):
        _, kv = self.config("mac-pro", op_connect_host=HOST, op_service_account=True)
        self.assertEqual(
            kv,
            {
                "OP_BACKEND": "cloud",
                "OP_CONNECT_HOST": "",
                "OP_CLOUD_MODE": "desktop",
                "ALERTS": "0",
            },
        )

    def test_rendered_for_every_unix_profile_and_package_profile(self):
        for p in UNIX_PROFILES:
            for pp in ("base", "personal"):
                data = {"machine_profile": p, "package_profile": pp}
                out = self.ok(CONFIG_TMPL.read_text(), data)
                self.assertIn("OP_BACKEND=", out, (p, pp))

    def test_travel_host(self):
        _, kv = self.config(
            "rpi", op_backend="auto", op_service_account=True, op_connect_host=HOST
        )
        self.assertEqual(kv["OP_BACKEND"], "auto")
        self.assertEqual(kv["OP_CLOUD_MODE"], "service-account")
        self.assertEqual(kv["OP_CONNECT_HOST"], HOST)
        self.assertEqual(kv["ALERTS"], "1")

    def test_cloud_mode_and_alerts(self):
        for p in UNIX_PROFILES:
            _, kv = self.config(p)
            want = "desktop" if p in DESKTOP_MODE else "none"
            self.assertEqual(kv["OP_CLOUD_MODE"], want, p)
            self.assertEqual(kv["ALERTS"], "0" if p == "mac-pro" else "1", p)

    def test_no_host_data_defaults(self):
        _, kv = self.config("toolbox")
        self.assertEqual((kv["OP_BACKEND"], kv["OP_CONNECT_HOST"]), ("connect", ""))

    def test_host_with_whitespace_rejected(self):
        r = self.render_text(
            CONFIG_TMPL.read_text(),
            {"machine_profile": "rpi", "op_connect_host": "a b\nOP_BACKEND=cloud"},
        )
        self.assertNotEqual(r.returncode, 0)

    def test_rendered_config_accepted_by_secret_read(self):
        sr = _load_secret_read()
        for p in UNIX_PROFILES:
            for extra in (
                {},
                {
                    "op_backend": "auto",
                    "op_service_account": True,
                    "op_connect_host": HOST,
                },
            ):
                out, _ = self.config(p, **extra)
                f = os.path.join(self.tmp, "sr-config")
                fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as fh:
                    fh.write(out)
                conf = sr.load_config(f)
                self.assertIsNotNone(conf, (p, extra))
                self.assertIn(conf.backend, sr.BACKENDS)
                self.assertIn(conf.cloud_mode, sr.CLOUD_MODES)

    def test_apply_writes_0600(self):
        self.assertEqual(CONFIG_TMPL.name, "private_config.tmpl")
        src = Path(self.tmp) / "src"
        dest = Path(self.tmp) / "home"
        dest.mkdir(exist_ok=True)
        shutil.rmtree(src, ignore_errors=True)
        (src / ".chezmoitemplates").mkdir(parents=True)
        (src / "dot_private").mkdir()
        (src / "dot_config/secret-read").mkdir(parents=True)
        for n in ("op-backend", "op-backend-default", "machine-profile"):
            shutil.copy(ROOT / ".chezmoitemplates" / n, src / ".chezmoitemplates" / n)
        shutil.copy(
            ROOT / "dot_private/package-layers.json",
            src / "dot_private/package-layers.json",
        )
        shutil.copy(CONFIG_TMPL, src / "dot_config/secret-read/private_config.tmpl")
        cfg = Path(self.tmp) / "apply.toml"
        cfg.write_text('[data]\n  machine_profile = "rpi"\n')
        r = subprocess.run(
            [
                CHEZMOI,
                "apply",
                "--source",
                str(src),
                "--destination",
                str(dest),
                "--config",
                str(cfg),
                "--persistent-state",
                str(Path(self.tmp) / "state.boltdb"),
                "--no-tty",
                "--force",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            preexec_fn=lambda: os.umask(0o022),
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        target = dest / ".config/secret-read/config"
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600)
        self.assertIn("OP_BACKEND=connect", target.read_text())

    # ignore file
    def test_ignore_only_on_windows(self):
        text = IGNORE.read_text()
        base = {"machine_profile": "rpi", "package_profile": "base"}
        win = self.ok(text, dict(base, chezmoi={"os": "windows"})).splitlines()
        linux = self.ok(text, dict(base, chezmoi={"os": "linux"})).splitlines()
        darwin = self.ok(text, dict(base, chezmoi={"os": "darwin"})).splitlines()
        for entry in (".local/bin/secret-read", ".config/secret-read/"):
            self.assertIn(entry, win, entry)
            self.assertNotIn(entry, linux, entry)
            self.assertNotIn(entry, darwin, entry)

    # init questions
    def init_render(self, profile, *flags, ci=False, data=None):
        cfg = Path(self.tmp) / "init.toml"
        cfg.write_text("")
        env = {k: v for k, v in os.environ.items() if k != "CI"}
        env["DOTFILES_PACKAGE_PROFILE"] = "base"
        if ci:
            env["CI"] = "true"
        cmd = [
            CHEZMOI,
            "execute-template",
            "--init",
            "--source",
            str(ROOT),
            "--config",
            str(cfg),
            "--override-data",
            json.dumps(dict(data or {}, machine_profile=profile)),
            "--promptString",
            "age public key (age1...)=age1test",
        ] + list(flags)
        return subprocess.run(
            cmd,
            input=TOML_TMPL.read_text(),
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )

    def test_init_prompt_choice_and_default(self):
        label = "1Password backend for automation (auto/connect/cloud)"
        r = self.init_render(
            "rpi",
            "--no-tty",
            "--promptChoice",
            "%s=auto" % label,
            "--promptBool",
            "Fallback to a read-only Infra service account when Connect is "
            "unreachable (travel host / fleet master)?=false",
            # the host prompt label contains a comma, which --promptString
            # cannot express: pre-seed the data key (promptStringOnce skips it)
            data={"op_connect_host": HOST},
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('op_backend = "auto"', r.stdout)
        self.assertIn('op_connect_host = "%s"' % HOST, r.stdout)
        self.assertIn("op_service_account = false", r.stdout)
        r = self.init_render("rpi", "--no-tty")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('op_backend = "connect"', r.stdout)
        r = self.init_render("mac-pro", "--no-tty")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('op_backend = "cloud"', r.stdout)
        self.assertNotIn("op_connect_host", r.stdout)

    def test_init_in_ci_never_prompts(self):
        r = self.init_render("rpi", ci=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('op_backend = "connect"', r.stdout)
        self.assertIn("op_service_account = false", r.stdout)

    # SSH guard
    def rendered_env(self, tmpl, name):
        out = Path(self.tmp) / name
        out.write_text(
            self.ok(
                tmpl.read_text(), {"machine_profile": "rpi", "package_profile": "base"}
            )
        )
        return out

    def probe(self, shell, script, env_extra):
        env = {
            "PATH": os.environ["PATH"],
            "HOME": self.tmp,
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        env.update(env_extra)
        snippet = (
            '. "%s" >/dev/null 2>&1; rc=$?; '
            'printf "%%s|%%s" "$rc" "${OP_BIOMETRIC_UNLOCK_ENABLED-unset}"' % script
        )
        r = subprocess.run(
            [shell, "-c", snippet], capture_output=True, text=True, env=env, timeout=60
        )
        rc, _, value = r.stdout.partition("|")
        # Sourcing must succeed: "unset" is only meaningful if the file ran.
        self.assertEqual(rc, "0", (shell, "sourcing the rendered 00-env failed"))
        return value

    def test_ssh_guard(self):
        for shell, tmpl in (("bash", BASH_ENV), ("zsh", ZSH_ENV)):
            with self.subTest(shell=shell):
                if not shutil.which(shell):
                    self.skipTest("%s not installed" % shell)
                script = self.rendered_env(tmpl, "env." + shell)
                for var in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
                    self.assertEqual(
                        self.probe(shell, script, {var: "x"}), "false", (shell, var)
                    )
                self.assertEqual(self.probe(shell, script, {}), "unset", shell)
                kept = self.probe(
                    shell,
                    script,
                    {"SSH_CONNECTION": "x", "OP_BIOMETRIC_UNLOCK_ENABLED": "true"},
                )
                self.assertEqual(kept, "true", shell)

    def test_no_real_hostnames_or_ips(self):
        new_files = list((ROOT / ".chezmoitemplates").glob("op-backend*")) + [
            CONFIG_TMPL
        ]
        touched = [TOML_TMPL, IGNORE, ZSH_ENV, BASH_ENV]
        placeholder = re.compile(
            r"(?:example|<tailnet>)\.ts\.net|<name>\.<tailnet>\.ts\.net"
        )
        ts_name = re.compile(r"[\w<>.-]+\.ts\.net")
        ipv4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
        for f in new_files + touched:
            # Pre-existing content of the touched files is out of scope: only
            # their op_/OP_ lines are checked; new files are checked whole.
            lines = f.read_text().splitlines()
            if f in touched:
                lines = [ln for ln in lines if re.search(r"op_|OP_", ln)]
            for ln in lines:
                for m in ts_name.findall(ln):
                    self.assertRegex(m, placeholder, (f.name, ln))
                self.assertIsNone(ipv4.search(ln), (f.name, ln))
        for f in new_files:
            self.assertNotIn(".chezmoi.hostname", f.read_text(), f.name)


if __name__ == "__main__":
    unittest.main()
