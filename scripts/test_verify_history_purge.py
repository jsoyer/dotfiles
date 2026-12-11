#!/usr/bin/env python3
"""Tests for scripts/verify_history_purge.py (cleanup-d, sprint 3).

Builds tiny throwaway git repos where a purge-list path and string were committed and
later deleted (history still holds them), on a side branch and in a tag message, and
checks that the verifier exits 1 without ever echoing the planted values, and exits 0
on a clean repo. Planted values are built by concatenation.

Python 3.9 compatible, stdlib only.
"""

import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "verify_history_purge.py")

SECRET_STR = "host-" + "alpha-zulu.tail" + "1234.example"
SECRET_DIR = "tools/" + "old-context"
SECRET_FILE = "inventory/" + "hosts.yml"


def git(cwd, *args):
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    subprocess.run(
        ["git"] + list(args),
        cwd=cwd,
        env=env,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def write(root, rel, text):
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as handle:
        handle.write(text)


def run_verify(clone, list_file):
    return subprocess.run(
        [sys.executable, SCRIPT, clone, list_file],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )


class VerifyHistoryPurge(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = os.path.join(self._tmp.name, "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        self.list_file = os.path.join(self._tmp.name, "purge-list.txt")
        with open(self.list_file, "w") as handle:
            handle.write(
                "# comment\n\npath:%s/\npath:%s\nstring:%s\n"
                % (SECRET_DIR, SECRET_FILE, SECRET_STR)
            )

    def commit(self, message):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)

    def test_clean_history_exits_zero(self):
        write(self.repo, "README.md", "nothing sensitive\n")
        self.commit("init")
        result = run_verify(self.repo, self.list_file)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_deleted_path_and_string_still_in_history(self):
        write(self.repo, "README.md", "ok\n")
        write(self.repo, SECRET_DIR + "/a.py", "x = 1\n")
        write(self.repo, "notes.txt", "see " + SECRET_STR + "\n")
        self.commit("add")
        os.remove(os.path.join(self.repo, SECRET_DIR, "a.py"))
        os.remove(os.path.join(self.repo, "notes.txt"))
        self.commit("remove")
        result = run_verify(self.repo, self.list_file)
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, out)
        self.assertIn(SECRET_DIR + "/a.py", out)
        self.assertIn("notes.txt", out)
        self.assertNotIn(SECRET_STR, out)

    def test_exact_file_path_and_side_branch(self):
        write(self.repo, "README.md", "ok\n")
        self.commit("init")
        git(self.repo, "checkout", "-q", "-b", "side")
        write(self.repo, SECRET_FILE, "a: b\n")
        self.commit("side")
        git(self.repo, "checkout", "-q", "main")
        result = run_verify(self.repo, self.list_file)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(SECRET_FILE, result.stdout)

    def test_string_in_commit_message(self):
        write(self.repo, "README.md", "ok\n")
        self.commit("mentions " + SECRET_STR)
        result = run_verify(self.repo, self.list_file)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(SECRET_STR, result.stdout + result.stderr)

    def test_string_in_annotated_tag_only(self):
        write(self.repo, "README.md", "ok\n")
        self.commit("init")
        git(self.repo, "tag", "-a", "v1", "-m", "tag " + SECRET_STR)
        result = run_verify(self.repo, self.list_file)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(SECRET_STR, result.stdout + result.stderr)

    def test_string_match_is_case_insensitive(self):
        write(self.repo, "a.txt", SECRET_STR.upper() + "\n")
        self.commit("add")
        self.assertEqual(run_verify(self.repo, self.list_file).returncode, 1)

    def test_prefix_does_not_match_sibling_name(self):
        write(self.repo, SECRET_DIR + "-other/a.py", "x\n")
        self.commit("add")
        self.assertEqual(run_verify(self.repo, self.list_file).returncode, 0)

    def test_bad_usage_exits_two(self):
        result = run_verify(self.repo, os.path.join(self._tmp.name, "missing.txt"))
        self.assertEqual(result.returncode, 2)
        empty = os.path.join(self._tmp.name, "empty.txt")
        with open(empty, "w") as handle:
            handle.write("# nothing\n")
        self.assertEqual(run_verify(self.repo, empty).returncode, 2)


if __name__ == "__main__":
    unittest.main()
