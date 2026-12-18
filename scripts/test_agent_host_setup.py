#!/usr/bin/env python3
"""agent-host-setup: shared mise template, merge of missing tools, bashrc block."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_agent-host-setup"
TEMPLATE = ROOT / "dot_local/share/agent-host/mise-agents.toml"
TOOLS = ("bash sh sed grep awk cat cut head tail tr dirname mkdir rm mv cp chmod "
         "stat cmp mktemp date id env printf ls sort python3 ldconfig jq curl git").split()


class Sandbox:
    def __init__(self, test):
        self.tmp = Path(tempfile.mkdtemp(prefix="agenthost-"))
        test.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for t in TOOLS:
            found = shutil.which(t) or (f"/sbin/{t}" if os.path.exists(f"/sbin/{t}") else None)
            if found:
                os.symlink(found, str(self.bin / t))
        self.log = self.tmp / "calls.log"
        self.log.write_text("")
        # mise stub: logs its calls, installs nothing.
        mise = self.bin / "mise"
        mise.write_text('#!/bin/sh\necho "mise $*" >> "%s"\n' % self.log)
        mise.chmod(0o755)
        # install-ai stub: owns nothing, logs its calls.
        ai = self.bin / "install-ai"
        ai.write_text('#!/bin/sh\n[ "$1" = --list-owned ] && exit 0\n'
                      'echo "install-ai $*" >> "%s"\n' % self.log)
        ai.chmod(0o755)
        self.config = self.home / ".config/mise/config.toml"
        self.bashrc = self.home / ".bashrc"
        self.bashrc.write_text("# user rc\n")
        self.env = {
            "HOME": str(self.home), "USER": "agent", "LANG": "C",
            "PATH": str(self.bin),
            "AGENT_HOST_TEMPLATE": str(TEMPLATE),
            "MISE_GLOBAL_CONFIG_FILE": str(self.config),
            "AGENT_HOST_BASHRC": str(self.bashrc),
            "AGENT_HOST_NO_PREREQS": "1",
            "AGENT_HOST_AGENT_FILE": str(self.home / ".config/agent-host/agent"),
        }
        self.agent_file = self.home / ".config/agent-host/agent"

    def run(self, *args):
        return subprocess.run(["bash", str(SCRIPT), *args], env=self.env,
                              capture_output=True, text=True, timeout=60)


@unittest.skipIf(os.geteuid() == 0, "the script refuses root")
class AgentHostSetup(unittest.TestCase):
    def test_parses(self):
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)

    def test_template_keeps_the_known_pitfalls(self):
        t = TEMPLATE.read_text()
        # pi/claude/codex/copilot/omp are owned by install-ai, not by mise.
        self.assertNotIn("@mariozechner", t.replace("the @mariozechner scope", ""))
        self.assertIn('"aqua:rtk-ai/rtk" = "1.1.0"', t)
        # opencode v1 must stay `opencode`: opencode-ai is listed before @opencode/cli.
        self.assertLess(t.index('"npm:opencode-ai"'), t.index('"npm:@opencode/cli"'))
        for pkg in ("opencode-ai", "@opencode/cli"):
            line = next(l for l in t.splitlines() if pkg in l and "=" in l and not l.startswith("#"))
            # mise's default installer (aube) ignores npm_args and skips
            # postinstall: the per-package allowance is `allow_builds`.
            self.assertIn(f'allow_builds = ["{pkg}"]', line)
            self.assertNotIn("--ignore-scripts=false", line)
            self.assertNotIn("allow_builds = true", line)
        self.assertNotIn("npm.package_manager", "\n".join(
            l for l in t.splitlines() if not l.startswith("#")))

    def test_fresh_host_gets_template_and_bashrc_block(self):
        sb = Sandbox(self)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sb.config.read_text(), TEMPLATE.read_text())
        rc = sb.bashrc.read_text()
        self.assertIn("# >>> agent-host (managed by agent-host-setup) >>>", rc)
        self.assertIn('$HOME/.local/share/mise/shims:$HOME/.local/bin:$HOME/.grok/bin', rc)
        self.assertIn("MISE_DATA_DIR=", rc)
        self.assertIn("mise install -y", sb.log.read_text())
        # Second run: nothing duplicated.
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sb.bashrc.read_text().count(">>> agent-host"), 1)
        self.assertEqual(sb.config.read_text(), TEMPLATE.read_text())

    def test_existing_config_only_gains_missing_tools(self):
        sb = Sandbox(self)
        sb.config.parent.mkdir(parents=True)
        sb.config.write_text('[tools]\nnode = "22"\n"npm:@openai/codex" = "0.1.0"\n\n'
                             '[settings]\nall_compile = false\n')
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = sb.config.read_text()
        self.assertIn('node = "22"', c)                       # kept
        self.assertIn('"npm:@openai/codex" = "0.1.0"', c)     # kept, not bumped
        self.assertEqual(c.count('"npm:@openai/codex"'), 1)
        self.assertIn('"npm:opencode-ai"', c)                 # added
        self.assertNotIn('getpaseo', c)                       # Paseo is npm -g, never mise
        # Added inside [tools], before [settings].
        self.assertLess(c.index('"npm:opencode-ai"'), c.index("[settings]"))
        self.assertTrue(Path(str(sb.config) + ".bak-agent-host").exists())

    def _chezmoi_managed(self, sb):
        chez = sb.bin / "chezmoi"
        chez.write_text('#!/bin/sh\n[ "$1" = source-path ] && echo /src/config.toml.tmpl\n')
        chez.chmod(0o755)
        sb.confd = sb.home / ".config/mise/conf.d/agent-host.toml"

    def test_chezmoi_managed_config_gets_additions_in_confd(self):
        sb = Sandbox(self)
        self._chezmoi_managed(sb)
        sb.config.parent.mkdir(parents=True)
        base = '[tools]\nnode = "22"\n"npm:@openai/codex" = "0.1.0"\n'
        sb.config.write_text(base)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sb.config.read_text(), base)          # chezmoi's file untouched
        c = sb.confd.read_text()
        self.assertTrue(c.startswith("[tools]"))
        self.assertNotIn('getpaseo', c)
        self.assertIn('"npm:opencode-ai"', c)                  # missing template tool
        self.assertNotIn('"npm:@openai/codex"', c)             # already in config.toml
        self.assertIn("mise trust -q %s" % sb.confd, sb.log.read_text())
        # Idempotent.
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sb.confd.read_text(), c)
        self.assertEqual(sb.config.read_text(), base)
        r = sb.run("--check")
        self.assertIn("missing tools  none", r.stdout)

    def test_unmanaged_config_still_edited_in_place(self):
        sb = Sandbox(self)
        chez = sb.bin / "chezmoi"
        chez.write_text("#!/bin/sh\nexit 1\n")
        chez.chmod(0o755)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"npm:opencode-ai"', sb.config.read_text())
        self.assertFalse((sb.home / ".config/mise/conf.d").exists())

    def test_check_reports_without_changing(self):
        sb = Sandbox(self)
        r = sb.run("--check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("missing tools", r.stdout)
        self.assertIn("bashrc", r.stdout)
        self.assertFalse(sb.config.exists())
        self.assertEqual(sb.bashrc.read_text(), "# user rc\n")
        # Nothing missing is not an error (pipefail on an empty grep).
        sb.run("--no-rtk")
        r = sb.run("--check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("missing tools  none", r.stdout)

    def test_hand_written_bashrc_pins_are_left_alone(self):
        sb = Sandbox(self)
        sb.bashrc.write_text('export PATH="$HOME/.local/share/mise/shims:$PATH"\n'
                             'export MISE_DATA_DIR="$HOME/.local/share/mise"\n')
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(">>> agent-host", sb.bashrc.read_text())

    def test_vendor_installers_only_with_flag(self):
        sb = Sandbox(self)
        r = sb.run("--no-rtk")
        self.assertIn("grok missing", r.stderr)
        self.assertIn("https://x.ai/cli/install.sh", r.stderr)
        r = sb.run("--no-rtk", "--vendor", "--dry-run")
        self.assertIn("curl -fsSL https://x.ai/cli/install.sh | bash", r.stdout)

    # --- LiveSync (step 9, opt-in) -------------------------------------------
    def _fake_livesync(self, sb, check_out=""):
        d = sb.home / ".local/bin"
        d.mkdir(parents=True, exist_ok=True)
        for name in ("livesync-setup", "livesync-update"):
            f = d / name
            body = '#!/bin/sh\necho "%s $*" >> "%s"\n' % (name, sb.log)
            if name == "livesync-setup" and check_out:
                body += 'case "$1" in --check) cat <<\'EOT\'\n%s\nEOT\n;; esac\n' % check_out
            f.write_text(body)
            f.chmod(0o755)

    def test_livesync_is_opt_in(self):
        sb = Sandbox(self)
        self._fake_livesync(sb)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        log = sb.log.read_text()
        self.assertNotIn("livesync-setup", log)
        self.assertNotIn("livesync-update", log)

    def test_livesync_dry_run_shows_one_daemon_call_per_vault(self):
        sb = Sandbox(self)
        r = sb.run("--no-rtk", "--dry-run", "--livesync", "noxys,jsoyer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("livesync-setup --mode daemon --instance noxys", r.stdout)
        self.assertIn("livesync-setup --mode daemon --instance jsoyer", r.stdout)
        self.assertNotIn("livesync-update", r.stdout)

    def test_livesync_bad_names_refused_before_any_action(self):
        for arg, code in (("noxys,Bad_Name", 2), ("noxys,work", 4), ("noxys,,x", 2)):
            sb = Sandbox(self)
            self._fake_livesync(sb)
            r = sb.run("--no-rtk", "--livesync", arg)
            self.assertEqual(r.returncode, code, (arg, r.stderr))
            self.assertEqual(sb.log.read_text(), "", arg)
            self.assertFalse(sb.config.exists(), arg)

    def test_livesync_real_run_prints_stdin_command_then_rerun(self):
        sb = Sandbox(self)
        self._fake_livesync(sb)
        r = sb.run("--no-rtk", "--livesync", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("livesync-setup --mode daemon --instance noxys", sb.log.read_text())
        out = r.stdout
        stdin_cmd = out.index("--from-stdin")
        rerun = out.index("livesync-setup --mode daemon --instance noxys", stdin_cmd)
        self.assertLess(stdin_cmd, rerun)
        self.assertIn("secret-read --item op://Infra/LiveSync-Noxys", out)
        self.assertNotIn("op item get", out)
        self.assertNotIn("Private", out)
        # Settings present: no hint for that vault.
        (sb.home / ".config/livesync-cli/noxys").mkdir(parents=True)
        (sb.home / ".config/livesync-cli/noxys/settings.json").write_text("{}")
        r = sb.run("--no-rtk", "--livesync", "noxys")
        self.assertNotIn("--from-stdin", r.stdout)

    def test_livesync_check_line(self):
        sb = Sandbox(self)
        r = sb.run("--check")
        self.assertIn("livesync=absent", r.stdout)
        self._fake_livesync(sb, "version=x\ninstance=noxys\nunit=active\nsettings=0600\n"
                                "instance=jsoyer\nunit=inactive\nsettings=missing")
        r = sb.run("--check")
        self.assertIn("livesync=noxys:active,jsoyer:inactive+settings-missing", r.stdout)


    def test_livesync_check_distinguishes_error_from_none(self):
        sb = Sandbox(self)
        self._fake_livesync(sb, "version=x")
        self.assertIn("livesync=none", sb.run("--check").stdout)
        # A livesync-setup whose --check fails must not read as "no instance".
        failing = sb.home / ".local/bin/livesync-setup"
        failing.write_text('#!/bin/sh\necho "livesync-setup $*" >> "%s"\n'
                           'case "$1" in --check) echo "boom" >&2; exit 3;; esac\n' % sb.log)
        failing.chmod(0o755)
        out = sb.run("--check").stdout
        self.assertIn("livesync=error", out)
        self.assertNotIn("livesync=none", out)
        # A failing --check that still lists instances (linger missing) keeps the summary.
        failing.write_text('#!/bin/sh\ncase "$1" in --check) printf "instance=noxys\\nunit=inactive\\n'
                           'settings=0600\\n"; exit 1;; esac\n')
        out = sb.run("--check").stdout
        self.assertIn("livesync=noxys:inactive (check=1)", out)
        self.assertNotIn("livesync=error", out)

    def test_livesync_hyphenated_name_prints_the_settings_item_name(self):
        sb = Sandbox(self)
        self._fake_livesync(sb)
        r = sb.run("--no-rtk", "--livesync", "my-vault")
        self.assertEqual(r.returncode, 0, r.stderr)
        name = "my-vault"
        expected = "LiveSync-" + name.capitalize()  # same rule as livesync-settings
        self.assertEqual(expected, "LiveSync-My-vault")
        self.assertIn("secret-read --item op://Infra/%s " % expected, r.stdout)

    # --- One channel per AI CLI (owned by install-ai) ------------------------
    OWNED = "claude copilot codex grok pi omp agy".split()
    MISE_OF = {
        "claude": "npm:@anthropic-ai/claude-code", "codex": "npm:@openai/codex",
        "copilot": "npm:@github/copilot", "pi": "npm:@earendil-works/pi-coding-agent",
        "omp": "npm:@oh-my-pi/pi-coding-agent",
    }

    def _stub(self, sb, name, body):
        f = sb.bin / name
        f.write_text("#!/bin/sh\n" + body)
        f.chmod(0o755)

    def _one_channel_sandbox(self, native, install_rc=0, uninstall_rc=0, reshim_rc=0,
                             mise_install_rc=0, ls_rc=0, list_owned_rc=0):
        """mise stub with state (ls/uninstall), install-ai stub, native stubs."""
        sb = Sandbox(self)
        sb.installed = sb.tmp / "installed.txt"
        sb.installed.write_text("".join("%s 1.0.0\n" % t for t in self.MISE_OF.values())
                                + "npm:opencode-ai 1.19.6\n")
        self._stub(sb, "mise", (
            'echo "mise $*" >> "%s"\n'
            'case "$1" in\n'
            '  ls) [ %d -eq 0 ] || exit %d; cat "%s" ;;\n'
            '  uninstall) [ %d -eq 0 ] || exit %d\n'
            '    awk -v t="$3" \'$1 != t\' "%s" > "%s.n" && mv "%s.n" "%s" ;;\n'
            '  reshim) exit %d ;;\n'
            '  install) exit %d ;;\n'
            'esac\n' % ((sb.log, ls_rc, ls_rc, sb.installed, uninstall_rc, uninstall_rc) + (sb.installed,) * 4
                        + (reshim_rc, mise_install_rc))))
        self._stub(sb, "install-ai", (
            'if [ "$1" = --list-owned ]; then [ %d -eq 0 ] || exit %d; printf "%%s\\n" %s; exit 0; fi\n'
            'echo "install-ai $*" >> "%s"\nexit %d\n'
            % (list_owned_rc, list_owned_rc, " ".join(self.OWNED), sb.log, install_rc)))
        for cli, ok in native.items():
            self._stub(sb, cli, 'echo "%s $*" >> "%s"\nexit %d\n' % (cli, sb.log, 0 if ok else 1))
        sb.config.parent.mkdir(parents=True)
        sb.config.write_text("[tools]\n" + "".join('"%s" = "1.0.0"\n' % t
                             for t in self.MISE_OF.values()) + '"npm:opencode-ai" = "1.19.6"\n')
        return sb

    def test_template_declares_no_owned_cli(self):
        # Owned names come from install-ai itself, never a hardcoded list.
        out = subprocess.run(["bash", str(ROOT / "dot_local/bin/executable_install-ai"),
                              "--list-owned"], capture_output=True, text=True, timeout=30)
        owned = out.stdout.split()
        self.assertTrue(owned)
        t = "\n".join(l for l in TEMPLATE.read_text().splitlines() if not l.lstrip().startswith("#"))
        for tool in self.MISE_OF.values():
            self.assertNotIn(tool, t)
        for cli in owned:
            self.assertNotRegex(t, r'"[^"]*\b%s\b[^"]*"\s*=' % cli.replace("-", r"\-"))

    def test_mise_copy_removed_only_after_native_answers(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF})
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        log = sb.log.read_text()
        self.assertLess(log.index("install-ai"), log.index("mise install -y"))
        for tool in self.MISE_OF.values():
            self.assertIn("mise uninstall --all %s" % tool, log)
            self.assertNotIn('"%s"' % tool, sb.config.read_text())   # pin dropped
        self.assertNotIn("mise uninstall --all npm:opencode-ai", log)  # not owned
        self.assertIn('"npm:opencode-ai"', sb.config.read_text())
        # Idempotent: a second run has nothing left to migrate.
        sb.log.write_text("")
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("mise uninstall", sb.log.read_text())

    def test_mise_copy_kept_when_native_does_not_answer(self):
        native = {c: True for c in self.MISE_OF}
        native["claude"] = False
        sb = self._one_channel_sandbox(native)
        r = sb.run("--no-rtk")
        self.assertNotEqual(r.returncode, 0)
        log = sb.log.read_text()
        self.assertNotIn("mise uninstall --all npm:@anthropic-ai/claude-code", log)
        self.assertIn('"npm:@anthropic-ai/claude-code"', sb.config.read_text())
        self.assertIn("mise uninstall --all npm:@openai/codex", log)

    def test_failed_native_install_keeps_mise_copy_and_names_next_command(self):
        sb = self._one_channel_sandbox({}, install_rc=1)
        r = sb.run("--no-rtk")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("mise uninstall", sb.log.read_text())
        self.assertIn("claude", r.stderr)
        self.assertIn("install-ai --only claude", r.stderr)
        for tool in self.MISE_OF.values():
            self.assertIn(tool, sb.installed.read_text())
            self.assertIn('"%s"' % tool, sb.config.read_text())

    def test_migration_runs_before_mise_install_even_if_that_fails(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF}, mise_install_rc=1)
        r = sb.run("--no-rtk")
        self.assertNotEqual(r.returncode, 0)
        log = sb.log.read_text()
        self.assertIn("mise uninstall --all npm:@anthropic-ai/claude-code", log)
        self.assertLess(log.index("mise uninstall"), log.index("mise install -y"))
        self.assertIn("removing the mise copy", r.stdout)       # outcome visible
        self.assertIn("mise install", r.stderr)                 # and the failure named

    def test_migration_failure_still_reported_when_mise_install_fails(self):
        native = {c: True for c in self.MISE_OF}
        native["claude"] = False
        sb = self._one_channel_sandbox(native, mise_install_rc=1)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 1)
        self.assertIn("install-ai --only claude", r.stderr)
        self.assertIn("mise install", r.stderr)

    def test_uninstall_failure_keeps_pin_fails_and_names_next_command(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF}, uninstall_rc=1)
        r = sb.run("--no-rtk")
        self.assertNotEqual(r.returncode, 0)
        for tool in self.MISE_OF.values():
            self.assertIn('"%s"' % tool, sb.config.read_text())   # no pin dropped
        self.assertIn("claude", r.stderr)
        self.assertIn("mise uninstall --all npm:@anthropic-ai/claude-code", r.stderr)
        self.assertNotIn("install-ai --only claude", r.stderr)   # native copy is fine

    def test_pin_dropped_after_uninstall_then_reshim_nonfatal(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF}, reshim_rc=1)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        log = sb.log.read_text()
        self.assertIn("mise reshim", log)
        self.assertGreater(log.rindex("mise reshim"), log.index("mise uninstall"))
        self.assertNotIn("npm:@openai/codex", sb.config.read_text())

    def test_drop_pin_backs_up_and_only_touches_tools_section(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF})
        sb.config.write_text('[tools]\n"npm:@openai/codex" = "1.0.0"\nnode = "22"\n'
                             '[env]\n"npm:@openai/codex" = "keep-me"\n')
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = sb.config.read_text()
        self.assertNotIn('"npm:@openai/codex" = "1.0.0"', c)
        self.assertIn('[env]\n"npm:@openai/codex" = "keep-me"\n', c)
        self.assertIn('node = "22"', c)
        bak = Path(str(sb.config) + ".bak-agent-host-migrate")
        self.assertIn('"npm:@openai/codex" = "1.0.0"', bak.read_text())

    def test_migration_backup_is_made_once_and_keeps_the_merge_backup(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF})
        original = sb.config.read_text()
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        # The merge step's backup is the untouched original...
        self.assertEqual(Path(str(sb.config) + ".bak-agent-host").read_text(), original)
        # ...and the migration backup holds every pin dropped this run.
        bak = Path(str(sb.config) + ".bak-agent-host-migrate").read_text()
        for tool in self.MISE_OF.values():
            self.assertIn('"%s"' % tool, bak)

    def test_owned_pin_left_in_chezmoi_managed_config_fails_loudly(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF})
        self._chezmoi_managed(sb)
        r = sb.run("--no-rtk")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(str(sb.config), r.stderr)
        self.assertIn("npm:@openai/codex", r.stderr)
        self.assertIn("config.toml.tmpl", r.stderr)
        self.assertIn("chezmoi-managed", r.stderr)
        self.assertIn('"npm:@openai/codex"', sb.config.read_text())   # never edited
        # The copy stays: uninstalling it would leave the pin without any copy.
        self.assertNotIn("mise uninstall", sb.log.read_text())
        self.assertIn("npm:@openai/codex", sb.installed.read_text())

    def test_unquoted_leftover_pin_is_found_too(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF})
        self._chezmoi_managed(sb)
        sb.config.write_text("[tools]\nnpm:@openai/codex = '1'\n")
        r = sb.run("--no-rtk")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("npm:@openai/codex", r.stderr)
        self.assertNotIn("mise uninstall --all npm:@openai/codex", sb.log.read_text())

    def test_kept_cli_is_reported_once_not_as_leftover_pin(self):
        native = {c: True for c in self.MISE_OF}
        native["claude"] = False
        sb = self._one_channel_sandbox(native)
        r = sb.run("--no-rtk")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("remove the pin", r.stderr)

    def test_mise_shim_is_not_a_native_copy(self):
        native = {c: True for c in self.MISE_OF}
        del native["claude"]
        sb = self._one_channel_sandbox(native)
        shims = sb.home / ".local/share/mise/shims"
        shims.mkdir(parents=True)
        shim = shims / "claude"
        shim.write_text("#!/bin/sh\nexit 0\n")
        shim.chmod(0o755)
        sb.env["PATH"] = "%s/:%s" % (shims, sb.bin)     # trailing slash: not the plain string
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("mise uninstall --all npm:@anthropic-ai/claude-code", sb.log.read_text())
        self.assertIn('"npm:@anthropic-ai/claude-code"', sb.config.read_text())

    def test_mise_ls_failure_touches_nothing_and_fails(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF}, ls_rc=1)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 1)
        self.assertIn("mise ls failed", r.stderr)
        self.assertNotIn("mise uninstall", sb.log.read_text())
        self.assertFalse(Path(str(sb.config) + ".bak-agent-host-migrate").exists())
        for tool in self.MISE_OF.values():
            self.assertIn('"%s" = "1.0.0"' % tool, sb.config.read_text())

    def test_list_owned_failure_fails_with_next_command_and_keeps_pins(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF}, list_owned_rc=1)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 1)
        self.assertIn("chezmoi apply", r.stderr)
        self.assertNotIn("mise uninstall", sb.log.read_text())
        self.assertFalse(Path(str(sb.config) + ".bak-agent-host-migrate").exists())
        for tool in self.MISE_OF.values():
            self.assertIn('"%s" = "1.0.0"' % tool, sb.config.read_text())

    def test_missing_install_ai_fails_with_next_command(self):
        sb = Sandbox(self)
        (sb.bin / "install-ai").unlink()
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 1)
        self.assertIn("install-ai not found", r.stderr)
        self.assertIn("chezmoi apply", r.stderr)

    def _pinned_by_hand(self, text, installed=True):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF})
        sb.config.write_text("[tools]\n" + text)
        if not installed:
            sb.installed.write_text("npm:opencode-ai 1.19.6\n")
        return sb

    def test_single_quoted_pin_is_dropped(self):
        sb = self._pinned_by_hand("'npm:@openai/codex' = \"1.0.0\"\nnode = \"22\"\n")
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("openai/codex", sb.config.read_text().split("[tools]", 1)[1])
        self.assertIn('node = "22"', sb.config.read_text())

    def test_commented_pin_is_not_a_pin(self):
        sb = self._pinned_by_hand('# "npm:@openai/codex" = "1.0.0"\n', installed=False)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("mise uninstall", sb.log.read_text())

    def test_pins_in_forms_we_do_not_edit_fail_without_editing(self):
        forms = ['[tools."npm:@openai/codex"]\nversion = "1"\n',
                 "[tools.'npm:@openai/codex']\nversion = \"1\"\n",
                 '"npm:@openai/codex" = {\n  version = "1"\n}\n',
                 '"npm:@openai/codex" = [\n  "1"\n]\n']
        for text in forms:
            with self.subTest(text=text):
                sb = self._pinned_by_hand(text)
                r = sb.run("--no-rtk")
                self.assertEqual(r.returncode, 1)
                self.assertIn("remove it by hand", r.stderr)
                self.assertIn(text, sb.config.read_text())          # not edited
                self.assertFalse(Path(str(sb.config) + ".bak-agent-host-migrate").exists())
                self.assertNotIn("mise uninstall --all npm:@openai/codex", sb.log.read_text())

    def test_version_probe_is_bounded_when_timeout_exists(self):
        sb = self._one_channel_sandbox({c: True for c in self.MISE_OF})
        self._stub(sb, "timeout", 'echo "timeout $*" >> "%s"\nshift\nexec "$@"\n' % sb.log)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(sb.log.read_text(), r"timeout \d+ claude --version")

    def test_mise_owned_names_are_all_owned_by_install_ai(self):
        out = subprocess.run(["bash", str(ROOT / "dot_local/bin/executable_install-ai"),
                              "--list-owned"], capture_output=True, text=True, timeout=30)
        owned = set(out.stdout.split())
        block = SCRIPT.read_text().split("MISE_OWNED=(", 1)[1].split("\n)", 1)[0]
        names = [l.strip().strip('"').split("|")[0] for l in block.splitlines() if "|" in l]
        self.assertTrue(names)
        for n in names:
            self.assertIn(n, owned)

    # --- Canary round 1: what the user's shell resolves, not the script's PATH ---
    def _interactive_path(self, sb, native_claude_first=False, npm_ok=False):
        """A broken npm claude AND a working native one, ordered by ~/.bashrc."""
        npm = sb.home / ".npm-global/bin"
        loc = sb.home / ".local/bin"
        for d, rc in ((npm, 0 if npm_ok else 1), (loc, 0)):
            d.mkdir(parents=True, exist_ok=True)
            f = d / "claude"
            f.write_text('#!/bin/sh\necho "claude-%s $*" >> "%s"\nexit %d\n' % (d.parent.name, sb.log, rc))
            f.chmod(0o755)
        order = "$HOME/.local/bin:$HOME/.npm-global/bin" if native_claude_first \
            else "$HOME/.npm-global/bin:$HOME/.local/bin"
        # Hand-written block (the script adds none), then the user's own PATH line.
        sb.bashrc.write_text('export PATH="$HOME/.local/share/mise/shims:$PATH"\n'
                             'export MISE_DATA_DIR="$HOME/.local/share/mise"\n'
                             'export PATH="%s:$PATH"\n' % order)

    def test_first_interactive_copy_broken_keeps_mise_copy(self):
        native = {c: True for c in self.MISE_OF}
        del native["claude"]
        sb = self._one_channel_sandbox(native)
        self._interactive_path(sb)          # ~/.npm-global/bin before ~/.local/bin
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertNotIn("mise uninstall --all npm:@anthropic-ai/claude-code", sb.log.read_text())
        self.assertIn('"npm:@anthropic-ai/claude-code"', sb.config.read_text())
        self.assertIn("npm:@anthropic-ai/claude-code", sb.installed.read_text())
        self.assertIn(str(sb.home / ".npm-global/bin/claude"), r.stderr)   # names the culprit
        self.assertIn("install-ai --only claude", r.stderr)
        # The other CLIs still migrate.
        self.assertIn("mise uninstall --all npm:@openai/codex", sb.log.read_text())

    def test_first_interactive_copy_working_migrates(self):
        native = {c: True for c in self.MISE_OF}
        del native["claude"]
        sb = self._one_channel_sandbox(native)
        self._interactive_path(sb, native_claude_first=True)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("mise uninstall --all npm:@anthropic-ai/claude-code", sb.log.read_text())

    def test_working_first_copy_wins_even_if_a_later_one_is_broken(self):
        # The probe is the shell's FIRST non-mise hit, nothing else.
        native = {c: True for c in self.MISE_OF}
        del native["claude"]
        sb = self._one_channel_sandbox(native)
        self._interactive_path(sb, npm_ok=True)
        r = sb.run("--no-rtk")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("claude-.npm-global --version", sb.log.read_text())

    def test_rejects_unknown_option(self):
        r = Sandbox(self).run("--bogus")
        self.assertNotEqual(r.returncode, 0)


@unittest.skipIf(os.geteuid() == 0, "the sandbox is per user")
class InstallAiChannels(unittest.TestCase):
    """install-ai: old channels (npm, mise) count as missing; status names the failing path."""
    SCRIPT = ROOT / "dot_local/bin/executable_install-ai"
    TOOLS = ("bash sh sed grep awk cat cut head tail tr dirname mkdir rm mv cp chmod mktemp rmdir "
             "uname readlink env printf ls id sort timeout").split()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="installai-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for t in self.TOOLS:
            found = shutil.which(t)
            if found:
                os.symlink(found, str(self.bin / t))
        self.log = self.tmp / "calls.log"
        self.log.write_text("")
        self.npm_pkg = self.home / ".npm-global/lib/node_modules/@anthropic-ai/claude-code/bin"
        self.local = self.home / ".local/bin"
        self.shims = self.home / ".local/share/mise/shims"
        self.env = {"HOME": str(self.home), "LANG": "C"}
        self.extra_env = {}

    def script(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():   # never write through a symlink to a real tool
            path.unlink()
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
        return path

    def exe(self, path, rc=0, out="1.0.0"):
        return self.script(path, 'echo "%s $*" >> "%s"\n[ "$1" = --version ] && echo %s\nexit %d\n'
                           % (path.name, self.log, out, rc))

    def broken_npm_claude(self):
        real = self.exe(self.npm_pkg / "claude.exe", rc=1)
        link = self.home / ".npm-global/bin/claude"
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(str(real), str(link))
        # npm stub: `ls -g` finds the package, `uninstall -g` removes the link; both logged.
        self.script(self.bin / "npm",
                    'echo "npm $*" >> "%s"\ncase "$1" in\n  ls) [ -e "%s" ] ;;\n'
                    '  uninstall) rm -f "%s" ;;\nesac\n' % (self.log, link, link))
        return link

    def curl_installs(self, name, rc=0):
        """curl stub: the "installer" it pipes to bash drops a working <name>."""
        target = self.local / name
        if rc:   # a failing installer drops nothing
            self.script(self.bin / "curl", 'echo "curl $*" >> "%s"\necho "exit %d"\n' % (self.log, rc))
            return
        self.script(self.bin / "curl",
                    'echo "curl $*" >> "%s"\ncat <<\'EOT\'\nmkdir -p "%s"\n'
                    'printf \'#!/bin/sh\\necho 9.9.9\\n\' > "%s"\nchmod +x "%s"\nexit %d\nEOT\n'
                    % (self.log, self.local, target, target, rc))

    def run_ai(self, *args, path_dirs=()):
        dirs = [str(d) for d in path_dirs] + [str(self.bin)]
        env = dict(self.env, PATH=":".join(dirs), **self.extra_env)
        return subprocess.run(["bash", str(self.SCRIPT), *args], env=env,
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)

    def interactive(self):   # ~/.npm-global/bin BEFORE ~/.local/bin, mise shims first
        return [self.shims, self.home / ".npm-global/bin", self.local]

    def status_line(self, r, name):
        return next(l for l in r.stdout.splitlines() if l.split()[:1] == [name])

    # 1. broken npm claude ahead of a working native one
    def test_npm_claude_is_removed_once_native_answers(self):
        link = self.broken_npm_claude()
        self.exe(self.local / "claude", out="2.1.335")
        r = self.run_ai("--only", "claude", path_dirs=self.interactive())
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        log = self.log.read_text()
        self.assertIn("npm uninstall -g @anthropic-ai/claude-code", log)
        self.assertNotIn("curl", log)            # native is there: nothing to install
        self.assertFalse(link.exists() or link.is_symlink())

    def test_npm_claude_is_kept_while_native_fails_version(self):
        link = self.broken_npm_claude()
        self.exe(self.local / "claude", rc=1)
        self.run_ai("--only", "claude", path_dirs=self.interactive())
        self.assertNotIn("npm uninstall", self.log.read_text())
        self.assertTrue(link.is_symlink())

    def curl_muse(self, rc=0):
        """curl stub for muse: honours `-o FILE`, writing an "installer" that drops ~/.local/bin/muse
        and records the env it was given."""
        body = ('echo "curl $*" >> "%s"\n'
                'while [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done\n'
                '[ -n "$out" ] || exit 2\n'
                'cat > "$out" <<\'EOT\'\n'
                'echo "installer NOPATH=$MUSE_NO_MODIFY_PATH DIR=$MUSE_INSTALL_DIR" >> "%s"\n'
                'mkdir -p "$MUSE_INSTALL_DIR"\n'
                'printf \'#!/bin/sh\\necho 1.0.0\\n\' > "$MUSE_INSTALL_DIR/muse"\n'
                'chmod +x "$MUSE_INSTALL_DIR/muse"\nEOT\nexit %d\n' % (self.log, self.log, rc))
        self.script(self.bin / "curl", body)

    def test_muse_linux_downloads_then_runs_with_no_modify_path(self):
        if sys.platform == "darwin":
            self.skipTest("Linux channel")
        self.script(self.bin / "uname", 'echo Linux\n')
        self.curl_muse()
        r = self.run_ai("--only", "muse", path_dirs=[self.local])
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        log = self.log.read_text()
        self.assertIn("--proto =https --tlsv1.2 -o", log)
        self.assertIn("https://dev.meta.ai/install.sh", log)
        self.assertIn("NOPATH=1 DIR=%s" % self.local, log)
        self.assertTrue((self.local / "muse").exists())
        self.assertEqual(self.status_line(r, "muse").split(None, 1)[1].strip(), "1.0.0")

    def test_muse_is_idempotent_and_never_reinstalled(self):
        self.script(self.bin / "uname", 'echo Linux\n')
        self.exe(self.local / "muse", out="1.0.0")
        self.curl_muse()
        r = self.run_ai("--only", "muse", path_dirs=[self.local])
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("already installed", r.stdout)
        self.assertNotIn("curl", self.log.read_text())

    def test_muse_failed_installer_fails(self):
        self.script(self.bin / "uname", 'echo Linux\n')
        self.curl_muse(rc=1)
        self.script(self.bin / "curl", 'echo "curl $*" >> "%s"\nexit 22\n' % self.log)
        r = self.run_ai("--only", "muse", path_dirs=[self.local])
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.local / "muse").exists())

    def test_muse_macos_uses_the_homebrew_cask(self):
        self.script(self.bin / "uname", 'echo Darwin\n')
        self.script(self.bin / "brew", 'echo "brew $*" >> "%s"\n' % self.log)
        r = self.run_ai("--only", "muse", "--dry-run", path_dirs=[self.local])
        self.assertIn("brew install --cask muse-code", r.stdout)
        self.assertNotIn("dev.meta.ai", r.stdout)

    def test_plain_install_ai_never_installs_muse_and_dry_run_prints_command(self):
        self.script(self.bin / "uname", 'echo Linux\n')
        r = self.run_ai("--dry-run", path_dirs=[self.local])
        self.assertNotIn("meta.ai", r.stdout)
        r = self.run_ai("--only", "muse", "--dry-run", path_dirs=[self.local])
        self.assertIn("MUSE_NO_MODIFY_PATH=1", r.stdout)
        self.assertNotIn("| bash", r.stdout)

    def test_only_npm_claude_installs_native_then_removes_npm(self):
        link = self.broken_npm_claude()
        self.curl_installs("claude")
        r = self.run_ai("--only", "claude", path_dirs=self.interactive())
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        log = self.log.read_text()
        self.assertIn("curl", log)
        self.assertLess(log.index("curl"), log.index("npm uninstall"))
        self.assertFalse(link.is_symlink())

    def test_failed_native_install_never_removes_the_only_claude(self):
        link = self.broken_npm_claude()
        self.curl_installs("claude", rc=1)
        r = self.run_ai("--only", "claude", path_dirs=self.interactive())
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("npm uninstall", self.log.read_text())
        self.assertTrue(link.is_symlink())

    # 2. mise copies are "missing": the native installer must run
    def test_mise_only_pi_and_omp_run_the_native_installer(self):
        for cli in ("pi", "omp"):
            for custom in (False, True):
                with self.subTest(cli=cli, custom_mise_data_dir=custom):
                    self.log.write_text("")
                    shutil.rmtree(str(self.local), True)
                    data = self.tmp / "custom-mise"
                    shims = data / "shims" if custom else self.shims
                    self.exe(shims / cli, out="1.8.0")
                    self.extra_env = {"MISE_DATA_DIR": str(data)} if custom else {}
                    self.curl_installs(cli)
                    r = self.run_ai("--only", cli, path_dirs=[shims, self.local])
                    self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                    self.assertNotIn("already installed", r.stdout)
                    self.assertIn("curl", self.log.read_text())
                    self.assertTrue((self.local / cli).exists())

    def test_pi_installer_hides_mise_pi_while_keeping_mise_node_and_npm(self):
        self.exe(self.shims / "pi", out="1.8.0")
        node_bin = self.home / ".local/share/mise/installs/node/22/bin"
        self.exe(node_bin / "node", out="v22.19.0")
        self.exe(node_bin / "npm", out="10.9.0")
        self.script(self.bin / "mise",
                    'if [ "$1" = which ]; then echo "%s/$2"; exit 0; fi\nexit 1\n' % node_bin)
        target = self.local / "pi"
        self.script(self.bin / "curl",
                    'echo "curl $*" >> "%s"\ncat <<\'EOT\'\n'
                    'if command -v pi >/dev/null 2>&1; then echo "PI_OTHER_PI_PATH=$(command -v pi)" >&2; exit 1; fi\n'
                    'command -v node >/dev/null 2>&1 || { echo "missing node" >&2; exit 1; }\n'
                    'command -v npm >/dev/null 2>&1 || { echo "missing npm" >&2; exit 1; }\n'
                    'mkdir -p "%s"\nprintf \'#!/bin/sh\\necho 9.9.9\\n\' > "%s"\nchmod +x "%s"\nEOT\n'
                    % (self.log, self.local, target, target))
        r = self.run_ai("--only", "pi", path_dirs=[self.shims, self.local])
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertTrue(target.exists())

    def test_mise_install_dir_copy_counts_as_missing_for_every_owned_cli(self):
        install = self.home / ".local/share/mise/installs/node/22/bin"
        for cli in ("claude", "codex", "copilot"):
            self.exe(install / cli, out="1.0.0")
        r = self.run_ai("--status", path_dirs=[install])
        for cli in ("claude", "codex"):
            self.assertIn("missing", self.status_line(r, cli))
        self.assertIn("missing", self.status_line(r, "copilot-cli"))

    # 4. the table names the failing copy instead of saying "missing"
    def test_status_names_the_failing_first_copy_when_another_works(self):
        self.broken_npm_claude()
        self.exe(self.local / "claude", out="2.1.335")
        r = self.run_ai("--status", path_dirs=self.interactive())
        line = self.status_line(r, "claude")
        self.assertNotIn("missing", line)
        self.assertIn("2.1.335", line)
        self.assertIn(str(self.home / ".npm-global/bin/claude"), line)

    def test_status_says_missing_with_the_path_when_only_an_old_copy_exists(self):
        self.broken_npm_claude()
        line = self.status_line(self.run_ai("--status", path_dirs=self.interactive()), "claude")
        self.assertIn("missing", line)
        self.assertIn(str(self.home / ".npm-global/bin/claude"), line)

    def test_status_healthy_copy_unchanged(self):
        self.exe(self.local / "claude", out="2.1.335")
        line = self.status_line(self.run_ai("--status", path_dirs=[self.local]), "claude")
        self.assertEqual(line.split(None, 1)[1].strip(), "2.1.335")


class InstallAiListOwned(unittest.TestCase):
    def test_prints_owned_names_one_per_line_without_network(self):
        r = subprocess.run(["bash", str(ROOT / "dot_local/bin/executable_install-ai"), "--list-owned"],
                           env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"},
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        names = r.stdout.split("\n")[:-1]
        self.assertEqual(names, "claude copilot codex grok pi omp agy muse".split())
        self.assertEqual(r.stderr, "")


class Cmupgrade(unittest.TestCase):
    SCRIPT = ROOT / "dot_local/bin/executable_cmupgrade"
    MANAGERS = "brew breww apt apt-get dnf pacman yay rpm-ostree flatpak uv mise sudo claude".split()

    def _sandbox(self):
        tmp = Path(tempfile.mkdtemp(prefix="cmupgrade-"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / "bin").mkdir()
        for t in ("bash", "cat", "sed", "env"):
            found = shutil.which(t)
            if found:
                os.symlink(found, str(tmp / "bin" / t))
        log = tmp / "calls.log"
        log.write_text("")
        for name in self.MANAGERS + ["sysup"]:
            f = tmp / "bin" / name
            f.write_text('#!/bin/sh\necho "%s $*" >> "%s"\n' % (name, log))
            f.chmod(0o755)
        return tmp, log

    def _run(self, tmp, *args):
        return subprocess.run(["bash", str(self.SCRIPT), *args], capture_output=True, text=True,
                              env={"PATH": str(tmp / "bin"), "HOME": str(tmp)}, timeout=30)

    def test_dry_run_executes_nothing(self):
        tmp, log = self._sandbox()
        for flag in ("--dry-run", "-n"):
            r = self._run(tmp, flag)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("sysup", r.stdout)
        self.assertEqual(log.read_text(), "")

    def test_delegates_to_sysup_without_yes_and_announces_it(self):
        tmp, log = self._sandbox()
        r = self._run(tmp, "--yes", "-y", "--reboot")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(log.read_text(), "sysup --reboot\n")
        self.assertIn("cmupgrade now runs sysup", r.stderr)

    def test_is_a_thin_wrapper_with_no_privilege_path(self):
        text = self.SCRIPT.read_text()
        self.assertLessEqual(len(text.splitlines()), 40)
        self.assertNotIn("sudo", text)


class AgentsUpdate(unittest.TestCase):
    """Moved from test_orca_headless.py when Orca was retired (2026-12-02)."""

    AGENTS = (ROOT / "dot_local/bin/executable_agents-update").read_text()

    def test_mise_keeps_previous_versions_for_rollback(self):
        self.assertIn("mise upgrade --bump --pin ", self.AGENTS)
        self.assertIn("mise_upgrade --no-prune --yes", self.AGENTS)
        self.assertIn('cp -f "$backup" "$MISE_CONFIG"', self.AGENTS)

    def test_never_probes_a_bare_agent_binary(self):
        # Grok and cursor-agent have both shipped an `agent` binary.
        self.assertNotRegex(self.AGENTS, r'"agent:|command -v agent\b')

    def test_refuses_root(self):
        self.assertIn("Run as the agents' user, not root", self.AGENTS)

    def test_alerts_go_through_agent_alert(self):
        self.assertIn('"$ALERT_BIN"', self.AGENTS)


GUARD = 'case $- in\n    *i*) ;;\n      *) return;;\nesac\n'
PRE_MARK = "PATH pour les shells non interactifs"


@unittest.skipIf(os.geteuid() == 0, "the script refuses root")
class BashrcPathPreamble(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox(self)

    def rc(self):
        return self.sb.bashrc.read_text()

    def test_inserted_before_guard_once_and_idempotent(self):
        self.sb.bashrc.write_text("# user rc\n" + GUARD + "alias x=y\n")
        self.assertEqual(self.sb.run().returncode, 0)
        rc = self.rc()
        self.assertEqual(rc.count(PRE_MARK), 1)
        self.assertLess(rc.index(PRE_MARK), rc.index("case $- in"))
        self.assertIn('.npm-global/bin:$PATH"', rc)
        self.assertIn(".local/share/mise/shims", rc.split("case $- in")[0])
        self.sb.run()
        self.assertEqual(self.rc().count(PRE_MARK), 1)

    def test_marker_already_present_untouched(self):
        pre = "# user rc\n# " + PRE_MARK + "\nexport PATH=/x:$PATH\n" + GUARD
        self.sb.bashrc.write_text(pre)
        self.sb.run()
        self.assertTrue(self.rc().startswith(pre))
        self.assertEqual(self.rc().count(PRE_MARK), 1)

    def test_no_guard_no_preamble(self):
        self.sb.run()
        self.assertNotIn(PRE_MARK, self.rc())

    def test_dry_run_writes_nothing(self):
        orig = "# user rc\n" + GUARD
        self.sb.bashrc.write_text(orig)
        self.assertEqual(self.sb.run("--dry-run").returncode, 0)
        self.assertEqual(self.rc(), orig)


@unittest.skipIf(os.geteuid() == 0, "the script refuses root")
class SingleAgent(unittest.TestCase):
    """--agent NAME: the common base plus only that CLI (one agent per CT)."""

    BASE = ('node = "lts"', 'bun = "', 'uv = "', '"aqua:rtk-ai/rtk"')

    def test_owned_agent_calls_install_ai_once_for_it_only(self):
        sb = Sandbox(self)
        r = sb.run("--no-rtk", "--agent", "claude")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = [l for l in sb.log.read_text().splitlines() if l.startswith("install-ai")]
        self.assertEqual(calls, ["install-ai --only claude"])
        c = sb.config.read_text()
        for b in self.BASE:
            self.assertIn(b, c)
        for other in ("opencode", "cline", "gemini", "mistral-vibe", "obsidian"):
            self.assertNotIn(other, c)
        self.assertIn("[settings]", c)
        self.assertEqual(sb.agent_file.read_text(), "claude\n")

    def test_mise_agent_merges_only_its_tool(self):
        for agent, key in (("cline", "npm:cline"), ("gemini", "npm:@google/gemini-cli"),
                           ("vibe", "pipx:mistral-vibe"), ("opencode", "npm:opencode-ai")):
            with self.subTest(agent=agent):
                sb = Sandbox(self)
                r = sb.run("--no-rtk", "--agent", agent)
                self.assertEqual(r.returncode, 0, r.stderr)
                c = sb.config.read_text()
                self.assertIn('"%s"' % key, c)
                tools = [l.split("=")[0].strip().strip('"') for l in c.split("[settings]")[0].splitlines()
                         if "=" in l and not l.startswith("#")]
                self.assertEqual(sorted(tools), sorted(["node", "bun", "uv", "aqua:rtk-ai/rtk", key]))
                self.assertNotIn("install-ai", sb.log.read_text())    # no owned CLI installed
                self.assertEqual(sb.agent_file.read_text(), agent + "\n")

    def test_mise_agent_on_existing_config_merges_only_missing_wanted_tools(self):
        sb = Sandbox(self)
        sb.config.parent.mkdir(parents=True)
        sb.config.write_text('[tools]\nnode = "22"\n')
        r = sb.run("--no-rtk", "--agent", "cline")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = sb.config.read_text()
        self.assertIn('node = "22"', c)
        self.assertIn('"npm:cline"', c)
        self.assertNotIn("opencode", c)
        self.assertNotIn("gemini", c)

    def test_unknown_agent_refused_before_anything(self):
        sb = Sandbox(self)
        r = sb.run("--no-rtk", "--agent", "nope")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown agent", r.stderr)
        self.assertFalse(sb.config.exists())
        self.assertFalse(sb.agent_file.exists())
        self.assertEqual(sb.bashrc.read_text(), "# user rc\n")

    def test_muse_installs_through_install_ai_and_is_persisted(self):
        sb = Sandbox(self)
        r = sb.run("--no-rtk", "--agent", "muse")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("install-ai --only muse", sb.log.read_text())
        self.assertEqual(sb.agent_file.read_text().strip(), "muse")
        self.assertNotIn("muse", sb.config.read_text())   # one channel: never in mise

    def test_dry_run_writes_nothing(self):
        sb = Sandbox(self)
        r = sb.run("--no-rtk", "--agent", "cline", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(sb.config.exists())
        self.assertFalse(sb.agent_file.exists())
        self.assertEqual(sb.bashrc.read_text(), "# user rc\n")

    def test_idempotent_and_persisted_agent_reused(self):
        sb = Sandbox(self)
        sb.run("--no-rtk", "--agent", "gemini")
        first = (sb.config.read_text(), sb.bashrc.read_text())
        r = sb.run("--no-rtk")                        # no flag: the persisted agent applies
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((sb.config.read_text(), sb.bashrc.read_text()), first)
        self.assertEqual(sb.agent_file.read_text(), "gemini\n")
        self.assertNotIn("opencode", sb.config.read_text())

    def test_check_reports_only_the_selected_agent(self):
        sb = Sandbox(self)
        r = sb.run("--check", "--agent", "grok")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("grok", r.stdout)
        self.assertNotIn("agy ", r.stdout)
        self.assertIn("agent          grok: MISSING", r.stdout)
        self.assertFalse(sb.agent_file.exists())      # --check changes nothing
        self.assertFalse(sb.config.exists())

    def test_vendor_flag_only_for_the_selected_vendor_cli(self):
        sb = Sandbox(self)
        r = sb.run("--no-rtk", "--agent", "agy", "--vendor", "--dry-run")
        self.assertIn("antigravity.google/cli/install.sh", r.stdout)
        self.assertNotIn("x.ai/cli/install.sh", r.stdout)

    def test_paseo_and_livesync_combine(self):
        sb = Sandbox(self)
        (sb.bin / "npm").write_text("#!/bin/sh\nexit 0\n")
        (sb.bin / "npm").chmod(0o755)
        r = sb.run("--no-rtk", "--agent", "pi", "--paseo", "--dry-run", "--livesync", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("install-ai --only pi", sb.log.read_text() + r.stdout)
        self.assertIn("livesync-setup --mode daemon --instance noxys", r.stdout)

    def test_owned_names_match_install_ai(self):
        out = subprocess.run(["bash", str(ROOT / "dot_local/bin/executable_install-ai"), "--list-owned"],
                             capture_output=True, text=True, timeout=30).stdout.split()
        m = [l for l in SCRIPT.read_text().splitlines() if l.startswith("AGENT_OWNED=")][0]
        self.assertEqual(sorted(m.split('"')[1].split()), sorted(out))

    def test_agents_update_needs_no_agent_filter(self):
        # It upgrades only the tools of the mise config and skips absent CLIs.
        u = (ROOT / "dot_local/bin/executable_agents-update").read_text()
        self.assertIn("command -v \"$bin\" >/dev/null 2>&1 || continue", u)


if __name__ == "__main__":
    unittest.main()
