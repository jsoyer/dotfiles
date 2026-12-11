"""_cache_eval fallbacks must evaluate the init script, never print it.

When the generator exits non-zero (or sourcing the cache fails) the helper
falls back to running the generator directly. The fallback has to eval the
generator's OUTPUT; a bare `eval "$cmd"` only prints the script to the
terminal at shell startup and leaves the tool inactive.
"""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (label, template, shell)
DEFINITIONS = (
    ("zsh dot_zshrc", "dot_zshrc.tmpl", "zsh"),
    ("bash 00-env", "dot_bash/00-env.bash.tmpl", "bash"),
    ("bash dot_bashrc", "dot_bashrc.tmpl", "bash"),
)

# Generators: exit non-zero after printing; or print a script whose last
# command fails so `source cache` returns non-zero.
GENERATORS = {
    "failing-generator": 'echo "export CACHE_EVAL_PROBE=ok"; exit 1',
    "failing-source": 'echo "export CACHE_EVAL_PROBE=ok; false"',
}


def extract_function(path: Path) -> str:
    text = path.read_text()
    match = re.search(r"^_cache_eval\(\) \{\n.*?^\}\n", text, re.S | re.M)
    if not match:
        raise AssertionError(f"_cache_eval not found in {path}")
    return match.group(0)


class CacheEvalFallbackTest(unittest.TestCase):
    def run_case(self, template: str, shell: str, body: str):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            bindir = Path(tmp) / "bin"
            home.mkdir()
            bindir.mkdir()
            gen = bindir / "fakegen"
            gen.write_text(f"#!/bin/sh\n{body}\n")
            gen.chmod(0o755)
            func = extract_function(ROOT / template)
            script = (
                f"{func}\n"
                "_cache_eval fakegen 'fakegen'\n"
                'echo "PROBE=${CACHE_EVAL_PROBE:-unset}" >&2\n'
            )
            env = {
                "HOME": str(home),
                "PATH": f"{bindir}:/usr/bin:/bin",
                "XDG_CACHE_HOME": str(home / ".cache"),
            }
            return subprocess.run(
                [shutil.which(shell), "-c", script],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )

    def test_fallbacks_evaluate_instead_of_printing(self):
        for label, template, shell in DEFINITIONS:
            if not shutil.which(shell):
                continue
            for gen_name, body in GENERATORS.items():
                with self.subTest(definition=label, generator=gen_name):
                    result = self.run_case(template, shell, body)
                    self.assertEqual(result.stdout, "", "init script was printed")
                    self.assertIn("PROBE=ok", result.stderr)


if __name__ == "__main__":
    unittest.main()
