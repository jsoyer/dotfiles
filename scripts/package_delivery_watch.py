#!/usr/bin/env python3
"""Notify once when a forced-migrated host ("migrated but not delivered") reports back.

Hosts of hosts.tsv whose note carries `forced-no-report` on a missing-report row
(docs/PACKAGE_ROLLOUT.md section 9) have been migrated from repository data only.
Each run looks for a fresh report of every such host and sends ONE message per
report through `agent-alert` (category fleet): no token or chat id is handled here.

  package_delivery_watch.py --table-dir DIR --reports DIR_OR_FILE... [--captures DIR]
      [--source .] [--fleet fleet.yml] [--state-dir DIR] [--alert-cmd CMD] [--dry-run]

  --captures DIR holds `<short hostname>.json` = `package-plan report --json --installed`
      made on the host (kept outside the repository). With it the message lists the
      installed packages the target layers do not select, per manager (names only);
      without it the message gives the commands to produce the capture.
  State: <state-dir>/package-delivery-watch.json (default
      $XDG_STATE_HOME/package-rollout, else ~/.local/state/package-rollout), keyed by
      host; a host is notified once per (report digest, stage), stage being `report`
      or `compared`. Nothing is marked on a failed send, so the next run retries.
  Exit 0 when every pending host was handled, 1 when a send failed, 2 on bad input.
  Never edits an overlay or any other file of the repository.

Python 3.9, stdlib only.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import package_rollout as rollout  # noqa: E402

layers = rollout.layers
STATE_FILE = "package-delivery-watch.json"
MAX_NAMES = 40
# Same patterns as `package_rollout check`, minus '@' (scoped package names carry it).
FORBIDDEN = [p for label, p in rollout.SECRET_PATTERNS if label != "'@' sign"]


def default_state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "state"
    )
    return Path(base) / "package-rollout"


def pending_hosts(table_dir):
    """Rows still waived: migrated, no real report confirmed yet."""
    return [r for r in rollout._host_rows(table_dir) if rollout._is_forced(r)]  # noqa: SLF001


def _folded(*names):
    out = set()
    for name in names:
        if name:
            out.add(name.casefold())
            out.add(rollout._short_host(name))  # noqa: SLF001
    return out


def find_report(row, chosen):
    wanted = _folded(row["hostname"], row["fleet_alias"])
    for candidate in chosen:
        if wanted & _folded(candidate["identity"], candidate["report"]["hostname"]):
            return candidate
    return None


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def missing_packages(source, hostname, capture):
    """{manager: [identity]} installed in the capture but not selected by the target."""
    registry = rollout.read_registry(source)
    entry = rollout._registry_entry(registry, hostname)  # noqa: SLF001
    if not entry:
        raise rollout.RolloutError("%s: not in package-machines.json" % hostname)
    try:
        context = layers.Context(
            source,
            entry.get("machine_profile", ""),
            entry.get("package_profile", ""),
            hostname,
            target_kind=entry.get("target_kind"),
        )
        _, installed = rollout._load_capture(capture)  # noqa: SLF001
        return {
            manager: sorted(set(items) - set(context.entries(manager)))
            for manager, items in sorted(installed.items())
            if manager in context.managers
        }
    except (layers.LayerError, rollout.UsageError) as error:
        raise rollout.RolloutError("%s: %s" % (hostname, error))


def build_message(hostname, report, missing):
    short = hostname.split(".", 1)[0]
    counts = ", ".join(
        "%s=%s" % (m, info.get("installed_count"))
        for m, info in sorted(report["managers"].items())
    )
    lines = [
        "%s: migrated without a report (D31), a report has now arrived." % short,
        "Installed counts: %s." % (counts or "n/a"),
    ]
    if missing is None:
        lines += [
            "No installed capture yet. On the host:",
            "  package-plan report --json --installed > ~/after.json",
            "Move it outside the repo as <outside-repo>/captures/%s.json, then on the master:"
            % short,
            "  python3 scripts/package_delivery_watch.py --table-dir <outside-repo>/rollout"
            " --reports <outside-repo>/reports --captures <outside-repo>/captures",
        ]
        return "\n".join(lines)
    total = sum(len(v) for v in missing.values())
    lines.append("Installed but not in the target layers: %d." % total)
    for manager, names in missing.items():
        if not names:
            continue
        shown = names[:MAX_NAMES]
        extra = len(names) - len(shown)
        lines.append(
            "%s (%d): %s%s"
            % (
                manager,
                len(names),
                ", ".join(shown),
                " (+%d more)" % extra if extra else "",
            )
        )
    lines += [
        "Nothing was edited. Add each wanted entry to dot_private/Brewfile_%s in a wave"
        " branch, then:" % short,
        "  python3 scripts/package_rollout.py ingest --paste ~/after.json --out <outside-repo>/reports",
        "  python3 scripts/package_rollout.py verify --reports <outside-repo>/reports"
        " --table-dir <outside-repo>/rollout",
        "See docs/PACKAGE_ROLLOUT.md section 9.",
    ]
    return "\n".join(lines)


def send(alert_cmd, title, message):
    if any(p.search(title + message) for p in FORBIDDEN):
        raise rollout.RolloutError("refusing to send: message matches a secret pattern")
    argv = alert_cmd + ["--category", "fleet", "--title", title, "--strict"]
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, message on stdin
            argv, input=message, text=True, capture_output=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def load_state(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def run(args, out, err):
    source = Path(args.source)
    fleet = rollout.load_fleet(args.fleet or rollout.inventory.default_file())
    pending = pending_hosts(args.table_dir)
    chosen = rollout.collect_reports(args.reports, fleet, err)
    state_path = Path(args.state_dir or default_state_dir()) / STATE_FILE
    state = load_state(state_path)
    alert_cmd = args.alert_cmd.split()
    failed = False
    for row in pending:
        label = row["fleet_alias"] or row["hostname"]
        candidate = find_report(row, chosen)
        if candidate is None:
            out.write("WAITING %s no report yet\n" % label)
            continue
        hostname = candidate["report"]["hostname"]
        capture = None
        if args.captures:
            path = Path(args.captures) / (hostname.split(".", 1)[0] + ".json")
            capture = path if path.is_file() else None
        missing = missing_packages(source, hostname, capture) if capture else None
        stage = "compared" if capture else "report"
        key = "%s:%s" % (digest(candidate["path"]), stage)
        if state.get(label, {}).get(key):
            out.write("SKIP %s already notified (%s)\n" % (label, stage))
            continue
        message = build_message(hostname, candidate["report"], missing)
        if args.dry_run:
            out.write("DRY-RUN %s %s\n%s\n" % (label, stage, message))
            continue
        if not send(alert_cmd, "package delivery: " + label, message):
            err.write(
                "package_delivery_watch: alert failed for %s, will retry\n" % label
            )
            failed = True
            continue
        state.setdefault(label, {})[key] = True
        content = json.dumps(state, indent=2, sort_keys=True) + "\n"
        rollout.atomic_write(state_path, content, 0o600)
        out.write("NOTIFIED %s %s\n" % (label, stage))
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--table-dir", required=True)
    parser.add_argument("--reports", nargs="+", required=True)
    parser.add_argument("--captures")
    parser.add_argument("--source", default=str(rollout.ROOT))
    parser.add_argument("--fleet")
    parser.add_argument("--state-dir")
    parser.add_argument("--alert-cmd", default="agent-alert")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        return run(args, sys.stdout, sys.stderr)
    except rollout.RolloutError as error:
        sys.stderr.write("package_delivery_watch: %s\n" % error)
        return 2


if __name__ == "__main__":
    sys.exit(main())
