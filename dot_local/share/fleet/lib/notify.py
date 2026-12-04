#!/usr/bin/env python3
"""Telegram notifications with a durable queue.

A ``Notifier`` fans a message out to its channels (today the single ``TelegramChannel``;
the list stays so another backend can be added without touching the callers). Each
channel owns its queue (``telegram-queue/``). The Telegram bot token lives only in the
request URL, built at send time: never queued, logged or put in an error.

Six event types (spec section 12): run summary (prio 2, or 4 when something
failed), stale host > 30 d (4), reboot not back (5), command refused by an agent
(5), pull-mode autonomous update (2), 14-day reminder (3). Priority 5 is sent as
``[URGENT]``, priority <= 2 silently.

Messages are masked, bodies are at most 20 lines and never carry a raw log_tail. A
message that cannot be delivered is queued (0600) and resent, in order, on the next
successful contact; a permanent failure for THAT message moves it to ``*.bad`` so it
never blocks the ones behind it.

Stdlib only, Python 3.9 compatible. The HTTP sender is injectable (tests never
touch a network).
"""

import contextlib
import http.client
import json
import os
import re
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

try:
    import fcntl
except ImportError:  # pragma: no cover (non-POSIX: in-process lock only)
    fcntl = None  # type: ignore

import report
import schema
import state as fstate

# Alert categories shared with agent-alert (Telegram forum topics); fleet messages use "fleet".
CATEGORIES = ("fleet", "agents", "chezmoi", "media")
MAX_BODY_LINES = 20
REMINDER_DAYS = 14
BAD = ("failed", "unreachable", "timeout")


def message(title: str, priority: int, tags: List[str], body: str) -> Dict[str, Any]:
    # Free-text fields are masked individually by the builders; the strong-pattern pass here
    # skips key=value so a host named "secret-nas" keeps its "failed" status.
    lines = schema.mask_secrets(body, keyval=False).splitlines()[:MAX_BODY_LINES]
    return {
        "title": schema.clean_text(title, 200), "priority": int(priority),
        "tags": list(tags), "body": "\n".join(lines),
    }


def _line(e: Dict[str, Any]) -> str:
    reason = schema.clean_text(e.get("reason") or "", 80)
    return "%s: %s%s" % (e["host"], e["status"], (" (%s)" % reason) if reason else "")


def _capped(lines: List[str]) -> str:
    if len(lines) > MAX_BODY_LINES:
        extra = len(lines) - (MAX_BODY_LINES - 1)
        lines = lines[: MAX_BODY_LINES - 1] + ["... +%d more" % extra]
    return "\n".join(lines)


def summary_message(master: str, entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    statuses = [e["status"] for e in entries]
    failed = any(s in BAD for s in statuses)
    degraded = "degraded" in statuses
    tags: List[str] = []
    if failed:
        tags.append("failed")
    if degraded:
        tags.append("degraded")
    if not tags:
        tags = ["ok"]
    prio = 4 if (failed or degraded) else 2
    interesting = [e for e in entries if e["status"] not in report.OK_STATUSES]
    ordered = interesting + [e for e in entries if e["status"] in report.OK_STATUSES]
    return message("fleet %s : %s" % (master, report.summary_line(entries)), prio, tags,
                   _capped([_line(e) for e in ordered]))


def stale_message(master: str, stale: Sequence[Tuple[str, str, int]]) -> Dict[str, Any]:
    lines = ["%s: no update for %d days (last %s)" % (h, age, when) for h, when, age in stale]
    return message("fleet %s : %d host(s) > 30 days without update" % (master, len(stale)),
                   4, ["degraded"], _capped(lines))


def not_back_message(master: str, host: str) -> Dict[str, Any]:
    return message("fleet %s : %s did not come back after reboot" % (master, host), 5,
                   ["reboot"], "%s: rebooted but not answering" % host)


def refused_message(master: str, host: str) -> Dict[str, Any]:
    return message("fleet %s : command refused by %s" % (master, host), 5, ["refused"],
                   "%s: the agent refused the call" % host)


def pull_message(master: str, host: str, detail: str) -> Dict[str, Any]:
    return message("fleet %s : autonomous update on %s" % (master, host), 2, ["pull"],
                   "%s: %s" % (host, schema.clean_text(detail, 160)))


def reminder_message(master: str, days: int) -> Dict[str, Any]:
    return message("fleet %s : no fleet up for %d days" % (master, days), 3, ["reminder"],
                   "Run `fleet up` (last run %d days ago or never)." % days)


# ------------------------------------------------------------------ transport


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: the token-bearing URL must never be re-sent elsewhere."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


OP_OUTPUT_CAP = 4096
BATCH_OUTPUT_CAP = 64 * 1024
# One secret-read call lasts at most 20 s (Connect) + 15 s (op) = 35 s: 40 s leaves a margin.
SECRET_TIMEOUT = 40

# Run-scoped, in-memory only (never on disk, never in state/): reference -> value, or None
# when the reference could not be read. Filled by prefetch_secrets, emptied by clear_secret_cache.
_SECRET_CACHE: Dict[str, Optional[str]] = {}
_SECRET_CACHE_LOCK = threading.Lock()


def clear_secret_cache() -> None:
    with _SECRET_CACHE_LOCK:
        _SECRET_CACHE.clear()


def _secret_read_cmd(env: Dict[str, str]) -> Optional[List[str]]:
    """The secret-read command prefix, or None when the FLEET_OP test double is in charge."""
    if env.get("FLEET_SECRET_READ"):
        return [env["FLEET_SECRET_READ"]]
    if env.get("FLEET_OP"):
        return None
    home = env.get("HOME") or os.path.expanduser("~")
    local = os.path.join(home, ".local", "bin", "secret-read")
    if os.path.isfile(local) and os.access(local, os.X_OK):
        return [local]
    return ["secret-read"]


_REF_RE = re.compile(r"op://[^\s\x00-\x1f\x7f]+")


def valid_ref(ref: Any) -> bool:
    """Only a plain ``op://`` reference: no whitespace/control char (batch stdin injection), no leading ``-``."""
    return isinstance(ref, str) and _REF_RE.fullmatch(ref) is not None


def _run_capped(
    cmd: List[str], cap: int, stdin_data: Optional[bytes] = None
) -> Tuple[bytes, int, bool]:
    """(stdout up to ``cap`` bytes, exit code, output reached the cap). stderr is discarded."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL if stdin_data is None else subprocess.PIPE,
    )
    watchdog = threading.Timer(SECRET_TIMEOUT, proc.kill)
    watchdog.start()
    try:
        if stdin_data is not None and proc.stdin:
            try:
                proc.stdin.write(stdin_data)
            except OSError:
                pass
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        data = proc.stdout.read(cap) if proc.stdout else b""
        capped = len(data) >= cap
        if capped:
            proc.kill()
        rc = proc.wait()
    finally:
        watchdog.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        if proc.stdout:
            proc.stdout.close()
    return data, rc, capped


def default_op_runner(args: List[str], env: Optional[Dict[str, str]] = None) -> str:
    """Read one secret through ``secret-read`` (``FLEET_OP`` keeps the ``op read`` test double).

    Served from the run's prefetch cache first. stdout is read at most OP_OUTPUT_CAP bytes,
    stderr is discarded; the error message never carries a reference or a value.
    """
    env = os.environ if env is None else env
    ref = args[2] if len(args) > 2 else ""
    with _SECRET_CACHE_LOCK:
        cached = ref in _SECRET_CACHE
        value = _SECRET_CACHE.get(ref)
    if cached:
        if value is None:
            raise OSError("secret read failed")
        return value
    if not valid_ref(ref):
        raise OSError("secret read failed")
    prefix = _secret_read_cmd(env)
    cmd = (prefix + args[2:3]) if prefix is not None else [env["FLEET_OP"]] + args[1:]
    data, rc, capped = _run_capped(cmd, OP_OUTPUT_CAP)
    if rc != 0 and not capped:
        raise OSError("secret read failed")
    return data.decode("utf-8", "replace")


def _parse_batch(raw: bytes, refs: List[str]) -> Dict[str, Optional[str]]:
    """Per-reference values of a ``secret-read --batch`` answer; every reference is in the result."""
    result: Dict[str, Optional[str]] = {ref: None for ref in refs}
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return result
    if not isinstance(doc, dict):
        return result
    for ref in refs:
        entry = doc.get(ref)
        if (
            isinstance(entry, dict)
            and entry.get("ok") is True
            and isinstance(entry.get("value"), str)
        ):
            result[ref] = entry["value"]
    return result


def prefetch_secrets(refs: Sequence[str], env: Optional[Dict[str, str]] = None) -> None:
    """One ``secret-read --batch`` call for the whole run (references on stdin, never argv).

    Fills the in-memory cache per reference: a missing one fails only its consumer. Any global
    failure (exit 2/3, bad JSON, timeout, oversize) marks every reference failed: no retry, no
    single read afterwards. With the ``FLEET_OP`` test double there is no batch.
    """
    env = os.environ if env is None else env
    candidates = list(dict.fromkeys(r for r in refs if isinstance(r, str) and r))
    prefix = _secret_read_cmd(env)
    if not candidates or prefix is None:
        return
    values: Dict[str, Optional[str]] = {ref: None for ref in candidates}
    unique = [r for r in candidates if valid_ref(r)]
    try:
        if not unique:
            raise OSError("no valid reference")
        raw, rc, capped = _run_capped(
            prefix + ["--batch"],
            BATCH_OUTPUT_CAP,
            ("\n".join(unique) + "\n").encode("utf-8"),
        )
        if rc in (0, 4) and not capped:
            values.update(_parse_batch(raw, unique))
    except OSError:
        pass
    with _SECRET_CACHE_LOCK:
        _SECRET_CACHE.update(values)


def valid_message(msg: Any) -> bool:
    if not isinstance(msg, dict):
        return False
    if not isinstance(msg.get("title"), str) or not isinstance(msg.get("body"), str):
        return False
    try:
        int(msg.get("priority", 3))
    except (TypeError, ValueError, OverflowError):
        return False
    tags = msg.get("tags", [])
    return isinstance(tags, list) and all(isinstance(t, str) for t in tags)


class _QueueChannel:
    """Durable per-channel queue: ordered resend, flock across processes, one file per message.

    Subclasses provide ``_deliver(msg) -> 'ok' | 'retry' | 'bad'`` and may override ``_cooling()``
    (True while the backend asked us to wait: nothing is sent, messages are only queued).
    """

    def __init__(self, queue_dir: Path, clock: Callable[[], datetime]) -> None:
        self.queue_dir = Path(queue_dir)
        self.clock = clock
        self._lock = threading.Lock()
        self._counter = 0

    def pending(self) -> List[Path]:
        if not self.queue_dir.is_dir():
            return []
        return sorted(p for p in self.queue_dir.iterdir() if p.suffix == ".json")

    def _deliver(self, msg: Dict[str, Any]) -> str:  # pragma: no cover (abstract)
        raise NotImplementedError

    def _cooling(self) -> bool:
        return False

    def _enqueue(self, msg: Dict[str, Any], suffix: str = ".json") -> None:
        self._counter += 1
        stamp = self.clock().strftime("%Y%m%dT%H%M%S%f")
        record = dict(msg)
        record["created"] = fstate.iso(self.clock())
        record["title"] = schema.mask_secrets(str(record["title"]))
        record["body"] = schema.mask_secrets(str(record["body"]), keyval=False)
        fstate.make_private_dir(self.queue_dir)
        fstate.write_private(self.queue_dir / ("%s-%06d%s" % (stamp, self._counter, suffix)),
                             json.dumps(record, sort_keys=True) + "\n")

    def _quarantine(self, path: Path) -> None:
        try:
            os.replace(str(path), str(path) + ".bad")
        except OSError:
            pass

    def flush(self) -> int:
        """Resend queued messages in order; stop at the first transient failure. Returns sent count."""
        with self._lock, self._queue_lock():
            return self._flush_locked(0)

    @contextlib.contextmanager
    def _queue_lock(self) -> Iterator[None]:
        """Cross-process exclusion (flock) so two fleet processes never resend the same message."""
        if fcntl is None:
            yield
            return
        fstate.make_private_dir(self.queue_dir)
        fd = os.open(str(self.queue_dir / ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)   # closing releases the lock

    def _flush_locked(self, sent: int) -> int:
        for path in self.pending():
            try:
                msg = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, RecursionError):
                msg = None
            if not valid_message(msg):
                self._quarantine(path)
                continue
            if self._cooling():
                break
            verdict = self._deliver(msg)
            if verdict == "retry":
                break
            if verdict == "ok":
                sent += 1
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()
            else:
                self._quarantine(path)
        return sent

    def send(self, msg: Dict[str, Any]) -> bool:
        """Deliver now (after the backlog) or queue. True if delivered immediately."""
        with self._lock, self._queue_lock():
            self._flush_locked(0)
            if self.pending() or self._cooling():
                self._enqueue(msg)
                return False
            verdict = self._deliver(msg)
            if verdict == "ok":
                return True
            self._enqueue(msg, ".json" if verdict == "retry" else ".json.bad")
            return False


class TelegramError(Exception):
    """A Telegram API failure reduced to what the queue needs; never carries the request URL."""

    def __init__(self, code: int, description: str = "", retry_after: Optional[int] = None) -> None:
        super().__init__("telegram error %d" % code)
        self.code = code
        self.description = description
        self.retry_after = retry_after


_TG_OPENER = urllib.request.build_opener(_NoRedirect)


def telegram_sender(url: str, form: Dict[str, str]) -> Dict[str, Any]:
    """POST ``form`` to ``url`` (which holds the bot token); returns the parsed JSON reply.

    Any failure is re-raised as TelegramError WITHOUT chaining the urllib exception, whose
    ``url`` / ``filename`` / traceback would expose the token. Code 0 = network error.
    """
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode("utf-8"), method="POST")
    failure: Optional[TelegramError] = None
    raw = b""
    try:
        with _TG_OPENER.open(req, timeout=10) as resp:  # noqa: S310 (fixed https host, no redirects)
            raw = resp.read(65536)
    except urllib.error.HTTPError as exc:
        code, desc, retry = int(exc.code), "", None
        try:
            body = json.loads(exc.read(65536).decode("utf-8", "replace"))
            desc = str(body.get("description") or "")[:200]
            retry = (body.get("parameters") or {}).get("retry_after")
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        failure = TelegramError(code, desc, retry if isinstance(retry, int) else None)
    except (OSError, ValueError, http.client.HTTPException):
        failure = TelegramError(0, "network")
    # Raised outside every ``except`` so __context__ / __cause__ stay None: the urllib
    # exception (its .url holds the token) is never reachable from the error we raise.
    if failure is not None:
        raise failure
    data: Any = None
    parsed_ok = True
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        parsed_ok = False
    if not parsed_ok:
        raise TelegramError(0, "unreadable reply")
    return data if isinstance(data, dict) else {"ok": False, "error_code": 0}


class TelegramChannel(_QueueChannel):
    """Telegram sendMessage with its own queue (``telegram-queue/``).

    The URL (it contains the token) is built at send time only: it is never stored in the queue,
    in an attribute, in a repr, or in an error. Failures are told apart: network, 5xx, 401, 403,
    404 and 408 keep the message queued; 429 also pauses sending until ``retry_after`` (marker file
    ``.retry-after``); 400 "thread not found" is resent once without the topic; other 4xx are
    permanent for that message (``*.bad``).
    """

    RETRY_AFTER_MAX = 3600
    TEXT_MAX = 3900

    def __init__(
        self, token: str, chat_id: str, thread_id: Optional[str], queue_dir: Path,
        sender: Optional[Callable[[str, Dict[str, str]], Dict[str, Any]]] = None,
        clock: Callable[[], datetime] = fstate.utcnow,
    ) -> None:
        super().__init__(queue_dir, clock)
        self._token = token   # secret: never log, repr or put in an error
        self._chat_id = chat_id
        self._thread_id = thread_id or ""
        self.sender = sender or telegram_sender
        self.last_error: Optional[str] = None

    def __repr__(self) -> str:
        return "TelegramChannel(queue=%s)" % self.queue_dir.name

    def _marker(self) -> Path:
        return self.queue_dir / ".retry-after"

    def _cooling(self) -> bool:
        try:
            until = int(self._marker().read_text().strip())
        except (OSError, ValueError):
            return False
        return self.clock().timestamp() < until

    def _start_cooling(self, retry_after: Any) -> None:
        try:
            wait = int(retry_after)
        except (TypeError, ValueError):
            wait = 30
        wait = max(1, min(wait, self.RETRY_AFTER_MAX))
        fstate.write_private(self._marker(), "%d\n" % (int(self.clock().timestamp()) + wait))

    def _form(self, msg: Dict[str, Any], with_thread: bool, prefix: str = "") -> Dict[str, str]:
        prio = int(msg.get("priority", 3))
        text = (("[URGENT] " if prio >= 5 else "") + str(msg["title"]) + "\n" + str(msg["body"]))
        form = {
            "chat_id": self._chat_id,
            "text": (prefix + text)[: self.TEXT_MAX],
            "disable_web_page_preview": "true",
        }
        if with_thread and self._thread_id:
            form["message_thread_id"] = self._thread_id
        if prio <= 2:
            form["disable_notification"] = "true"
        return form

    def _post(self, form: Dict[str, str]) -> Tuple[str, str]:
        """(verdict, description) for one request; verdict 'ok' | 'retry' | 'bad' | 'thread'."""
        url = "https://api.telegram.org/bot%s/sendMessage" % self._token   # built here, never kept
        code, desc, retry = 0, "", None
        try:
            reply = self.sender(url, form)
        except TelegramError as exc:
            code, desc, retry = exc.code, exc.description, exc.retry_after
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            try:
                body = json.loads(exc.read(65536).decode("utf-8", "replace"))
                desc = str(body.get("description") or "")
                retry = (body.get("parameters") or {}).get("retry_after")
            except (OSError, ValueError, AttributeError, TypeError):
                pass
        except Exception as exc:   # noqa: BLE001 (any failure: queue it; keep the class name only)
            self.last_error = type(exc).__name__
            return "retry", ""
        else:
            if isinstance(reply, dict) and reply.get("ok") is True:
                self.last_error = None
                return "ok", ""
            reply = reply if isinstance(reply, dict) else {}
            code = int(reply.get("error_code") or 0)
            desc = str(reply.get("description") or "")
            retry = (reply.get("parameters") or {}).get("retry_after")
        self.last_error = "http %d" % code
        if code == 429:
            self._start_cooling(retry)
            return "retry", desc
        if code == 400:
            return ("thread" if "thread" in desc.lower() else "bad"), desc
        if code in (0, 401, 403, 404, 408) or code >= 500:
            return "retry", desc
        return "bad", desc

    def _deliver(self, msg: Dict[str, Any]) -> str:
        verdict, _ = self._post(self._form(msg, True))
        if verdict == "thread" and self._thread_id:
            verdict, _ = self._post(self._form(msg, False, "[sujet fleet introuvable] "))
        if verdict == "ok":
            return "ok"
        return "retry" if verdict == "retry" else "bad"


class Notifier:
    """Fan-out over channels: ``Notifier([TelegramChannel(...)])``."""

    def __init__(self, channels: Sequence[Any]) -> None:
        if not isinstance(channels, (list, tuple)):
            raise TypeError("Notifier takes a list of channels")
        self.channels: List[Any] = list(channels)
        self.errors: List[str] = []      # last ERRORS_MAX exception class names, never messages

    ERRORS_MAX = 50

    def _note(self, exc: BaseException) -> None:
        self.errors.append(type(exc).__name__)
        del self.errors[:-self.ERRORS_MAX]

    def pending(self) -> List[Path]:
        out: List[Path] = []
        for channel in self.channels:
            out.extend(channel.pending())
        return out

    def send(self, msg: Dict[str, Any]) -> bool:
        """Deliver to every channel (one failing never blocks another); True only if all delivered."""
        delivered = True
        for channel in self.channels:
            try:
                delivered = bool(channel.send(msg)) and delivered
            except Exception as exc:   # noqa: BLE001 (contained; only the class name is kept)
                self._note(exc)
                delivered = False
        return delivered

    def flush(self) -> int:
        sent = 0
        for channel in self.channels:
            try:
                sent += int(channel.flush())
            except Exception as exc:   # noqa: BLE001
                self._note(exc)
        return sent


_TG_TOKEN_RE = re.compile(r"[0-9]{6,}:[A-Za-z0-9_-]{30,}")
_TG_CHAT_RE = re.compile(r"-100[0-9]{5,}")
_TG_THREAD_RE = re.compile(r"[0-9]{1,10}")


def resolve_telegram(
    cfg: Optional[Dict[str, Any]], env: Dict[str, str],
    runner: Optional[Callable[[List[str]], str]],
) -> Tuple[Optional[Dict[str, str]], str]:
    """(settings, '') or (None, reason). Reasons never contain a value.

    FLEET_TELEGRAM_TOKEN / _CHAT_ID / _THREAD_ID win; otherwise ``op read`` of the three
    references from fleet.yml (``token_ref``, ``chat_ref``, optional ``thread_ref``).
    """
    cfg = cfg or {}

    def get(env_key: str, ref_key: str) -> str:
        if env.get(env_key):
            return env[env_key].strip()
        ref = cfg.get(ref_key)
        if not ref or runner is None:
            return ""
        try:
            return runner(["op", "read", ref]).strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    token = get("FLEET_TELEGRAM_TOKEN", "token_ref")
    chat = get("FLEET_TELEGRAM_CHAT_ID", "chat_ref")
    thread = get("FLEET_TELEGRAM_THREAD_ID", "thread_ref")
    if not token:
        return None, "telegram token unavailable"
    if not _TG_TOKEN_RE.fullmatch(token):
        return None, "telegram token has an invalid format"
    if not chat:
        return None, "telegram chat id unavailable"
    if not _TG_CHAT_RE.fullmatch(chat):
        return None, "telegram chat id must be a supergroup id (-100...)"
    if thread and not _TG_THREAD_RE.fullmatch(thread):
        return None, "telegram thread id must be 1-10 digits"
    return {"token": token, "chat_id": chat, "thread_id": thread}, ""


def reminder_check(
    st: "fstate.State", notifier: Notifier, now: Optional[datetime] = None, days: int = REMINDER_DAYS,
) -> bool:
    """Reads merged history only; opens no connection to any fleet host."""
    moment = now or datetime.now(timezone.utc)
    last = st.last_run_started()
    age = (moment - last).days if last else None
    if age is not None and age < days:
        return False
    notifier.send(reminder_message(st.master, age if age is not None else days))
    return True
