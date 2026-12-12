#!/usr/bin/env python3
"""``fleet bootstrap <host>``: install the fleet agent outside chezmoi.

Targets: OMV and PiKVM boxes, and Debian-family hosts (Debian, DietPi, Proxmox VE) of kind
chezmoi-linux, proxmox or guardian that carry ``tags: [no-chezmoi]`` in fleet.yml (the
"apt" profile). A chezmoi-linux / proxmox / guardian host without that tag is refused: chezmoi
installs its agent.

What it installs on the target (spec sections 10 and 12):
  * /usr/local/libexec/fleet-agent  root:root 0755
  * apt profile only: /usr/local/libexec/fleet-apt-upgrade  root:root 0755 (apt update,
    dist-upgrade, autoremove; takes no argument). It replaces sysup on hosts without chezmoi.
  * authorized_keys lines  ``restrict,command="/usr/local/libexec/fleet-agent" ssh-ed25519 ...``
    (public keys of the masters, read from 1Password)
  * a sudoers fragment for the ``kind``: the CLOSED list of section 10, nothing else
        omv    omv-upgrade, systemctl reboot
        pikvm  rw, ro, pikvm-update, /usr/local/bin/cloudflared update,
               systemctl restart cloudflared, systemctl reboot
        apt    /usr/local/libexec/fleet-apt-upgrade, systemctl reboot
    Absolute paths are resolved with ``command -v`` ON THE TARGET, the fragment is
    validated with ``visudo -cf`` (here, and again on the target) and ``:`` ``=`` ``,``
    ``\\`` are escaped as sudoers requires.
  * the target's host key in this master's known_hosts (pinned, shown with its fingerprint).

Safety: the default mode is a DRY RUN that renders, validates and prints everything and
changes nothing. ``--apply`` renders and shows the same things, then requires an explicit
confirmation (typing the host alias on a terminal; no terminal => declined). On PiKVM the
whole application runs inside one ``rw`` window with a trap that restores ``ro``.

Privileges: the FIRST bootstrap needs root, or an account with NOPASSWD sudo, on the target
(the apply script uses ``sudo -n``: no password prompt, it fails fast without a tty). Afterwards
the account only has the closed list below.

Trust: absolute paths are resolved with PATH fixed to REMOTE_PATH (never the account's own
PATH) and each resolved path, plus every parent directory, must be owned by uid 0 and not
group/other-writable, otherwise nothing is rendered or applied. The apply script stages every
file as root under a dotted name, verifies it there (visudo -cf on the root-owned copy, sha256
of the agent and of the sudoers fragment) and only then renames; nothing live changes earlier.

Every outside effect (ssh, scp, ssh-keyscan, ssh-keygen, visudo, 1Password, the
confirmation) goes through an injectable seam: tests use fakes and never touch a host.

Stdlib only, Python 3.9 compatible.
"""

import argparse
import hashlib
import os
import platform
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_LIB = os.path.dirname(os.path.abspath(__file__))
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)

import inventory as inv  # noqa: E402
import notify  # noqa: E402
import orchestrate  # noqa: E402

AGENT_DEST = "/usr/local/libexec/fleet-agent"
SUDOERS_DEST = "/etc/sudoers.d/fleet-agent"
FORCED = 'restrict,command="%s"' % AGENT_DEST
OP_ITEM = "op://Infra/Fleet"
CLOUDFLARED = "/usr/local/bin/cloudflared"
APT_HELPER_DEST = "/usr/local/libexec/fleet-apt-upgrade"
APT_HELPER_STAGE = "/usr/local/libexec/.fleet-apt-upgrade.new"   # dotted name: never live
APT_HELPER_SOURCE = "fleet-apt-upgrade.sh"                        # next to fleet-agent.sh
# Same search path as the agent itself, so both resolve to the same absolute path.
REMOTE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# kind -> closed list of root commands: (program, args). A program without "/" is
# resolved on the target; one with "/" is fixed by spec section 10.
CLOSED_LIST: Dict[str, List[Tuple[str, Tuple[str, ...]]]] = {
    "omv": [("omv-upgrade", ()), ("systemctl", ("reboot",))],
    "pikvm": [
        ("rw", ()), ("ro", ()), ("pikvm-update", ()),
        (CLOUDFLARED, ("update",)),
        ("systemctl", ("restart", "cloudflared")),
        ("systemctl", ("reboot",)),
    ],
    # Hosts tagged no-chezmoi: the helper installed by this bootstrap (fixed path, root-owned,
    # verified by sha256 before it goes live), no argument allowed.
    "apt": [(APT_HELPER_DEST, ()), ("systemctl", ("reboot",))],
}
# Programs that must exist (resolved and ownership-checked on the target) without being granted.
REQUIRED_ONLY: Dict[str, List[str]] = {"apt": ["apt-get"]}
# Non-interactive apt inside omv-upgrade (no extra command). The agent exports DEBIAN_FRONTEND
# and NEEDRESTART_MODE, but sudo resets the environment: this `env_keep` limited to the
# omv-upgrade command (together with `!requiretty` for the account) is what lets them through.
ENV_KEEP_FOR = {"omv": "omv-upgrade"}
AGENT_STAGE = "/usr/local/libexec/.fleet-agent.new"      # dotted name: never live
SUDOERS_STAGE = "/etc/sudoers.d/.fleet-agent.new"        # sudo ignores names containing a dot
SHA256 = re.compile(r"[0-9a-f]{64}")

ABS_PATH = re.compile(r"/[A-Za-z0-9_./+-]{1,200}")
PROGRAM = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,40}")
KEY_BLOB = re.compile(r"[A-Za-z0-9+/]+={0,2}")
HOSTKEY_LINE = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9_.-]*|\[[A-Za-z0-9][A-Za-z0-9_.-]*\]:[0-9]{1,5}) ssh-ed25519 [A-Za-z0-9+/]+={0,2}")
REMOTE_TMP = re.compile(r"/(?:var/)?tmp/[A-Za-z0-9._-]{1,100}")
VERIFY_OK = re.compile(r"OK (/[A-Za-z0-9_./+-]{1,200}) (/[A-Za-z0-9_./+-]{1,200})")
VERIFY_BAD = re.compile(r"BAD (/[A-Za-z0-9_./+-]{1,200})")
# Run ON the target (read-only, no sudo). Arguments: <root uid> <trust anchor> <path>...
# (production: "0" and "/"; tests inject their own uid and a tmp anchor). For each path it
# prints `OK <requested> <canonical>` or `BAD <requested>`, where <canonical> is `readlink -f`.
# The canonical path must be an absolute regular file; it and EVERY ancestor up to the anchor
# must be owned by the root uid, not group/other-writable (stat %A: group w is char 6, other
# w char 9) and not a symlink; `stat -c` and `[ -L ]` do not follow links (lstat semantics).
VERIFY_SCRIPT = r'''U=$1; T=$2; shift 2
for p in "$@"; do
  r=$(readlink -f -- "$p" 2>/dev/null) || r=""
  case "$r" in /*) ;; *) echo "BAD $p"; continue ;; esac
  ok=1; d=$r
  { [ -f "$r" ] && [ ! -L "$r" ]; } || ok=0
  while :; do
    s=$(stat -c '%u %A' -- "$d" 2>/dev/null) || s=""
    case "$s" in "$U "*) ;; *) ok=0 ;; esac
    case "$s" in "$U "?????w*|"$U "????????w*) ok=0 ;; esac
    [ ! -L "$d" ] || ok=0
    [ "$d" = "$T" ] && break
    [ "$d" = / ] && break
    d=$(dirname -- "$d")
  done
  if [ "$ok" = 1 ]; then echo "OK $p $r"; else echo "BAD $p"; fi
done'''

Runner = Callable[[List[str], float], Tuple[int, str, str]]


class BootstrapError(Exception):
    """Something prevents bootstrapping; the message is safe to print."""


# ---------------------------------------------------------------- sudoers fragment


def sudoers_escape(text: str) -> str:
    """Backslash-escape the characters sudoers treats as syntax in a command line."""
    return re.sub(r"([,:=\\])", r"\\\1", text)


def programs_needed(kind: str) -> List[str]:
    seen: List[str] = []
    for program, _ in CLOSED_LIST[kind]:
        if "/" not in program and program not in seen:
            seen.append(program)
    return seen


def profile_for(host: Dict[str, Any]) -> str:
    """The bootstrap profile of a host (key of CLOSED_LIST), or BootstrapError when it has none."""
    kind = host.get("kind")
    if kind in ("omv", "pikvm"):
        return str(kind)
    if kind in inv.NO_CHEZMOI_TAG_KINDS:
        if inv.has_no_chezmoi(host):
            return "apt"
        raise BootstrapError("kind %s gets its agent from chezmoi; if this host has no chezmoi, add "
                             "`%s` to its tags in fleet.yml, then rerun" % (kind, inv.NO_CHEZMOI_TAG))
    raise BootstrapError("kind %s is not bootstrapped here (opnsense and homeassistant have no "
                         "agent, only an API; macOS and Windows have their own procedure)" % kind)


def render_sudoers(kind: str, user: str, paths: Dict[str, str], sudo_rs: bool = False) -> str:
    """The sudoers fragment for ``kind``: the closed list of section 10 and nothing more.
    sudo-rs does not implement ``requiretty``: its visudo rejects the Defaults line, so it is
    left out there (every other line is identical)."""
    if kind not in CLOSED_LIST:
        raise BootstrapError("no sudoers list for kind %s" % kind)
    if not inv.SAFE_USER.fullmatch(user or ""):
        raise BootstrapError("unsafe user name")
    lines = [
        "# Generated by `fleet bootstrap` (spec fleet-updates, section 10). DO NOT EDIT BY HAND.",
        "# Closed list for kind %s: exact commands, no wildcard, no shell, no systemd-run." % kind,
    ]
    if not sudo_rs:
        lines.append("Defaults:%s !requiretty" % user)
    keep = ENV_KEEP_FOR.get(kind)
    if keep:
        lines.append('Defaults!%s env_keep += "DEBIAN_FRONTEND NEEDRESTART_MODE"'
                     % sudoers_escape(_resolve(keep, paths)))
    for program, args in CLOSED_LIST[kind]:
        path = _resolve(program, paths)
        # A command without an argument list lets sudo accept ANY argument; the explicit
        # empty list `""` makes sudo refuse every argument (exact command only).
        argv = [sudoers_escape(a) for a in args] if args else ['""']
        command = " ".join([sudoers_escape(path)] + argv)
        lines.append("%s ALL=(root) NOPASSWD: %s" % (user, command))
    return "\n".join(lines) + "\n"


def _resolve(program: str, paths: Dict[str, str]) -> str:
    # `paths` holds the CANONICAL (readlink -f, verified) path of each command; a program with
    # a fixed path (cloudflared) is also looked up there by that path.
    path = paths.get(program, program if "/" in program else "")
    if not ABS_PATH.fullmatch(path or "") or ".." in path:
        raise BootstrapError("no absolute path for %s" % program)
    return path


def granted_commands(fragment: str) -> List[str]:
    """The ``NOPASSWD:`` command lines of a fragment, unescaped (used to prove it is the closed list)."""
    out = []
    for line in fragment.splitlines():
        if "NOPASSWD:" in line:
            out.append(re.sub(r"\\(.)", r"\1", line.split("NOPASSWD:", 1)[1].strip()))
    return out


def detect_sudo_rs(run: Runner, env: Dict[str, str], known_hosts: Path, target: str, visudo: str) -> bool:
    """True when the target's visudo is sudo-rs: its canonical path is under a cargo directory
    (/usr/lib/cargo/bin/visudo) or `visudo --version` (read-only, no sudo) names sudo-rs."""
    if "/cargo/" in visudo:
        return True
    rc, out, _ = run(ssh_argv(env, known_hosts, target, "%s --version" % shlex.quote(visudo)), 30)
    return rc == 0 and "sudo-rs" in out.lower()


def find_visudo(env: Dict[str, str]) -> Optional[str]:
    if env.get("FLEET_VISUDO"):
        return env["FLEET_VISUDO"]
    for cand in (shutil.which("visudo"), "/usr/sbin/visudo", "/usr/bin/visudo"):
        if cand and os.access(cand, os.X_OK):
            return cand
    return None


def validate_fragment(fragment: str, env: Dict[str, str], run: Runner, workdir: Path) -> Tuple[bool, str]:
    """(valid, message): `visudo -cf` on the rendered fragment written to a temp file."""
    visudo = find_visudo(env)
    if visudo is None:
        return False, "visudo not found: cannot validate"
    path = workdir / "fleet-sudoers"
    path.write_text(fragment, encoding="utf-8")
    os.chmod(str(path), 0o440)
    rc, out, err = run([visudo, "-cf", str(path)], 30)
    text = " ".join((out + " " + err).split())[:200]
    return rc == 0, text or "visudo exit %d" % rc


# ---------------------------------------------------------------- keys / host key


# Cause classes of a master public key (shared contract with the other fleet 1Password readers).
KEY_OK, KEY_NOT_SIGNED_IN, KEY_MISSING, KEY_MALFORMED = "ok", "not-signed-in", "missing", "malformed"
KEY_NEXT = ("overwrite the field public-key-%s in op://Infra/Fleet with the master's ssh-ed25519 "
            "public key (docs/FLEET.md, Key revocation)")
SIGNIN_NEXT = "eval $(op signin)"
CONNECT_DIAGNOSTICS = {
    "unreachable": ("the 1Password Connect probe failed",
                    "secret-read --status, then check the Connect HTTPS endpoint over Tailscale"),
    "auth": ("the 1Password Connect probe got HTTP 401 or 403",
             "secret-read --status, then verify the Connect token and its vault access"),
    "unconfigured": ("the 1Password Connect host or token is unconfigured or invalid",
                     "secret-read --status"),
}
STATUS_TOKENS = {
    "backend": ("auto", "connect", "cloud", "unconfigured"),
    "connect": ("ok", "unreachable", "auth", "unconfigured"),
    "cloud": ("desktop", "service-account", "none"),
    "session": ("gui", "terminal", "none"),
    "token_service_account": ("present", "missing", "bad-perms", "invalid"),
}
Preflight = Callable[[], Optional[Tuple[str, str]]]


def _first_line(text: str, cap: int = 80) -> str:
    """First line of untrusted tool output, printable ASCII only, capped (never more than that)."""
    line = (text.strip().splitlines() or [""])[0]
    return "".join(c if " " <= c <= "~" else "?" for c in line)[:cap]


def parse_status(text: str) -> Dict[str, str]:
    """Strictly parse `secret-read --status`: only known keys with known tokens survive."""
    found: Dict[str, str] = {}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if value in STATUS_TOKENS.get(key.strip(), ()):
            found[key.strip()] = value
    return found


def _scrubbed(env: Dict[str, str]) -> Dict[str, str]:
    """``env`` without the Connect and service-account credentials (never handed to `op whoami`)."""
    return dict((k, v) for k, v in env.items()
                if not k.startswith("OP_CONNECT_") and k != "OP_SERVICE_ACCOUNT_TOKEN")


def op_preflight(env: Dict[str, str], run: Runner,
                 probe: Optional[Dict[str, bool]] = None) -> Optional[Tuple[str, str]]:
    """Is 1Password usable through the backend ``secret-read`` would pick?

    None when it is, else (cause, next command). Reads no key and prints nothing: the only
    outside text it keeps is the first line of `op whoami` stderr (sanitized, capped).
    ``secret-read --status`` is the only source of backend, mode and session. When the
    `op whoami` probe is skipped on purpose (desktop GUI session), ``probe["skipped"]`` is set.
    """
    prefix = notify._secret_read_cmd(env)
    if prefix is None:  # FLEET_OP test double stands in for op: one whoami through it
        return _whoami(env, [env["FLEET_OP"], "whoami"])
    try:
        rc, text, _ = run(prefix + ["--status"], 30)
    except OSError:  # secret-read itself cannot start
        rc, text = 1, ""
    st = parse_status(text) if rc == 0 else {}
    backend = st.get("backend")
    if backend is None or backend == "unconfigured":
        return ("secret-read is not configured (config missing, invalid or not owner-only) or its "
                "status is unreadable", "secret-read --status")
    if backend in ("auto", "connect") and st.get("connect") == "ok":
        return None
    if backend == "connect":
        return CONNECT_DIAGNOSTICS.get(st.get("connect", ""),
                                       ("the 1Password Connect status is unreadable", "secret-read --status"))
    mode = st.get("cloud", "none")
    if mode == "service-account":
        if st.get("token_service_account") == "present":
            return None
        return ("the service-account token is %s" % st.get("token_service_account", "unknown"),
                "secret-read --install-token service-account")
    if mode == "desktop":
        session = st.get("session")
        if session == "gui":
            if probe is not None:
                probe["skipped"] = True
            return None  # the desktop app unlocks on the first read; whoami would only prompt
        if session != "terminal":
            return ("no terminal or desktop session to sign in from", SIGNIN_NEXT)
        op_bin = shutil.which("op", path=env.get("PATH"))
        if not op_bin:
            return ("the 1Password CLI (op) is not installed", "secret-read --status")
        cenv = _scrubbed(env)
        cenv["OP_BIOMETRIC_UNLOCK_ENABLED"] = "false"
        return _whoami(cenv, [op_bin, "whoami"])
    if backend == "auto" and st.get("connect") in ("unreachable", "auth"):
        cause, next_step = CONNECT_DIAGNOSTICS[st["connect"]]
        return (cause + " and no cloud mode is set", next_step)
    return ("no usable 1Password backend (connect %s, cloud %s)" % (st.get("connect", "?"), mode),
            "secret-read --status")


def _whoami(env: Dict[str, str], argv: List[str]) -> Optional[Tuple[str, str]]:
    # Always a real run with exactly this (scrubbed) environment: `op` never sees OP_CONNECT_* here.
    try:
        rc, _, serr = orchestrate.run_capped(argv, 15, env=_scrubbed(env))
    except OSError:
        rc, serr = 1, ""
    if rc == 0:
        return None
    detail = _first_line(serr)
    return ("`op whoami` failed%s" % (": " + detail if detail else ""), SIGNIN_NEXT)


def classify_masters(masters: Sequence[str], op: Callable[[List[str]], str],
                     signed_in: bool = True) -> List[Tuple[str, str, Optional[str]]]:
    """[(master, cause class, authorized_keys line or None)].

    With ``signed_in`` False no key is read and every master is ``not-signed-in``. Otherwise:
    a failed read (or an empty one) is ``missing``, a value that is not ``ssh-ed25519 <blob>``
    is ``malformed``. The value read is never echoed anywhere.
    """
    result: List[Tuple[str, str, Optional[str]]] = []
    for master in masters:
        if not signed_in:
            result.append((master, KEY_NOT_SIGNED_IN, None))
            continue
        try:
            text = op(["op", "read", "%s/public-key-%s" % (OP_ITEM, master)]).strip()
        except Exception:  # noqa: BLE001 (item or field absent on a reachable store)
            result.append((master, KEY_MISSING, None))
            continue
        raw = text.split()
        if not raw:
            result.append((master, KEY_MISSING, None))
        elif len(raw) < 2 or raw[0] != "ssh-ed25519" or not KEY_BLOB.fullmatch(raw[1]):
            result.append((master, KEY_MALFORMED, None))
        else:
            result.append((master, KEY_OK, "%s %s %s fleet-master-%s" % (FORCED, raw[0], raw[1], master)))
    return result


def authorized_lines(masters: Sequence[str], env: Dict[str, str],
                     op: Callable[[List[str]], str]) -> Tuple[List[str], List[str]]:
    """(authorized_keys lines, masters whose public key could not be read or is malformed)."""
    rows = classify_masters(masters, op)
    return ([line for _, _, line in rows if line], [m for m, cls, _ in rows if cls != KEY_OK])


def signin_message(alias: str, cause: str, next_cmd: str) -> str:
    """The one-line contract message for an unusable 1Password (no `fleet bootstrap:` prefix)."""
    return ("cannot read the master public keys for %s: 1Password is not usable on %s (%s). Next: %s"
            % (alias, platform.node() or "this machine", cause, next_cmd))


def key_messages(rows: Sequence[Tuple[str, str, Optional[str]]], probe_skipped: bool = False) -> List[str]:
    """One contract line per master whose key is missing or malformed (no prefix).

    ``probe_skipped``: the sign-in probe did not run (desktop GUI session), so a read failure may
    just be a locked 1Password app and the line says so."""
    what = {KEY_MISSING: "no public key readable in %s" % OP_ITEM,
            KEY_MALFORMED: "the stored value is not an ssh-ed25519 public key"}
    lines = []
    for m, cls, _ in rows:
        if cls == KEY_MISSING and probe_skipped:
            lines.append("public key of master %s: could not tell a missing key from a locked 1Password "
                         "app (%s). Next: unlock the 1Password app and rerun; if it is unlocked, check "
                         "the item %s/public-key-%s" % (m, cls, OP_ITEM, m))
        elif cls in what:
            lines.append("public key of master %s: %s (%s). Next: %s" % (m, what[cls], cls, KEY_NEXT % m))
    return lines


def scan_host_key(run: Runner, env: Dict[str, str], name: str, label: Optional[str] = None,
                  timeout: int = 10, port: int = 22) -> str:
    """The target's ed25519 host key as a known_hosts line (ssh-keyscan, read-only).

    ``name`` is what gets scanned; ``label`` (default ``name``) is the name written in the line,
    so a peer can be scanned at its tailnet address and pinned under the name ssh will use.
    ``port`` (default 22) is passed as ``-p`` only when it is not 22."""
    label = label or name
    port_args = ["-p", str(port)] if port != 22 else []
    rc, out, _ = run([env.get("FLEET_SSH_KEYSCAN", "ssh-keyscan"), "-t", "ed25519"] + port_args
                     + ["-T", str(timeout), name], timeout + 20)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[1] == "ssh-ed25519":
            candidate = "%s %s %s" % (label, parts[1], parts[2])
            if HOSTKEY_LINE.fullmatch(candidate):
                return candidate
    raise BootstrapError("cannot read the ed25519 host key of %s (rc %d)" % (name, rc))


def ssh_target(name: str, user: Optional[str], env: Dict[str, str]) -> List[str]:
    """`ssh -G` argv for the target fleet connects to (same -F / identity as the real ssh calls)."""
    argv = [env.get("FLEET_SSH", "ssh"), "-G"]
    if env.get("FLEET_SSH_IDENTITY"):
        argv += ["-i", env["FLEET_SSH_IDENTITY"], "-o", "IdentitiesOnly=yes"]
    return argv + ["--", "%s@%s" % (user, name) if user else name]


def resolve_ssh(name: str, user: Optional[str], run: Runner,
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
    if not HOSTKEY_LINE.fullmatch("%s ssh-ed25519 AAAA" % label):
        return 22, name
    return port, label


def fingerprint(run: Runner, env: Dict[str, str], line: str, workdir: Path) -> str:
    path = workdir / "hostkey.pub"
    path.write_text(line.split(" ", 1)[1] + "\n", encoding="utf-8")
    rc, out, _ = run([env.get("FLEET_SSH_KEYGEN", "ssh-keygen"), "-lf", str(path)], 15)
    return " ".join(out.split())[:120] if rc == 0 else "(fingerprint unavailable)"


# ---------------------------------------------------------------- remote side


def ssh_argv(env: Dict[str, str], known_hosts: Path, target: str, remote: str) -> List[str]:
    argv = [env.get("FLEET_SSH", "ssh"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=%s" % known_hosts]
    if env.get("FLEET_SSH_IDENTITY"):
        argv += ["-i", env["FLEET_SSH_IDENTITY"], "-o", "IdentitiesOnly=yes"]
    return argv + ["-T", "--", target, remote]


def scp_argv(env: Dict[str, str], known_hosts: Path, sources: Sequence[str], target: str, dest: str) -> List[str]:
    argv = [env.get("FLEET_SCP", "scp"), "-q", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "UserKnownHostsFile=%s" % known_hosts]
    if env.get("FLEET_SSH_IDENTITY"):
        argv += ["-i", env["FLEET_SSH_IDENTITY"], "-o", "IdentitiesOnly=yes"]
    return argv + ["--"] + list(sources) + ["%s:%s/" % (target, dest)]


SSH_FAILED_RC = 255   # ssh's own failure (host key, auth, timeout), never the remote command's status


def ssh_failure(target: str, stderr: str) -> str:
    """`<what failed>: <cause>. Next: <command>` for an ssh that did not reach the remote command.

    The Next command never names the run's scratch known_hosts: it is deleted when the run ends."""
    cause = _first_line(stderr, 120).rstrip(". ") or "no ssh output"
    return ("ssh to %s failed (rc %d): %s. Next: reproduce with `ssh -o BatchMode=yes %s true` "
            "(host key not pinned or changed, or key auth refused)"
            % (target, SSH_FAILED_RC, cause, shlex.quote(target)))


def resolve_remote_paths(run: Runner, env: Dict[str, str], known_hosts: Path, target: str,
                         names: Sequence[str], given: Dict[str, str]) -> Dict[str, str]:
    """`command -v` on the target for each program (read-only). Operator overrides win."""
    paths = dict(given)
    for name in names:
        if name in paths:
            continue
        if not PROGRAM.fullmatch(name):
            raise BootstrapError("unsafe program name")
        remote = "PATH='%s'; command -v %s" % (REMOTE_PATH, name)   # fixed PATH: never the account's own
        rc, out, serr = run(ssh_argv(env, known_hosts, target, remote), 30)
        if rc == SSH_FAILED_RC:
            raise BootstrapError(ssh_failure(target, serr))
        if rc not in (0, 1):
            raise BootstrapError("command -v %s on the target failed (rc %d): %s. Next: run `ssh %s "
                                 "command -v %s` by hand, or pass --path %s=/abs/path"
                                 % (name, rc, _first_line(serr, 120) or "no ssh output",
                                    shlex.quote(target), name, name))
        found = out.strip().splitlines()[0].strip() if out.strip() else ""
        if rc != 0 or not ABS_PATH.fullmatch(found) or ".." in found:
            raise BootstrapError("%s not found on the target (command -v). Next: install it there, or "
                                 "pass --path %s=/abs/path" % (name, name))
        paths[name] = found
    return paths


def _clean_path(path: str) -> bool:
    return bool(ABS_PATH.fullmatch(path)) and ".." not in path and "//" not in path


def verify_trusted(run: Runner, env: Dict[str, str], known_hosts: Path, target: str,
                   paths: Sequence[str]) -> Dict[str, str]:
    """{requested path: canonical path}. Refuses unless every canonical path (`readlink -f` on
    the target) is a regular file and it and all its ancestors are root-owned, not
    group/other-writable and not symlinks. The target's answer is untrusted: parsed strictly."""
    wanted = sorted(set(paths))
    for path in wanted:
        if not _clean_path(path):
            raise BootstrapError("unsafe path %r" % path[:60])
    remote = "sh -c %s fleet-verify 0 / %s" % (shlex.quote(VERIFY_SCRIPT), " ".join(shlex.quote(p) for p in wanted))
    rc, out, serr = run(ssh_argv(env, known_hosts, target, remote), 30)
    if rc == SSH_FAILED_RC:
        raise BootstrapError(ssh_failure(target, serr))
    seen: Dict[str, str] = {}
    for line in out.splitlines():
        ok, bad = VERIFY_OK.fullmatch(line), VERIFY_BAD.fullmatch(line)
        match = ok or bad
        if not match or match.group(1) not in wanted or match.group(1) in seen:
            raise BootstrapError("unparseable answer while checking path ownership on the target")
        if ok and not _clean_path(ok.group(2)):
            raise BootstrapError("unusable canonical path returned for %s" % match.group(1))
        seen[match.group(1)] = ok.group(2) if ok else ""
    if rc != 0 or set(seen) != set(wanted):
        raise BootstrapError("cannot verify path ownership on the target (rc %d)" % rc)
    untrusted = [p for p in wanted if not seen[p]]
    if untrusted:
        raise BootstrapError("untrusted path on the target (not a root-owned regular file, or a symlink, "
                             "or group/other-writable somewhere in its parents): %s" % ", ".join(untrusted))
    return seen


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def apply_script(kind: str, masters: Sequence[str], paths: Dict[str, str], agent_sha: str,
                 sudoers_sha: str, helper_sha: Optional[str] = None) -> str:
    """POSIX sh run ON the target. Stage + verify everything, rename at the very end (nothing
    live changes before). PiKVM: all inside one rw window, ro restored by trap. apt profile:
    the helper (``helper_sha``) is staged, verified and renamed like the agent, before it."""
    for master in masters:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", master):
            raise BootstrapError("unsafe master name")
    if not SHA256.fullmatch(agent_sha or "") or not SHA256.fullmatch(sudoers_sha or ""):
        raise BootstrapError("bad sha256")
    if (kind == "apt") != bool(helper_sha) or (helper_sha and not SHA256.fullmatch(helper_sha)):
        raise BootstrapError("bad helper sha256")
    q = shlex.quote
    # first bootstrap needs root or NOPASSWD sudo: `sudo -n` fails fast, never waits for a password
    out = ["#!/bin/sh", "set -eu", 'D="$(cd "$(dirname "$0")" && pwd)"',
           'SUDO="sudo -n"; [ "$(id -u)" = 0 ] && SUDO=""']
    # Staged copies are dotted names that are never live; removed at start (leftovers of a failed
    # run) and on any exit, so a failure leaves nothing behind (renames below are the only commit).
    out.append("cleanup() { $SUDO rm -f -- %s || :; }"
               % " ".join(q(f) for f in (AGENT_STAGE, APT_HELPER_STAGE, SUDOERS_STAGE)))
    if kind != "pikvm":
        out += ['on_exit() { rc=$?; trap - EXIT; cleanup; exit "$rc"; }',
                "trap on_exit EXIT", "trap 'exit 1' HUP INT TERM", "cleanup"]
    if kind == "pikvm":
        out += ["RW=%s" % q(paths["rw"]), "RO=%s" % q(paths["ro"]),
                'restore_ro() { rc=$?; trap - EXIT; cleanup; if ! $SUDO "$RO"; then',
                '  echo "fleet-bootstrap: ERROR: ro failed, the filesystem may still be read-write" >&2',
                '  [ "$rc" -ne 0 ] || rc=1; fi; exit "$rc"; }',
                "trap restore_ro EXIT",
                # SIGKILL cannot be trapped; HUP/INT/TERM still run the EXIT trap (ro)
                "trap 'exit 1' HUP INT TERM", '$SUDO "$RW"', "cleanup"]
    out += [
        "$SUDO install -d -o root -g root -m 0755 %s" % q(os.path.dirname(AGENT_DEST)),
        # --- stage as root under dotted names, verify the ROOT-OWNED copies
        '$SUDO install -o root -g root -m 0755 "$D/fleet-agent" %s' % q(AGENT_STAGE),
        'GOT=$($SUDO sha256sum %s | cut -d" " -f1)' % q(AGENT_STAGE),
        '[ "$GOT" = %s ] || { echo "fleet-bootstrap: agent sha256 mismatch" >&2; exit 1; }' % agent_sha,
    ]
    if helper_sha:
        out += [
            '$SUDO install -o root -g root -m 0755 "$D/fleet-apt-upgrade" %s' % q(APT_HELPER_STAGE),
            'GOT=$($SUDO sha256sum %s | cut -d" " -f1)' % q(APT_HELPER_STAGE),
            '[ "$GOT" = %s ] || { echo "fleet-bootstrap: helper sha256 mismatch" >&2; exit 1; }'
            % helper_sha,
        ]
    out += [
        '$SUDO install -o root -g root -m 0440 "$D/fleet-sudoers" %s' % q(SUDOERS_STAGE),
        'GOT=$($SUDO sha256sum %s | cut -d" " -f1)' % q(SUDOERS_STAGE),
        '[ "$GOT" = %s ] || { echo "fleet-bootstrap: sudoers sha256 mismatch" >&2; exit 1; }' % sudoers_sha,
        '$SUDO %s -cf %s' % (q(paths["visudo"]), q(SUDOERS_STAGE)),
        'AK="$HOME/.ssh/authorized_keys"; mkdir -p "$HOME/.ssh"; chmod 700 "$HOME/.ssh"',
        '[ -f "$AK" ] || : > "$AK"',
        'cp "$AK" "$D/ak.new"',
    ]
    for master in masters:
        # grep exits 1 when nothing is left (fine); 2 or more is an error and must abort
        out.append("rc=0; grep -v -e ' fleet-master-%s$' \"$D/ak.new\" > \"$D/ak.tmp\" || rc=$?; "
                   "[ \"$rc\" -le 1 ] || { echo 'fleet-bootstrap: grep failed' >&2; exit 1; }; "
                   "mv \"$D/ak.tmp\" \"$D/ak.new\"" % master)
    out += ['cat "$D/authorized.lines" >> "$D/ak.new"',
            'cp "$D/ak.new" "$AK.fleet-new" && chmod 600 "$AK.fleet-new"',
            # --- commit: renames only, at the very end (the helper before the rule that grants it)
            ] + (['$SUDO mv -f %s %s' % (q(APT_HELPER_STAGE), q(APT_HELPER_DEST))] if helper_sha else []) + [
            '$SUDO mv -f %s %s' % (q(AGENT_STAGE), q(AGENT_DEST)),
            '$SUDO mv -f %s %s' % (q(SUDOERS_STAGE), q(SUDOERS_DEST)),
            'mv -f "$AK.fleet-new" "$AK"',
            "echo fleet-bootstrap: done"]
    return "\n".join(out) + "\n"


def known_entries(path: Path, name: str, run: Runner, env: Dict[str, str]) -> List[Tuple[str, str]]:
    """(key type, blob) of every key known for ``name`` in ``path`` (`ssh-keygen -F`, hashed or not)."""
    if not path.exists():
        return []
    rc, out, _ = run([env.get("FLEET_SSH_KEYGEN", "ssh-keygen"), "-F", name, "-f", str(path)], 15)
    found = []
    for entry in out.splitlines():
        parts = entry.split()
        if rc == 0 and len(parts) >= 3 and not entry.startswith("#"):
            found.append((parts[-2], parts[-1]))
    return found


def pin_known_host(path: Path, line: str, run: Runner, env: Dict[str, str], write: bool = True) -> bool:
    """Pin the verified host key in known_hosts (0600). True if added, False if already there.

    Refuses (BootstrapError "host key mismatch") when a DIFFERENT key is already pinned for the
    name (`ssh-keygen -F`). ``write=False`` only performs the check."""
    name, keytype, blob = line.split(" ")
    found = known_entries(path, name, run, env)
    if (keytype, blob) in found:
        return False
    if found:
        raise BootstrapError("host key mismatch: a different key is already pinned for %s in %s"
                             % (name, path))
    if not write:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(("" if not existing or existing.endswith("\n") else "\n") + line + "\n")
    return True


# ---------------------------------------------------------------- confirmation / CLI


def tty_confirm(alias: str, detail: str = "") -> bool:
    """Explicit confirmation: type the host alias on a terminal. No terminal => declined.
    ``detail`` (host key fingerprint, agent sha256) is part of the prompt text."""
    if not sys.stdin.isatty():
        return False
    sys.stderr.write("Apply the changes above to %s?%s Type the host name to confirm: "
                     % (alias, (" " + detail) if detail else ""))
    sys.stderr.flush()
    return sys.stdin.readline().strip() == alias


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="fleet bootstrap")
    ap.add_argument("host")
    ap.add_argument("--user", required=True, help="account on the target: runs the agent, needs sudo to install")
    ap.add_argument("--apply", action="store_true", help="apply after review + confirmation (default: dry run)")
    ap.add_argument("--path", action="append", default=[], metavar="NAME=/abs/path",
                    help="use this absolute path instead of `command -v` on the target")
    return ap


def _given_paths(items: Sequence[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for item in items:
        name, _, path = item.partition("=")
        if not PROGRAM.fullmatch(name) or not ABS_PATH.fullmatch(path) or ".." in path:
            raise BootstrapError("bad --path %r (expected NAME=/absolute/path)" % item[:40])
        out[name] = path
    return out


def _show(out: Any, title: str, body: str) -> None:
    out.write("--- %s\n%s\n" % (title, body.rstrip("\n")))


def main(
    argv: Sequence[str], env: Optional[Dict[str, str]] = None, run: Optional[Runner] = None,
    confirm: Optional[Callable[[str], bool]] = None, op: Optional[Callable[[List[str]], str]] = None,
    out: Any = None, err: Any = None, agent_path: Optional[str] = None,
    preflight: Optional[Preflight] = None, helper_path: Optional[str] = None,
) -> int:
    """``preflight`` (seam): () -> None when 1Password is usable, else (cause, next command).

    Default: the real ``op_preflight`` when ``op`` is the default reader (so it checks what
    ``secret-read`` would use); when the caller injects its own ``op`` reader, no preflight
    runs unless one is injected too.
    """
    env = dict(os.environ) if env is None else env
    probe: Dict[str, bool] = {}
    out, err = out or sys.stdout, err or sys.stderr
    try:
        args = build_parser().parse_args(list(argv))
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    run = run or (lambda cmd, timeout: orchestrate.run_capped(cmd, timeout, env=env))
    if op is None:
        op = lambda a: notify.default_op_runner(a, env)  # noqa: E731
        if preflight is None:
            preflight = lambda: op_preflight(env, run, probe)  # noqa: E731
    confirm = confirm or tty_confirm
    workdir = Path(tempfile.mkdtemp(prefix="fleet-bootstrap-"))
    try:
        return _bootstrap(args, env, run, confirm, op, out, err, workdir, agent_path, preflight, probe,
                          helper_path)
    except BootstrapError as exc:
        err.write("fleet bootstrap: %s\n" % exc)
        return 2
    finally:
        shutil.rmtree(str(workdir), ignore_errors=True)


def _bootstrap(args: argparse.Namespace, env: Dict[str, str], run: Runner,
               confirm: Callable[[str], bool], op: Callable[[List[str]], str], out: Any, err: Any,
               workdir: Path, agent_path: Optional[str], preflight: Optional[Preflight] = None,
               probe: Optional[Dict[str, bool]] = None, helper_path: Optional[str] = None) -> int:
    fleet_dir = env.get("FLEET_DIR") or os.path.join(
        env.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "fleet")
    try:
        data = inv.load_inventory(env.get("FLEET_YML") or os.path.join(fleet_dir, "fleet.yml"))
    except inv.InventoryError as exc:
        raise BootstrapError(str(exc))
    if args.host not in data["hosts"]:
        raise BootstrapError("unknown host")
    host = data["hosts"][args.host]
    name = host["tailnet_name"]
    kind = profile_for(host)          # omv | pikvm | apt (no-chezmoi Debian-family host)
    if not inv.SAFE_USER.fullmatch(args.user):
        raise BootstrapError("unsafe --user")
    agent = Path(agent_path or os.path.join(fleet_dir, "agent", "fleet-agent.sh"))
    if not agent.is_file():
        raise BootstrapError("agent script not found: %s" % agent)
    helper: Optional[Path] = None
    if kind == "apt":
        helper = Path(helper_path or str(agent.parent / APT_HELPER_SOURCE))
        if not helper.is_file():
            raise BootstrapError("apt helper script not found: %s" % helper)
    target = "%s@%s" % (args.user, name)
    masters = list(data.get("masters") or [])
    # One preflight per run, before any key is read (and, for --apply, before any ssh work).
    blocked = preflight() if preflight is not None else None
    if blocked is not None:
        msg = signin_message(args.host, blocked[0], blocked[1])
        if args.apply:
            raise BootstrapError(msg)
        err.write("fleet bootstrap: %s\n" % msg)

    port, label = resolve_ssh(name, args.user, run, env)   # ssh config's port + the known_hosts name ssh will look up
    host_key = scan_host_key(run, env, name, label=label, port=port)
    known = workdir / "known_hosts"       # scratch: only the key shown below is trusted for this run
    known.write_text(host_key + "\n", encoding="utf-8")
    kh = Path(env.get("FLEET_KNOWN_HOSTS") or os.path.expanduser("~/.ssh/known_hosts"))
    pin_known_host(kh, host_key, run, env, write=False)       # refuse early on a key mismatch
    names = programs_needed(kind) + REQUIRED_ONLY.get(kind, []) + ["visudo"]
    paths = resolve_remote_paths(run, env, known, target, names, _given_paths(args.path))
    to_check = [paths[n] for n in names]
    if kind == "pikvm":
        to_check += [paths["rw"], paths["ro"], CLOUDFLARED]
    canonical = verify_trusted(run, env, known, target, to_check)
    # From here on ONLY the canonical (checked) paths are used: fragment, display, apply script.
    paths = dict((n, canonical[p]) for n, p in paths.items() if p in canonical)
    if kind == "pikvm":
        paths[CLOUDFLARED] = canonical[CLOUDFLARED]
    sudo_rs = detect_sudo_rs(run, env, known, target, paths["visudo"])
    fragment = render_sudoers(kind, args.user, paths, sudo_rs)
    valid, vmsg = validate_fragment(fragment, env, run, workdir)
    rows = classify_masters(masters, op, signed_in=blocked is None)
    keys = [line for _, _, line in rows if line]
    missing = [m for m, cls, _ in rows if cls in (KEY_MISSING, KEY_MALFORMED)]
    unusable = [(m, cls) for m, cls, _ in rows if cls != KEY_OK]
    for line in key_messages(rows, probe_skipped=bool((probe or {}).get("skipped"))):
        err.write("fleet bootstrap: %s\n" % line)
    agent_sha = sha256_hex(agent.read_bytes())
    helper_sha = sha256_hex(helper.read_bytes()) if helper is not None else None
    script = apply_script(kind, masters, paths, agent_sha, sha256_hex(fragment.encode("utf-8")), helper_sha)
    fp = fingerprint(run, env, host_key, workdir)

    _show(out, "host", "%s (%s, %s%s) -> %s" % (args.host, host["kind"], host["site"],
                                                ", no-chezmoi: apt profile" if kind == "apt" else "", target))
    _show(out, "host key to pin (check the fingerprint)%s" % (" (port %d)" % port if port != 22 else ""),
          "%s\n%s" % (host_key, fp))
    out.write("sudoers variant: %s\n" % ("sudo-rs (no !requiretty line)" if sudo_rs else "classic sudo (with !requiretty)"))
    _show(out, "sudoers fragment -> %s" % SUDOERS_DEST, fragment)
    _show(out, "visudo -cf", ("OK: " if valid else "INVALID: ") + vmsg)
    _show(out, "authorized_keys lines (forced command)", "\n".join(keys) or "(none)")
    _show(out, "agent sha256 (verified on the target before it goes live)", agent_sha)
    if helper is not None:
        _show(out, "apt helper -> %s (sha256 %s, verified on the target)" % (APT_HELPER_DEST, helper_sha),
              helper.read_text(encoding="utf-8"))
    _show(out, "apply script (runs on the target)", script)
    if kind == "pikvm":
        _show(out, "PiKVM", "everything is applied inside ONE rw window; ro is restored by a trap")
    if missing:
        out.write("fleet bootstrap: WARNING: no usable public key in 1Password for: %s\n" % ", ".join(missing))
    if not args.apply:
        out.write("DRY RUN: nothing was applied. Review the above, then re-run with --apply.\n")
        return 0 if valid else 1
    if not valid:
        raise BootstrapError("the sudoers fragment is invalid: nothing applied")
    if unusable:
        raise BootstrapError("master public keys not usable (%s): nothing applied. Next: see the lines above"
                             % ", ".join("%s: %s" % mc for mc in unusable))
    detail = "host key %s; agent sha256 %s." % (fp, agent_sha)
    if not (confirm(args.host, detail) if confirm is tty_confirm else confirm(args.host)):
        err.write("fleet bootstrap: not confirmed, nothing applied\n")
        return 1
    return _apply(args, env, run, out, err, workdir, agent, script, fragment, keys, known,
                  target, host_key, kh, helper)


def _apply(args: argparse.Namespace, env: Dict[str, str], run: Runner, out: Any, err: Any, workdir: Path,
           agent: Path, script: str, fragment: str,
           keys: List[str], known: Path, target: str, host_key: str, kh: Path,
           helper: Optional[Path] = None) -> int:
    (workdir / "authorized.lines").write_text("\n".join(keys) + "\n", encoding="utf-8")
    (workdir / "apply.sh").write_text(script, encoding="utf-8")
    shutil.copyfile(str(agent), str(workdir / "fleet-agent"))
    names = ["fleet-agent", "fleet-sudoers", "authorized.lines", "apply.sh"]
    if helper is not None:
        shutil.copyfile(str(helper), str(workdir / "fleet-apt-upgrade"))
        names.insert(1, "fleet-apt-upgrade")
    rc, tmp_out, serr = run(ssh_argv(env, known, target, "mktemp -d"), 30)
    if rc == SSH_FAILED_RC:
        err.write("fleet bootstrap: %s\n" % ssh_failure(target, serr))
        return 2
    remote = tmp_out.strip().splitlines()[0].strip() if tmp_out.strip() else ""
    if (rc != 0 or not REMOTE_TMP.fullmatch(remote) or ".." in remote
            or not remote.rsplit("/", 1)[1].strip(".")):
        err.write("fleet bootstrap: cannot create a temp dir on the target\n")
        return 2
    files = [str(workdir / n) for n in names]
    rc, _, serr = run(scp_argv(env, known, files, target, remote), 120)
    if rc != 0:
        err.write("fleet bootstrap: copy failed (%s)\n" % " ".join(serr.split())[:120])
        return 2
    rc, rout, serr = run(ssh_argv(env, known, target, "sh %s/apply.sh; rc=$?; rm -rf %s; exit $rc"
                                  % (shlex.quote(remote), shlex.quote(remote))), 300)
    if rc != 0:
        err.write("fleet bootstrap: apply failed on the target (exit %d): %s\n"
                  % (rc, " ".join((rout + " " + serr).split())[-160:]))
        return 2
    added = pin_known_host(kh, host_key, run, env)
    out.write("applied on %s%s. Set ssh_user: %s in fleet.yml, then run `fleet check %s`.\n"
              % (args.host, ("; host key pinned in %s" % kh) if added else "", args.user, args.host))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
