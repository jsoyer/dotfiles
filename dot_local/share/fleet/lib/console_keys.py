#!/usr/bin/env python3
"""Install fleet *console* public keys into ~/.ssh/authorized_keys of a master (never anywhere else).

A console key lets a workstation open an interactive shell on a master to run ``fleet`` there. Source:
``console-keys`` next to fleet.yml (``<alias> ssh-ed25519 <blob>`` lines, public keys only). Each
key becomes one line

    from="100.64.0.0/10,fd7a:115c:a1e0::/48",no-agent-forwarding,no-X11-forwarding,no-port-forwarding ssh-ed25519 <blob> fleet-console <alias>

(no forced command: it needs a shell). Idempotent and additive: an existing line carrying the same
key blob is left alone; a stale line with the comment ``fleet-console <alias>`` (rotated key) is replaced;
no other line is ever touched. Silent no-op off the masters (hostname not in ``masters:``), and
always exit 0 so it can never block chezmoi apply. Atomic write (temp file + rename), symlink-safe.

Stdlib only, Python 3.9 compatible.
"""

import os
import re
import socket
import stat
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import inventory as inv  # noqa: E402

FROM = "100.64.0.0/10,fd7a:115c:a1e0::/48"
OPTIONS = 'from="%s",no-agent-forwarding,no-X11-forwarding,no-port-forwarding' % FROM
MARK = "fleet-console"
BLOB_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
ALIAS_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def parse_keys(text: str) -> Tuple[List[Tuple[str, str]], List[str]]:
    """([(alias, blob)], [warnings]); malformed lines are skipped with a warning."""
    keys, warns = [], []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        f = line.split()
        if len(f) != 3 or f[1] != "ssh-ed25519" or not ALIAS_RE.match(f[0]) or not BLOB_RE.match(f[2]):
            warns.append("console-keys line %d ignored (expected: <alias> ssh-ed25519 <blob>)" % n)
            continue
        keys.append((f[0], f[2]))
    return keys, warns


def entry(alias: str, blob: str) -> str:
    return "%s ssh-ed25519 %s %s %s" % (OPTIONS, blob, MARK, alias)


def merge(current: str, keys: List[Tuple[str, str]]) -> str:
    """Return the new authorized_keys text; only fleet-console lines of the given aliases may be replaced."""
    lines = current.splitlines()
    for alias, blob in keys:
        if any(blob in l.split() for l in lines):
            continue  # key already present (ours or the user's): keep it as is
        suffix = " %s %s" % (MARK, alias)
        lines = [l for l in lines if not l.endswith(suffix)]
        lines.append(entry(alias, blob))
    return "\n".join(lines) + "\n" if lines else ""


def write_atomic(path: str, text: str) -> None:
    real = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(prefix=".authorized_keys.", dir=os.path.dirname(real))
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        os.replace(tmp, real)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def run(env: Dict[str, str], err) -> int:
    fleet_dir = env.get("FLEET_DIR") or os.path.join(
        env.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "fleet")
    yml = env.get("FLEET_YML") or os.path.join(fleet_dir, "fleet.yml")
    keyfile = env.get("FLEET_CONSOLE_KEYS") or os.path.join(fleet_dir, "console-keys")
    data = inv.load_inventory(yml)
    hostname = (env.get("FLEET_HOSTNAME") or socket.gethostname()).split(".")[0].lower()
    if hostname not in (data.get("masters") or []):
        return 0
    with open(keyfile) as fh:
        keys, warns = parse_keys(fh.read())
    for w in warns:
        err.write("fleet-console-keys: %s\n" % w)
    if not keys:
        return 0
    ak = env.get("FLEET_AUTHORIZED_KEYS") or os.path.expanduser("~/.ssh/authorized_keys")
    os.makedirs(os.path.dirname(ak), mode=0o700, exist_ok=True)
    try:
        with open(ak) as fh:
            current = fh.read()
    except FileNotFoundError:
        current = ""
    new = merge(current, keys)
    if new != current:
        write_atomic(ak, new)
        err.write("fleet-console-keys: authorized_keys updated (%d console key(s))\n" % len(keys))
    return 0


def main(env: Optional[Dict[str, str]] = None, err=None) -> int:
    """Always 0: a problem is reported on stderr, never fails chezmoi."""
    err = err or sys.stderr
    try:
        return run(dict(os.environ if env is None else env), err)
    except Exception as exc:  # noqa: BLE001 - must never block chezmoi
        err.write("fleet-console-keys: skipped (%s: %s)\n" % (type(exc).__name__, exc))
        return 0


if __name__ == "__main__":
    sys.exit(main())
