#!/usr/bin/env python3
"""dot_zprofile.tmpl: mise shims + npm -g bin are appended for non-interactive shells."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "dot_zprofile.tmpl"
SHIMS, NPMG = ".local/share/mise/shims", ".npm-global/bin"


def render(os_name: str) -> str:
    pre = '{{- $_ := set .chezmoi "os" "%s" -}}\n' % os_name
    res = subprocess.run(["chezmoi", "execute-template", "--source", str(ROOT)],
                         input=pre + TEMPLATE.read_text(), capture_output=True,
                         text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return res.stdout


@unittest.skipUnless(shutil.which("zsh") and shutil.which("chezmoi"), "needs zsh + chezmoi")
class ZprofilePath(unittest.TestCase):
    def path_after(self, os_name, dirs, start="/usr/bin:/bin"):
        tmp = Path(tempfile.mkdtemp(prefix="zprofile-"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        for d in dirs:
            (tmp / d).mkdir(parents=True)
        rc = tmp / "zprofile"
        rc.write_text(render(os_name))
        res = subprocess.run(["zsh", "-fc", f'. "{rc}"; print -r -- "$PATH"'],
                             env={"HOME": str(tmp), "PATH": start},
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        return tmp, res.stdout.strip().split(":")

    def test_appended_last_when_present(self):
        for os_name in ("linux", "darwin"):
            tmp, p = self.path_after(os_name, [SHIMS, NPMG])
            self.assertEqual(p[-2:], [str(tmp / SHIMS), str(tmp / NPMG)], os_name)
            self.assertIn("/usr/bin", p[:-2])

    def test_absent_dirs_not_added(self):
        tmp, p = self.path_after("linux", [])
        self.assertNotIn(str(tmp / SHIMS), p)
        self.assertNotIn(str(tmp / NPMG), p)

    def test_only_existing_dir_added(self):
        tmp, p = self.path_after("linux", [NPMG])
        self.assertIn(str(tmp / NPMG), p)
        self.assertNotIn(str(tmp / SHIMS), p)

    def test_no_duplicates_when_already_in_path(self):
        tmp = Path(tempfile.mkdtemp(prefix="zprofile-pre-"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / SHIMS).mkdir(parents=True)
        rc = tmp / "zprofile"
        rc.write_text(render("linux"))
        res = subprocess.run(["zsh", "-fc", f'. "{rc}"; print -r -- "$PATH"'],
                             env={"HOME": str(tmp), "PATH": f"{tmp / SHIMS}:/usr/bin"},
                             capture_output=True, text=True, timeout=30)
        p = res.stdout.strip().split(":")
        self.assertEqual(p, [str(tmp / SHIMS), "/usr/bin"])

    def test_idempotent_when_sourced_twice(self):
        tmp = Path(tempfile.mkdtemp(prefix="zprofile-twice-"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / SHIMS).mkdir(parents=True)
        (tmp / NPMG).mkdir(parents=True)
        rc = tmp / "zprofile"
        rc.write_text(render("linux"))
        res = subprocess.run(["zsh", "-fc", f'. "{rc}"; . "{rc}"; print -r -- "$PATH"'],
                             env={"HOME": str(tmp), "PATH": "/usr/bin:/bin"},
                             capture_output=True, text=True, timeout=30)
        p = res.stdout.strip().split(":")
        self.assertEqual(sum(x == str(tmp / SHIMS) for x in p), 1)
        self.assertEqual(sum(x == str(tmp / NPMG) for x in p), 1)


if __name__ == "__main__":
    unittest.main()
