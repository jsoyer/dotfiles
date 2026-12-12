"""Linuxbrew must be enabled only when bin/brew is executable.

An empty (or half-removed) ~/.linuxbrew directory used to make 01-path run
`_cache_eval linuxbrew '<dir>/bin/brew shellenv'`, printing
"no such file or directory: .../bin/brew" in every new shell. Only the HOME
variant is exercised, so the real /home/linuxbrew is never touched.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_cache_eval_fallback import extract_function

ROOT = Path(__file__).resolve().parents[1]

# (label, path file, _cache_eval template, shell)
DEFINITIONS = (
    ("zsh", "dot_zsh/01-path.zsh", "dot_zshrc.tmpl", "zsh"),
    ("bash", "dot_bash/01-path.bash", "dot_bash/00-env.bash.tmpl", "bash"),
)

SYSTEM_LINUXBREW = Path("/home/linuxbrew/.linuxbrew")


def run_path(path_file: str, template: str, shell: str, home: Path):
    func = extract_function(ROOT / template)
    script = f'{func}\nsource "{ROOT / path_file}"\necho "PATH=$PATH"\n'
    env = {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin",
        "XDG_CACHE_HOME": str(home / ".cache"),
    }
    flags = ["-f"] if shell == "zsh" else ["--norc", "--noprofile"]
    return subprocess.run(
        [shutil.which(shell), *flags, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


class LinuxbrewGuardTest(unittest.TestCase):
    def setUp(self):
        if os.access(SYSTEM_LINUXBREW / "bin" / "brew", os.X_OK):
            self.skipTest("real /home/linuxbrew brew present; HOME variant is shadowed")

    def test_empty_linuxbrew_dir_is_silent(self):
        for label, path_file, template, shell in DEFINITIONS:
            if not shutil.which(shell):
                continue
            with self.subTest(shell=label), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                (home / ".linuxbrew").mkdir()
                result = run_path(path_file, template, shell, home)
                self.assertEqual(result.stderr, "")
                self.assertNotIn(".linuxbrew/bin", result.stdout)

    def test_executable_brew_is_still_enabled(self):
        for label, path_file, template, shell in DEFINITIONS:
            if not shutil.which(shell):
                continue
            with self.subTest(shell=label), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                brew = home / ".linuxbrew" / "bin" / "brew"
                brew.parent.mkdir(parents=True)
                brew.write_text(
                    '#!/bin/sh\necho "export PATH=\\"$HOME/.linuxbrew/bin:$PATH\\""\n'
                )
                os.chmod(brew, 0o755)
                result = run_path(path_file, template, shell, home)
                self.assertEqual(result.stderr, "")
                self.assertIn(f"{home}/.linuxbrew/bin", result.stdout)


if __name__ == "__main__":
    unittest.main()
