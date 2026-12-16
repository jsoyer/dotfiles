#!/usr/bin/env python3
"""LiveSync CLI chezmoi integration: data block, run_onchange script, ignore rules,
agent-host-setup --livesync wiring, README/CI contracts and the bump workflow.

Render tests need `chezmoi`. Without it they are skipped explicitly, except when
LIVESYNC_REQUIRE_CHEZMOI=1 or CI is set: then its absence is a failure. Fake secret
values start with TEST-. Python 3.9 compatible, stdlib only.
"""

import difflib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import tomllib  # Python >= 3.11
except ImportError:  # pragma: no cover
    tomllib = None

ROOT = Path(__file__).resolve().parents[1]
TOML_TMPL = ROOT / ".chezmoi.toml.tmpl"
RUN_TMPL = ROOT / ".chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl"
IGNORE_TMPL = ROOT / ".chezmoiignore.tmpl"
AGENT_HOST = ROOT / "dot_local/bin/executable_agent-host-setup"
README = ROOT / "dot_local/bin/README.md"
BUMP = ROOT / ".github/workflows/livesync-bump.yml"
VALIDATE = ROOT / ".github/workflows/validate.yml"
PIN = ROOT / "dot_local/share/livesync-cli/pin.env"
# The PRD lives in the private notes repo (env DOTFILES_NOTES, default: sibling checkout).
NOTES = Path(os.environ.get("DOTFILES_NOTES") or ROOT.parent / "dotfiles-notes")
INVARIANTS = (
    NOTES / "docs/tasks/infra/feature/2026-12-01_0950-livesync-cli/INVARIANTS.md"
)

CHEZMOI = shutil.which("chezmoi")
REQUIRE = os.environ.get("LIVESYNC_REQUIRE_CHEZMOI") == "1" or bool(
    os.environ.get("CI")
)

POSTE = [
    "mac-personal",
    "fedora-desktop",
    "fedora-atomic",
    "toolbox",
    "ubuntu-desktop",
    "arch-desktop",
    "omarchy",
]
HEADLESS = [
    "rpi",
    "debian",
    "debian-server",
    "ubuntu-server",
    "fedora-server",
    "arch-server",
    "arch-container",
]
HOST_NAMES = (
    "zz-host-1 zz-host-2 zz-host-3 zz-host-4 zz-host-5 zz-host-6 zz-host-7 openbot "
    "orcadev zz-host-8 zz-host-9 zz-host-10"
).split()
HASH_LABELS = [
    "pin.env",
    "runtime/package.json",
    "runtime/package-lock.json",
    "settings.base.json",
    "livesync-update",
    "livesync-setup",
    "livesync",
    "livesync-settings",
    "livesync-uninstall",
    "vault-git-backup",
    "vault-gitignore",
    "livesync-incoming.path",
    "livesync-incoming.service",
    "livesync-mirror@.service",
    "vault-git-backup@.service",
    "vault-git-backup@.timer",
]
VAULT_RE = re.compile(
    r'\{ name = "([^"]+)", path = "([^"]*)", mirror = (true|false), backup = (true|false)'
)


def need_chezmoi(test):
    if CHEZMOI:
        return
    if REQUIRE:
        test.fail(
            "chezmoi is required (LIVESYNC_REQUIRE_CHEZMOI=1 or CI) but not installed"
        )
    test.skipTest("chezmoi not installed")


class Render(unittest.TestCase):
    """Base class: rendering helpers around `chezmoi execute-template`."""

    def setUp(self):
        need_chezmoi(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="lschezmoi-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def render(
        self,
        tmpl,
        data=None,
        os_name="linux",
        config=None,
        init=False,
        env=None,
        extra=None,
    ):
        cfg = self.tmp / "chezmoi.toml"
        cfg.write_text(config if config is not None else "[data]\n")
        merged = dict(data or {})
        merged["chezmoi"] = {"os": os_name}
        cmd = [CHEZMOI, "execute-template", "--source", str(ROOT), "--config", str(cfg)]
        if init:
            cmd.append("--init")
        if data is not None or not init:
            cmd += ["--override-data", json.dumps(merged)]
        cmd += list(extra or [])
        run_env = {k: v for k, v in os.environ.items() if k != "CI"}
        run_env.update(env or {})
        r = subprocess.run(
            cmd,
            input=Path(tmpl).read_text(encoding="utf-8"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=run_env,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def script(
        self,
        profile,
        vaults,
        os_name="linux",
        deny=False,
        build=True,
        push_to=None,
        pp="server",
    ):
        return self.render(
            RUN_TMPL,
            {
                "machine_profile": profile,
                "package_profile": pp,
                "livesync": {
                    "deny": deny,
                    "build": build,
                    "push_to": push_to or [],
                    "vaults": vaults,
                },
            },
            os_name=os_name,
        )


def v(name, mirror=True, backup=False, path=""):
    return {"name": name, "path": path, "mirror": mirror, "backup": backup}


# ----------------------------------------------------------------------------------
class ConfigTemplate(Render):
    PROMPTS = [
        "--promptString",
        "age public key (age1...)=age1TESTKEY",
        "--promptChoice",
        "1Password backend for automation (auto/connect/cloud)=auto",
        "--promptBool",
        "Install the LiveSync CLI?=true",
        "--promptBool",
        "Install OpenCode extensions (ocx + npm plugins)=false",
        "--promptBool",
        "Install a container engine (Docker; Podman on Fedora; Colima on macOS)=false",
        "--promptBool",
        "Fallback to a read-only Infra service account when Connect is unreachable "
        "(travel host / fleet master)?=false",
    ]

    def toml(self, profile, pp="server", config=None, env=None, prompts=None):
        data = (
            {"machine_profile": profile, "package_profile": pp}
            if config is None
            else None
        )
        return self.render(
            TOML_TMPL,
            data,
            config=config,
            init=True,
            env=env,
            extra=prompts if prompts is not None else self.PROMPTS,
        )

    @staticmethod
    def vaults(text):
        return [
            (a, b, c == "true", d == "true") for a, b, c, d in VAULT_RE.findall(text)
        ]

    def test_headless_profile_gets_two_mirrored_vaults_and_no_work(self):
        out = self.toml("rpi")
        self.assertEqual(
            self.vaults(out), [("noxys", "", True, False), ("jsoyer", "", True, False)]
        )
        self.assertNotIn("work", [n for n, _, _, _ in self.vaults(out)])
        self.assertIn("[data.livesync]", out)

    def test_workstation_gets_three_cli_only_vaults(self):
        out = self.toml("mac-personal")
        self.assertEqual(
            self.vaults(out),
            [
                ("noxys", "", False, False),
                ("jsoyer", "", False, False),
                ("work", "", False, False),
            ],
        )

    def test_every_headless_profile_never_gets_work(self):
        for p in HEADLESS:
            self.assertNotIn("work", [n for n, _, _, _ in self.vaults(self.toml(p))], p)

    def test_no_prompt_cases_give_an_empty_list(self):
        for label, profile, pp, env in (
            ("base", "rpi", "base", None),
            ("mac-pro", "mac-pro", "server", None),
            ("windows", "windows", "server", None),
            ("alpine", "alpine", "server", None),
            ("freebsd", "freebsd", "server", None),
            ("CI", "rpi", "server", {"CI": "true"}),
        ):
            # the "Install the LiveSync CLI?=true" answer is given and must NOT be used
            out = self.toml(profile, pp=pp, env=env)
            self.assertIn("vaults = []", out, label)
            self.assertIn("deny = false", out, label)

    def test_existing_block_is_reemitted_verbatim_on_a_base_host(self):
        # bootstrap A: package_profile=base + debian + a hand-written block
        cfg = (
            '[data]\n    machine_profile = "debian"\n    package_profile = "base"\n'
            "[data.livesync]\n    deny = false\n    build = true\n    push_to = []\n"
            '    vaults = [\n      { name = "noxys", path = "", mirror = true, backup = false },\n'
            '      { name = "jsoyer", path = "", mirror = true, backup = false },\n    ]\n'
        )
        out = self.toml("debian", config=cfg, prompts=self.PROMPTS[:4])
        self.assertEqual(
            self.vaults(out), [("noxys", "", True, False), ("jsoyer", "", True, False)]
        )

    def test_existing_data_is_reemitted_identically(self):
        cfg = (
            '[data]\n    machine_profile = "rpi"\n    package_profile = "server"\n'
            '[data.livesync]\n    deny = true\n    build = false\n    push_to = ["h1"]\n'
            '    vaults = [\n      { name = "noxys", path = "", mirror = true, backup = true },\n'
            '      { name = "extra", path = "/srv/extra", mirror = false, backup = false },\n    ]\n'
        )
        # enable=true answer present: it must NOT override existing data
        out = self.toml("rpi", config=cfg)
        self.assertEqual(
            self.vaults(out),
            [("noxys", "", True, True), ("extra", "/srv/extra", False, False)],
        )
        self.assertIn("deny = true", out)
        self.assertIn("build = false", out)
        self.assertIn('push_to = ["h1"]', out)
        self.assertNotIn("jsoyer", [n for n, _, _, _ in self.vaults(out)])

    def test_existing_empty_list_stays_empty_without_asking(self):
        cfg = (
            '[data]\n    machine_profile = "rpi"\n    package_profile = "server"\n'
            "[data.livesync]\n    deny = false\n    vaults = []\n"
        )
        out = self.toml(
            "rpi", config=cfg
        )  # the yes answer is given and must be ignored
        self.assertIn("vaults = []", out)

    def parsed(self, out):
        """tomllib view of a rendered config, None below Python 3.11 (parse assertions skipped)."""
        return tomllib.loads(out) if tomllib is not None else None

    def ls_cfg(self, body, mp="rpi", pp="server"):
        return (
            '[data]\n    machine_profile = "%s"\n    package_profile = "%s"\n[data.livesync]\n%s'
            % (mp, pp, body)
        )

    def test_rendered_config_is_valid_toml_and_other_tables_are_unchanged(self):
        out = self.toml("rpi")
        d = self.parsed(out)
        if d is None:
            self.skipTest("tomllib needs Python >= 3.11")
        ls = d["data"]["livesync"]
        self.assertEqual((ls["deny"], ls["build"], ls["push_to"]), (False, True, []))
        self.assertEqual([x["name"] for x in ls["vaults"]], ["noxys", "jsoyer"])
        self.assertEqual(d["data"]["machine_profile"], "rpi")
        self.assertEqual(
            d["age"]["recipient"],  # public default, no prompt
            "age1uylugjfzcgzrjdy0znqh7387c74twnkj94heajuunh8hrx3h397svxns73",
        )
        # The editor is chosen when the template renders: nvim, else vim, else vi.
        editor = next((e for e in ("nvim", "vim") if shutil.which(e)), "vi")
        self.assertEqual(d["edit"]["command"], editor)
        self.assertEqual(d["merge"]["command"], editor)
        self.assertEqual(d["git"]["autoAdd"], False)

    def test_existing_values_survive_a_toml_round_trip(self):
        cfg = self.ls_cfg(
            '    deny = false\n    build = false\n    push_to = ["h1", "h.2"]\n'
            "    vaults = [\n"
            '      { name = "noxys", path = "", mirror = true, backup = true },\n'
            '      { name = "extra", path = "/srv/extra", mirror = false, backup = false, team = "a" },\n    ]\n'
        )
        out = self.toml("rpi", config=cfg)
        d = self.parsed(out)
        if d is None:
            self.skipTest("tomllib needs Python >= 3.11")
        ls = d["data"]["livesync"]
        self.assertEqual(
            (ls["deny"], ls["build"], ls["push_to"]), (False, False, ["h1", "h.2"])
        )
        self.assertEqual(
            ls["vaults"],
            [
                {"name": "noxys", "path": "", "mirror": True, "backup": True},
                {
                    "name": "extra",
                    "path": "/srv/extra",
                    "mirror": False,
                    "backup": False,
                    "team": "a",
                },
            ],
        )

    def test_path_with_quote_or_backslash_stays_valid_toml(self):
        weird = 'C:\\srv\\we"ird'
        cfg = self.ls_cfg(
            "    vaults = [\n      { name = 'noxys', path = '%s', mirror = false, backup = false },\n    ]\n"
            % weird
        )
        out = self.toml("rpi", config=cfg)
        d = self.parsed(out)
        if d is None:
            self.skipTest("tomllib needs Python >= 3.11")
        self.assertEqual(d["data"]["livesync"]["vaults"][0]["path"], weird)

    def test_non_table_vault_entries_are_dropped_loudly_not_fatal(self):
        cfg = self.ls_cfg(
            '    vaults = [\n      "junk",\n      42,\n'
            '      { name = "noxys", path = "", mirror = true, backup = false },\n    ]\n'
        )
        out = self.toml("rpi", config=cfg)
        self.assertEqual(self.vaults(out), [("noxys", "", True, False)])
        self.assertEqual(out.count("# ignored non-table entry"), 2)
        d = self.parsed(out)
        if d is not None:
            self.assertEqual(
                [x["name"] for x in d["data"]["livesync"]["vaults"]], ["noxys"]
            )

    def test_extra_keys_of_an_entry_are_emitted_with_valid_key_quoting(self):
        cfg = self.ls_cfg(
            '    vaults = [\n      { name = "noxys", path = "", mirror = true, backup = false, '
            '"odd key" = 1, "a.b" = "x", note = "hi" },\n    ]\n'
        )
        out = self.toml("rpi", config=cfg)
        self.assertIn('"odd key" = 1', out)
        self.assertIn('"a.b" = "x"', out)
        d = self.parsed(out)
        if d is not None:
            v0 = d["data"]["livesync"]["vaults"][0]
            self.assertEqual((v0["odd key"], v0["a.b"], v0["note"]), (1, "x", "hi"))

    def test_existing_deny_without_vaults_key_does_not_prompt(self):
        cfg = self.ls_cfg("    deny = true\n")
        # no --promptBool answer for the LiveSync question: asking would fail without a tty
        out = self.toml("rpi", config=cfg, prompts=self.PROMPTS[:4])
        self.assertIn("deny = true", out)
        self.assertIn("vaults = []", out)
        d = self.parsed(out)
        if d is not None:
            self.assertEqual(d["data"]["livesync"]["vaults"], [])
            self.assertIs(d["data"]["livesync"]["deny"], True)

    def test_only_the_livesync_block_is_added(self):
        text = TOML_TMPL.read_text()
        start = text.index("{{- /* LiveSync CLI: per-machine vault list")
        end = text.index("{{- $opConfigFile")
        stripped = self.tmp / "stripped.tmpl"
        stripped.write_text(text[:start] + text[end:])
        for profile, pp in (
            ("rpi", "server"),
            ("mac-personal", "personal"),
            ("debian", "base"),
        ):
            data = {"machine_profile": profile, "package_profile": pp}
            full = self.render(
                TOML_TMPL,
                data,
                init=True,
                extra=self.PROMPTS[:4]
                + ["--promptBool", "Install the LiveSync CLI?=false"]
                + self.PROMPTS[6:],
            )
            base = self.render(
                stripped, data, init=True, extra=self.PROMPTS[:4] + self.PROMPTS[6:]
            )
            diff = [
                ln
                for ln in difflib.unified_diff(
                    base.splitlines(), full.splitlines(), lineterm="", n=0
                )
                if ln[:1] in "+-" and not ln.startswith(("+++", "---"))
            ]
            self.assertTrue(all(ln.startswith("+") for ln in diff), (profile, diff))
            added = "\n".join(ln[1:] for ln in diff).strip()
            self.assertTrue(added.startswith("[data.livesync]"), (profile, added))
            self.assertIn("vaults = []", added)
            if tomllib is not None:
                fd, bd = tomllib.loads(full), tomllib.loads(base)
                fd["data"].pop("livesync")
                self.assertEqual(fd, bd, profile)


# ----------------------------------------------------------------------------------
class Sandbox:
    """HOME with fake tools that log their argv, to run a rendered script."""

    def __init__(self, test, with_op=False):
        self.tmp = Path(tempfile.mkdtemp(prefix="lsrun-"))
        test.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.bin = self.home / ".local/bin"
        self.fake = self.tmp / "fakebin"
        self.bin.mkdir(parents=True)
        self.fake.mkdir()
        self.log = self.tmp / "calls.log"
        self.log.write_text("")
        for name in (
            "livesync-setup",
            "livesync-settings",
            "livesync-update",
            "vault-git-backup",
        ):
            self._tool(self.bin / name, name)
        if with_op:
            # prints a fake secret on `item get`: it must never reach argv or the output
            (self.fake / "op").write_text(
                '#!/bin/sh\necho "op $*" >> "%s"\n'
                'case "$*" in "item get"*) echo TEST-secret;; esac\nexit 0\n' % self.log
            )
            (self.fake / "op").chmod(0o755)
        for t in (
            "bash",
            "sh",
            "cat",
            "chmod",
            "mkdir",
            "mv",
            "rm",
            "basename",
            "dirname",
            "printf",
            "env",
            "ls",
        ):
            found = shutil.which(t)
            if found and not (self.fake / t).exists():
                os.symlink(found, str(self.fake / t))

    def _tool(self, path, name):
        path.write_text(
            "#!/bin/sh\n"
            'echo "%(n)s $*" >> "%(log)s"\n'
            '[ "${FAKE_FAIL:-}" = "%(n)s" ] && exit 5\n'
            'case "$*" in *"--instance $FAKE_SETUP_FAIL_FOR"*) [ "%(n)s" = livesync-setup ] && [ -n "$FAKE_SETUP_FAIL_FOR" ] && exit 3;; esac\n'
            "exit 0\n" % {"n": name, "log": self.log}
        )
        path.chmod(0o755)

    def conf(self, *parts):
        p = self.home / ".config/livesync-cli" / Path(*parts)
        return p

    def state(self, *parts):
        return self.home / ".local/state/livesync-cli" / Path(*parts)

    def run(self, script_text, env=None):
        script = self.tmp / "run.sh"
        script.write_text(script_text, encoding="utf-8")
        run_env = {"HOME": str(self.home), "PATH": str(self.fake), "LANG": "C"}
        run_env.update(env or {})
        r = subprocess.run(
            ["bash", str(script)],
            env=run_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        return r

    def calls(self):
        return [ln for ln in self.log.read_text().splitlines() if ln]


class RunOnchangeRender(Render):
    def test_workstation_profiles_never_render_a_daemon_nor_vault(self):
        vaults = [v("noxys"), v("jsoyer", path="/srv/x"), v("work")]
        for p in POSTE:
            for os_name in ("linux", "darwin"):
                text = self.script(p, vaults, os_name=os_name)
                self.assertNotIn("--mode daemon", text, p)
                self.assertNotIn("daemon", text, p)
                self.assertNotIn("--vault", text, p)
                self.assertIn("process_vault 'noxys' '' cli 1 0", text, p)
                sb = Sandbox(self)
                r = sb.run(text)
                self.assertEqual(r.returncode, 0, r.stderr)
                setups = [c for c in sb.calls() if c.startswith("livesync-setup")]
                self.assertEqual(len(setups), 3, (p, setups))
                self.assertTrue(
                    all("--mode cli " in c and "--vault" not in c for c in setups),
                    setups,
                )

    def test_headless_profile_runs_daemon_per_vault_with_path_only_in_daemon(self):
        text = self.script("rpi", [v("noxys"), v("jsoyer", path="/srv/vault/j")])
        sb = Sandbox(self)
        r = sb.run(text)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            [c for c in sb.calls() if c.startswith("livesync-setup")],
            [
                "livesync-setup --mode daemon --instance noxys",
                "livesync-setup --mode daemon --instance jsoyer --vault /srv/vault/j",
            ],
        )

    def test_darwin_forces_cli_even_for_a_headless_profile_name(self):
        text = self.script("debian", [v("noxys")], os_name="darwin")
        self.assertNotIn("--mode daemon", text)
        self.assertIn("process_vault 'noxys' '' cli 1 0", text)
        sb = Sandbox(self)
        r = sb.run(text)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            [c for c in sb.calls() if c.startswith("livesync-setup")],
            ["livesync-setup --mode cli --instance noxys"],
        )

    def test_bootstrap_a_base_profile_with_two_vaults_gets_two_daemons(self):
        text = self.script("debian", [v("noxys"), v("jsoyer")], pp="base")
        sb = Sandbox(self)
        sb.run(text)
        daemons = [c for c in sb.calls() if "--mode daemon" in c]
        self.assertEqual(len(daemons), 2, sb.calls())

    def test_empty_list_makes_no_call_and_no_update_env(self):
        text = self.script("rpi", [])
        self.assertNotIn("process_vault '", text)
        sb = Sandbox(self)
        (sb.home / ".local/lib/livesync-cli/current").mkdir(parents=True)
        r = sb.run(text)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sb.calls(), [])
        self.assertFalse(sb.conf("update.env").exists())

    def test_excluded_os_and_profiles_render_empty(self):
        self.assertEqual(
            self.script("rpi", [v("noxys")], os_name="windows").strip(), ""
        )
        for p in ("mac-pro", "alpine", "freebsd"):
            self.assertEqual(
                self.script(p, [v("noxys")], os_name="linux").strip(), "", p
            )
        self.assertEqual(
            self.script("debian", [v("noxys")], os_name="freebsd").strip(), ""
        )

    def test_hash_comments_for_every_pinned_file(self):
        text = self.script("rpi", [v("noxys")])
        for label in HASH_LABELS:
            self.assertRegex(
                text, r"(?m)^# %s: [0-9a-f]{64}$" % re.escape(label), label
            )

    def test_payload_owner_called_once_and_before_any_setup(self):
        for profile, os_name in (("rpi", "linux"), ("mac-personal", "darwin")):
            text = self.script(profile, [v("noxys"), v("jsoyer")], os_name=os_name)
            call = '"$BIN/livesync-update" </dev/null'
            self.assertEqual(text.count(call), 1)
            self.assertLess(text.index(call), text.index("process_vault 'noxys'"))
            sb = Sandbox(self)
            (sb.home / ".local/lib/livesync-cli/current").mkdir(parents=True)
            sb.run(text)
            calls = sb.calls()
            updates = [
                i for i, c in enumerate(calls) if c.startswith("livesync-update")
            ]
            setups = [i for i, c in enumerate(calls) if c.startswith("livesync-setup")]
            self.assertEqual(len(updates), 1, calls)
            self.assertLess(updates[0], min(setups), calls)

    def test_no_payload_means_no_update_call(self):
        sb = Sandbox(self)
        sb.run(self.script("rpi", [v("noxys")]))
        self.assertFalse([c for c in sb.calls() if c.startswith("livesync-update")])

    def test_update_env_from_build_and_push_to(self):
        text = self.script(
            "rpi", [v("noxys")], build=False, push_to=["h1", "bad host", "x;y"]
        )
        sb = Sandbox(self)
        r = sb.run(text)
        self.assertEqual(r.returncode, 0, r.stderr)
        f = sb.conf("update.env")
        self.assertEqual(f.read_text(), 'LIVESYNC_BUILD=0\nLIVESYNC_PUSH_TO="h1"\n')
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertIn("invalid", r.stdout)
        sb2 = Sandbox(self)
        sb2.run(self.script("rpi", [v("noxys")]))
        self.assertEqual(
            sb2.conf("update.env").read_text(),
            'LIVESYNC_BUILD=1\nLIVESYNC_PUSH_TO=""\n',
        )

    def test_push_to_entry_with_a_leading_dash_is_ignored(self):
        text = self.script(
            "rpi", [v("noxys")], push_to=["-oProxyCommand=x", "--x", "ok-host", "h.1@a"]
        )
        sb = Sandbox(self)
        r = sb.run(text)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            sb.conf("update.env").read_text(),
            'LIVESYNC_BUILD=1\nLIVESYNC_PUSH_TO="ok-host h.1@a"\n',
        )
        self.assertIn("2 invalid entry(ies) in data.livesync ignored", r.stdout)
        self.assertNotIn("ProxyCommand", text)

    def test_vault_path_with_dotdot_or_double_slash_is_ignored(self):
        bad = ["/srv/../etc", "/srv/..", "/../x", "/srv//x", "//srv", "/srv/a/../b"]
        text = self.script(
            "rpi",
            [v("ok1", path="/srv/a..b/c"), v("ok2", path="/srv/.hid")]
            + [v("bad%d" % i, path=p) for i, p in enumerate(bad)],
        )
        self.assertEqual(text.count("process_vault '"), 2, text)
        self.assertIn("'/srv/a..b/c'", text)
        self.assertIn("%d invalid entry" % len(bad), text)

    def test_only_invalid_entries_write_nothing_and_never_call_the_updater(self):
        sb = Sandbox(self)
        (sb.home / ".local/lib/livesync-cli/current").mkdir(parents=True)
        r = sb.run(self.script("rpi", [v("Bad"), "notamap", v("x y")], push_to=["h1"]))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sb.calls(), [])
        self.assertFalse(sb.conf("update.env").exists())
        self.assertIn("invalid entry", r.stdout)

    def test_all_vaults_opted_out_means_no_updater_call(self):
        sb = Sandbox(self)
        (sb.home / ".local/lib/livesync-cli/current").mkdir(parents=True)
        sb.state("opt-out.d").mkdir(parents=True)
        for n in ("noxys", "jsoyer"):
            sb.state("opt-out.d", n).write_text("")
        r = sb.run(self.script("rpi", [v("noxys"), v("jsoyer")]))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sb.calls(), [])

    def test_invalid_entries_are_ignored_and_never_reach_the_shell(self):
        evil = [
            v("noxys"),
            v("Bad"),
            v("x; rm -rf /"),
            v("jsoyer", path="rel/path"),
            v("noxys"),
            v("ok", path="/a b"),
            "notamap",
        ]
        text = self.script("rpi", evil)
        self.assertNotIn("rm -rf", text)
        self.assertEqual(text.count("process_vault '"), 1)
        self.assertIn("invalid entry", text)

    def test_opt_out_guard_precedes_every_call(self):
        text = self.script("rpi", [v("noxys")])
        guard = text.index('[ -e "$STATE/opt-out" ]')
        self.assertLess(guard, text.index('"$BIN/livesync-update" </dev/null'))
        self.assertLess(guard, text.index("process_vault 'noxys'"))
        self.assertLess(guard, text.index("write_update_env 1"))

    def test_deny_wins_over_profile_and_makes_no_call(self):
        for profile, pp in (
            ("debian", "base"),
            ("mac-pro", "server"),
            ("rpi", "server"),
        ):
            text = self.script(profile, [v("noxys")], deny=True, pp=pp)
            self.assertNotIn("livesync-setup", text)
            self.assertNotIn("livesync-update", text)
            sb = Sandbox(self)
            r = sb.run(text)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(sb.calls(), [])
            marker = sb.conf("deny")
            self.assertTrue(marker.is_file(), profile)
            self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o600)
            self.assertEqual(
                marker.read_bytes(), "pos\u00e9 par chezmoi\n".encode("utf-8")
            )
        self.assertEqual(
            self.script("rpi", [v("noxys")], deny=True, os_name="windows").strip(), ""
        )

    def test_rendered_scripts_parse(self):
        for profile, os_name in (
            ("rpi", "linux"),
            ("mac-personal", "darwin"),
            ("fedora-desktop", "linux"),
        ):
            out = self.tmp / ("r-%s-%s.sh" % (profile, os_name))
            out.write_text(
                self.script(
                    profile,
                    [v("noxys", backup=True)],
                    os_name=os_name,
                    build=False,
                    push_to=["h1"],
                )
            )
            subprocess.run(["bash", "-n", str(out)], check=True)
        deny = self.tmp / "deny.sh"
        deny.write_text(self.script("rpi", [], deny=True))
        subprocess.run(["bash", "-n", str(deny)], check=True)

    def test_profile_comes_from_the_machine_profile_template(self):
        self.assertIn('includeTemplate "machine-profile"', RUN_TMPL.read_text())


class RunOnchangeExecution(Render):
    def run_script(self, sb, profile="rpi", vaults=None, env=None, **kw):
        text = self.script(
            profile, vaults if vaults is not None else [v("noxys"), v("jsoyer")], **kw
        )
        return sb.run(text, env=env)

    def test_host_opt_out_means_no_call(self):
        sb = Sandbox(self)
        sb.state("opt-out").parent.mkdir(parents=True)
        sb.state("opt-out").write_text("")
        r = self.run_script(sb)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(sb.calls(), [])
        self.assertFalse(sb.conf("update.env").exists())
        self.assertIn("uninstalled on purpose", r.stdout)

    def test_vault_opt_out_skips_only_that_vault(self):
        sb = Sandbox(self)
        (sb.state("opt-out.d")).mkdir(parents=True)
        sb.state("opt-out.d", "noxys").write_text("")
        r = self.run_script(sb)
        self.assertEqual(r.returncode, 0)
        setups = [c for c in sb.calls() if c.startswith("livesync-setup")]
        self.assertEqual(setups, ["livesync-setup --mode daemon --instance jsoyer"])
        self.assertNotIn("--force", " ".join(sb.calls()))
        self.assertIn("noxys: uninstalled on purpose", r.stdout)

    def test_without_op_still_renders_for_connect_hosts(self):
        sb = Sandbox(self)  # no `op` on PATH: Connect-only host
        self.run_script(sb)
        calls = sb.calls()
        self.assertEqual(
            len([c for c in calls if c.startswith("livesync-settings render")]),
            2,
            calls,
        )
        self.assertFalse([c for c in calls if c.startswith("op")], calls)

    def test_unattended_autoupdate_never_renders_nor_asks_op(self):
        sb = Sandbox(self, with_op=True)
        r = self.run_script(sb, vaults=[v("noxys")], env={"CHEZMOI_AUTOUPDATE": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.calls()
        self.assertFalse(
            [c for c in calls if c.startswith(("livesync-settings", "op"))], calls
        )
        self.assertIn("by hand", r.stdout)
        self.assertIn("livesync-settings render --instance noxys --from-op", r.stdout)
        self.assertTrue([c for c in calls if c.startswith("livesync-setup")], calls)

    def test_a_failed_render_still_runs_setup_for_every_vault(self):
        sb = Sandbox(self, with_op=True)
        r = self.run_script(sb, env={"FAKE_FAIL": "livesync-settings"})
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.calls()
        self.assertEqual(
            len([c for c in calls if c.startswith("livesync-settings")]), 2, calls
        )
        self.assertEqual(
            len([c for c in calls if c.startswith("livesync-setup")]), 2, calls
        )
        self.assertIn("noxys: render failed (code 5)", r.stdout)
        self.assertIn("jsoyer: render failed (code 5)", r.stdout)

    def test_render_uses_from_op_without_secret_and_comes_before_setup(self):
        sb = Sandbox(self, with_op=True)
        secret = "TEST-secret"  # what the fake `op item get` prints
        r = self.run_script(sb, vaults=[v("noxys")])
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.calls()
        self.assertIn("livesync-settings render --instance noxys --from-op", calls)
        self.assertNotIn("op whoami", calls)
        self.assertFalse(
            [c for c in calls if c.startswith("op item")], calls
        )  # the script never reads items
        self.assertNotIn(secret, " ".join(calls) + r.stdout + r.stderr)
        self.assertLess(
            calls.index("livesync-settings render --instance noxys --from-op"),
            next(i for i, c in enumerate(calls) if c.startswith("livesync-setup")),
        )
        # existing settings: nothing rendered
        sb2 = Sandbox(self, with_op=True)
        sb2.conf("noxys").mkdir(parents=True)
        sb2.conf("noxys", "settings.json").write_text("{}")
        self.run_script(sb2, vaults=[v("noxys")])
        self.assertFalse([c for c in sb2.calls() if c.startswith("livesync-settings")])

    def test_backup_timer_only_with_backup_env(self):
        sb = Sandbox(self)
        r = self.run_script(sb, vaults=[v("noxys", backup=True)])
        self.assertFalse([c for c in sb.calls() if c.startswith("vault-git-backup")])
        self.assertIn("vault-git-backup init", r.stdout)
        sb.conf("noxys").mkdir(parents=True)
        sb.conf("noxys", "backup.env").write_text("")
        self.run_script(sb, vaults=[v("noxys", backup=True)])
        self.assertIn("vault-git-backup --install-timer --instance noxys", sb.calls())

    def test_a_failed_vault_does_not_stop_the_next_one(self):
        sb = Sandbox(self)
        r = self.run_script(sb, env={"FAKE_SETUP_FAIL_FOR": "noxys"})
        self.assertEqual(r.returncode, 0)
        setups = [c for c in sb.calls() if c.startswith("livesync-setup")]
        self.assertEqual(len(setups), 2)
        self.assertIn("code 3", r.stdout)
        self.assertIn("1 vault(s) refused", r.stdout)

    def test_graphical_session_or_obsidian_config_reduces_daemon_to_cli(self):
        for how in ("DISPLAY", "obsidian"):
            sb = Sandbox(self)
            env = {"DISPLAY": ":0"} if how == "DISPLAY" else {}
            if how == "obsidian":
                (sb.home / ".config/obsidian").mkdir(parents=True)
            r = self.run_script(sb, vaults=[v("noxys", path="/srv/v")], env=env)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(
                [c for c in sb.calls() if c.startswith("livesync-setup")],
                ["livesync-setup --mode cli --instance noxys"],
                how,
            )
            self.assertIn("mirror reduced to the CLI", r.stdout)

    def test_removed_instance_is_reported_never_uninstalled(self):
        sb = Sandbox(self)
        sb.conf("gone").mkdir(parents=True)
        sb.conf("gone", "instance.env").write_text("LIVESYNC_MODE=cli\n")
        r = self.run_script(sb, vaults=[v("noxys")])
        self.assertIn(
            "gone: removed from the list, run: livesync-uninstall --instance gone",
            r.stdout,
        )
        self.assertFalse([c for c in sb.calls() if "uninstall" in c])
        # reported even with an empty list, but not when opted out
        sb2 = Sandbox(self)
        sb2.conf("gone").mkdir(parents=True)
        sb2.conf("gone", "instance.env").write_text("")
        r2 = self.run_script(sb2, vaults=[])
        self.assertIn("livesync-uninstall --instance gone", r2.stdout)
        sb3 = Sandbox(self)
        sb3.conf("gone").mkdir(parents=True)
        sb3.conf("gone", "instance.env").write_text("")
        sb3.state("opt-out.d").mkdir(parents=True)
        sb3.state("opt-out.d", "gone").write_text("")
        self.assertNotIn("gone", self.run_script(sb3, vaults=[]).stdout)


# ----------------------------------------------------------------------------------
class NoHostNames(unittest.TestCase):
    def test_no_host_name_in_this_sprints_templates_and_scripts(self):
        toml = TOML_TMPL.read_text()
        block = toml[
            toml.index("{{- /* LiveSync CLI: per-machine vault list") : toml.index(
                "{{- $opConfigFile"
            )
        ]
        for label, text in (
            ("run_onchange", RUN_TMPL.read_text()),
            ("toml block", block),
            ("agent-host-setup", AGENT_HOST.read_text()),
        ):
            for h in HOST_NAMES:
                self.assertNotIn(h, text, "%s mentions %s" % (label, h))
        self.assertNotIn(".chezmoi.hostname", RUN_TMPL.read_text())
        self.assertNotIn(".chezmoi.hostname", block)

    def test_invariant_regex_matches_nothing(self):
        # the invariant's own Verify list, when it can be read
        if not INVARIANTS.exists():
            self.skipTest(
                "private PRD INVARIANTS.md not found (set DOTFILES_NOTES to the "
                "dotfiles-notes checkout; CI has no private repo)"
            )
        names = "|".join(HOST_NAMES)
        pattern = re.compile(names)
        self.assertIsNone(pattern.search(RUN_TMPL.read_text(encoding="utf-8")))
        # the deny invariant greps this literal path
        self.assertIn("livesync-cli/deny", RUN_TMPL.read_text(encoding="utf-8"))


class IgnoreRules(Render):
    def lines(self, os_name):
        out = self.render(
            IGNORE_TMPL,
            {"machine_profile": "rpi", "package_profile": "server"},
            os_name=os_name,
        )
        return set(
            ln.strip()
            for ln in out.splitlines()
            if ln.strip() and not ln.startswith("#")
        )

    def test_windows_ignores_everything_livesync(self):
        s = self.lines("windows")
        for p in (
            ".local/bin/livesync",
            ".local/bin/livesync-*",
            ".local/bin/vault-git-backup",
            ".local/share/livesync-cli",
        ):
            self.assertIn(p, s)

    def test_macos_keeps_the_cli_and_the_updater_but_not_linux_units(self):
        s = self.lines("darwin")
        for p in (
            ".local/bin/vault-git-backup",
            ".local/share/livesync-cli/*.service",
            ".local/share/livesync-cli/*.timer",
            ".local/share/livesync-cli/*.path",
        ):
            self.assertIn(p, s)
        for p in (
            ".local/bin/livesync",
            ".local/bin/livesync-*",
            ".local/bin/livesync-update",
            ".local/share/livesync-cli",
        ):
            self.assertNotIn(p, s)

    def test_linux_ignores_none_of_it(self):
        s = self.lines("linux")
        self.assertFalse(
            [p for p in s if "livesync" in p or "vault-git-backup" in p], s
        )


class AgentHostSetupWiring(unittest.TestCase):
    def test_parses_and_documents_the_option(self):
        subprocess.run(["bash", "-n", str(AGENT_HOST)], check=True)
        text = AGENT_HOST.read_text()
        self.assertIn("--livesync", text)
        self.assertIn("livesync=", text)

    def test_default_rejection_no_unconditional_livesync_update(self):
        text = AGENT_HOST.read_text()
        self.assertNotIn(
            "livesync-update", text
        )  # the PR #90 default install is rejected
        self.assertIn("LIVESYNC_LIST[@]", text)


class ReadmeAndCi(unittest.TestCase):
    def test_rrsync_key_line_is_confined(self):
        readme = README.read_text()
        want = re.compile(
            r'command="/usr/(local/)?bin/rrsync -wo /[^"]*/\.local/share/livesync-cli/incoming",restrict,from="'
        )
        self.assertTrue(want.search(readme))
        for line in readme.splitlines():
            if 'from="' in line and ("ssh-ed25519" in line or "ssh-rsa" in line):
                self.assertRegex(line, r'command="/usr/(local/)?bin/rrsync -wo /')
        self.assertIn("test -x /usr/bin/rrsync", readme)

    def test_readme_covers_the_sections_and_copy_list(self):
        readme = README.read_text()
        for needle in (
            "Self-hosted LiveSync CLI",
            "livesync-uninstall",
            "--force",
            "vault-git-backup init",
            "--readonly-clone",
            "Syncthing",
            "linger",
            "chezmoi.toml",
            "Agent policy",
            "(`ob`)",
            "livesync-settings",
            "--from-stdin",
        ):
            self.assertIn(needle, readme, needle)
        for f in (
            "livesync livesync-setup livesync-settings livesync-uninstall livesync-update",
            "vault-git-backup",
            "cp -R dot_local/share/livesync-cli/.",
        ):
            self.assertIn(f, readme, f)

    def test_ignore_template_drops_path_units_off_linux(self):
        self.assertIn(".local/share/livesync-cli/*.path", IGNORE_TMPL.read_text())

    def test_validate_runs_every_livesync_test_and_has_the_mock_data(self):
        text = VALIDATE.read_text()
        for t in (
            "test_livesync_update",
            "test_livesync_settings",
            "test_livesync_cli",
            "test_livesync_daemon",
            "test_vault_git_backup",
            "test_livesync_chezmoi",
        ):
            self.assertIn("scripts/%s.py" % t, text, t)
        mock = text[text.index("cat > ~/.config/chezmoi/chezmoi.toml") :]
        self.assertIn("[data.livesync]", mock.split("EOF")[1])
        self.assertIn("vaults = []", mock.split("EOF")[1])


# ----------------------------------------------------------------------------------
def extract_run_block(text, step_name):
    lines = text.splitlines()
    start = next(
        i for i, ln in enumerate(lines) if ln.strip() == "- name: %s" % step_name
    )
    run = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run + 1]) - len(lines[run + 1].lstrip())
    out = []
    for ln in lines[run + 1 :]:
        if ln.strip() and (len(ln) - len(ln.lstrip())) < indent:
            break
        out.append(ln[indent:] if ln.strip() else "")
    return "\n".join(out) + "\n"


class BumpWorkflowContract(unittest.TestCase):
    def test_triggers_permissions_and_forbidden_tokens(self):
        text = BUMP.read_text()
        self.assertRegex(
            text,
            r"(?m)^on:\n  schedule:\n    - cron: '[0-9*/, ]+ [0-9*/, ]+ \* \* [0-6]'",
        )
        self.assertRegex(text, r"(?m)^  workflow_dispatch:")
        self.assertRegex(text, r"(?m)^permissions: \{\}$")
        job = text[text.index("\n  bump:") :]
        perms = re.search(r"(?m)^    permissions:\n((?:      .*\n)+)", job).group(1)
        self.assertEqual(
            sorted(ln.strip() for ln in perms.splitlines()),
            ["actions: write", "contents: write", "pull-requests: write"],
        )
        for bad in ("secrets.", "gh pr merge", "--auto", "set -x"):
            self.assertNotIn(bad, text, bad)

    def test_checkout_does_not_persist_credentials(self):
        text = BUMP.read_text()
        self.assertRegex(
            text,
            r"uses: actions/checkout@v5\n        with:\n(?:          .*\n)*?          persist-credentials: false\n",
        )
        self.assertEqual(text.count("persist-credentials"), 1)

    def test_runner_node_ships_npm_11_for_the_lockfile_refresh(self):
        # npm 10 (Node 22) dies with "Cannot read properties of null (reading
        # 'edgesOut')" on `npm install --package-lock-only` for the pinned
        # package.json; the committed lockfiles come from npm 11 (Node 24+).
        m = re.search(r"node-version: '(\d+)'", BUMP.read_text())
        self.assertIsNotNone(m)
        self.assertGreaterEqual(int(m.group(1)), 24)

    def test_header_warns_that_the_bot_owns_the_branch(self):
        head = BUMP.read_text().split("\non:\n")[0]
        self.assertIn("livesync/pin-bump", head)
        self.assertIn("--force-with-lease", head)
        self.assertRegex(head, r"overwrites? (any )?human")

    def test_no_expression_inside_run_except_token_via_env(self):
        text = BUMP.read_text()
        run = extract_run_block(text, "Propose the pin bump")
        self.assertNotIn("${{", run)
        self.assertRegex(text, r"env:\n          GH_TOKEN: \$\{\{ github\.token \}\}")
        self.assertEqual(len(re.findall(r"\$\{\{", text)), 1)

    def test_tag_pattern_matches_pin_env_and_the_invariant(self):
        run = extract_run_block(BUMP.read_text(), "Propose the pin bump")
        pattern = r"[0-9]+\.[0-9]+\.[0-9]+(-patch[0-9]+)?-cli$"
        self.assertIn("tag_re='^%s'" % pattern, run)
        if INVARIANTS.exists():
            self.assertIn(pattern, INVARIANTS.read_text().replace("[.]", r"\."))

    def test_refresh_lock_dispatch_and_single_pushed_branch(self):
        run = extract_run_block(BUMP.read_text(), "Propose the pin bump")
        self.assertIn("livesync-update --refresh-lock", run)
        self.assertIn('gh workflow run validate.yml --ref "$branch"', run)
        self.assertIn("branch=livesync/pin-bump", run)
        pushes = [ln for ln in run.splitlines() if "git push" in ln]
        self.assertEqual(len(pushes), 1, pushes)
        self.assertIn(
            'git push --force-with-lease="$branch" origin "$branch"', pushes[0]
        )
        self.assertNotIn("main", pushes[0])
        self.assertNotIn("--force ", run)

    def test_yaml_parses_when_pyyaml_exists(self):
        try:
            import yaml  # type: ignore
        except ImportError:
            return  # the textual assertions above cover the same contract
        doc = yaml.safe_load(BUMP.read_text())
        self.assertEqual(doc["permissions"], {})
        triggers = doc.get("on", doc.get(True))
        self.assertIn("workflow_dispatch", triggers)
        self.assertEqual(
            doc["jobs"]["bump"]["permissions"],
            {"contents": "write", "pull-requests": "write", "actions": "write"},
        )


class BumpWorkflowRun(unittest.TestCase):
    SHA = "a" * 40

    def sandbox(self, current, tags, pr="", staged=True):
        tmp = Path(tempfile.mkdtemp(prefix="lsbump-"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        repo = tmp / "repo"
        (repo / "dot_local/share/livesync-cli").mkdir(parents=True)
        (repo / "dot_local/bin").mkdir(parents=True)
        pin = repo / "dot_local/share/livesync-cli/pin.env"
        pin.write_text(
            "LIVESYNC_REPO=https://github.com/vrtmrz/obsidian-livesync\n"
            "LIVESYNC_TAG=%s\nLIVESYNC_COMMIT=%s\nNODE_MIN=22.22.0\n"
            % (current, "0" * 40)
        )
        log = tmp / "calls.log"
        log.write_text("")
        (repo / "dot_local/bin/executable_livesync-update").write_text(
            'echo "update $* share=$LIVESYNC_SHARE" >> "%s"\n' % log
        )
        fake = tmp / "fake"
        fake.mkdir()
        (fake / "gh").write_text(
            "#!/bin/sh\n"
            'echo "gh $*" >> "%(log)s"\n'
            'case "$1 $2" in\n'
            '  "api repos/vrtmrz/obsidian-livesync/tags") printf "%%s\\n" %(tags)s;;\n'
            '  "api repos/vrtmrz/obsidian-livesync/commits/"*) echo %(sha)s;;\n'
            '  "pr list") echo "%(pr)s";;\n'
            "esac\n"
            "exit 0\n"
            % {
                "log": log,
                "tags": " ".join("'%s'" % t for t in tags),
                "sha": self.SHA,
                "pr": pr,
            }
        )
        # The credential header, when present, is logged on its own "authenv" line so the tests can
        # tell which git subcommand received it and that it never shows up in argv.
        (fake / "git").write_text(
            '#!/bin/sh\necho "git $*" >> "%(log)s"\n'
            '[ -n "${GIT_CONFIG_COUNT:-}" ] && echo "authenv $1 count=$GIT_CONFIG_COUNT key=$GIT_CONFIG_KEY_0 value=$GIT_CONFIG_VALUE_0" >> "%(log)s"\n'
            '[ "$1 $2 $3" = "diff --cached --quiet" ] && exit %(diff)d\nexit 0\n'
            % {"log": log, "diff": 1 if staged else 0}
        )
        (fake / "npm").write_text('#!/bin/sh\necho "npm $*" >> "%s"\nexit 0\n' % log)
        for f in fake.iterdir():
            f.chmod(0o755)
        for t in (
            "bash",
            "sh",
            "sed",
            "awk",
            "sort",
            "tail",
            "head",
            "cut",
            "grep",
            "mv",
            "cat",
            "printf",
            "env",
            "base64",
            "tr",
        ):
            found = shutil.which(t)
            if found and not (fake / t).exists():
                os.symlink(found, str(fake / t))
        return repo, fake, log, pin

    def run_bump(self, repo, fake):
        script = repo.parent / "bump.sh"
        script.write_text(extract_run_block(BUMP.read_text(), "Propose the pin bump"))
        return subprocess.run(
            ["bash", str(script)],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=60,
            env={"PATH": str(fake), "GH_TOKEN": "TEST-token", "LANG": "C"},
        )

    TAGS = ["1.0.53-cli", "1.0.54-cli", "1.0.55-beta1-cli", "1.0.54-patch1-cli"]

    def test_picks_the_newest_release_and_opens_one_pr(self):
        repo, fake, log, pin = self.sandbox("1.0.53-cli", self.TAGS)
        r = self.run_bump(repo, fake)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = pin.read_text()
        self.assertIn("LIVESYNC_TAG=1.0.54-patch1-cli\n", text)
        self.assertIn("LIVESYNC_COMMIT=%s\n" % self.SHA, text)
        self.assertIn("NODE_MIN=22.22.0", text)
        calls = log.read_text()
        self.assertIn("--refresh-lock", calls)
        self.assertIn(
            "git push --force-with-lease=livesync/pin-bump origin livesync/pin-bump",
            calls,
        )
        self.assertEqual(calls.count("gh pr create"), 1)
        self.assertNotIn("gh pr edit", calls)
        self.assertNotIn("gh pr merge", calls)
        self.assertIn("gh workflow run validate.yml --ref livesync/pin-bump", calls)

    def test_updates_the_open_pr_instead_of_a_second_one(self):
        repo, fake, log, _ = self.sandbox("1.0.53-cli", self.TAGS, pr="7")
        r = self.run_bump(repo, fake)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = log.read_text()
        self.assertNotIn("gh pr create", calls)
        self.assertIn("gh pr edit 7", calls)

    def test_current_tag_already_newest_does_nothing(self):
        repo, fake, log, pin = self.sandbox("1.0.54-patch1-cli", self.TAGS)
        before = pin.read_text()
        r = self.run_bump(repo, fake)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = log.read_text()
        self.assertNotIn("git push", calls)
        self.assertNotIn("gh pr", calls)
        self.assertNotIn("git checkout", calls)
        self.assertEqual(pin.read_text(), before)

    def test_token_reaches_git_only_on_fetch_and_push_never_in_argv(self):
        import base64

        repo, fake, log, _ = self.sandbox("1.0.53-cli", self.TAGS)
        r = self.run_bump(repo, fake)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = log.read_text().splitlines()
        token = "TEST-token"
        encoded = base64.b64encode(("x-access-token:%s" % token).encode()).decode()
        argv_lines = [ln for ln in calls if not ln.startswith("authenv ")]
        for ln in argv_lines:
            self.assertNotIn(token, ln)
            self.assertNotIn(encoded, ln)
            self.assertNotRegex(ln, r"(?i)authorization|extraheader")
        self.assertNotIn(token, r.stdout + r.stderr)
        self.assertNotIn(encoded, r.stdout + r.stderr)
        auth = [ln for ln in calls if ln.startswith("authenv ")]
        self.assertEqual(sorted(ln.split()[1] for ln in auth), ["fetch", "push"], auth)
        for ln in auth:
            self.assertIn(
                "count=1 key=http.https://github.com/.extraheader "
                "value=AUTHORIZATION: basic %s" % encoded,
                ln,
            )

    def test_nothing_to_commit_does_not_push_or_open_a_pr(self):
        repo, fake, log, _ = self.sandbox("1.0.53-cli", self.TAGS, staged=False)
        r = self.run_bump(repo, fake)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing to commit", r.stdout)
        calls = log.read_text()
        self.assertNotIn("git push", calls)
        self.assertNotIn("git commit", calls)
        self.assertNotIn("gh pr", calls)
        self.assertNotIn("gh workflow run", calls)

    def test_prerelease_only_is_not_a_bump(self):
        repo, fake, log, _ = self.sandbox(
            "1.0.53-cli", ["1.0.53-cli", "1.0.55-beta1-cli"]
        )
        self.run_bump(repo, fake)
        self.assertNotIn("git push", log.read_text())


if __name__ == "__main__":
    unittest.main()
