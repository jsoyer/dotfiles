"""Summarize a completed brew pass. Only waive fully accounted bundle failures."""
import argparse
import re
import shlex
import sys
from pathlib import Path

DECL = re.compile(r"""^\s*(\w+)\s+["']([^"']+)["']""")
MISSING = re.compile(
    r"^(?:Warning|Error): (?:'[^']+' formula is unreadable: )?"
    r'No available formula(?: or cask)? with the name "([^"]+)"\.(?: Did you mean .+\?)?$'
)
FAILED = re.compile(r"^(?:Error: )?(?:Installing|Upgrading|Tapping) (.+?) has failed!$")
SUMMARY = re.compile(r"^(?:Error: )?`brew bundle` failed! (\d+) Brewfile dependenc(?:y|ies) failed to install$")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retry-file", type=Path, help="temporary effective Brewfile to prune for a retry")
    parser.add_argument("--upgrade", action="store_true")
    parser.add_argument("status", type=int)
    parser.add_argument("manifests", type=Path, nargs="*")
    args = parser.parse_args()
    if args.status == 0:
        return 0

    sources = {}
    formulae = set()
    for path in args.manifests:
        for line in path.read_text().splitlines():
            match = DECL.match(line)
            if match:
                kind, name = match.groups()
                sources.setdefault(name, path)
                if kind == "brew":
                    formulae.add(name)

    missing, failed, counts = set(), set(), []
    unexpected = False
    for line in sys.stdin:
        line = re.sub(r"\x1b\[[0-9;]*m", "", line.strip())
        if counts and line:
            unexpected = True  # additional diagnostics after the final bundle summary
        if match := MISSING.fullmatch(line):
            missing.add(match[1])
        elif match := FAILED.fullmatch(line):
            failed.add(match[1])
        elif match := SUMMARY.fullmatch(line):
            counts.append(int(match[1]))
        elif line.startswith("Failed to install "):
            failed.add(line[len("Failed to install "):].split(": ", 1)[0])
            unexpected = True
        elif line.startswith(("Error:", "Warning:", "curl:", "fatal:")):
            unexpected = True

    if args.retry_file:
        lines = args.retry_file.read_text().splitlines(True)
        active = {entry[2] for line in lines if (entry := DECL.match(line)) and entry[1] == "brew"}
        formulae &= active
    removed = missing & formulae
    if not args.upgrade:
        removed &= failed
    for name in sorted(failed | missing):
        source = sources.get(name)
        if name in removed:
            print(f"brew-bundle: {name} no longer exists upstream (upstream-removed). Remove its manifest entry. "
                  f"Next: ${{EDITOR:-vi}} {shlex.quote(str(source))}", file=sys.stderr)
        else:
            location = f" in {source}" if source else ""
            print(f"brew-bundle: {name}{location}: other install failure. Next: brew doctor", file=sys.stderr)

    if args.retry_file and removed:
        def keep(line):
            entry = DECL.match(line)
            return not entry or entry[1] != "brew" or entry[2] not in removed
        remaining = [line for line in lines if keep(line)]
        if (len(remaining) < len(lines) and removed == missing and counts == [len(failed)]
                and args.status == 1 and not unexpected and failed - removed):
            args.retry_file.write_text("".join(remaining))
            return 3

    if (not args.upgrade and args.status == 1 and removed and removed == failed == missing
            and counts == [len(failed)] and not unexpected):
        return 0
    command = "brew upgrade --verbose" if args.upgrade else "brew doctor"
    print(f"brew-bundle: brew exited {args.status}: other failure. Next: {command}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
