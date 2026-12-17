#!/usr/bin/env python3
"""Package selection and machine isolation, with fake managers (no installations)."""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dot_local/bin"))
import package_layers as layers  # noqa: E402

PS_ENGINE = os.environ.get("PACKAGE_TEST_POWERSHELL") or shutil.which("pwsh")

CATALOG = json.loads(
    (ROOT / "dot_private/package-layers.json").read_text(encoding="utf-8")
)


# Throwaway age PUBLIC key answering chezmoi init's age_recipient prompt
# (1Password is not available here). Private half discarded.
CI_AGE_RECIPIENT = "age1xzmhl7dngfl8erf5xudsc9e03y49a7r4wwhgxyy5864v3x7sqdzq96qet9"

class Fixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        shutil.copytree(ROOT / "dot_private", self.source / "dot_private")
        self.private = self.source / "dot_private"
        self.context = layers.Context(self.source, "mac-personal", "base", "Neo")


class Selection(Fixture):
    def test_neo_gets_only_core_and_its_own_additions(self):
        (self.private / "Brewfile_OtherMac").write_text(
            'cask "discord"\n', encoding="utf-8"
        )
        (self.private / "Brewfile_Neo").write_text('cask "ghostty"\n', encoding="utf-8")
        entries = self.context.entries("brew")
        self.assertIn("brew:chezmoi", entries)
        self.assertIn("brew:mise", entries)
        self.assertIn("cask:ghostty", entries)
        self.assertNotIn("cask:discord", entries)
        self.assertNotIn("go:golang.org/x/tools/gopls", entries)
        self.assertEqual(len(entries), 21)

    def test_every_platform_has_a_base_without_legacy_gui_or_languages(self):
        forbidden = {
            "node",
            "nodejs",
            "npm",
            "go",
            "golang",
            "rust",
            "cargo",
            "docker",
            "claude-code",
        }
        for mp in CATALOG["profiles"]:
            context = layers.Context(self.source, mp, "base", "LayerTest")
            for manager in context.managers:
                with self.subTest(profile=mp, manager=manager):
                    entries = context.entries(manager)
                    names = {key.split(":", 1)[-1] for key in entries}
                    self.assertFalse(names & forbidden)
                    self.assertFalse(any(key.startswith("cask:") for key in entries))
                    if manager in ("flatpak", "snap", "aur"):
                        self.assertFalse(entries)

    def test_legacy_manifests_are_byte_for_byte_preserved(self):
        baseline = json.loads(
            (ROOT / "docs/PACKAGE_BASELINE_2026-11-14.json").read_text(encoding="utf-8")
        )
        for name, expected in baseline["files"].items():
            if expected["scope"] != "compatibility-shared":
                continue
            with self.subTest(file=name):
                raw = (ROOT / "dot_private" / name).read_bytes().replace(b"\r\n", b"\n")
                self.assertEqual(hashlib.sha256(raw).hexdigest(), expected["sha256"])

    def test_legacy_mac_preserves_the_full_shared_package_list(self):
        context = layers.Context(self.source, "mac-personal", "legacy", "Neo")
        self.assertEqual(
            context.selection("brew")["shared"], ["Brewfile_macos", "Brewfile_personal"]
        )
        self.assertGreater(len(context.entries("brew")), 400)

    def test_saved_rpi_debian_profile_keeps_omv_package_selection(self):
        for pp in layers.PROFILES:
            with self.subTest(package_profile=pp):
                saved = layers.Context(self.source, "rpi/debian", pp, "omv-test")
                canonical = layers.Context(self.source, "rpi", pp, "omv-test")
                self.assertEqual(saved.machine_profile, "rpi")
                for manager in canonical.managers:
                    self.assertEqual(
                        saved.selection(manager), canonical.selection(manager)
                    )
                    self.assertEqual(saved.entries(manager), canonical.entries(manager))

    VIM_PACKAGE = {
        "apt": "vim",
        "dnf": "vim-enhanced",
        "pacman": "vim",
        "apk": "vim",
        "pkg": "vim",
        "scoop": "vim",
    }

    def _editor_matrix(self, usage):
        for mp, profile in CATALOG["profiles"].items():
            if profile["os"] == "darwin":
                continue
            context = layers.Context(self.source, mp, usage, "LayerTest")
            for manager, vim in self.VIM_PACKAGE.items():
                if manager not in context.managers:
                    continue
                names = {k.split(":", 1)[-1] for k in context.entries(manager)}
                yield mp, manager, vim, names

    def test_server_usage_gets_vim_and_not_neovim(self):
        seen = 0
        for mp, manager, vim, names in self._editor_matrix("server"):
            with self.subTest(profile=mp, manager=manager):
                self.assertIn(vim, names)
                self.assertNotIn("neovim", names)
                seen += 1
        self.assertGreater(seen, 5)

    def test_personal_and_professional_usage_get_neovim_and_vim(self):
        for usage in ("personal", "professional"):
            for mp, manager, vim, names in self._editor_matrix(usage):
                with self.subTest(usage=usage, profile=mp, manager=manager):
                    self.assertIn("neovim", names)
                    self.assertIn(vim, names)

    def test_base_alone_has_no_neovim_on_any_platform(self):
        for mp in CATALOG["profiles"]:
            if CATALOG["profiles"][mp]["os"] == "darwin":
                continue
            context = layers.Context(self.source, mp, "base", "LayerTest")
            for manager in self.VIM_PACKAGE:
                if manager in context.managers:
                    with self.subTest(profile=mp, manager=manager):
                        names = {k.split(":", 1)[-1] for k in context.entries(manager)}
                        self.assertNotIn("neovim", names)

    def test_mac_base_keeps_neovim_until_its_layer_rollout(self):
        context = layers.Context(self.source, "mac-pro", "professional", "Neo")
        self.assertTrue(
            any(k.endswith(":neovim") or k == "neovim" for k in context.entries("brew"))
        )

    def test_editor_settings_fall_back_when_nvim_is_missing(self):
        for name in (".chezmoi.toml.tmpl", "dot_gitconfig.tmpl"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn('lookPath "nvim"', text, name)
        for name in ("dot_zsh/00-env.zsh.tmpl", "dot_bash/00-env.bash.tmpl"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("command -v nvim", text, name)
        script = (ROOT / "dot_local/bin/executable_config-search").read_text(encoding="utf-8")
        self.assertNotIn("EDITOR:-nvim", script)
        aliases = (ROOT / "dot_shell_common/aliases.sh").read_text(encoding="utf-8")
        self.assertIn("if command -v nvim", aliases)

    FONTCONFIG_MANAGERS = ("apt", "dnf", "pacman")

    def _linux_names(self, mp, usage, manager):
        context = layers.Context(self.source, mp, usage, "LayerTest")
        if manager not in context.managers:
            return None
        return {k.split(":", 1)[-1] for k in context.entries(manager)}

    def test_fontconfig_is_absent_from_base_and_server_usage(self):
        seen = 0
        for mp, profile in CATALOG["profiles"].items():
            if profile["os"] == "darwin":
                continue
            for usage in ("base", "server"):
                for manager in self.FONTCONFIG_MANAGERS:
                    names = self._linux_names(mp, usage, manager)
                    if names is None:
                        continue
                    with self.subTest(profile=mp, usage=usage, manager=manager):
                        self.assertNotIn("fontconfig", names)
                        seen += 1
        self.assertGreater(seen, 3)

    def test_fontconfig_is_on_personal_and_professional_linux(self):
        seen = 0
        for usage in ("personal", "professional"):
            for mp, profile in CATALOG["profiles"].items():
                if profile["os"] == "darwin":
                    continue
                for manager in self.FONTCONFIG_MANAGERS:
                    names = self._linux_names(mp, usage, manager)
                    if names is None:
                        continue
                    with self.subTest(usage=usage, profile=mp, manager=manager):
                        self.assertIn("fontconfig", names)
                        seen += 1
        self.assertGreater(seen, 5)

    def test_mac_brew_set_keeps_fontconfig_until_its_layer_rollout(self):
        context = layers.Context(self.source, "mac-pro", "professional", "Neo")
        self.assertTrue(
            any(k.endswith(":fontconfig") or k == "fontconfig" for k in context.entries("brew"))
        )

    def test_font_consumers_tolerate_a_missing_fontconfig(self):
        script = (
            ROOT / ".chezmoiscripts/03-configure/run_once_configure-linux.sh.tmpl"
        ).read_text(encoding="utf-8")
        self.assertIn("command -v fc-cache", script)
        self.assertIn("fc-cache -f > /dev/null 2>&1 || true", script)
        health = (ROOT / "dot_local/bin/executable_cmhealth").read_text(encoding="utf-8")
        self.assertIn('elif [[ -n "${DISPLAY:-}"', health)
        self.assertIn("WAYLAND_DISPLAY", health)

    def test_usage_is_optional_and_small(self):
        context = layers.Context(self.source, "mac-personal", "personal", "Neo")
        self.assertIn("brew:lazygit", context.entries("brew"))
        self.assertLess(len(context.entries("brew")), 35)

    def test_unknown_profiles_and_path_traversal_are_rejected(self):
        for mp, pp, host in [
            ("unknown", "base", "Neo"),
            ("windows", "typo", "PC"),
            ("windows", "base", "../other"),
        ]:
            with self.subTest(mp=mp, pp=pp, host=host), self.assertRaises(
                layers.LayerError
            ):
                layers.Context(self.source, mp, pp, host)
        with self.assertRaises(layers.LayerError):
            layers.Context(self.source, "mac-personal", "base", "macos").selection(
                "brew"
            )

    def test_conflicting_options_fail_instead_of_losing_metadata(self):
        (self.private / "Brewfile_Neo").write_text(
            'brew "git", args: ["HEAD"]\n', encoding="utf-8"
        )
        with self.assertRaises(layers.LayerError):
            self.context.entries("brew")

    def test_short_hostname_is_shared_with_templates(self):
        context = layers.Context(self.source, "windows", "base", "WindowsA.example.net")
        self.assertEqual(context.selection("scoop")["host"], "Scoopfile_WindowsA.json")


class Edits(Fixture):
    def test_uninstall_excludes_locally_without_touching_either_shared_layer(self):
        context = layers.Context(self.source, "mac-personal", "personal", "Neo")
        before = {
            name: (self.private / name).read_bytes()
            for name in context.selection("brew")["shared"]
        }
        layers.record(context, "brew", "remove", ["git", "lazygit"])
        self.assertNotIn("brew:git", context.entries("brew"))
        self.assertNotIn("brew:lazygit", context.entries("brew"))
        other = layers.Context(self.source, "mac-personal", "personal", "OtherMac")
        self.assertIn("brew:git", other.entries("brew"))
        self.assertIn("brew:lazygit", other.entries("brew"))
        for name, original in before.items():
            self.assertEqual((self.private / name).read_bytes(), original)
        layers.record(context, "brew", "add", ["git"])
        self.assertIn("brew:git", context.entries("brew"))

    def test_remove_last_or_absent_machine_package_does_not_fail(self):
        context = layers.Context(self.source, "ubuntu-desktop", "base", "LinuxA")
        layers.record(context, "apt", "remove", ["missing"])
        layers.record(context, "apt", "add", ["htop"])
        layers.record(context, "apt", "remove", ["htop"])
        self.assertEqual(
            (self.private / "Aptfile_LinuxA").read_text(encoding="utf-8"), ""
        )

    def test_aur_additions_never_modify_shared_aur_list(self):
        context = layers.Context(self.source, "arch-desktop", "personal", "ArchA")
        original = (self.private / "Pacfile_aur_desktop").read_bytes()
        # A package no shared layer declares: a real one (rtk-bin) moved into
        # Pacfile_aur_usage_arch_desktop, so adding it became a no-op.
        layers.record(context, "aur", "add", ["layer-test-aur-only"])
        self.assertEqual(
            (self.private / "Pacfile_aur_ArchA").read_text(encoding="utf-8"),
            "layer-test-aur-only\n",
        )
        self.assertEqual((self.private / "Pacfile_aur_desktop").read_bytes(), original)

    def test_dump_subtracts_all_shared_layers_and_preserves_non_dumped_entries(self):
        context = layers.Context(self.source, "mac-personal", "personal", "Neo")
        host = self.private / "Brewfile_Neo"
        host.write_text(
            'go "example.org/tool/cmd/tool"\nnpm "@scope/tool"\n', encoding="utf-8"
        )
        installed = {
            "brew:git": 'brew "git"',
            "brew:lazygit": 'brew "lazygit"',
            "cask:ghostty": 'cask "ghostty"',
        }
        layers.dump_overlay(context, "brew", installed)
        self.assertEqual(
            set(layers.parse_entries(host, "brew")),
            {"go:example.org/tool/cmd/tool", "npm:@scope/tool", "cask:ghostty"},
        )

    def test_promotion_requires_an_explicit_nonlegacy_layer(self):
        (self.private / "Brewfile_Neo").write_text('cask "ghostty"\n', encoding="utf-8")
        with self.assertRaises(layers.LayerError):
            layers.promote(self.context, "brew", "ghostty", "usage")
        context = layers.Context(self.source, "mac-personal", "personal", "Neo")
        layers.promote(context, "brew", "ghostty", "usage")
        self.assertNotIn("cask:ghostty", context.entries("brew", layer="machine"))
        self.assertIn("cask:ghostty", context.entries("brew", shared=True))

    def test_migration_previews_then_preserves_only_this_machine(self):
        context = layers.Context(self.source, "mac-personal", "legacy", "Neo")
        (self.private / "Brewfile_OtherMac").write_text(
            'cask "a-different-app"\n', encoding="utf-8"
        )
        old = context.entries("brew")
        config = self.root / "chezmoi.toml"
        config.write_text(
            '[data]\nmachine_profile="mac-personal"\ncustom_setting="keep"\n',
            encoding="utf-8",
        )
        report = layers.migrate(context, "personal", config=config)
        self.assertNotIn("backup", report)
        self.assertNotIn("package_profile", config.read_text(encoding="utf-8"))
        layers.migrate(context, "personal", config=config, write=True)
        new = layers.Context(self.source, "mac-personal", "personal", "Neo")
        self.assertLessEqual(set(old), set(new.entries("brew")))
        self.assertNotIn("cask:a-different-app", new.entries("brew"))
        self.assertIn(
            'package_profile = "personal"', config.read_text(encoding="utf-8")
        )
        self.assertIn('custom_setting="keep"', config.read_text(encoding="utf-8"))
        self.assertEqual(
            (self.private / "Brewfile_OtherMac").read_text(encoding="utf-8"),
            'cask "a-different-app"\n',
        )

    def test_failed_native_install_does_not_record_or_publish(self):
        context = layers.Context(self.source, "ubuntu-desktop", "base", "LinuxA")
        with patch.object(
            layers.subprocess, "run", return_value=subprocess.CompletedProcess([], 42)
        ):
            self.assertEqual(layers.wrapper(context, "apt", ["install", "htop"]), 42)
        self.assertFalse((self.private / "Aptfile_LinuxA").exists())

    def test_each_unix_wrapper_records_only_its_machine_after_success(self):
        cases = [
            ("ubuntu-desktop", "apt", ["install", "htop"], "htop"),
            ("fedora-desktop", "dnf", ["install", "htop"], "htop"),
            ("arch-desktop", "pacman", ["-S", "htop"], "htop"),
            ("arch-desktop", "aur", ["-S", "rtk-bin"], "rtk-bin"),
            ("fedora-atomic", "rpm", ["install", "openssh-server"], "openssh-server"),
            (
                "fedora-desktop",
                "flatpak",
                ["install", "flathub", "org.example.App"],
                "org.example.App",
            ),
            (
                "ubuntu-desktop",
                "snap",
                ["install", "example-app", "--classic"],
                "example-app",
            ),
        ]
        for mp, manager, argv, name in cases:
            with self.subTest(manager=manager):
                context = layers.Context(self.source, mp, "base", "LocalHost")
                before = {
                    path.name: path.read_bytes()
                    for path in self.private.iterdir()
                    if path.is_file()
                }
                with patch.object(
                    layers.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], 0),
                ), patch.object(layers, "sync_manifests"), patch.object(
                    layers.os, "geteuid", return_value=1000, create=True
                ):
                    self.assertEqual(layers.wrapper(context, manager, argv), 0)
                path = self.private / context.selection(manager)["host"]
                self.assertIn(name, layers.parse_entries(path, manager))
                for filename in context.selection(manager)["shared"]:
                    self.assertEqual(
                        (self.private / filename).read_bytes(), before[filename]
                    )

    def test_simulation_does_not_claim_a_package_was_installed(self):
        context = layers.Context(self.source, "ubuntu-desktop", "base", "LinuxA")
        with patch.object(
            layers.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)
        ), patch.object(layers, "sync_manifests") as sync:
            self.assertEqual(
                layers.wrapper(context, "apt", ["install", "--simulate", "htop"]), 0
            )
            sync.assert_not_called()
        self.assertFalse((self.private / "Aptfile_LinuxA").exists())

    def test_failed_inventory_never_replaces_a_good_overlay(self):
        context = layers.Context(self.source, "ubuntu-desktop", "base", "LinuxA")
        path = self.private / "Aptfile_LinuxA"
        path.write_text("important-package\n", encoding="utf-8")
        with patch.object(
            layers.subprocess,
            "run",
            side_effect=subprocess.CalledProcessError(1, "apt-mark"),
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                layers.wrapper(context, "apt", ["dump"])
        self.assertEqual(path.read_text(encoding="utf-8"), "important-package\n")

    def test_reinstalling_an_auto_detected_cask_clears_only_its_exclusion(self):
        self.context.exclude_file.write_text(
            json.dumps({"brew": ["cask:ghostty", "brew:git"]}), encoding="utf-8"
        )
        layers.clear_exclusions(self.context, ["ghostty"])
        self.assertEqual(self.context.exclusions("brew"), ["brew:git"])
        self.assertFalse((self.private / "Brewfile_Neo").exists())

    def test_git_commit_is_limited_even_with_unrelated_staged_files(self):
        with patch.object(layers.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout=" M file\n")
            path = self.private / "Aptfile_LinuxA"
            layers.sync_manifests(self.context, [path], "test")
            commit = [
                call.args[0]
                for call in run.call_args_list
                if call.args[0][:2] == ["git", "commit"]
            ][0]
            self.assertIn("--only", commit)
            self.assertEqual(commit[-1], str(path.resolve()))


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi not installed")
class Templates(Fixture):
    def setUp(self):
        super().setUp()
        shutil.copytree(ROOT / ".chezmoitemplates", self.source / ".chezmoitemplates")
        (self.source / ".chezmoitemplates/can-sudo").write_text(
            "true", encoding="utf-8"
        )
        (self.source / "dot_local/bin").mkdir(parents=True)
        for helper in ("executable_brewfile-filter-bottled", "brew-bundle-classify.py"):
            shutil.copy2(ROOT / "dot_local/bin" / helper, self.source / "dot_local/bin" / helper)
        (self.source / "dot_config/dotfiles").mkdir(parents=True)
        shutil.copy2(
            ROOT / "dot_config/dotfiles/package-shell.ps1.tmpl",
            self.source / "dot_config/dotfiles/package-shell.ps1.tmpl",
        )
        self.config = self.root / "empty.toml"
        self.config.write_text("", encoding="utf-8")

    def render(self, text, mp="mac-personal", pp="base", arch="arm64", host="Neo", flags=None):
        canonical = CATALOG["profile_aliases"].get(mp, mp)
        os_name = CATALOG["profiles"][canonical]["os"]
        data = {
            "machine_profile": mp,
            "package_profile": pp,
            "install_mas": False,
            "install_ocx": False,
            "install_docker": False,
            **(flags or {}),
        }
        preamble = "".join(
            "{{- $_ := set . %s %s -}}"
            % (
                json.dumps(key),
                json.dumps(value) if isinstance(value, str) else str(value).lower(),
            )
            for key, value in data.items()
        )
        preamble += "".join(
            "{{- $_ := set .chezmoi %s %s -}}" % (json.dumps(key), json.dumps(value))
            for key, value in {"os": os_name, "arch": arch, "hostname": host}.items()
        )
        result = subprocess.run(
            [
                "chezmoi",
                "--config",
                str(self.config),
                "--source",
                str(self.source),
                "execute-template",
            ],
            input=preamble + text,
            text=True,
            capture_output=True,
            timeout=30,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_template_and_wrapper_selection_agree_for_every_supported_profile(self):
        for mp in CATALOG["profiles"]:
            for pp in layers.PROFILES:
                context = layers.Context(self.source, mp, pp, "LayerTest")
                for manager in context.managers:
                    with self.subTest(mp=mp, pp=pp, manager=manager):
                        template = (
                            '{{ includeTemplate "package-files" (dict "data" . "manager" "%s") }}'
                            % manager
                        )
                        actual = json.loads(
                            self.render(template, mp, pp, host="LayerTest")
                        )
                        self.assertEqual(actual, context.selection(manager))

    def test_effective_brewfile_matches_preview_and_stays_stable(self):
        text = (
            '{{ includeTemplate "package-manifest" (dict "data" . "manager" "brew") }}'
        )
        for pp in layers.PROFILES:
            with self.subTest(pp=pp):
                rendered = self.render(text, pp=pp)
                path = self.root / "rendered.Brewfile"
                path.write_text(rendered, encoding="utf-8")
                expected = layers.Context(
                    self.source, "mac-personal", pp, "Neo"
                ).entries("brew")
                expected = {
                    key: value
                    for key, value in expected.items()
                    if not key.startswith("mas:")
                }
                self.assertEqual(layers.parse_entries(path, "brew"), expected)
                self.assertEqual(rendered, self.render(text, pp=pp))

    def test_pi_minimal_flag_selects_the_legacy_brew_only_files_without_a_host_prefix(self):
        wanted = ["Brewfile_brew_only", "Brewfile_rpi"]
        plain = layers.Context(self.source, "rpi", "legacy", "plain-pi")
        flagged = layers.Context(
            self.source, "rpi", "legacy", "plain-pi", pi_minimal=True
        )
        prefixed = layers.Context(self.source, "rpi", "legacy", "omv-test")
        self.assertNotEqual(plain.selection("brew")["base"], wanted)
        self.assertEqual(flagged.selection("brew")["base"], wanted)
        self.assertEqual(prefixed.selection("brew")["base"], wanted)
        template = '{{ includeTemplate "package-files" (dict "data" . "manager" "brew") }}'
        for context, flags in ((plain, {}), (flagged, {"pi_minimal": True})):
            with self.subTest(flags=flags):
                actual = json.loads(
                    self.render(template, "rpi", "legacy", host="plain-pi", flags=flags)
                )
                self.assertEqual(actual, context.selection("brew"))

    def test_pi_minimal_flag_skips_linuxbrew_only_when_set(self):
        text = (ROOT / ".chezmoiscripts/02-install/run_once_02-install-linuxbrew.sh.tmpl").read_text(
            encoding="utf-8"
        )
        unflagged = self.render(text, "rpi", "legacy", host="plain-pi")
        flagged = self.render(
            text, "rpi", "legacy", host="plain-pi", flags={"pi_minimal": True}
        )
        self.assertIn("Linuxbrew", unflagged)
        self.assertFalse(flagged.strip())

    def test_saved_rpi_alias_renders_the_same_installers_as_rpi(self):
        paths = [
            ".chezmoiscripts/01-setup/run_once_setup-linux.sh.tmpl",
            ".chezmoiscripts/02-install/run_once_02-install-linuxbrew.sh.tmpl",
            ".chezmoiscripts/02-install/run_onchange_03-brew-bundle.sh.tmpl",
            ".chezmoiscripts/02-install/run_onchange_04-install-linux-packages.sh.tmpl",
            ".chezmoiscripts/02-install/run_onchange_05-install-linux-flatpak.sh.tmpl",
            ".chezmoiscripts/03-configure/run_once_configure-linux.sh.tmpl",
            ".chezmoiscripts/04-update/run_onchange_update-linux.sh.tmpl",
            "dot_config/dotfiles/package-context.json.tmpl",
            "dot_config/mise/config.toml.tmpl",
        ]
        for pp in ("base", "legacy", "server"):
            for name in paths:
                with self.subTest(profile=pp, template=name):
                    text = (ROOT / name).read_text(encoding="utf-8")
                    actual = self.render(text, "rpi/debian", pp, host="omv-test")
                    expected = self.render(text, "rpi", pp, host="omv-test")
                    self.assertEqual(actual, expected)
                    if name.endswith("run_once_02-install-linuxbrew.sh.tmpl"):
                        self.assertFalse(actual.strip())
                    if name.endswith("run_onchange_04-install-linux-packages.sh.tmpl"):
                        self.assertIn("sudo apt", actual)
                        if pp == "legacy":
                            self.assertIn("Aptfile_rpi", actual)

    def test_optional_installers_are_empty_in_base(self):
        names = [
            "run_once_01-install-1password.sh.tmpl",
            "run_once_06-install-claude-plugins.sh.tmpl",
            "run_once_after_14-install-herdr.sh.tmpl",
        ]
        for name in names:
            with self.subTest(script=name):
                self.assertFalse(
                    self.render(
                        (ROOT / ".chezmoiscripts/02-install" / name).read_text(
                            encoding="utf-8"
                        )
                    ).strip()
                )

    def test_intel_base_selects_shims_and_python_without_full_development_toolchains(
        self,
    ):
        text = (ROOT / "dot_config/mise/config.toml.tmpl").read_text(encoding="utf-8")
        output = self.render(text, arch="amd64")
        self.assertIn('"aqua:twpayne/chezmoi" = "latest"', output)
        self.assertIn('"aqua:carapace-sh/carapace-bin" = "latest"', output)
        self.assertIn('python = "latest"', output)
        for tool in (
            "node",
            "go",
            "rust",
            "java",
            "conda:ruby",
            "aqua:helm/helm",
            "aqua:derailed/k9s",
        ):
            self.assertNotIn(tool + " =", output)
            self.assertNotIn('"' + tool + '" =', output)

    def test_linux_scripts_and_macos_bash_parse_on_available_bash(self):
        if os.name == "nt" or not shutil.which("bash"):
            self.skipTest("Bash not available")
        paths = [
            ROOT / ".chezmoiscripts/02-install/run_onchange_03-brew-bundle.sh.tmpl",
            ROOT
            / ".chezmoiscripts/02-install/run_onchange_04-install-linux-packages.sh.tmpl",
        ]
        for mp in CATALOG["profiles"]:
            if mp == "windows":
                continue
            for path in paths:
                with self.subTest(profile=mp, script=path.name):
                    rendered = self.render(path.read_text(encoding="utf-8"), mp=mp)
                    result = subprocess.run(
                        ["bash", "-n"],
                        input=rendered,
                        text=True,
                        capture_output=True,
                        encoding="utf-8",
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_legacy_linux_local_removal_is_filtered_on_next_apply(self):
        if os.name == "nt" or not shutil.which("bash"):
            self.skipTest("Native Bash check")
        context = layers.Context(self.source, "ubuntu-desktop", "legacy", "Neo")
        layers.record(context, "apt", "remove", ["git"])
        rendered = self.render(
            '{{ includeTemplate "package-exclusion-filter" . }}',
            mp="ubuntu-desktop",
            pp="legacy",
        )
        result = subprocess.run(
            ["bash"],
            input=rendered + "\n_filter_pkg_exclusions apt <<EOF\ngit\ntmux\nEOF\n",
            text=True,
            capture_output=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "tmux\n")

    def test_legacy_host_app_store_choices_are_preserved(self):
        (self.private / "Brewfile_Neo").write_text(
            'mas "Explicit App", id: 123\n', encoding="utf-8"
        )
        text = (
            '{{ includeTemplate "package-manifest" (dict "data" . "manager" "brew") }}'
        )
        self.assertIn('mas "Explicit App"', self.render(text, pp="legacy"))
        self.assertNotIn('mas "Explicit App"', self.render(text, pp="base"))

    @unittest.skipUnless(PS_ENGINE, "PowerShell not installed")
    def test_windows_installer_and_shell_profiles_parse_natively(self):
        templates = [
            ROOT
            / ".chezmoiscripts/02-install/run_onchange_04-install-windows-packages.ps1.tmpl",
            ROOT / "dot_config/dotfiles/package-shell.ps1.tmpl",
            ROOT
            / ".chezmoiscripts/03-configure/run_onchange_after_package-shell.ps1.tmpl",
        ]
        check = self.root / "check.ps1"
        check.write_text(
            "param($Path)\n$tokens=$null; $errors=$null\n[System.Management.Automation.Language.Parser]::ParseFile($Path,[ref]$tokens,[ref]$errors) | Out-Null\nif ($errors.Count) { $errors | Format-List; exit 1 }\n",
            encoding="utf-8",
        )
        for pp in ("base", "legacy"):
            for template in templates:
                with self.subTest(template=template.name, profile=pp):
                    output = self.root / "rendered.ps1"
                    output.write_text(
                        self.render(
                            template.read_text(encoding="utf-8"), mp="windows", pp=pp
                        ),
                        encoding="utf-8",
                    )
                    result = subprocess.run(
                        [PS_ENGINE, "-NoProfile", "-File", str(check), str(output)],
                        text=True,
                        capture_output=True,
                        encoding="utf-8",
                    )
                    self.assertEqual(
                        result.returncode, 0, result.stdout + result.stderr
                    )

    @unittest.skipUnless(PS_ENGINE, "PowerShell not installed")
    def test_shell_import_preserves_profile_bytes_and_is_idempotent(self):
        script = self.root / "install-shell.ps1"
        template = (
            ROOT
            / ".chezmoiscripts/03-configure/run_onchange_after_package-shell.ps1.tmpl"
        )
        script.write_text(
            self.render(template.read_text(encoding="utf-8"), mp="windows"),
            encoding="utf-8",
        )
        samples = [
            ("utf8", b"\xef\xbb\xbf" + 'Write-Host "été"\r\n'.encode("utf-8"), "utf-8"),
            (
                "utf16",
                b"\xff\xfe" + 'Write-Host "été"\r\n'.encode("utf-16-le"),
                "utf-16-le",
            ),
            ("ansi", b'Write-Host "\xe9t\xe9"\r\n', "cp1252"),
        ]
        for name, original, encoding in samples:
            with self.subTest(encoding=name):
                profile = self.root / (name + ".ps1")
                profile.write_bytes(original)
                command = [
                    PS_ENGINE,
                    "-NoProfile",
                    "-File",
                    str(script),
                    "-PackageShellProfilePath",
                    str(profile),
                ]
                result = subprocess.run(
                    command, text=True, capture_output=True, encoding="utf-8"
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                after = profile.read_bytes()
                self.assertTrue(after.startswith(original))
                self.assertIn(
                    "# chezmoi-package-layers", after[len(original) :].decode(encoding)
                )
                result = subprocess.run(
                    command, text=True, capture_output=True, encoding="utf-8"
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(profile.read_bytes(), after)
                backups = list(self.root.glob(name + ".ps1.before-package-layers-*"))
                self.assertEqual(len(backups), 1)
                self.assertEqual(backups[0].read_bytes(), original)

    def test_new_init_defaults_to_base_and_reinit_preserves_legacy(self):
        shutil.copy2(ROOT / ".chezmoi.toml.tmpl", self.source / ".chezmoi.toml.tmpl")
        # This fixture represents a genuinely new host, not a clone of this workstation.
        for prefix in CATALOG["host_prefixes"].values():
            for suffix in ("", ".json"):
                (
                    self.private
                    / (prefix + layers.short_hostname(platform.node()) + suffix)
                ).unlink(missing_ok=True)
        self.config.unlink()
        environment = dict(os.environ, CI="1")
        environment.pop("DOTFILES_PACKAGE_PROFILE", None)
        command = [
            "chezmoi",
            "--config",
            str(self.config),
            "--source",
            str(self.source),
            "--destination",
            str(self.root / "home"),
            "--persistent-state",
            str(self.root / "state.boltdb"),
            "init",
            "--no-tty",
            "--promptDefaults",
            "--promptString",
            f"age public key (age1...)={CI_AGE_RECIPIENT}",
        ]
        result = subprocess.run(
            command, env=environment, text=True, capture_output=True, encoding="utf-8"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            'package_profile = "base"', self.config.read_text(encoding="utf-8")
        )
        self.config.write_text(
            '[data]\nmachine_profile="ubuntu-desktop"\n', encoding="utf-8"
        )
        result = subprocess.run(
            command, env=environment, text=True, capture_output=True, encoding="utf-8"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            'package_profile = "legacy"', self.config.read_text(encoding="utf-8")
        )
        self.config.write_text(
            '[data]\nmachine_profile="rpi/debian"\n', encoding="utf-8"
        )
        result = subprocess.run(
            command, env=environment, text=True, capture_output=True, encoding="utf-8"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        reinitialized = self.config.read_text(encoding="utf-8")
        self.assertIn('machine_profile = "rpi"', reinitialized)
        self.assertIn('package_profile = "legacy"', reinitialized)
        environment["DOTFILES_PACKAGE_PROFILE"] = "base"
        result = subprocess.run(
            command, env=environment, text=True, capture_output=True, encoding="utf-8"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            'package_profile = "base"', self.config.read_text(encoding="utf-8")
        )

    def test_new_host_cannot_silently_reuse_another_machines_packages(self):
        shutil.copy2(ROOT / ".chezmoi.toml.tmpl", self.source / ".chezmoi.toml.tmpl")
        self.config.unlink()
        manager = "scoop" if os.name == "nt" else "brew"
        suffix = ".json" if manager == "scoop" else ""
        path = self.private / (
            CATALOG["host_prefixes"][manager]
            + layers.short_hostname(platform.node())
            + suffix
        )
        path.write_text(
            '{"apps":[],"buckets":[]}'
            if manager == "scoop"
            else 'cask "another-machines-app"\n',
            encoding="utf-8",
        )
        environment = dict(os.environ, CI="1", DOTFILES_PACKAGE_PROFILE="base")
        environment.pop("DOTFILES_REUSE_HOST_PACKAGES", None)
        command = [
            "chezmoi",
            "--config",
            str(self.config),
            "--source",
            str(self.source),
            "--destination",
            str(self.root / "home"),
            "--persistent-state",
            str(self.root / "state.boltdb"),
            "init",
            "--no-tty",
            "--promptDefaults",
            "--promptString",
            f"age public key (age1...)={CI_AGE_RECIPIENT}",
        ]
        result = subprocess.run(
            command, env=environment, text=True, capture_output=True, encoding="utf-8"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already owns package lists", result.stderr)
        environment["DOTFILES_REUSE_HOST_PACKAGES"] = "1"
        result = subprocess.run(
            command, env=environment, text=True, capture_output=True, encoding="utf-8"
        )
        self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(PS_ENGINE, "PowerShell not installed")
class Scoop(Fixture):
    def run_scoop(self, action, names, *, fail=False, malformed=False):
        context = layers.Context(self.source, "windows", "base", "WindowsA")
        (self.root / "selection.json").write_text(
            json.dumps(context.selection("scoop")), encoding="utf-8"
        )
        (self.root / "export.json").write_text(
            "broken"
            if malformed
            else json.dumps(
                {
                    "buckets": [{"name": "main"}],
                    "apps": [
                        {"name": "git", "bucket": "main"},
                        {"name": "machine-app", "bucket": "main", "version": "1.0"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        harness = self.root / "harness.ps1"
        harness.write_text(
            r"""
param($Source, $Fixture, $Wrapper, $Operation, $Names, $Fail)
$env:CHEZMOI_SOURCE_PATH = $Source
$global:Fixture = $Fixture
$global:Fail = $Fail -eq 'true'
function global:chezmoi { $global:LASTEXITCODE = 0; Get-Content (Join-Path $global:Fixture 'selection.json') -Raw }
function global:scoop {
    param($Operation, [Parameter(ValueFromRemainingArguments)]$Rest)
    $global:LASTEXITCODE = 0
    if ($global:Fail -and $Operation -ne 'export') { $global:LASTEXITCODE = 42; return }
    if ($Operation -eq 'export') { Get-Content (Join-Path $global:Fixture 'export.json') -Raw }
}
function global:git {
    param([Parameter(ValueFromRemainingArguments)]$Rest)
    $global:LASTEXITCODE = 0
    Add-Content -Path (Join-Path $global:Fixture 'git.log') -Value ($Rest -join ' ')
    if ($Rest[0] -eq 'status') { ' M tracked-manifest' }
}
& $Wrapper $Operation ($Names -split ',')
exit $LASTEXITCODE
""",
            encoding="utf-8",
        )
        return subprocess.run(
            [
                PS_ENGINE,
                "-NoProfile",
                "-File",
                str(harness),
                str(self.source),
                str(self.root),
                str(ROOT / "dot_local/bin/scoopw.ps1"),
                action,
                ",".join(names),
                str(fail).lower(),
            ],
            text=True,
            capture_output=True,
            encoding="utf-8",
        )

    def test_windows_install_only_records_machine_delta_without_pin(self):
        other = self.private / "Scoopfile_WindowsB.json"
        other.write_text('{"apps":[],"buckets":[]}', encoding="utf-8")
        result = self.run_scoop("install", ["machine-app"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = json.loads(
            (self.private / "Scoopfile_WindowsA.json").read_text(encoding="utf-8-sig")
        )
        self.assertEqual(manifest["apps"], [{"name": "machine-app", "bucket": "main"}])
        self.assertEqual(other.read_text(encoding="utf-8"), '{"apps":[],"buckets":[]}')
        self.assertIn(
            "commit --only", (self.root / "git.log").read_text(encoding="utf-8")
        )

    def test_existing_scoop_manifest_can_be_replaced_atomically(self):
        for _ in range(2):
            result = self.run_scoop("install", ["machine-app"])
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_inherited_scoop_removal_uses_canonical_case(self):
        result = self.run_scoop("uninstall", ["Git"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        context = layers.Context(self.source, "windows", "base", "WindowsA")
        self.assertEqual(context.exclusions("scoop"), ["git"])
        self.assertNotIn("git", context.entries("scoop"))

    def test_failed_install_and_invalid_export_leave_manifest_unchanged(self):
        path = self.private / "Scoopfile_WindowsA.json"
        original = '{"apps":[{"name":"important"}],"buckets":[]}'
        path.write_text(original, encoding="utf-8")
        for options in ({"fail": True}, {"malformed": True}):
            with self.subTest(options=options):
                result = self.run_scoop("install", ["machine-app"], **options)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(path.read_text(encoding="utf-8"), original)
                self.assertFalse((self.root / "git.log").exists())


FORCED_MAC_TWINS = {
    "intel": ("Jerome-Soyers-MacMini-Intel", "MacMiniIntel"),
    "m4": ("Jerome-Soyers-MacMini-M4", "Jerome-Soyers-Mac-mini-M4"),
}


class DebianServerProfile(unittest.TestCase):
    """debian-server mirrors ubuntu-server; debian keeps its own legacy files."""

    def names(self, mp, usage, manager="apt", host="zz-host"):
        context = layers.Context(ROOT, mp, usage, host)
        return {k.split(":", 1)[-1] for k in context.entries(manager)}

    def test_is_a_valid_linux_profile_with_the_ubuntu_server_package_set(self):
        self.assertIn("debian-server", CATALOG["profiles"])
        self.assertEqual(CATALOG["profiles"]["debian-server"]["os"], "linux")
        for usage in ("base", "server", "legacy"):
            for manager in ("apt", "brew"):
                with self.subTest(usage=usage, manager=manager):
                    self.assertEqual(
                        self.names("debian-server", usage, manager),
                        self.names("ubuntu-server", usage, manager),
                    )

    def test_server_set_has_vim_and_no_neovim_or_fontconfig(self):
        for usage in ("base", "server"):
            names = self.names("debian-server", usage)
            self.assertIn("vim", names)
            self.assertNotIn("neovim", names)
            self.assertNotIn("fontconfig", names)

    def test_debian_profile_is_unchanged(self):
        expected = {
            "base": ["Aptfile_base"],
            "legacy": ["Aptfile_debian"],
            "personal": ["Aptfile_usage_personal"],
            "professional": ["Aptfile_usage_professional"],
            "server": ["Aptfile_usage_server"],
        }
        self.assertEqual(CATALOG["profiles"]["debian"]["managers"]["apt"], expected)
        self.assertNotIn("debian", CATALOG["profile_aliases"])
        machines = json.loads(
            (ROOT / "dot_private/package-machines.json").read_text(encoding="utf-8")
        )["machines"]
        self.assertTrue(
            all(m["machine_profile"] != "debian-server" for m in machines.values())
        )

    def test_registered_debian_server_host_is_accepted(self):
        context = layers.Context(ROOT, "debian-server", "server", "ct-paseo", True, "host")
        self.assertEqual(context.machine_profile, "debian-server")
        self.assertIn("vim", {k.split(":", 1)[-1] for k in context.entries("apt")})

    def test_template_lists_treat_it_as_a_server(self):
        toml = (ROOT / ".chezmoi.toml.tmpl").read_text(encoding="utf-8")
        self.assertNotIn("debian-server", toml.split("promptStringOnce")[0])
        for rel in (
            "dot_zsh/00-env.zsh.tmpl",
            "dot_bash/00-env.bash.tmpl",
            "dot_config/private_fish/config.fish.tmpl",
            "dot_local/bin/executable_sysup",
            "dot_local/bin/executable_breww",
            ".chezmoitemplates/install-layered-linux",
        ):
            with self.subTest(rel):
                self.assertIn("debian-server", (ROOT / rel).read_text(encoding="utf-8"))


class ForcedMacMigration(unittest.TestCase):
    """Decision D31: two Macs registered before their first report, under both
    candidate short hostnames (only one is real; the other never matches)."""

    def registry(self):
        path = ROOT / "dot_private/package-machines.json"
        return json.loads(path.read_text(encoding="utf-8"))["machines"]

    def context(self, hostname, profile="personal"):
        return layers.Context(ROOT, "mac-personal", profile, hostname, True, "host")

    def test_every_candidate_is_registered_personal_and_unique(self):
        machines = self.registry()
        folded = [name.casefold() for name in machines]
        self.assertEqual(len(folded), len(set(folded)))
        for twins in FORCED_MAC_TWINS.values():
            for name in twins:
                self.assertEqual(
                    machines[name],
                    {
                        "machine_profile": "mac-personal",
                        "package_profile": "personal",
                        "target_kind": "host",
                    },
                )

    def test_twin_overlays_are_identical_and_only_host_extras(self):
        for twins in FORCED_MAC_TWINS.values():
            entries = []
            for name in twins:
                context = self.context(name)
                host = context.directory / f"Brewfile_{name}"
                parsed = layers.parse_entries(host, "brew")
                self.assertTrue(parsed)
                self.assertFalse(set(parsed) & set(context.entries("brew", shared=True)))
                self.assertEqual(
                    context.selection("brew")["files"][-1], f"Brewfile_{name}"
                )
                entries.append(parsed)
            self.assertEqual(entries[0], entries[1])

    def test_no_legacy_blob_is_inlined(self):
        legacy = set(layers.parse_entries(ROOT / "dot_private/Brewfile_personal", "brew"))
        for twins in FORCED_MAC_TWINS.values():
            host = layers.parse_entries(ROOT / f"dot_private/Brewfile_{twins[0]}", "brew")
            self.assertLess(len(host), 100)
            self.assertLess(len(set(host) & legacy), 40)

    def test_unrelated_host_never_reads_these_overlays(self):
        files = self.context("Neo").selection("brew")["files"]
        for twins in FORCED_MAC_TWINS.values():
            for name in twins:
                self.assertNotIn(f"Brewfile_{name}", files)


class MacBookProRegistration(unittest.TestCase):
    """The personal MacBook Pro 14 (short hostname MacBookPro) is personal and
    its overlay file name matches the host key so that it is actually applied."""

    def test_registered_personal_under_its_short_hostname(self):
        machines = json.loads(
            (ROOT / "dot_private/package-machines.json").read_text(encoding="utf-8")
        )["machines"]
        self.assertEqual(
            machines["MacBookPro"],
            {
                "machine_profile": "mac-personal",
                "package_profile": "personal",
                "target_kind": "host",
            },
        )

    def test_overlay_is_selected_last_and_old_name_is_gone(self):
        context = layers.Context(ROOT, "mac-personal", "personal", "MacBookPro", True, "host")
        self.assertEqual(
            context.selection("brew")["files"],
            ["Brewfile_macos", "Brewfile_package_tools", "Brewfile_usage_personal",
             "Brewfile_MacBookPro"],
        )
        self.assertFalse(
            (ROOT / "dot_private/Brewfile_Jerome-Soyers-MacBook-Pro-14").exists()
        )

    def test_overlay_adds_host_extras_without_duplicating_shared_layers(self):
        context = layers.Context(ROOT, "mac-personal", "personal", "MacBookPro", True, "host")
        host = layers.parse_entries(context.directory / "Brewfile_MacBookPro", "brew")
        self.assertIn("cask:logitune", host)
        self.assertFalse(set(host) & set(context.entries("brew", shared=True)))
        self.assertNotIn("cask:ngrok", context.entries("brew"))

    # Registering the host as personal switched it away from legacy without the
    # migrate() step, so every legacy-only entry must live in the overlay.
    LEGACY_EXCLUSIONS = {"cask:ngrok"}  # PackageExcludes_MacBookPro.json
    # Homebrew renamed these casks. The legacy Brewfile_personal is byte-preserved
    # (test_legacy_manifests_are_byte_for_byte_preserved) and keeps the old tokens;
    # the overlay declares the new ones, so legacy is compared through this map.
    RENAMED_CASKS = {
        "cask:balenaetcher": "cask:etcher",
        "cask:cursor": "cask:grok-build-app",
    }

    def test_personal_set_keeps_every_legacy_declaration(self):
        directory = ROOT / "dot_private"
        legacy = {}
        for name in ("Brewfile_macos", "Brewfile_personal", "Brewfile_MacBookPro"):
            legacy.update(layers.parse_entries(directory / name, "brew"))
        for identity in self.LEGACY_EXCLUSIONS:
            legacy.pop(identity, None)
        for old, new in self.RENAMED_CASKS.items():
            if old in legacy:
                line = legacy.pop(old)
                legacy[new] = line.replace(old.split(":", 1)[1], new.split(":", 1)[1])
        personal = layers.Context(
            ROOT, "mac-personal", "personal", "MacBookPro", True, "host"
        ).entries("brew")
        missing = sorted(set(legacy) - set(personal))
        self.assertEqual(missing, [])
        for identity, line in legacy.items():
            self.assertEqual(personal[identity], line, identity)

    def test_migrate_to_personal_loses_nothing(self):
        legacy = layers.Context(ROOT, "mac-personal", "legacy", "MacBookPro", True, "host")
        report = layers.migrate(legacy, "personal", write=False)
        brew = report["managers"]["brew"]
        self.assertEqual(brew["removed"], [])
        host = layers.parse_entries(legacy.directory / "Brewfile_MacBookPro", "brew")
        # Legacy shared files still declare the old (renamed) cask tokens.
        stale = [old for old in self.RENAMED_CASKS if old in legacy.entries("brew")]
        self.assertEqual(brew["preserved"], len(host) + len(stale))

    def test_retired_agent_stacks_stay_out_of_the_overlay(self):
        host = layers.parse_entries(ROOT / "dot_private/Brewfile_MacBookPro", "brew")
        for identity in host:
            for retired in ("orca", "cursor-agent", "happy"):
                self.assertNotIn(retired, identity.lower())


class MacMiniM6Registration(unittest.TestCase):
    """The personal Mac mini M6 reports hostname Jerome-Soyers-MacMini-M6 (uname -n
    before the first dot, NOT macOS hostname -s). Registering it and giving it
    its overlay happen in the same change, so no legacy declaration is lost."""

    HOST = "Jerome-Soyers-MacMini-M6"
    # No exclusions: every legacy declaration of the legacy files is kept.
    LEGACY_EXCLUSIONS = set()
    # Brewfile_personal is byte-pinned and keeps the old cask tokens (see
    # MacBookProRegistration); the overlay declares the renamed ones.
    RENAMED_CASKS = MacBookProRegistration.RENAMED_CASKS

    def context(self, profile="personal"):
        return layers.Context(ROOT, "mac-personal", profile, self.HOST, True, "host")

    def test_registered_personal_under_its_real_hostname(self):
        machines = json.loads(
            (ROOT / "dot_private/package-machines.json").read_text(encoding="utf-8")
        )["machines"]
        self.assertEqual(
            machines[self.HOST],
            {
                "machine_profile": "mac-personal",
                "package_profile": "personal",
                "target_kind": "host",
            },
        )
        self.assertNotIn("JeromeSacMiniM6", machines)

    def test_overlay_matches_host_key_and_old_name_is_gone(self):
        self.assertEqual(
            self.context().selection("brew")["files"],
            ["Brewfile_macos", "Brewfile_package_tools", "Brewfile_usage_personal",
             "Brewfile_" + self.HOST],
        )
        self.assertFalse((ROOT / "dot_private/Brewfile_JeromeSacMiniM6").exists())

    def test_overlay_does_not_duplicate_shared_layers(self):
        context = self.context()
        host = layers.parse_entries(context.directory / ("Brewfile_" + self.HOST), "brew")
        self.assertFalse(set(host) & set(context.entries("brew", shared=True)))

    def legacy_entries(self):
        # The legacy view is read from the two legacy files only: the registered
        # overlay is not part of what a legacy host declared (and may refine options).
        legacy = {}
        for name in ("Brewfile_macos", "Brewfile_personal"):
            legacy.update(layers.parse_entries(ROOT / "dot_private" / name, "brew"))
        for identity in self.LEGACY_EXCLUSIONS:
            legacy.pop(identity, None)
        for old, new in self.RENAMED_CASKS.items():
            if old in legacy:
                line = legacy.pop(old)
                legacy[new] = line.replace(old.split(":", 1)[1], new.split(":", 1)[1])
        return legacy

    def test_personal_set_keeps_every_legacy_declaration(self):
        personal = self.context().entries("brew")
        self.assertEqual(sorted(set(self.legacy_entries()) - set(personal)), [])

    def test_migrate_to_personal_loses_nothing(self):
        # migrate() on a copy without the overlay: this is what the overlay replaces.
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            shutil.copytree(ROOT / "dot_private", source / "dot_private")
            (source / "dot_private" / ("Brewfile_" + self.HOST)).unlink()
            legacy = layers.Context(
                source, "mac-personal", "legacy", self.HOST, True, "host"
            )
            report = layers.migrate(legacy, "personal", write=False)
            self.assertEqual(report["managers"]["brew"]["removed"], [])
            shared = layers.Context(
                source, "mac-personal", "personal", self.HOST, True, "host"
            ).entries("brew", shared=True)
            preserved = {k for k in legacy.entries("brew") if k not in shared}
        overlay = layers.parse_entries(
            ROOT / ("dot_private/Brewfile_" + self.HOST), "brew"
        )
        self.assertEqual(report["managers"]["brew"]["preserved"], len(preserved))
        renamed = {k for k in self.RENAMED_CASKS if k in preserved}
        self.assertEqual(sorted((preserved - renamed) - set(overlay)), [])

    def test_retired_agent_stacks_stay_out_of_the_overlay(self):
        host = layers.parse_entries(ROOT / ("dot_private/Brewfile_" + self.HOST), "brew")
        for identity in host:
            for retired in ("orca", "cursor-agent", "happy"):
                self.assertNotIn(retired, identity.lower())


if __name__ == "__main__":
    unittest.main()
