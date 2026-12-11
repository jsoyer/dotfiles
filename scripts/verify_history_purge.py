#!/usr/bin/env python3
"""Verify that a git clone's history contains none of the purge-list entries.

Usage: verify_history_purge.py <clone-path> <purge-list-file>

The purge list lives OUTSIDE the repo (it names infra). One entry per line, `#` comments
and blank lines ignored:

    path:<file or dir/>      a path (exact file, or directory prefix) that must never
                             appear in any commit of any ref
    string:<literal>         a text that must not appear (case-insensitive) in any blob,
                             commit message or annotated tag message

Scans ALL refs: every path ever touched (git log --all --name-only), every reachable blob
(git rev-list --objects --all | git cat-file --batch), every commit message and every
ref/tag message.

Exit 0 = no hits, 1 = hits, 2 = usage or git error. Output never contains matched text:
only the entry kind and index, the short object/commit sha and the path. For `path:`
entries the path is the purge-list path itself (already known to the operator).

Python 3.9 compatible, stdlib only.
"""

import subprocess
import sys

KINDS = ("path", "string")


def parse_list(text):
    paths, strings = [], []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        kind, sep, value = line.partition(":")
        if not sep or kind not in KINDS or not value:
            raise ValueError("bad purge-list line (expected path:... or string:...)")
        (paths if kind == "path" else strings).append(value)
    if not paths and not strings:
        raise ValueError("purge list has no entries")
    return paths, strings


def git_out(clone, args):
    return subprocess.run(
        ["git", "-C", clone] + args,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).stdout


def path_matches(path, entry):
    if entry.endswith("/"):
        return path.startswith(entry)
    return path == entry or path.startswith(entry + "/")


def scan_paths(clone, paths):
    hits = []
    out = git_out(clone, ["log", "--all", "--name-only", "--format=%x01%h", "-z"])
    seen = set()
    sha = ""
    for token in out.decode("utf-8", "replace").split("\0"):
        if token.startswith("\x01"):
            sha = token[1:].split("\n")[0]
            token = token.split("\n", 1)[1] if "\n" in token else ""
        name = token.strip("\n")
        if not name:
            continue
        for idx, entry in enumerate(paths):
            key = (idx, name)
            if key not in seen and path_matches(name, entry):
                seen.add(key)
                hits.append("path[%d] %s first-seen-in %s" % (idx, name, sha))
    return hits


def blob_listing(clone):
    out = git_out(clone, ["rev-list", "--objects", "--all"]).decode("utf-8", "replace")
    names = {}
    for line in out.splitlines():
        sha, _, name = line.partition(" ")
        names.setdefault(sha, name)
    return names


def scan_blobs(clone, strings):
    needles = [s.lower().encode("utf-8") for s in strings]
    names = blob_listing(clone)
    hits = []
    proc = subprocess.Popen(
        ["git", "-C", clone, "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    data, _ = proc.communicate("".join(sha + "\n" for sha in names).encode())
    pos = 0
    while pos < len(data):
        eol = data.index(b"\n", pos)
        header = data[pos:eol].split()
        if len(header) < 3:
            pos = eol + 1
            continue
        sha, kind, size = header[0].decode(), header[1], int(header[2])
        body = data[eol + 1 : eol + 1 + size]
        pos = eol + 1 + size + 1
        if kind != b"blob":
            continue
        lowered = body.lower()
        for idx, needle in enumerate(needles):
            if needle in lowered:
                hits.append(
                    "string[%d] blob %s path %s" % (idx, sha[:10], names.get(sha, "?"))
                )
    return hits


def scan_messages(clone, strings):
    needles = [s.lower() for s in strings]
    hits = []
    log = git_out(
        clone, ["log", "--all", "--format=%x01%h%x02%an <%ae>%n%cn <%ce>%n%B"]
    )
    for chunk in log.decode("utf-8", "replace").split("\x01"):
        sha, _, msg = chunk.partition("\x02")
        for idx, needle in enumerate(needles):
            if needle in msg.lower():
                hits.append("string[%d] commit-message/author %s" % (idx, sha.strip()))
    refs = git_out(
        clone, ["for-each-ref", "--format=%(refname)%02%(contents)%01"]
    ).decode("utf-8", "replace")
    for chunk in refs.split("\x01"):
        ref, _, msg = chunk.partition("\x02")
        for idx, needle in enumerate(needles):
            if needle in (ref + "\n" + msg).lower():
                hits.append("string[%d] ref %s" % (idx, ref.strip()))
    return hits


def main(argv):
    if len(argv) != 3:
        print("usage: verify_history_purge.py <clone-path> <purge-list-file>")
        return 2
    clone, list_file = argv[1], argv[2]
    try:
        with open(list_file) as handle:
            paths, strings = parse_list(handle.read())
        git_out(clone, ["rev-parse", "--git-dir"])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("error: %s" % type(exc).__name__)
        return 2
    hits = []
    try:
        if paths:
            hits += scan_paths(clone, paths)
        if strings:
            hits += scan_blobs(clone, strings) + scan_messages(clone, strings)
    except subprocess.CalledProcessError:
        print("error: git failed (empty repository?)")
        return 2
    for hit in hits:
        print("HIT " + hit)
    print(
        "%d hit(s); %d path entries, %d string entries"
        % (len(hits), len(paths), len(strings))
    )
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
