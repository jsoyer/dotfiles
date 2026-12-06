#!/usr/bin/env python3
"""``fleet pin-keys [hosts]``: pin the SSH host keys of fleet hosts (trust on first use, over Tailscale).

The masters connect with StrictHostKeyChecking=yes, so a host whose key was never recorded fails
with "No ED25519 host key is known". For every inventory host that fleet reaches by SSH
(``ssh_user`` set, not an API-only kind), that Tailscale reports online and for which NO key is
known under the name ssh uses, this runs ``ssh-keyscan -t ed25519`` against the peer's Tailscale
address and appends the key to known_hosts under that name. Fleet passes no port itself, but the
user's ssh config may set one (Port, HostKeyAlias): both are read with ``ssh -G`` for the same
target fleet connects to (``user@tailnet_name``), the scan uses that port and the key is pinned as
``name`` (port 22) or ``[name]:port`` (any other port), or the bare HostKeyAlias when one is set
(ssh never brackets an alias), exactly what ssh looks up. If ``ssh -G``
fails, port 22 and the plain name are assumed. The address comes from ``tailscale status --json`` and is used only if the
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
import time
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
DEADLINE = 90.0   # seconds for the whole run (FLEET_PINKEYS_DEADLINE overrides)
TAILSCALE_STATUS_CAP = 8 * 1024 * 1024   # bytes of local `tailscale status --json` kept (66 KB on a 20-host tailnet; agent output stays at OUT_CAP)
KEYTYPE = "ssh-ed25519"


def is_tailnet_ip(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    return any(ip.version == net.version and ip in net for net in TAILNET_NETS)


def magicdns_suffix(status: Dict[str, Any]) -> str:
    """The tailnet's MagicDNS suffix from the same status (CurrentTailnet, else the legacy top-level key)."""
    current = status.get("CurrentTailnet")
    raw = (current.get("MagicDNSSuffix") if isinstance(current, dict) else None) or status.get("MagicDNSSuffix")
    return str(raw or "").strip(".").lower()


def find_peer(status: Dict[str, Any], name: str) -> Optional[Dict[str, Any]]:
    """The tailscale entry whose full MagicDNS name is ``<name>.<this tailnet's suffix>``.

    Label alone is not enough: a node shared in from another tailnet could carry the same label.
    No suffix in the status, or more than one match, gives None (refused)."""
    suffix = magicdns_suffix(status)
    if not suffix:
        return None
    entries = list((status.get("Peer") or {}).values())
    if isinstance(status.get("Self"), dict):
        entries.append(status["Self"])
    wanted = ("%s.%s" % (name, suffix)).lower()
    found = [e for e in entries if isinstance(e, dict)
             and str(e.get("DNSName") or "").rstrip(".").lower() == wanted]
    return found[0] if len(found) == 1 else None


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


def ssh_target(name: str, user: Optional[str], env: Dict[str, str]) -> List[str]:
    """`ssh -G` argv for the target fleet connects to (same -F / identity as the real ssh calls)."""
    argv = [env.get("FLEET_SSH", "ssh"), "-G"]
    if env.get("FLEET_SSH_IDENTITY"):
        argv += ["-i", env["FLEET_SSH_IDENTITY"], "-o", "IdentitiesOnly=yes"]
    return argv + ["--", "%s@%s" % (user, name) if user else name]


def resolve_ssh(name: str, user: Optional[str], run: bootstrap.Runner,
                env: Dict[str, str]) -> Tuple[int, str]:
    """(port, known_hosts name) ssh will use for ``user@name``; (22, name) when ``ssh -G`` fails."""
    try:
        rc, out, _ = run(ssh_target(name, user, env), 15)
    except OSError:
        return 22, name
    if rc != 0:
        return 22, name
    port, alias = 22, None
    for raw in out.splitlines():
        key, _, value = raw.partition(" ")
        value = value.strip()
        if key == "port" and value.isdigit() and 0 < int(value) < 65536:
            port = int(value)
        elif key == "hostkeyalias" and value and value.lower() != "none":
            alias = value.lower()
    # OpenSSH: an alias is looked up as-is (any port); otherwise [name]:port for a non-22 port
    label = alias or (name if port == 22 else "[%s]:%d" % (name, port))
    if not bootstrap.HOSTKEY_LINE.fullmatch("%s ssh-ed25519 AAAA" % label):
        return 22, name
    return port, label


def pin_one(name: str, peers: Dict[str, Any], kh: Path, run: bootstrap.Runner,
            env: Dict[str, str], user: Optional[str] = None) -> Tuple[str, str]:
    """(status, detail) for one host. status: pinned known offline mismatch failed."""
    port, label = resolve_ssh(name, user, run, env)
    entries = bootstrap.known_entries(kh, label, run, env)
    has_ed = any(t == KEYTYPE for t, _ in entries)
    if entries and not has_ed:
        return "known", ""
    entry = find_peer(peers, name)
    if entry is not None and not entry.get("Online"):
        return ("known", "") if entries else ("offline", "")
    if entry is None:
        return ("known", "") if entries else ("failed", "ambiguous-or-missing: no unique tailscale peer with this MagicDNS name")
    address = peer_address(entry)
    if address is None:
        return "failed", "refused: no tailnet address"
    try:
        line = bootstrap.scan_host_key(run, env, address, label=label, timeout=SCAN_TIMEOUT, port=port)
    except bootstrap.BootstrapError:
        return ("known", "") if entries else ("failed", "no ed25519 host key answered")
    parts = line.split()
    if len(parts) != 3 or parts[1] != KEYTYPE:
        return "failed", "bad-scan"
    keytype, blob = parts[1], parts[2]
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
    """With --if-master (the automatic hook) the exit code is ALWAYS 0: it must never fail or
    block chezmoi apply / update / autoupdate. Problems are written to stderr (the caller logs)."""
    err = err or sys.stderr
    if "--if-master" not in argv:
        return _main(argv, env, run, out, err)
    try:
        rc = _main(argv, env, run, out, err)
        if rc:
            err.write("fleet pin-keys: exit %d ignored (--if-master never fails)\n" % rc)
    except Exception as exc:  # noqa: BLE001 (hook: log, never abort)
        err.write("fleet pin-keys: %s: %s\n" % (type(exc).__name__, str(exc)[:120]))
    return 0


def _main(argv: Sequence[str], env: Optional[Dict[str, str]], run: Optional[bootstrap.Runner],
          out: Any, err: Any) -> int:
    env = dict(os.environ) if env is None else env
    out = out or sys.stdout
    try:
        args = build_parser().parse_args(list(argv))
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    try:
        budget = float(env.get("FLEET_PINKEYS_DEADLINE") or DEADLINE)
    except ValueError:
        budget = DEADLINE
    end = time.monotonic() + budget
    real = run or (lambda cmd, timeout: orchestrate.run_capped(cmd, timeout, env=env))
    # `tailscale status --json` is local and trusted but large (>64 KiB on a big tailnet): own cap
    status_run = run or (lambda cmd, timeout: orchestrate.run_capped(
        cmd, timeout, env=env, out_cap=TAILSCALE_STATUS_CAP))

    def run(cmd: List[str], timeout: float) -> Tuple[int, str, str]:  # every external call is bounded
        return real(cmd, max(1.0, min(timeout, end - time.monotonic())))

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
    rc, raw, _ = status_run([env.get("FLEET_TAILSCALE", "tailscale"), "status", "--json"],
                            max(1.0, min(20, end - time.monotonic())))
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
        if time.monotonic() >= end:
            out.write("%-22s failed   deadline reached, retried on the next run\n" % alias)
            continue
        name = data["hosts"][alias]["tailnet_name"].lower()
        status, detail = pin_one(name, peers, kh, run, env, data["hosts"][alias].get("ssh_user"))
        if status == "mismatch":
            worst = 1
        if args.quiet and status in ("known", "offline"):
            continue
        out.write("%-22s %-8s %s\n" % (alias, status, detail) if detail else "%-22s %s\n" % (alias, status))
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
