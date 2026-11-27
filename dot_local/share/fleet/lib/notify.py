#!/usr/bin/env python3
"""ntfy and Telegram notifications with durable per-channel queues.

A ``Notifier`` fans a message out to its channels (``NtfyChannel``, ``TelegramChannel``);
each channel owns its queue (``ntfy-queue/``, ``telegram-queue/``). The Telegram bot token
lives only in the request URL, built at send time: never queued, logged or put in an error.

ntfy details follow.

Six event types (spec section 12): run summary (prio 2, or 4 when something
failed), stale host > 30 d (4), reboot not back (5), command refused by an agent
(5), pull-mode autonomous update (2), 14-day reminder (3).

The ntfy token is resolved at run time (env FLEET_NTFY_TOKEN, else 1Password
``op read <ref>``); it is only ever put in the Authorization header, never in the
queue, a report or a log. Messages are masked, bodies are at most 20 lines and
never carry a raw log_tail. A message that cannot be delivered is queued under
``ntfy-queue/`` (0600) and resent, in order, on the next successful contact.
Delivery failures are told apart: network errors, 5xx, 401/403/408/429 are
transient (the queue waits); any other HTTP 4xx (400/413/422...) is permanent for
THAT message, which is moved to ``*.bad`` so it never blocks the ones behind it.
A token is only ever sent over https (or to a loopback host).

Stdlib only, Python 3.9 compatible. The HTTP sender is injectable (tests never
touch a network).
"""

import base64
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
TRANSIENT_HTTP = (401, 403, 408, 429)
LOOPBACK = ("localhost", "127.0.0.1", "::1")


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


def encode_header(value: str) -> str:
    """HTTP headers are latin-1; anything else goes RFC 2047 (ntfy decodes it)."""
    try:
        value.encode("latin-1")
        return value
    except UnicodeEncodeError:
        return "=?UTF-8?B?%s?=" % base64.b64encode(value.encode("utf-8")).decode("ascii")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: the Authorization header must not leave the configured URL."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def http_sender(url: str, topic: str, headers: Dict[str, str], body: str) -> None:
    req = urllib.request.Request(
        url.rstrip("/") + "/" + topic, data=body.encode("utf-8"),
        headers={k: encode_header(v) for k, v in headers.items()}, method="POST")
    with _OPENER.open(req, timeout=10) as resp:  # noqa: S310 (URL from fleet.yml, no redirects)
        resp.read(1024)


OP_OUTPUT_CAP = 4096


def default_op_runner(args: List[str], env: Optional[Dict[str, str]] = None) -> str:
    """Run ``op read``; stdout is read at most OP_OUTPUT_CAP bytes, stderr is discarded."""
    cmd = [(env if env is not None else os.environ).get("FLEET_OP", "op")] + args[1:]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL)
    watchdog = threading.Timer(20, proc.kill)
    watchdog.start()
    try:
        data = proc.stdout.read(OP_OUTPUT_CAP) if proc.stdout else b""
        capped = len(data) >= OP_OUTPUT_CAP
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
    if rc != 0 and not capped:
        raise OSError("op read failed")
    return data.decode("utf-8", "replace")


def resolve_token(
    token_ref: Optional[str], env: Dict[str, str],
    runner: Optional[Callable[[List[str]], str]],
) -> Optional[str]:
    if env.get("FLEET_NTFY_TOKEN"):
        return env["FLEET_NTFY_TOKEN"]
    if not token_ref or runner is None:
        return None
    try:
        value = runner(["op", "read", token_ref]).strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return value or None


def check_url(url: str, token: Optional[str]) -> None:
    """ValueError unless the ntfy URL is http(s), and https whenever a token would travel on it."""
    parts = urllib.parse.urlsplit(url or "")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("ntfy url must be an http(s) URL")
    if token and parts.scheme != "https" and parts.hostname.lower() not in LOOPBACK:
        raise ValueError("ntfy url must be https when a token is used")


def classify_failure(exc: BaseException) -> str:
    """'bad' (permanent for this message) or 'retry' (try again later)."""
    if isinstance(exc, urllib.error.HTTPError):
        if 300 <= exc.code < 400:     # redirects are refused: a misconfigured URL never heals
            return "bad"
        if 400 <= exc.code < 500 and exc.code not in TRANSIENT_HTTP:
            return "bad"
        return "retry"
    if isinstance(exc, (ValueError, http.client.InvalidURL)):   # invalid header value or URL
        return "bad"
    return "retry"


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


class NtfyChannel(_QueueChannel):
    def __init__(
        self, url: str, topic: str, token: Optional[str], queue_dir: Path,
        sender: Optional[Callable[[str, str, Dict[str, str], str], None]] = None,
        clock: Callable[[], datetime] = fstate.utcnow,
    ) -> None:
        check_url(url, token)
        super().__init__(queue_dir, clock)
        self.url, self.topic, self.token = url, topic, token
        self.sender = sender or http_sender

    def _headers(self, msg: Dict[str, Any]) -> Dict[str, str]:
        headers = {
            "Title": str(msg["title"]), "Priority": str(int(msg.get("priority", 3))),
            "Tags": ",".join(msg.get("tags") or []),
        }
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        return headers

    def _deliver(self, msg: Dict[str, Any]) -> str:
        """'ok', 'retry' (transient) or 'bad' (permanent for this message)."""
        try:
            self.sender(self.url, self.topic, self._headers(msg), msg["body"])
        except (OSError, ValueError, http.client.HTTPException) as exc:
            return classify_failure(exc)
        return "ok"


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
    """Fan-out over channels. ``Notifier(channels)`` or, kept for compatibility until sprint 3,
    the historical ntfy-only ``Notifier(url, topic, token, queue_dir, sender, clock)``."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        if len(args) == 1 and not kwargs and isinstance(args[0], (list, tuple)):
            self.channels: List[Any] = list(args[0])
            self._legacy = False
        else:
            self.channels = [NtfyChannel(*args, **kwargs)]
            self._legacy = True
        self.errors: List[str] = []      # last ERRORS_MAX exception class names, never messages

    # Legacy attribute access (``notifier.token``, ``notifier.sender = ...``) hits the first channel.
    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name in ("channels", "errors") or not self.channels:
            raise AttributeError(name)
        return getattr(self.channels[0], name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("sender", "clock") and self.__dict__.get("_legacy") and self.__dict__.get("channels"):
            for channel in self.channels:
                setattr(channel, name, value)
            return
        object.__setattr__(self, name, value)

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
