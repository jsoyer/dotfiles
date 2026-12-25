"""Which machines get global mise language toolchains.

Languages (node/python/go/rust/ruby/java) are declared globally only on the
work Mac (mac-pro) and Intel macOS. Personal Apple Silicon Macs use Homebrew,
Linux desktops the native package manager; they keep an empty [tools].
"""

import os
import shutil
import json
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MISE_CONFIG = ROOT / "dot_config/mise/config.toml.tmpl"
INSTALL_SCRIPT = (
    ROOT / ".chezmoiscripts/03-configure/run_onchange_after_install-mise-tools.sh.tmpl"
)
LANGS = ("node", "python", "go", "rust", "java")

# (profile, os, arch, expects global languages)
CASES = [
    ("mac-pro", "darwin", "arm64", True),
    ("mac-personal", "darwin", "arm64", False),
    ("mac-personal", "darwin", "amd64", True),
    ("fedora-desktop", "linux", "amd64", False),
    ("rpi", "linux", "arm64", False),
    ("rpi", "linux", "arm", False),
    ("ubuntu-server", "linux", "amd64", False),
    ("fedora-server", "linux", "arm64", False),
    ("arch-server", "linux", "amd64", False),
    ("debian", "linux", "amd64", False),
]

STANDALONE_ASSETS = ("linux-x64", "linux-arm64", "linux-armv7")


def render(path: Path, profile: str, os_name: str, arch: str) -> str:
    preamble = (
        '{{- $_ := set . "package_profile" "legacy" -}}'
        '{{- $_ := set . "machine_profile" "%s" -}}'
        '{{- $_ := set .chezmoi "os" "%s" -}}'
        '{{- $_ := set .chezmoi "arch" "%s" -}}'
        '{{- $_ := set .chezmoi "hostname" "MiseScopeTest" -}}\n'
        % (profile, os_name, arch)
    )
    res = subprocess.run(
        ["chezmoi", "execute-template", "--source", str(ROOT)],
        input=preamble + path.read_text(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr
    return res.stdout


def tools_keys(rendered: str) -> set:
    keys, in_tools = set(), False
    for raw in rendered.splitlines():
        line = raw.strip()
        if line.startswith("["):
            in_tools = line == "[tools]"
        elif in_tools and "=" in line and not line.startswith("#"):
            keys.add(line.split("=")[0].strip().strip('"'))
    return keys


class TextualGating(unittest.TestCase):
    def test_languages_sit_inside_mac_pro_or_intel_block(self):
        text = MISE_CONFIG.read_text()
        self.assertIn('(eq $mp "mac-pro")', text)
        start = text.index("{{- if $globalLangs }}")
        end = text.index("{{ if $intel }}", start)
        block = text[start:end]
        for lang in LANGS:
            self.assertIn(f"\n{lang} = ", block)
        self.assertNotIn("[settings]", block)

    def test_install_script_prunes_only_without_global_languages(self):
        text = INSTALL_SCRIPT.read_text()
        self.assertIn("prune --yes", text)
        self.assertIn('(eq $mp "mac-pro")', text)


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi not installed")
class RenderedGating(unittest.TestCase):
    def test_intel_entrypoints_have_active_defaults(self):
        tools = ("aqua:twpayne/chezmoi", "aqua:carapace-sh/carapace-bin")
        for profile, os_name, arch, _ in CASES:
            with self.subTest(profile=profile, os=os_name, arch=arch):
                out = render(MISE_CONFIG, profile, os_name, arch)
                intel_mac = os_name == "darwin" and arch == "amd64"
                for tool in tools:
                    self.assertEqual(tool in tools_keys(out), intel_mac, tool)
                    if intel_mac:
                        self.assertIn(f'"{tool}" = "latest"', out)

    def test_config_languages_per_machine(self):
        for profile, os_name, arch, expected in CASES:
            with self.subTest(profile=profile, os=os_name, arch=arch):
                keys = tools_keys(render(MISE_CONFIG, profile, os_name, arch))
                for lang in LANGS:
                    self.assertEqual(
                        lang in keys, expected, f"{lang} in {sorted(keys)}"
                    )
                self.assertEqual("ruby" in keys or "conda:ruby" in keys, expected)

    def test_settings_kept_everywhere(self):
        for profile, os_name, arch, _ in CASES:
            with self.subTest(profile=profile):
                out = render(MISE_CONFIG, profile, os_name, arch)
                self.assertIn("all_compile = false", out)

    def test_prune_rendered_only_without_global_languages(self):
        for profile, os_name, arch, expected in CASES:
            with self.subTest(profile=profile, os=os_name, arch=arch):
                out = render(INSTALL_SCRIPT, profile, os_name, arch)
                self.assertEqual("prune --yes" in out, not expected)

    def test_every_linux_profile_gets_mise_install(self):
        for profile, os_name, arch, _ in [c for c in CASES if c[1] == "linux"]:
            with self.subTest(profile=profile, arch=arch):
                out = render(INSTALL_SCRIPT, profile, os_name, arch)
                self.assertIn("install_standalone_mise", out)
                self.assertIn("brew_has_bottle_for_mise", out)
                for asset in STANDALONE_ASSETS:
                    self.assertIn(asset, out)
                self.assertNotIn("macos-x64", out)
                res = subprocess.run(
                    ["bash", "-n"], input=out, text=True, capture_output=True
                )
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_server_rpi_debian_config_empty_and_pruned(self):
        for profile in (
            "rpi",
            "debian",
            "ubuntu-server",
            "fedora-server",
            "arch-server",
        ):
            with self.subTest(profile=profile):
                # RPi takes atuin alone from mise (apt's is too old).
                expected = {"aqua:atuinsh/atuin"} if profile == "rpi" else set()
                self.assertEqual(
                    tools_keys(render(MISE_CONFIG, profile, "linux", "arm64")),
                    expected,
                )
                self.assertIn(
                    "prune --yes", render(INSTALL_SCRIPT, profile, "linux", "arm64")
                )

    def test_nothing_ignores_mise_config(self):
        for profile, os_name, arch in [
            ("rpi", "linux", "arm"),
            ("ubuntu-server", "linux", "amd64"),
            ("debian", "linux", "arm64"),
            ("windows", "windows", "amd64"),
        ]:
            with self.subTest(profile=profile):
                self.assertNotIn(
                    ".config/mise/",
                    render(ROOT / ".chezmoiignore.tmpl", profile, os_name, arch),
                )
                render(MISE_CONFIG, profile, os_name, arch)

    def test_windows_has_no_bash_install_script(self):
        self.assertEqual(
            render(INSTALL_SCRIPT, "windows", "windows", "amd64").strip(), ""
        )
        self.assertIn(
            '"name": "mise"', (ROOT / "dot_private/Scoopfile.json").read_text()
        )


REMOVE_APT_ATUIN = (
    ROOT / ".chezmoiscripts/03-configure/run_after_remove-apt-atuin.sh.tmpl"
)


class AtuinOnRaspberryPi(unittest.TestCase):
    """apt's atuin (18.6.1 on trixie) cannot open a history.db migrated by 18.13+."""

    def test_no_rpi_apt_manifest_lists_atuin(self):
        registry = json.loads((ROOT / "dot_private/package-machines.json").read_text())
        # Aptfile_rpi itself is frozen byte for byte for unmigrated (legacy)
        # machines (test_package_layers); the removal script covers them.
        names = [
            host
            for host, data in registry["machines"].items()
            if data["machine_profile"] == "rpi"
        ]
        for name in names:
            path = ROOT / f"dot_private/Aptfile_{name}"
            if path.exists():
                with self.subTest(file=path.name):
                    self.assertNotIn("atuin", path.read_text().split())

    @unittest.skipUnless(shutil.which("chezmoi"), "chezmoi not installed")
    def test_no_mise_atuin_on_32_bit(self):
        # upstream ships no armv7 binary
        self.assertEqual(tools_keys(render(MISE_CONFIG, "rpi", "linux", "arm")), set())

    @unittest.skipUnless(shutil.which("chezmoi"), "chezmoi not installed")
    def test_removal_script_renders_only_on_64_bit_rpi(self):
        for profile, arch in [("rpi", "arm"), ("debian", "amd64")]:
            with self.subTest(profile=profile, arch=arch):
                out = render(REMOVE_APT_ATUIN, profile, "linux", arch)
                self.assertEqual(out.strip(), "")

    @unittest.skipUnless(shutil.which("chezmoi"), "chezmoi not installed")
    def test_apt_atuin_removed_only_once_mise_provides_it(self):
        # can-sudo is evaluated at render time; force it on hosts without sudo
        with unittest.mock.patch.dict(os.environ, {"CHEZMOI_ASSUME_SUDO": "1"}):
            script = render(REMOVE_APT_ATUIN, "rpi", "linux", "arm64")
        for mise_has_atuin, installed, removed in [
            (True, True, True),
            (False, True, False),
            (True, False, False),
        ]:
            with self.subTest(mise=mise_has_atuin, apt=installed):
                with tempfile.TemporaryDirectory() as tmp:
                    home = Path(tmp)
                    bindir = home / "bin"
                    log = home / "sudo.log"
                    fakes = {
                        "mise": f"exit {0 if mise_has_atuin else 1}",
                        "dpkg-query": "echo 'install ok installed'"
                        if installed
                        else "exit 1",
                        "sudo": f'echo "$*" >>"{log}"',
                    }
                    bindir.mkdir()
                    for name, body in fakes.items():
                        (bindir / name).write_text(f"#!/bin/sh\n{body}\n")
                        (bindir / name).chmod(0o755)
                    res = subprocess.run(
                        ["bash"],
                        input=script,
                        text=True,
                        capture_output=True,
                        env={"HOME": tmp, "PATH": f"{bindir}:/usr/bin:/bin"},
                    )
                    self.assertEqual(res.returncode, 0, res.stderr)
                    calls = log.read_text() if log.exists() else ""
                    self.assertEqual("apt-get remove -y atuin" in calls, removed, calls)


class LinuxbrewDefault(unittest.TestCase):
    BREW = ROOT / ".chezmoiscripts/02-install/run_once_02-install-linuxbrew.sh.tmpl"
    BUNDLE = ROOT / ".chezmoiscripts/02-install/run_onchange_03-brew-bundle.sh.tmpl"

    @unittest.skipUnless(shutil.which("chezmoi"), "chezmoi not installed")
    def test_linuxbrew_gate_by_arch(self):
        # can-sudo is evaluated for real; only assert the arch gate (32-bit never renders)
        self.assertEqual(render(self.BREW, "rpi", "linux", "arm").strip(), "")
        self.assertEqual(render(self.BREW, "windows", "windows", "amd64").strip(), "")

    def test_server_profiles_use_minimal_brewfile(self):
        self.assertEqual(
            (ROOT / "dot_private/Brewfile_minimal").read_text().split("\n")[2:3],
            ['brew "mise"'],
        )
        lines = [
            line
            for line in (ROOT / "dot_private/Brewfile_minimal").read_text().splitlines()
            if line and not line.startswith("#")
        ]
        self.assertEqual(lines, ['brew "mise"'])
        catalog = json.loads((ROOT / "dot_private/package-layers.json").read_text())
        for profile in (
            "rpi",
            "debian",
            "ubuntu-server",
            "fedora-server",
            "arch-server",
        ):
            self.assertEqual(
                catalog["profiles"][profile]["managers"]["brew"]["legacy"],
                ["Brewfile_minimal"],
            )

    def test_light_profiles_render_mise_only_brewfile(self):
        tmpl = ROOT / "dot_private/Brewfile.tmpl"
        for profile, arch in (
            ("rpi", "arm64"),
            ("debian", "amd64"),
            ("ubuntu-server", "amd64"),
            ("fedora-server", "amd64"),
            ("arch-server", "amd64"),
        ):
            with self.subTest(profile=profile):
                entries = [
                    line.strip()
                    for line in render(tmpl, profile, "linux", arch).splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]
                self.assertEqual(entries, ['brew "mise"'])


if __name__ == "__main__":
    unittest.main()
