#!/usr/bin/env python3
"""Tests for scripts/livesync_plugin_watch.py and its workflow (no network)."""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import livesync_plugin_watch as w  # noqa: E402

WORKFLOW = ROOT / ".github/workflows/livesync-plugin-watch.yml"


def rel(tag, prerelease=False, draft=False):
    return {
        "tag_name": tag,
        "prerelease": prerelease,
        "draft": draft,
        "html_url": "https://github.com/vrtmrz/obsidian-livesync/releases/tag/" + tag,
    }


class FakeGh:
    """Stands in for the GitHub API: records created issues, never touches the net."""

    def __init__(self, releases, titles=()):
        self.releases = releases
        self.titles = list(titles)
        self.created = []

    def list_releases(self):
        return self.releases

    def issues(self):
        out = []
        for t in self.titles:
            # plain strings are genuine bot issues; tuples carry an explicit author
            title, author = t if isinstance(t, tuple) else (t, "app/github-actions")
            out.append({"title": title, "author": {"login": author}})
        return out

    def create_issue(self, title, body):
        self.created.append((title, body))
        self.titles.append(title)


class PickRelease(unittest.TestCase):
    def test_skips_prerelease_draft_and_cli_tags(self):
        rels = [
            rel("1.0.56-cli"),
            rel("1.0.57", prerelease=True),
            rel("1.0.58", draft=True),
            rel("1.0.55"),
            rel("1.0.54"),
            rel("v2-beta"),
        ]
        self.assertEqual(w.pick_release(rels)["tag_name"], "1.0.55")

    def test_numeric_not_lexical_order(self):
        self.assertEqual(
            w.pick_release([rel("1.0.9"), rel("1.0.10")])["tag_name"], "1.0.10"
        )

    def test_none_when_nothing_stable(self):
        self.assertIsNone(w.pick_release([rel("1.0.1-cli")]))


class Run(unittest.TestCase):
    def test_opens_one_issue_for_new_release(self):
        gh = FakeGh([rel("1.0.55")], ["LiveSync plugin 1.0.54 released"])
        self.assertEqual(w.run(gh), 0)
        self.assertEqual(len(gh.created), 1)
        title, body = gh.created[0]
        self.assertEqual(title, "LiveSync plugin 1.0.55 released")
        self.assertIn("releases/tag/1.0.55", body)
        self.assertIn("Obsidian", body)
        self.assertIn("pin.env", body)

    def test_no_duplicate_on_second_run(self):
        gh = FakeGh([rel("1.0.55")])
        w.run(gh)
        w.run(gh)
        self.assertEqual(len(gh.created), 1)

    def test_closed_issue_counts_as_announced(self):
        # issues() covers open and closed issues alike
        gh = FakeGh([rel("1.0.55")], ["LiveSync plugin 1.0.55 released"])
        w.run(gh)
        self.assertEqual(gh.created, [])

    def test_older_release_than_announced_is_ignored(self):
        gh = FakeGh([rel("1.0.54")], ["LiveSync plugin 1.0.55 released"])
        w.run(gh)
        self.assertEqual(gh.created, [])

    def test_first_run_announces_only_latest(self):
        gh = FakeGh([rel("1.0.54"), rel("1.0.55")])
        w.run(gh)
        self.assertEqual(
            [t for t, _ in gh.created], ["LiveSync plugin 1.0.55 released"]
        )

    def test_forged_issue_by_another_user_does_not_suppress(self):
        forged = ("LiveSync plugin 99.0.0 released", "mallory")
        gh = FakeGh([rel("1.0.55")], [forged])
        w.run(gh)
        self.assertEqual([t for t, _ in gh.created], ["LiveSync plugin 1.0.55 released"])

    def test_forged_same_title_does_not_block_real_announcement(self):
        gh = FakeGh([rel("1.0.55")], [("LiveSync plugin 1.0.55 released", "mallory")])
        w.run(gh)
        self.assertEqual(len(gh.created), 1)

    def test_bot_login_spellings_are_accepted(self):
        for login in ("app/github-actions", "github-actions", "github-actions[bot]"):
            gh = FakeGh([rel("1.0.55")], [("LiveSync plugin 1.0.55 released", login)])
            w.run(gh)
            self.assertEqual(gh.created, [], login)

    def test_unrelated_titles_do_not_block(self):
        gh = FakeGh([rel("1.0.55")], ["LiveSync plugin 1.0.55 released?", "other"])
        w.run(gh)
        self.assertEqual(len(gh.created), 1)

    def test_no_release_is_a_clean_noop(self):
        gh = FakeGh([rel("1.0.5-cli")])
        self.assertEqual(w.run(gh), 0)
        self.assertEqual(gh.created, [])


class WorkflowShape(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()

    def test_triggers_and_permissions(self):
        self.assertRegex(self.text, r"(?m)^  schedule:\n    - cron: '")
        self.assertRegex(self.text, r"(?m)^  workflow_dispatch:")
        self.assertRegex(self.text, r"(?m)^permissions: \{\}$")
        perms = re.search(r"(?m)^    permissions:\n((?:      .*\n)+)", self.text).group(
            1
        )
        self.assertEqual([ln.strip() for ln in perms.splitlines()], ["issues: write"])

    def test_token_only_via_env_and_no_credentials_persisted(self):
        self.assertEqual(len(re.findall(r"\$\{\{", self.text)), 1)
        self.assertRegex(
            self.text, r"env:\n          GH_TOKEN: \$\{\{ github\.token \}\}"
        )
        self.assertIn("persist-credentials: false", self.text)
        self.assertIn("python3 scripts/livesync_plugin_watch.py", self.text)


if __name__ == "__main__":
    unittest.main()
