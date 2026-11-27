#!/usr/bin/env python3
"""Check, host by host, that api.telegram.org is reachable from every agent host.

Reads the fleet inventory (dot_local/share/fleet/fleet.yml via lib/inventory.py, read only),
keeps the hosts that have an ssh_user and an agent kind, and runs one harmless HTTPS probe on each
over the OPERATOR's own ssh configuration (no fleet key, no -i/-F, no token: the probe only asks
for the Telegram front page and prints the HTTP status).

    python3 scripts/telegram_egress_check.py [--host ALIAS ...] [--dry-run]

Table: host, result (ok | fail | unreachable), http_code. Exit 1 when a host is `fail`
(reachable over ssh but cannot reach Telegram); `unreachable` (ssh itself failed) is reported
without failing the run. Python 3.9, stdlib only.
"""

import argparse
import importlib.util
import re
import shlex
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INVENTORY = ROOT / "dot_local/share/fleet/fleet.yml"
INVENTORY_PY = ROOT / "dot_local/share/fleet/lib/inventory.py"

AGENT_KINDS = (
    "chezmoi-linux",
    "chezmoi-macos",
    "omv",
    "pikvm",
    "guardian",
    "windows",
    "proxmox",
)
URL = "https://api.telegram.org/"
UNIX_PROBE = "curl -s -o /dev/null -w '%{http_code}' --max-time 10 " + URL
WINDOWS_PROBE = 'curl.exe -s -o NUL -w "%{http_code}" --max-time 10 ' + URL
SSH_PREFIX = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
OUTPUT_CAP = 64  # bytes of remote stdout ever looked at
TIMEOUT = 30  # seconds before the ssh child is killed
HTTP_CODE = re.compile(r"^[0-9]{3}$")

Runner = Callable[[Sequence[str]], Tuple[int, str]]


class Host(NamedTuple):
    alias: str
    ssh_user: str
    target: str
    kind: str


def load_inventory(path: str) -> Dict[str, Any]:
    spec = importlib.util.spec_from_file_location("fleet_inventory_ro", INVENTORY_PY)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module.load_inventory(path)


def select_hosts(
    data: Dict[str, Any], only: Optional[Sequence[str]] = None
) -> List[Host]:
    """Agent-kind hosts with an ssh_user; ValueError when such a host lacks tailnet_name."""
    wanted = set(only or [])
    out = []
    for alias, entry in data.get("hosts", {}).items():
        if wanted and alias not in wanted:
            continue
        user = entry.get("ssh_user")
        if entry.get("kind") in AGENT_KINDS and user:
            target = entry.get("tailnet_name")
            if not target:
                raise ValueError("host %s has no tailnet_name" % alias)
            out.append(Host(alias, str(user), str(target), entry["kind"]))
    return out


def skip_reason(entry: Dict[str, Any]) -> Optional[str]:
    """Why an inventory entry is never probed (None when it is)."""
    if entry.get("kind") not in AGENT_KINDS:
        return "kind %r is not an agent kind" % entry.get("kind")
    if not entry.get("ssh_user"):
        return "no ssh_user"
    return None


def ssh_argv(host: Host) -> List[str]:
    probe = WINDOWS_PROBE if host.kind == "windows" else UNIX_PROBE
    return SSH_PREFIX + ["%s@%s" % (host.ssh_user, host.target), probe]


def default_runner(argv: Sequence[str]) -> Tuple[int, str]:
    """Run argv; keep at most OUTPUT_CAP bytes of stdout (the rest is drained and dropped),
    discard stderr, kill the child after TIMEOUT seconds (-> TimeoutExpired)."""
    proc = subprocess.Popen(
        list(argv),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(TIMEOUT, _kill)
    timer.start()
    try:
        assert proc.stdout is not None
        head = proc.stdout.read(OUTPUT_CAP)
        while proc.stdout.read(65536):
            pass
        rc = proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        if proc.stdout:
            proc.stdout.close()
    if timed_out.is_set():
        raise subprocess.TimeoutExpired(list(argv), TIMEOUT)
    return rc, head.decode("utf-8", "replace")


def classify(rc: int, stdout: str) -> Tuple[str, str]:
    """(result, http_code) from the ssh exit status and the probe's stdout."""
    if rc == 255:
        return "unreachable", "-"
    code = stdout.strip()[:OUTPUT_CAP]
    if rc == 0 and HTTP_CODE.match(code) and code != "000":
        return "ok", code
    return "fail", code if HTTP_CODE.match(code) else "-"


def check_host(host: Host, runner: Runner) -> Tuple[str, str]:
    try:
        rc, stdout = runner(ssh_argv(host))
    except (OSError, subprocess.SubprocessError):
        return "unreachable", "-"
    return classify(rc, stdout)


def main(
    argv: Optional[Sequence[str]] = None,
    runner: Optional[Runner] = None,
    out: Any = None,
    err: Any = None,
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    parser = argparse.ArgumentParser(
        description="Check egress to api.telegram.org host by host."
    )
    parser.add_argument(
        "--host", action="append", default=[], help="alias to check (repeatable)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print the ssh commands, run nothing"
    )
    parser.add_argument(
        "--inventory", default=str(DEFAULT_INVENTORY), help=argparse.SUPPRESS
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        data = load_inventory(args.inventory)
    except Exception as exc:  # noqa: BLE001 (InventoryError lives in a dynamically loaded module)
        err.write("telegram_egress_check: %s\n" % exc)
        return 2
    inventory = data.get("hosts", {})
    unknown = [h for h in args.host if h not in inventory]
    if unknown:
        err.write("telegram_egress_check: unknown host(s): %s\n" % ", ".join(unknown))
        return 2
    filtered = [
        "%s (%s)" % (h, skip_reason(inventory[h]))
        for h in args.host
        if skip_reason(inventory[h])
    ]
    if filtered:
        err.write(
            "telegram_egress_check: host(s) not probed: %s\n" % ", ".join(filtered)
        )
        return 2
    try:
        hosts = select_hosts(data, args.host)
    except ValueError as exc:
        err.write("telegram_egress_check: %s\n" % exc)
        return 2
    if args.dry_run:
        for host in hosts:
            out.write("%s\t%s\n" % (host.alias, shlex.join(ssh_argv(host))))
        return 0

    if runner is None and shutil.which("ssh") is None:
        err.write("telegram_egress_check: ssh not found in PATH\n")
        return 2
    run = runner or default_runner
    width = max([len(h.alias) for h in hosts] + [4])
    out.write("%-*s  %-11s  %s\n" % (width, "host", "result", "http_code"))
    failed = False
    for host in hosts:
        result, code = check_host(host, run)
        failed = failed or result == "fail"
        out.write("%-*s  %-11s  %s\n" % (width, host.alias, result, code))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
