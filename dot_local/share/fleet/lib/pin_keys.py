#!/usr/bin/env python3
"""``fleet pin-keys [hosts]``: pin the SSH host keys of fleet hosts (trust on first use, over Tailscale).

The masters connect with StrictHostKeyChecking=yes, so a host whose key was never recorded fails
with "No ED25519 host key is known". For every inventory host that fleet reaches by SSH
(``ssh_user`` set, not an API-only kind), that Tailscale reports online and for which NO key is
known under the name ssh uses (``tailnet_name``, plain: fleet never passes a port), this runs
``ssh-keyscan -t ed25519`` against the peer's Tailscale address and appends the key to known_hosts
under that name. The address comes from ``tailscale status --json`` and is used only if the
peer's MagicDNS label equals ``tailnet_name`` and the address is in the tailnet ranges; the host
name itself is never resolved or scanned.

Never replaces or removes an entry. A scanned key that differs from a known ed25519 key is
reported ``mismatch`` and nothing is written. Output is one line per host, aliases only (no
address, no tailnet domain: this repo is public and the output ends up in logs).

Exit 0 unless a mismatch (1) or a hard error (2). ``--if-master`` makes it a silent no-op off the
masters (used by chezmoi-autoupdate). Every outside effect goes through the ``run`` seam.

Stdlib only, Python 3.9 compatible.
"""

import argparse
import ipaddress
import json
import os
import socket
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

_LIB = os.path.dirname(os.path.abspath(__file__))
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)

import bootstrap  # noqa: E402
import inventory as inv  # noqa: E402
import orchestrate  # noqa: E402
import selector  # noqa: E402

API_KINDS = orchestrate.API_KINDS
TAILNET_NETS = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
SCAN_TIMEOUT = 8
KEYTYPE = "ssh-ed25519"


def is_tailnet_ip(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    return any(ip.version == net.version and ip in net for net in TAILNET_NETS)


def find_peer(status: Dict[str, Any], name: str) -> Optional[Dict[str, Any]]:
    """The tailscale entry whose MagicDNS label is exactly ``name`` (HostName alone is not enough)."""
    entries = list((status.get("Peer") or {}).values())
    if isinstance(status.get("Self"), dict):
        entries.append(status["Self"])
    for entry in entries:
        dns = str(entry.get("DNSName") or "").rstrip(".")
        if dns and dns.split(".")[0].lower() == name.lower():
            return entry
    return None


def peer_address(entry: Dict[str, Any]) -> Optional[str]:
    """The peer's tailnet address (IPv4 first), None when it has none inside the tailnet ranges."""
    ips = [str(i) for i in entry.get("TailscaleIPs") or [] if is_tailnet_ip(str(i))]
    ips.sort(key=lambda i: ":" in i)
    return ips[0] if ips else None


def ssh_reached(host: Dict[str, Any]) -> bool:
    return bool(host.get("ssh_user")) and host.get("kind") not in API_KINDS


@contextmanager
def known_hosts_lock(path: Path) -> Iterator[None]:
    """Exclusive advisory lock next to known_hosts (concurrent pin-keys / autoupdate runs)."""
    import fcntl
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path) + ".fleet-lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def pin_one(name: str, peers: Dict[str, Any], kh: Path, run: bootstrap.Runner,
            env: Dict[str, str]) -> Tuple[str, str]:
    """(status, detail) for one host. status: pinned known offline mismatch failed."""
    entries = bootstrap.known_entries(kh, name, run, env)
    has_ed = any(t == KEYTYPE for t, _ in entries)
    if entries and not has_ed:
        return "known", ""
    entry = find_peer(peers, name)
    if entry is not None and not entry.get("Online"):
        return ("known", "") if entries else ("offline", "")
    if entry is None:
        return ("known", "") if entries else ("failed", "refused: no tailscale peer with this MagicDNS name")
    address = peer_address(entry)
    if address is None:
        return "failed", "refused: no tailnet address"
    try:
        line = bootstrap.scan_host_key(run, env, address, label=name, timeout=SCAN_TIMEOUT)
    except bootstrap.BootstrapError:
        return ("known", "") if entries else ("failed", "no ed25519 host key answered")
    _, keytype, blob = line.split(" ")
    if has_ed:
        return ("known", "") if (keytype, blob) in entries else (
            "mismatch", "scanned key differs from the pinned one, nothing written")
    with known_hosts_lock(kh):
        try:
            bootstrap.pin_known_host(kh, line, run, env)   # re-checks under the lock, never replaces
        except bootstrap.BootstrapError:
            return "mismatch", "a different key was pinned meanwhile, nothing written"
    return "pinned", ""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fleet pin-keys", add_help=True,
                                description="pin SSH host keys of fleet hosts over Tailscale (TOFU)")
    p.add_argument("hosts", nargs="*", help="alias, selector (default: every host reached by SSH)")
    p.add_argument("--if-master", action="store_true", help="silent no-op unless this machine is a master")
    p.add_argument("--quiet", action="store_true", help="print only pinned / mismatch / failed lines")
    return p


def main(argv: Sequence[str], env: Optional[Dict[str, str]] = None, run: Optional[bootstrap.Runner] = None,
         out: Any = None, err: Any = None) -> int:
    env = dict(os.environ) if env is None else env
    out, err = out or sys.stdout, err or sys.stderr
    try:
        args = build_parser().parse_args(list(argv))
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    run = run or (lambda cmd, timeout: orchestrate.run_capped(cmd, timeout, env=env))
    yml = env.get("FLEET_YML") or os.path.join(
        env.get("FLEET_DIR") or os.path.join(env.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
                                             "fleet"), "fleet.yml")
    try:
        data = inv.load_inventory(yml)
    except inv.InventoryError as exc:
        err.write("fleet: %s\n" % exc)
        return 2
    hostname = (env.get("FLEET_HOSTNAME") or socket.gethostname()).split(".")[0].lower()
    if args.if_master and hostname not in (data.get("masters") or []):
        return 0
    explicit = bool(args.hosts)
    try:
        aliases = selector.resolve(data, args.hosts) if explicit else list(data["hosts"])
    except selector.SelectorError as exc:
        err.write("fleet: %s\n" % exc)
        return selector.EXIT_EMPTY
    targets = [a for a in aliases if ssh_reached(data["hosts"][a])]
    skipped = [a for a in aliases if a not in targets]
    if explicit:
        for alias in skipped:
            out.write("%-22s skipped      not reached by ssh (no ssh_user or API-only kind)\n" % alias)
    if not targets:
        return 0
    rc, raw, _ = run([env.get("FLEET_TAILSCALE", "tailscale"), "status", "--json"], 20)
    try:
        peers = json.loads(raw) if rc == 0 else None
    except ValueError:
        peers = None
    if not isinstance(peers, dict):
        err.write("fleet pin-keys: tailscale status is unavailable, nothing pinned\n")
        return 2
    kh = Path(env.get("FLEET_KNOWN_HOSTS") or os.path.expanduser("~/.ssh/known_hosts"))
    worst = 0
    for alias in targets:
        name = data["hosts"][alias]["tailnet_name"].lower()
        status, detail = pin_one(name, peers, kh, run, env)
        if status == "mismatch":
            worst = 1
        if args.quiet and status in ("known", "offline"):
            continue
        out.write("%-22s %-8s %s\n" % (alias, status, detail) if detail else "%-22s %s\n" % (alias, status))
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
