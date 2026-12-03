#!/usr/bin/env python3
"""Tests for dot_local/bin/executable_vault-reorg (temporary Git vaults, no network)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "dot_local/bin/executable_vault-reorg"
ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
           GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null")


def sh(cwd, *args, check=True):
    r = subprocess.run(args, cwd=cwd, env=ENV, capture_output=True, text=True)
    if check and r.returncode:
        raise AssertionError(f"{args}: {r.stdout}{r.stderr}")
    return r


class VaultReorg(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.remote = t / "remote.git"
        sh(t, "git", "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.v = t / "vault"
        sh(t, "git", "clone", "-q", str(self.remote), str(self.v))
        self.write({
            "Projects/Alpha/Plan.md": "# Plan\nsee [[Notes]] and [[Projects/Beta/Spec|the spec]]\n"
                                      "![[diagram.png]] and [[Spec#Goals]] and [[Missing note]]\n",
            "Projects/Alpha/Notes.md": "back to [[Plan]], [rel](../Beta/Spec.md), [root](/Inbox/Todo.md)\n"
                                       "```\n[[Spec]] in code stays\n```\n`[[Spec]]` inline too\n",
            "Projects/Alpha/diagram.png": "PNG",
            "Projects/Beta/Spec.md": "# Goals\nlinked from [[Plan#Plan]] and [x](../Alpha/Notes.md)\n",
            "Inbox/Todo.md": "[[Spec]] [[Spec|alias]] ![[Spec#^b1]] [sp](My%20Note.md)\n",
            "Inbox/My Note.md": "spaces\n",
            ".obsidian/app.json": "{}",
        })
        sh(self.v, "git", "add", "-A")
        sh(self.v, "git", "commit", "-qm", "seed")
        sh(self.v, "git", "push", "-q", "origin", "HEAD:main")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, files):
        for rel, text in files.items():
            p = self.v / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)

    def run_tool(self, *args, check=True):
        r = subprocess.run([sys.executable, str(TOOL), "-C", str(self.v), *args],
                           env=ENV, capture_output=True, text=True)
        if check and r.returncode:
            raise AssertionError(f"vault-reorg {args}: rc={r.returncode}\n{r.stdout}{r.stderr}")
        return r

    def read(self, rel):
        return (self.v / rel).read_text()

    def unresolved_new(self):
        return self.run_tool("check", check=False)

    # ------------------------------------------------------------------ moves
    def test_folder_move_keeps_bare_links_and_rewrites_paths(self):
        self.run_tool("start", "beta")
        self.run_tool("mv", "Projects/Beta", "Archive/Beta")
        self.assertTrue((self.v / "Archive/Beta/Spec.md").exists())
        plan = self.read("Projects/Alpha/Plan.md")
        self.assertIn("[[Archive/Beta/Spec|the spec]]", plan)   # path-style rewritten
        self.assertIn("[[Spec#Goals]]", plan)                     # bare name still unique
        self.assertIn("[[Missing note]]", plan)                   # unresolved before: untouched
        notes = self.read("Projects/Alpha/Notes.md")
        self.assertIn("[rel](../../Archive/Beta/Spec.md)", notes)
        self.assertIn("```\n[[Spec]] in code stays\n```", notes)
        spec = self.read("Archive/Beta/Spec.md")
        self.assertIn("[x](../../Projects/Alpha/Notes.md)", spec)  # moved note's own md link
        self.assertEqual(self.unresolved_new().returncode, 0)
        self.assertEqual(sh(self.v, "git", "status", "--porcelain").stdout, "")  # committed

    def test_rename_rewrites_bare_links_keeping_alias_heading_embed(self):
        self.run_tool("start", "rename")
        self.run_tool("mv", "Projects/Beta/Spec.md", "Projects/Beta/Specification.md")
        todo = self.read("Inbox/Todo.md")
        self.assertIn("[[Specification]] [[Specification|alias]] ![[Specification#^b1]]", todo)
        self.assertIn("`[[Spec]]` inline too", self.read("Projects/Alpha/Notes.md"))

    def test_ambiguous_name_after_move_gets_a_path(self):
        self.write({"Other/Spec.md": "another spec\n"})
        sh(self.v, "git", "add", "-A"); sh(self.v, "git", "commit", "-qm", "dup")
        self.run_tool("start", "dup")
        # Inbox/Todo [[Spec]] resolved to the shortest path: Other/Spec.md (depth 1 < 2)
        self.run_tool("mv", "Other/Spec.md", "Deep/Er/Spec.md")
        self.assertIn("[[Deep/Er/Spec]]", self.read("Inbox/Todo.md"))
        self.assertEqual(self.unresolved_new().returncode, 0)

    def test_md_link_with_spaces_stays_encoded(self):
        self.run_tool("start", "sp")
        self.run_tool("mv", "Inbox/My Note.md", "Areas/My Note.md")
        self.assertIn("[sp](../Areas/My%20Note.md)", self.read("Inbox/Todo.md"))

    def test_crlf_is_kept(self):
        (self.v / "Inbox/Win.md").write_bytes(b"line\r\n[[Notes]]\r\n[[Projects/Alpha/Notes]]\r\n")
        sh(self.v, "git", "add", "-A"); sh(self.v, "git", "commit", "-qm", "crlf")
        self.run_tool("start", "crlf")
        self.run_tool("mv", "Projects/Alpha/Notes.md", "Projects/Alpha/Journal.md")
        self.assertEqual((self.v / "Inbox/Win.md").read_bytes(),
                         b"line\r\n[[Journal]]\r\n[[Projects/Alpha/Journal]]\r\n")

    def test_dry_run_changes_nothing(self):
        self.run_tool("start", "dry")
        head = sh(self.v, "git", "rev-parse", "HEAD").stdout
        out = self.run_tool("mv", "--dry-run", "Projects/Beta", "Archive/Beta").stdout
        self.assertIn("nothing changed", out)
        self.assertIn("[[Archive/Beta/Spec|the spec]]", out)  # exact rewrites shown
        self.assertEqual(sh(self.v, "git", "worktree", "list").stdout.count("\n"), 1)
        self.assertEqual(sh(self.v, "git", "rev-parse", "HEAD").stdout, head)
        self.assertTrue((self.v / "Projects/Beta/Spec.md").exists())

    # ------------------------------------------------------------------ guards
    def test_guards_refuse_dangerous_moves(self):
        self.run_tool("start", "guards")
        for src, dst in ((".obsidian", "X"), ("Inbox", ".hidden/Inbox"), ("../x", "y"),
                         ("Inbox/Todo.md", "Inbox/My Note.md"), ("Inbox/Todo.md", "inbox/todo.md"),
                         ("Projects", "Projects/Sub"), ("Nope.md", "Yes.md"), ("/etc/passwd", "x")):
            r = self.run_tool("mv", src, dst, check=False)
            self.assertNotEqual(r.returncode, 0, f"{src} -> {dst} should be refused")
        self.assertEqual(sh(self.v, "git", "status", "--porcelain").stdout, "")

    def test_dirty_tree_refused(self):
        self.run_tool("start", "dirty")
        (self.v / "Inbox/Todo.md").write_text("changed\n")
        r = self.run_tool("mv", "Inbox/My Note.md", "Areas/My Note.md", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not clean", r.stderr)

    def test_live_livesync_folder_refused(self):
        self.write({".obsidian/plugins/obsidian-livesync/data.json": "{}"})
        r = self.run_tool("start", "live", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("live LiveSync vault", r.stderr)

    def test_sync_work_tree_refused(self):
        sh(self.v, "git", "remote", "set-url", "origin", "git@github-vault-x:o/r.git")
        r = self.run_tool("start", "sync", check=False)
        self.assertIn("vault-git-sync work tree", r.stderr)

    def test_move_is_rolled_back_when_a_link_would_break(self):
        # a wiki link to a folder-path that only resolves by suffix match would break
        self.run_tool("start", "rb")
        head = sh(self.v, "git", "rev-parse", "HEAD").stdout
        tool = TOOL.read_text()
        # simulate a rewrite bug: make rewrite_all a no-op
        broken_tool = Path(self.tmp.name) / "vr-broken"
        broken_tool.write_text(tool.replace("        if edits:\n", "        if False:\n", 1))
        r = subprocess.run([sys.executable, str(broken_tool), "-C", str(self.v), "mv",
                            "Projects/Beta", "Archive/Beta"], env=ENV, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rolled back", r.stderr)
        self.assertEqual(sh(self.v, "git", "rev-parse", "HEAD").stdout, head)
        self.assertTrue((self.v / "Projects/Beta/Spec.md").exists())
        self.assertEqual(sh(self.v, "git", "status", "--porcelain").stdout, "")

    # ------------------------------------------------------------------ review findings
    def test_md_link_with_parentheses(self):
        self.write({"Inbox/Report(v2).md": "r\n",
                    "Inbox/Links.md": "[report](Report(v2).md) [esc](Report\\(v2\\).md)\n"})
        sh(self.v, "git", "add", "-A"); sh(self.v, "git", "commit", "-qm", "parens")
        self.run_tool("start", "parens")
        self.run_tool("mv", "Inbox/Report(v2).md", "Inbox/Report(v3).md")
        text = self.read("Inbox/Links.md")
        self.assertIn("[report](Report(v3).md)", text)
        self.assertNotIn("v2", text)
        self.assertEqual(self.unresolved_new().returncode, 0)

    def test_symlinked_note_refused(self):
        outside = Path(self.tmp.name) / "outside.md"
        outside.write_text("[[Spec]]\n")
        os.symlink(outside, self.v / "Inbox/Link.md")
        sh(self.v, "git", "add", "-A"); sh(self.v, "git", "commit", "-qm", "symlink")
        r = self.run_tool("start", "sym", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("symbolic link", r.stderr)
        self.assertEqual(outside.read_text(), "[[Spec]]\n")

    def test_failing_commit_hook_rolls_back(self):
        self.run_tool("start", "hook")
        head = sh(self.v, "git", "rev-parse", "HEAD").stdout
        hook = self.v / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n"); hook.chmod(0o755)
        r = self.run_tool("mv", "Projects/Beta", "Archive/Beta", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rolled back", r.stderr)
        self.assertEqual(sh(self.v, "git", "rev-parse", "HEAD").stdout, head)
        self.assertEqual(sh(self.v, "git", "status", "--porcelain").stdout, "")
        self.assertTrue((self.v / "Projects/Beta/Spec.md").exists())

    def test_baseline_is_per_note(self):
        self.run_tool("start", "base")          # Plan.md already has [[Missing note]]
        (self.v / "Inbox/Todo.md").write_text("[[Missing note]]\n")   # same text, other note
        sh(self.v, "git", "commit", "-qam", "edit")
        self.assertEqual(self.unresolved_new().returncode, 1)
        # and the known one is still known after its note moved
        sh(self.v, "git", "checkout", "-q", "--", "."); sh(self.v, "git", "reset", "-q", "--hard", "HEAD~1")
        self.run_tool("mv", "Projects/Alpha", "Archive/Alpha")
        self.assertEqual(self.unresolved_new().returncode, 0)

    def test_folder_with_hidden_descendant_refused(self):
        self.write({"Projects/Beta/.cache/x": "x"})
        sh(self.v, "git", "add", "-A", "-f"); sh(self.v, "git", "commit", "-qm", "hidden")
        self.run_tool("start", "hid")
        r = self.run_tool("mv", "Projects/Beta", "Archive/Beta", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("hidden", r.stderr)
        self.assertTrue((self.v / "Projects/Beta/.cache/x").exists())

    def test_abort_refused_off_branch_keeps_main_edits(self):
        self.run_tool("start", "off")
        sh(self.v, "git", "checkout", "-q", "main")
        (self.v / "Inbox/Todo.md").write_text("precious edit\n")
        r = self.run_tool("abort", "--yes", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.read("Inbox/Todo.md"), "precious edit\n")

    def test_sync_name_validated(self):
        self.run_tool("start", "inj")
        self.run_tool("mv", "Inbox", "Archive/Inbox")
        head = sh(self.v, "git", "rev-parse", "origin/main").stdout
        for args in (["--sync-name", "x;touch /tmp/pwned"], ["--sync-ssh", "-oProxyCommand=x", "--sync-name", "j"]):
            r = self.run_tool("finish", "--merge", *args, check=False)
            self.assertNotEqual(r.returncode, 0)
        sh(self.v, "git", "fetch", "-q")
        self.assertEqual(sh(self.v, "git", "rev-parse", "origin/main").stdout, head)

    # ------------------------------------------------------------------ finish / abort
    def test_finish_merge_pushes(self):
        self.run_tool("start", "fin")
        self.run_tool("mv", "Projects/Beta", "Archive/Beta")
        out = self.run_tool("finish", "--merge", "--sync-name", "jsoyer").stdout
        self.assertIn("merged into main and pushed", out)
        self.assertIn("vault-git-sync@jsoyer", out)
        log = sh(self.v, "git", "log", "--oneline", "origin/main").stdout
        self.assertIn("vault: reorg/", log)

    def test_finish_undoes_merge_that_breaks_links(self):
        self.run_tool("start", "race")
        self.run_tool("mv", "Projects/Beta/Spec.md", "Projects/Beta/Specification.md")
        # meanwhile, someone adds on main a note linking to the old name
        other = Path(self.tmp.name) / "other"
        sh(self.tmp.name, "git", "clone", "-q", str(self.remote), str(other))
        (other / "Inbox/New.md").write_text("[[Spec]]\n")
        sh(other, "git", "add", "-A"); sh(other, "git", "commit", "-qm", "new")
        sh(other, "git", "push", "-q", "origin", "HEAD:main")
        remote_before = sh(other, "git", "rev-parse", "HEAD").stdout
        r = self.run_tool("finish", "--merge", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("merge undone", r.stderr)
        self.assertEqual(sh(self.v, "git", "ls-remote", "origin", "main").stdout.split()[0],
                         remote_before.strip())
        self.assertEqual(sh(self.v, "git", "branch", "--show-current").stdout.strip()[:6], "reorg/")

    def test_abort(self):
        self.run_tool("start", "ab")
        self.run_tool("mv", "Inbox", "Archive/Inbox")
        self.assertNotEqual(self.run_tool("abort", check=False).returncode, 0)  # needs --yes
        self.run_tool("abort", "--yes")
        self.assertEqual(sh(self.v, "git", "branch", "--show-current").stdout.strip(), "main")
        self.assertTrue((self.v / "Inbox/Todo.md").exists())


if __name__ == "__main__":
    unittest.main(verbosity=1)
