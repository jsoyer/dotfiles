#!/usr/bin/env python3
"""Package reports over Taildrop: ``send`` (every non-master host) and ``receive`` (masters).

Macs, Windows PCs and hosts without the fleet agent cannot be polled by ``fleet packages``, so
they push their ``package-report/1`` (``package-plan report --json``, no secrets, never an
``installed`` list) to a master with ``tailscale file cp``; the master drops it where
``scripts/package_rollout.py`` reads reports.

  send     run on each chezmoi apply/update. Sends ``<hostname>.package-report.json`` to the first
           reachable master (own site's master first, like fleet) only when the report differs from
           the last SUCCESSFULLY sent one (sha256 in ~/.local/state/package-report/last-sent.sha256,
           written after the send, so a failure retries on the next run). No-op on masters, without
           Tailscale, package-plan or a local routing configuration.
  receive  run on masters (chezmoi-autoupdate). ``tailscale file get`` into a private staging dir;
           ``*.package-report.json`` files are size-capped (64 KiB), validated with the fleet schema
           (the validator package_rollout uses), their ``hostname`` must equal the file stem, and the
           clean report is written 0600 to ~/.local/state/fleet/packages/taildrop/<hostname>.json
           (latest wins; the directory name makes package_rollout rank it by file mtime). Invalid
           reports are never stored and never deleted: they go to ~/Downloads like every other file,
           never overwriting. is moved to ~/Downloads, never overwriting.
           Received content is only parsed as JSON, never executed or sourced.

HARD CONTRACT: both commands ALWAYS exit 0 and never raise: they must not fail or block
``chezmoi apply`` / ``update`` / autoupdate. Every external call is bounded (run_capped on Unix,
subprocess timeout on Windows; no GNU ``timeout``) and the whole run has a deadline
(FLEET_TAILDROP_DEADLINE, default 120 s). Problems go to stderr (the caller logs them locally).

Stdlib only, Python 3.9 compatible.
"""

import hashlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_LIB = os.path.dirname(os.path.abspath(__file__))
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)

import inventory as inv  # noqa: E402
import schema  # noqa: E402

DEADLINE = 120.0
CALL_TIMEOUT = 30.0
PLAN_TIMEOUT = 60.0
MAX_REPORT_BYTES = 64 * 1024
SUFFIX = ".package-report.json"
STEM = re.compile(r"[A-Za-z0-9-]{1,63}")
MAGICDNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
MAC_TAILSCALE = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def run_bounded(
    cmd: Sequence[str], timeout: float, env: Dict[str, str]
) -> Tuple[int, str, str]:
    """(rc, stdout, stderr); rc 124 on timeout, 127 when the program cannot start. Never raises."""
    try:
        if os.name == "posix":
            import orchestrate

            return orchestrate.run_capped(list(cmd), timeout, env=env)
        done = subprocess.run(
            list(cmd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            timeout=timeout,
        )
        return (
            done.returncode,
            done.stdout.decode("utf-8", "replace"),
            done.stderr.decode("utf-8", "replace"),
        )
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as exc:  # noqa: BLE001 (OSError, import problems...: report, never raise)
        return 127, "", "%s: %s" % (type(exc).__name__, str(exc)[:120])


class Ctx:
    def __init__(self, env: Dict[str, str], err: Any) -> None:
        self.env = env
        self.err = err
        try:
            budget = float(env.get("FLEET_TAILDROP_DEADLINE") or DEADLINE)
        except ValueError:
            budget = DEADLINE
        self.end = time.monotonic() + budget
        self.home = Path(os.path.expanduser("~"))

    def log(self, msg: str) -> None:
        self.err.write("package-taildrop: %s\n" % msg)

    def run(self, cmd: Sequence[str], timeout: float) -> Tuple[int, str, str]:
        left = self.end - time.monotonic()
        if left <= 0:
            return 124, "", "deadline reached"
        return run_bounded(cmd, max(1.0, min(timeout, left)), self.env)

    def hostname(self) -> str:
        return (
            (self.env.get("FLEET_HOSTNAME") or socket.gethostname())
            .split(".")[0]
            .lower()
        )

    def fleet_dir(self) -> Path:
        data_home = Path(self.env.get("XDG_DATA_HOME") or self.home / ".local/share")
        return Path(self.env.get("FLEET_DIR") or data_home / "fleet")

    def inventory(self) -> Optional[Dict[str, Any]]:
        yml = self.env.get("FLEET_YML") or str(self.fleet_dir() / "fleet.yml")
        try:
            return inv.load_inventory(yml)
        except inv.InventoryError as exc:
            self.log("fleet.yml unusable, skipped: %s" % str(exc)[:160])
            return None

    def tailscale(self) -> Optional[str]:
        override = self.env.get("FLEET_TAILSCALE")
        if override:
            return override
        found = shutil.which("tailscale", path=self.env.get("PATH"))
        if found:
            return found
        return MAC_TAILSCALE if os.path.isfile(MAC_TAILSCALE) else None


def _masters(data: Dict[str, Any]) -> List[str]:
    return [str(m).lower() for m in data.get("masters") or []]


def ordered_masters(data: Dict[str, Any], hostname: str) -> List[str]:
    """Masters to try, best first: the master_priority of this host's site, then the others."""
    masters = list(data.get("masters") or [])
    for alias, host in (data.get("hosts") or {}).items():
        if hostname in (alias.lower(), str(host.get("tailnet_name", "")).lower()):
            preferred = (data.get("master_priority") or {}).get(host.get("site"))
            if preferred in masters:
                masters.remove(preferred)
                masters.insert(0, preferred)
            break
    return masters


# ------------------------------------------------------------------------ send


def _plan_command(ctx: Ctx) -> Optional[List[str]]:
    override = ctx.env.get("PACKAGE_PLAN")
    if override:
        return [override]
    script = ctx.home / ".local" / "bin" / "package_layers.py"
    if script.is_file():
        return [sys.executable, str(script)]
    found = shutil.which("package-plan", path=ctx.env.get("PATH"))
    return [found] if found else None


def package_targets(ctx: Ctx) -> List[str]:
    """Use a sender's private ordered route list, or the full local inventory."""
    route_path = ctx.fleet_dir() / "package-masters"
    try:
        with route_path.open(encoding="utf-8") as stream:
            contents = stream.read(4097)
    except FileNotFoundError:
        data = ctx.inventory()
        if data is None or ctx.hostname() in _masters(data):
            return []
        return [
            data["hosts"][master].get("tailnet_name") or master
            for master in ordered_masters(data, ctx.hostname())
        ]

    targets = [line.strip().lower() for line in contents.splitlines() if line.strip()]
    if len(contents) > 4096 or not targets or any(not MAGICDNS_LABEL.fullmatch(target) for target in targets):
        ctx.log("invalid package-masters file; no report sent")
        return []
    if ctx.hostname() in targets:
        return []
    return list(dict.fromkeys(targets))


def send(ctx: Ctx) -> None:
    targets = package_targets(ctx)
    if not targets:
        return
    tailscale = ctx.tailscale()
    plan = _plan_command(ctx)
    if tailscale is None or plan is None:
        return
    rc, out, err = ctx.run(plan + ["report", "--json"], PLAN_TIMEOUT)
    if rc != 0:
        ctx.log("package-plan report failed (rc %d): %s" % (rc, err.strip()[:120]))
        return
    try:
        raw = json.loads(out)
        if not isinstance(raw, dict) or "installed" in raw:
            raise ValueError("not a plain report")
        report = schema._package_report(raw)  # noqa: SLF001 - same validator as package_rollout
    except (ValueError, schema._Invalid) as exc:  # noqa: SLF001
        ctx.log("report refused locally: %s" % str(exc)[:120])
        return
    digest = hashlib.sha256(
        json.dumps(report, sort_keys=True).encode("utf-8")
    ).hexdigest()
    state = ctx.home / ".local" / "state" / "package-report"
    state.mkdir(parents=True, exist_ok=True)
    marker = state / "last-sent.sha256"
    try:
        if marker.read_text(encoding="utf-8").strip() == digest:
            return
    except OSError:
        pass
    staging = Path(tempfile.mkdtemp(prefix="send-", dir=str(state)))
    try:
        path = staging / (report["hostname"] + SUFFIX)
        path.write_text(json.dumps(report, sort_keys=True) + "\n", encoding="utf-8")
        for target in targets:
            rc, _, err = ctx.run(
                [tailscale, "file", "cp", str(path), "%s:" % target], CALL_TIMEOUT
            )
            if rc == 0:
                tmp = marker.with_suffix(".tmp")
                tmp.write_text(digest + "\n", encoding="utf-8")
                os.replace(str(tmp), str(marker))
                return
            ctx.log(
                "send to master %s failed (rc %d): %s" % (target, rc, err.strip()[:120])
            )
        ctx.log("no master reachable, retried on the next run")
    finally:
        shutil.rmtree(str(staging), ignore_errors=True)


# --------------------------------------------------------------------- receive


def _unique_target(directory: Path, name: str) -> Path:
    stem, dot, ext = name.rpartition(".")
    base, suffix = (stem, "." + ext) if dot and stem else (name, "")
    candidate, n = directory / name, 1
    while candidate.exists() or candidate.is_symlink():
        n += 1
        candidate = directory / ("%s-%d%s" % (base, n, suffix))
    return candidate


def _open_regular(path: Path) -> int:
    """Read-only fd of a regular file; a symlink (or anything else) is refused (O_NOFOLLOW)."""
    fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError("not a regular file")
    return fd


def _move_to_downloads(ctx: Ctx, src: Path) -> None:
    downloads = ctx.home / "Downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    for _ in range(100):
        dest = _unique_target(downloads, src.name)
        try:
            with os.fdopen(_open_regular(src), "rb") as fin, open(
                str(dest), "xb"
            ) as fout:  # "x": never overwrite
                shutil.copyfileobj(fin, fout)
        except FileExistsError:
            continue
        except BaseException:
            # partial copy: remove it, keep src in staging for the next run
            try:
                dest.unlink()
            except OSError:
                pass
            raise
        src.unlink()
        ctx.log("moved received file to Downloads: %s" % dest.name)
        return
    ctx.log("could not place %s in Downloads, left in staging" % src.name)


def _accept_report(ctx: Ctx, src: Path, dest_dir: Path) -> None:
    stem = src.name[: -len(SUFFIX)]
    try:
        if src.stat().st_size > MAX_REPORT_BYTES:
            raise ValueError("larger than %d bytes" % MAX_REPORT_BYTES)
        with os.fdopen(_open_regular(src), "rb") as fin:
            raw = json.loads(fin.read(MAX_REPORT_BYTES + 1).decode("utf-8"))
        if not isinstance(raw, dict) or "installed" in raw:
            raise ValueError("not a plain report")
        report = schema._package_report(raw)  # noqa: SLF001
        if report["hostname"].casefold() != stem.casefold():
            raise ValueError("hostname does not match the file name")
    except (OSError, ValueError, schema._Invalid) as exc:  # noqa: SLF001
        ctx.log("invalid report %s: %s" % (src.name[:80], str(exc)[:120]))
        _move_to_downloads(ctx, src)
        return
    dest_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(str(dest_dir), 0o700)
    fd, tmp = tempfile.mkstemp(prefix=".incoming-", dir=str(dest_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fout:
            fout.write(json.dumps(report, sort_keys=True) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, str(dest_dir / (stem.lower() + ".json")))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    src.unlink()
    ctx.log("stored report of %s" % report["hostname"])


def receive(ctx: Ctx) -> None:
    data = ctx.inventory()
    if data is None or ctx.hostname() not in _masters(data):
        return
    tailscale = ctx.tailscale()
    if tailscale is None:
        return
    staging = ctx.home / ".local" / "state" / "fleet" / "taildrop-staging"
    staging.mkdir(parents=True, exist_ok=True)
    os.chmod(str(staging), 0o700)
    rc, _, err = ctx.run(
        [tailscale, "file", "get", "--conflict=rename", str(staging)], CALL_TIMEOUT
    )
    if rc != 0:
        ctx.log("tailscale file get failed (rc %d): %s" % (rc, err.strip()[:120]))
    dest_dir = ctx.home / ".local" / "state" / "fleet" / "packages" / "taildrop"
    for src in sorted(staging.iterdir()):
        try:
            if src.name.endswith(".partial") or not src.is_file() or src.is_symlink():
                continue
            if src.name.endswith(SUFFIX) and STEM.fullmatch(src.name[: -len(SUFFIX)]):
                _accept_report(ctx, src, dest_dir)
            else:
                _move_to_downloads(ctx, src)
        except Exception as exc:  # noqa: BLE001 (one bad file must not stop the others)
            ctx.log("%s: %s: %s" % (src.name[:80], type(exc).__name__, str(exc)[:120]))


def main(
    argv: Sequence[str], env: Optional[Dict[str, str]] = None, err: Any = None
) -> int:
    """Always 0. ``--if-master`` is accepted for symmetry with pin-keys (receive is master-only anyway)."""
    err = err or sys.stderr
    try:
        ctx = Ctx(dict(os.environ) if env is None else env, err)
        verbs = [a for a in argv if not a.startswith("-")]
        if verbs == ["send"]:
            send(ctx)
        elif verbs == ["receive"]:
            receive(ctx)
        else:
            err.write("usage: package_taildrop.py send|receive\n")
    except BaseException as exc:  # noqa: BLE001 (hook: log, never abort chezmoi)
        try:
            err.write(
                "package-taildrop: %s: %s\n" % (type(exc).__name__, str(exc)[:120])
            )
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
