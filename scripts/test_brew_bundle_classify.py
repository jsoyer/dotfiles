"""Regression cases from brew bundle --verbose with a temporary local tap."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "dot_local/bin/brew-bundle-classify.py"
FIXTURES = HERE / "fixtures/brew-bundle"


class BundleFailure(unittest.TestCase):
    def run_case(self, output, status=1, options=()):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "Brewfile_base"
            manifest.write_text('brew "cleanup-fixtures/test/removed"\nbrew "cleanup-fixtures/test/broken-build"\n')
            return subprocess.run([sys.executable, str(SCRIPT), *options, str(status), str(manifest)],
                                  input=output, text=True, capture_output=True)

    def test_removed(self):
        proc = self.run_case((FIXTURES / "removed.txt").read_text())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("upstream-removed", proc.stderr)
        self.assertIn("Brewfile_base", proc.stderr)

    def test_upgrade_reports_removal_and_preserves_failure(self):
        proc = self.run_case((FIXTURES / "removed.txt").read_text(), options=("--upgrade",))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("upstream-removed", proc.stderr)
        self.assertIn("Brewfile_base", proc.stderr)

    def test_other(self):
        missing = (FIXTURES / "removed.txt").read_text()
        for output in ((FIXTURES / "build.txt").read_text(), "", "curl: download failed",
                       missing + "Error: cannot fetch tap", missing + "Installing another has failed!",
                       missing.replace("1 Brewfile dependency", "2 Brewfile dependencies"),
                       missing.replace("test/removed", "test/undeclared")):
            proc = self.run_case(output)
            self.assertNotEqual(proc.returncode, 0, output)
            self.assertIn("other", proc.stderr)
            self.assertIn("Next:", proc.stderr)

    @unittest.skipUnless(shutil.which("chezmoi"), "chezmoi required")
    def test_rendered_bundle_retries_surviving_batch_entries(self):
        template = HERE.parent / ".chezmoiscripts/02-install/run_onchange_03-brew-bundle.sh.tmpl"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for directory in ("dot_private", ".chezmoitemplates", "dot_local/bin", "bin"):
                (root / directory).mkdir(parents=True)
            templates = root / ".chezmoitemplates"
            (templates / "package-files").write_text('{"files":["Brewfile_base"],"hostname":"fixture","package_profile":"base"}')
            (templates / "package-manifest").write_text('{{ include "dot_private/Brewfile_base" }}')
            shutil.copy(HERE.parent / ".chezmoitemplates/script-guard.sh", templates)
            shutil.copy(SCRIPT, root / "dot_local/bin")
            (root / "dot_local/bin/executable_brewfile-filter-bottled").write_text(
                "import sys; sys.stdout.write(sys.stdin.read())")
            manifest = root / "dot_private/Brewfile_base"
            original = 'brew "cleanup-fixtures/test/removed"\nbrew "wanted"\n'
            manifest.write_text(original)
            brew = root / "bin/brew"
            brew.write_text("""#!/bin/sh
case "$1" in
    --prefix) echo "$HOME" ;;
    bundle)
        case "$*" in *--verbose*) ;; *) exit 0 ;; esac
        for arg do case "$arg" in --file=*) file=${arg#--file=} ;; esac; done
        if grep -q '/removed' "$file"; then
            awk '/^`brew bundle`/ { print "Installing wanted has failed!";
                sub("1 Brewfile dependency", "2 Brewfile dependencies") } { print }' "$FIXTURE"
            exit 1
        fi
        grep -q 'brew "wanted"' "$file" || exit 2
        echo 'attempted wanted'
        exit "$RETRY_STATUS"
        ;;
esac
""")
            brew.chmod(0o755)
            config = root / "empty.toml"
            config.touch()
            env = dict(os.environ, HOME=tmp, PATH=str(brew.parent) + os.pathsep + os.environ["PATH"],
                       FIXTURE=str(FIXTURES / "removed.txt"))
            rendered = subprocess.run(["chezmoi", "--source", tmp, "--config", str(config),
                                       "execute-template"], input=template.read_text(), env=env,
                                      capture_output=True, text=True, check=True)
            script = root / "install-bundle"
            script.write_text(rendered.stdout)
            state = root / "state"
            pending = state / "dotfiles/pending-scripts/run_onchange_03-brew-bundle.sh"
            for status in ("0", "1"):
                run = subprocess.run(["bash", str(script)], text=True, capture_output=True,
                                     env=dict(env, RETRY_STATUS=status, XDG_STATE_HOME=str(state)))
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(pending.exists(), status == "1", run.stderr)
                self.assertIn("attempted wanted", run.stdout)
                self.assertIn("upstream-removed", run.stderr)
                self.assertEqual(manifest.read_text(), original)

    def test_success(self):
        proc = self.run_case("", 0)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()
