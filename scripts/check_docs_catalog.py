#!/usr/bin/env python3
"""Check that scripts in dot_local/bin, docs/*.md, and relative doc links stay in sync.

Rules enforced (PRD cleanup-c-english-docs):
1. Every entry in dot_local/bin/ (after stripping chezmoi prefixes and .tmpl),
   except an explicit allowlist of helper libraries, tests, Windows .ps1
   counterparts, and README.md itself, has a `### <name>` heading in
   dot_local/bin/README.md.
2. Every docs/*.md file (excluding docs/README.md and docs/archive/) is linked
   from docs/README.md.
3. Every relative Markdown link in README.md, docs/*.md (excluding
   docs/archive/), and dot_local/bin/README.md points to an existing path.

Python 3.9 compatible, stdlib only.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterator, List, Optional, Sequence, Set, Tuple

# Explicit allowlist of non-catalog entries in dot_local/bin/.
EXEMPT_BIN_FILES = frozenset(
    {
        "README.md",
        # Helper libraries imported or invoked by other scripts
        "brew-bundle-classify.py",
        "package_layers.py",
        # Windows PowerShell counterparts of cataloged executable_* scripts
        "gh-app-token.ps1",
        "git-credential-ghapp.ps1",
        "package-plan.ps1",
        "scoopw.ps1",
        "sysup-os-check.ps1",
        # Unit tests co-located in dot_local/bin/
        "test_brew_untap_blacklisted.py",
        "test_brewfile_filter_bottled.py",
        "test_breww.py",
        "test_misew.py",
    }
)

CHEZMOI_PREFIXES = ("private_", "readonly_", "executable_")
HEADING_RE = re.compile(r"^###\s+`?([A-Za-z0-9._-]+)`?(?:\s|$)")
INLINE_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
REF_DEF_RE = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
SKIP_SCHEMES = ("http://", "https://", "mailto:", "tel:", "javascript:")


def normalize_chezmoi_bin_name(filename: str) -> str:
    """Return the deployed command name for a dot_local/bin source file."""
    name = filename
    changed = True
    while changed:
        changed = False
        for prefix in CHEZMOI_PREFIXES:
            if name.startswith(prefix):
                name = name[len(prefix) :]
                changed = True
    if name.startswith("dot_"):
        name = "." + name[len("dot_") :]
    if name.endswith(".tmpl"):
        name = name[: -len(".tmpl")]
    return name


def iter_lines_outside_fences(text: str) -> Iterator[Tuple[int, str]]:
    """Yield (1-based line number, line) skipping fenced code blocks."""
    fence_char: Optional[str] = None
    fence_len = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(1)
            if fence_char is None:
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and line.strip() == marker:
                fence_char = None
                fence_len = 0
                continue
        if fence_char is not None:
            continue
        yield lineno, line


def _strip_inline_code(line: str) -> str:
    """Remove backtick-delimited inline code spans in O(n) without regex backtracking."""
    out: List[str] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] != "`":
            out.append(line[i])
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        tick_len = j - i
        close = line.find("`" * tick_len, j)
        if close == -1:
            out.append(line[i:j])
            i = j
        else:
            # Make sure we don't match inside a longer backtick run when possible;
            # good enough for Markdown inline spans on a single line.
            i = close + tick_len
    return "".join(out)


def _clean_link_target(raw_target: str) -> str:
    """Extract the URL/path portion from a Markdown link destination."""
    target = raw_target.strip()
    if target.startswith("<") and ">" in target:
        return target[1 : target.index(">")].strip()
    if " " in target:
        target = target.split(" ", 1)[0]
    return target.strip()


def extract_bin_headings(text: str) -> Set[str]:
    """Return all command names declared via `### <name>` headings."""
    headings: Set[str] = set()
    for _, line in iter_lines_outside_fences(text):
        m = HEADING_RE.match(line)
        if m:
            headings.add(m.group(1))
    return headings


def extract_markdown_links(text: str) -> List[Tuple[int, str]]:
    """Return (lineno, target) for inline and reference links outside code."""
    links: List[Tuple[int, str]] = []
    for lineno, line in iter_lines_outside_fences(text):
        cleaned = _strip_inline_code(line)
        for m in INLINE_LINK_RE.finditer(cleaned):
            target = _clean_link_target(m.group(1))
            if target:
                links.append((lineno, target))
        ref = REF_DEF_RE.match(cleaned)
        if ref:
            target = _clean_link_target(ref.group(1))
            if target:
                links.append((lineno, target))
    return links


def check_bin_catalog(root: Path) -> List[str]:
    """Verify every non-exempt entry in dot_local/bin/ has a `### <name>` heading."""
    problems: List[str] = []
    bin_dir = root / "dot_local" / "bin"
    readme = bin_dir / "README.md"
    if not readme.is_file():
        return [
            "dot_local/bin/README.md: catalog file missing. "
            "Next: Create dot_local/bin/README.md"
        ]

    headings = extract_bin_headings(readme.read_text(encoding="utf-8"))
    for entry in sorted(bin_dir.iterdir()):
        if entry.name in EXEMPT_BIN_FILES:
            continue
        if not entry.is_file():
            problems.append(
                f"dot_local/bin/README.md: unexpected subdirectory dot_local/bin/{entry.name}. "
                f"Next: Remove or allowlist dot_local/bin/{entry.name} in scripts/check_docs_catalog.py"
            )
            continue
        cmd_name = normalize_chezmoi_bin_name(entry.name)
        if cmd_name not in headings:
            problems.append(
                f"dot_local/bin/README.md: {cmd_name}: no entry in dot_local/bin/README.md "
                f"(source: dot_local/bin/{entry.name}). "
                f"Next: Add a '### {cmd_name}' section to dot_local/bin/README.md"
            )
    return problems


def check_docs_index(root: Path) -> List[str]:
    """Verify every docs/*.md (excluding README.md and archive/) is linked from docs/README.md."""
    problems: List[str] = []
    docs_dir = root / "docs"
    index_file = docs_dir / "README.md"
    if not index_file.is_file():
        return [
            "docs/README.md: documentation index missing. "
            "Next: Create docs/README.md"
        ]

    linked_paths: Set[Path] = set()
    for _, target in extract_markdown_links(index_file.read_text(encoding="utf-8")):
        if target.startswith(SKIP_SCHEMES) or target.startswith("#"):
            continue
        path_part = target.split("#", 1)[0].split("?", 1)[0]
        if path_part:
            linked_paths.add((docs_dir / path_part).resolve())

    for doc in sorted(docs_dir.glob("*.md")):
        if doc.name == "README.md":
            continue
        if doc.resolve() not in linked_paths:
            problems.append(
                f"docs/README.md: {doc.name} is not linked from docs/README.md. "
                f"Next: Add a link to [{doc.name}]({doc.name}) in docs/README.md"
            )
    return problems


def _rel_display(root: Path, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def check_relative_links(root: Path) -> List[str]:
    """Verify relative links in README.md, docs/*.md (not archive/), and dot_local/bin/README.md."""
    problems: List[str] = []
    candidates: List[Path] = []
    root_readme = root / "README.md"
    if root_readme.is_file():
        candidates.append(root_readme)
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        candidates.extend(sorted(docs_dir.glob("*.md")))
    bin_readme = root / "dot_local" / "bin" / "README.md"
    if bin_readme.is_file():
        candidates.append(bin_readme)

    for md_file in candidates:
        rel_md = _rel_display(root, md_file)
        text = md_file.read_text(encoding="utf-8")
        for lineno, target in extract_markdown_links(text):
            if target.startswith(SKIP_SCHEMES) or target.startswith("#"):
                continue
            path_part = target.split("#", 1)[0].split("?", 1)[0]
            if not path_part:
                continue
            resolved = (md_file.parent / path_part).resolve()
            if not resolved.exists():
                missing_rel = _rel_display(root, resolved)
                problems.append(
                    f"{rel_md}:{lineno}: broken relative link '{target}' "
                    f"(missing {missing_rel}). "
                    f"Next: Fix or remove the link in {rel_md}"
                )
    return problems


def check_repo(root: Path) -> List[str]:
    """Run all catalog, index, and relative-link checks against root."""
    problems: List[str] = []
    problems.extend(check_bin_catalog(root))
    problems.extend(check_docs_index(root))
    problems.extend(check_relative_links(root))
    return problems


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root directory (defaults to parent of scripts/)",
    )
    args = parser.parse_args(argv)
    problems = check_repo(args.root.resolve())
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    print("docs catalog check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
