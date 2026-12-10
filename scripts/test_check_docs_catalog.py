#!/usr/bin/env python3
"""Unit tests for scripts/check_docs_catalog.py using temp-dir fixtures.

Python 3.9 compatible, stdlib only.
"""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_docs_catalog as cdc  # noqa: E402


def _make_clean_repo(root: Path) -> None:
    """Create a minimal repository tree that satisfies all catalog checks."""
    (root / "dot_local" / "bin").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "archive").mkdir(parents=True, exist_ok=True)

    (root / "README.md").write_text(
        "# Dotfiles\n\n"
        "See [docs](docs/README.md) and [scripts](dot_local/bin/README.md).\n"
        "External [chezmoi](https://www.chezmoi.io/) and [mail](mailto:a@example.com).\n"
        "[section](#dotfiles)\n",
        encoding="utf-8",
    )
    (root / "docs" / "README.md").write_text(
        "# Documentation Index\n\n"
        "- [GUIDE.md](GUIDE.md)\n"
        "- [GUIDE section](GUIDE.md#details)\n"
        "- [Root](../README.md)\n",
        encoding="utf-8",
    )
    (root / "docs" / "GUIDE.md").write_text(
        "# Guide\n\n## Details\n\nBack to [index](README.md).\n",
        encoding="utf-8",
    )
    # Archived docs are exempt from docs/README.md and from link checking.
    (root / "docs" / "archive" / "OLD.md").write_text(
        "# Old\n\nBroken [missing](does-not-exist.md).\n",
        encoding="utf-8",
    )
    (root / "dot_local" / "bin" / "executable_hello").write_text(
        "#!/usr/bin/env bash\necho hi\n",
        encoding="utf-8",
    )
    (root / "dot_local" / "bin" / "README.md").write_text(
        "# Utility Scripts\n\n"
        "### hello\n\n"
        "Print a greeting. See [guide](../../docs/GUIDE.md#details).\n",
        encoding="utf-8",
    )


class CheckDocsCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        _make_clean_repo(self.root)

    def _run_main(self) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = cdc.main(["--root", str(self.root)])
        return rc, stdout.getvalue(), stderr.getvalue()

    def test_clean_tree_passes_exit_zero(self) -> None:
        rc, stdout, stderr = self._run_main()
        self.assertEqual(rc, 0, msg=stderr)
        self.assertEqual(stderr, "")
        self.assertIn("OK", stdout)

    def test_cli_subprocess_exit_zero_on_clean_tree(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "check_docs_catalog.py"), "--root", str(self.root)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_missing_heading_in_bin_readme(self) -> None:
        (self.root / "dot_local" / "bin" / "executable_foo").write_text(
            "#!/usr/bin/env bash\n",
            encoding="utf-8",
        )
        rc, _, stderr = self._run_main()
        self.assertEqual(rc, 1)
        self.assertIn("dot_local/bin/README.md:", stderr)
        self.assertIn("foo", stderr)
        self.assertIn(". Next: ", stderr)

    def test_prose_or_prefix_heading_does_not_satisfy_bin_catalog(self) -> None:
        (self.root / "dot_local" / "bin" / "executable_foo").write_text(
            "#!/usr/bin/env bash\n",
            encoding="utf-8",
        )
        (self.root / "dot_local" / "bin" / "executable_foo-bar").write_text(
            "#!/usr/bin/env bash\n",
            encoding="utf-8",
        )
        bin_readme = self.root / "dot_local" / "bin" / "README.md"
        bin_readme.write_text(
            bin_readme.read_text(encoding="utf-8")
            + "\nMentioning foo in prose only.\n\n### foo-bar\n\nDoes foo-bar.\n",
            encoding="utf-8",
        )
        rc, _, stderr = self._run_main()
        self.assertEqual(rc, 1)
        self.assertIn("foo:", stderr)
        self.assertNotIn("foo-bar:", stderr)

    def test_chezmoi_prefix_and_tmpl_normalization(self) -> None:
        (self.root / "dot_local" / "bin" / "private_executable_nuke.tmpl").write_text(
            "#!/usr/bin/env bash\n",
            encoding="utf-8",
        )
        (self.root / "dot_local" / "bin" / "dot_helper").write_text(
            "#!/usr/bin/env bash\n",
            encoding="utf-8",
        )
        bin_readme = self.root / "dot_local" / "bin" / "README.md"
        bin_readme.write_text(
            bin_readme.read_text(encoding="utf-8")
            + "\n### nuke\n\nWipe state.\n\n### .helper\n\nHidden helper.\n",
            encoding="utf-8",
        )
        rc, _, stderr = self._run_main()
        self.assertEqual(rc, 0, msg=stderr)

    def test_exempt_helper_libraries_and_tests_ignored(self) -> None:
        for fname in (
            "brew-bundle-classify.py",
            "package_layers.py",
            "package-plan.ps1",
            "scoopw.ps1",
            "sysup-os-check.ps1",
            "test_brew_untap_blacklisted.py",
            "test_brewfile_filter_bottled.py",
            "test_breww.py",
            "test_misew.py",
        ):
            (self.root / "dot_local" / "bin" / fname).write_text("# helper\n", encoding="utf-8")
        rc, _, stderr = self._run_main()
        self.assertEqual(rc, 0, msg=stderr)

    def test_unlisted_non_executable_file_is_flagged(self) -> None:
        (self.root / "dot_local" / "bin" / "unlisted_helper.py").write_text(
            "# not allowlisted\n",
            encoding="utf-8",
        )
        (self.root / "dot_local" / "bin" / "NOTES.txt").write_text(
            "random notes\n",
            encoding="utf-8",
        )
        rc, _, stderr = self._run_main()
        self.assertEqual(rc, 1)
        self.assertIn("unlisted_helper.py", stderr)
        self.assertIn("NOTES.txt", stderr)

    def test_missing_docs_index_link_in_docs_readme(self) -> None:
        (self.root / "docs" / "NEW_DOC.md").write_text("# New Doc\n", encoding="utf-8")
        rc, _, stderr = self._run_main()
        self.assertEqual(rc, 1)
        self.assertIn("docs/README.md:", stderr)
        self.assertIn("NEW_DOC.md", stderr)
        self.assertIn(". Next: ", stderr)

    def test_broken_relative_links_across_root_docs_and_bin(self) -> None:
        (self.root / "README.md").write_text(
            "# Dotfiles\n\nBroken [link](docs/NO_SUCH.md).\n",
            encoding="utf-8",
        )
        (self.root / "docs" / "GUIDE.md").write_text(
            "# Guide\n\nBroken [other](MISSING.md#sec).\n",
            encoding="utf-8",
        )
        bin_readme = self.root / "dot_local" / "bin" / "README.md"
        bin_readme.write_text(
            bin_readme.read_text(encoding="utf-8")
            + "\nBroken [bad](../docs/RUNBOOK.md#x).\n",
            encoding="utf-8",
        )
        rc, _, stderr = self._run_main()
        self.assertEqual(rc, 1)
        self.assertIn("README.md:3:", stderr)
        self.assertIn("docs/GUIDE.md:3:", stderr)
        self.assertIn("dot_local/bin/README.md:", stderr)
        self.assertIn(". Next: ", stderr)

    def test_fenced_and_inline_code_links_are_ignored(self) -> None:
        (self.root / "docs" / "GUIDE.md").write_text(
            "# Guide\n\n"
            "Inline `[fake](NOPE.md)` is ignored.\n\n"
            "```markdown\n"
            "[example](ALSO_NOPE.md)\n"
            "### fake-script-heading\n"
            "```\n",
            encoding="utf-8",
        )
        rc, _, stderr = self._run_main()
        self.assertEqual(rc, 0, msg=stderr)


if __name__ == "__main__":
    unittest.main()
