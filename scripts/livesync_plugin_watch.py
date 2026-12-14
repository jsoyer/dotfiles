#!/usr/bin/env python3
"""Open ONE issue when a new Self-hosted LiveSync plugin release appears upstream.

Looks at the stable (non-draft, non-prerelease, not `-cli`) releases of
vrtmrz/obsidian-livesync. When the newest one is newer than every release already
announced, it opens the issue `LiveSync plugin <version> released` in the current
repository. "Already announced" is read from the issues themselves (open and closed,
exact title match, bot-authored only), so no state file is needed and a re-run never duplicates.

Uses the `gh` CLI; the token comes from GH_TOKEN in the environment only.
Exit 0 on success or nothing to do, 1 when a GitHub call fails.

Python 3.9, stdlib only.
"""

import json
import re
import subprocess
import sys
from typing import List, Optional, Tuple

UPSTREAM = "vrtmrz/obsidian-livesync"
TAG_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)$")
# Login of issues created with GITHUB_TOKEN: gh prints `app/github-actions`, the REST
# API `github-actions[bot]`. Any other author is untrusted (the repo is public).
BOT_LOGINS = {"app/github-actions", "github-actions", "github-actions[bot]"}
TITLE_RE = re.compile(r"^LiveSync plugin ([0-9]+\.[0-9]+\.[0-9]+) released$")


def title_for(version: str) -> str:
    return "LiveSync plugin %s released" % version


def version_key(tag: str) -> Optional[Tuple[int, int, int]]:
    m = TAG_RE.match(tag)
    return tuple(int(g) for g in m.groups()) if m else None  # type: ignore[return-value]


def pick_release(releases: List[dict]) -> Optional[dict]:
    """Newest stable plugin release, or None."""
    best, best_key = None, None
    for rel in releases:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        key = version_key(str(rel.get("tag_name", "")))
        if key is not None and (best_key is None or key > best_key):
            best, best_key = rel, key
    return best


def announced_max(titles: List[str]) -> Optional[Tuple[int, int, int]]:
    keys = []
    for title in titles:
        m = TITLE_RE.match(title)
        if m:
            keys.append(version_key(m.group(1)))
    return max(keys) if keys else None


def body_for(rel: dict) -> str:
    tag = rel["tag_name"]
    return (
        "Upstream released the Self-hosted LiveSync plugin %s: %s\n\n"
        "- [ ] Update the plugin in Obsidian on the clients (Settings > Community plugins).\n"
        "- [ ] Check whether the CLI pin moved: `dot_local/share/livesync-cli/pin.env` "
        "(the weekly `livesync-bump` workflow proposes the PR when a `-cli` tag follows).\n"
        % (
            tag,
            rel.get("html_url")
            or "https://github.com/%s/releases/tag/%s" % (UPSTREAM, tag),
        )
    )


def run(gh) -> int:
    rel = pick_release(gh.list_releases())
    if rel is None:
        print("no stable plugin release found")
        return 0
    key = version_key(rel["tag_name"])
    titles = [
        i.get("title", "")
        for i in gh.issues()
        if (i.get("author") or {}).get("login") in BOT_LOGINS
    ]
    if title_for(rel["tag_name"]) in titles:
        print("%s already announced" % rel["tag_name"])
        return 0
    seen = announced_max(titles)
    if seen is not None and key <= seen:
        print("%s is not newer than the last announced release" % rel["tag_name"])
        return 0
    gh.create_issue(title_for(rel["tag_name"]), body_for(rel))
    print("announced %s" % rel["tag_name"])
    return 0


class GhCli:
    def _gh(self, *args: str) -> str:
        return subprocess.run(
            ("gh",) + args, check=True, capture_output=True, text=True
        ).stdout

    def list_releases(self) -> List[dict]:
        out = self._gh("api", "repos/%s/releases?per_page=50" % UPSTREAM)
        return json.loads(out)

    def issues(self) -> List[dict]:
        out = self._gh(
            "issue",
            "list",
            "--state",
            "all",
            "--search",
            '"LiveSync plugin" in:title',
            "--limit",
            "200",
            "--json",
            "title,author",
        )
        return json.loads(out)

    def create_issue(self, title: str, body: str) -> None:
        self._gh("issue", "create", "--title", title, "--body", body)


def main() -> int:
    try:
        return run(GhCli())
    except (subprocess.CalledProcessError, OSError, ValueError) as exc:
        detail = getattr(exc, "stderr", "") or exc
        print("livesync-plugin-watch failed: %s" % str(detail).strip(), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
