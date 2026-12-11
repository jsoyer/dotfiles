#!/usr/bin/env python3
"""Agent-output schema, secret masking, state files, reports, Telegram queue, reminder.

Nothing here talks to a network, a real home directory or 1Password: state lives
in a tmp dir and the Telegram sender is a fake (or a local http.server on 127.0.0.1).
"""

import json
import os
import re
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "dot_local/share/fleet/lib"
sys.path.insert(0, str(LIB))

import inventory as inv  # noqa: E402
import notify  # noqa: E402
import report  # noqa: E402
import schema  # noqa: E402
import state as fstate  # noqa: E402

NOW = datetime(2026, 10, 30, 21, 0, 0, tzinfo=timezone.utc)
SECRET_GREP = re.compile(r"BEGIN [A-Z ]*PRIVATE KEY|tk_[A-Za-z0-9]{20,}|eyJ[A-Za-z0-9_-]{20,}\.")
FAKE_TOKEN = "tk_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"
FAKE_JWT = "eyJ" + "hbGciOiJIUzI1NiJ9" + "xx.payloadpayloadpayload.sigsigsig"
PEM_BEGIN = "-----BEGIN OPENSSH " + "PRIVATE KEY-----"  # split: keeps scanners quiet
PEM_END = "-----END OPENSSH " + "PRIVATE KEY-----"
PEM_TRUNC = PEM_BEGIN + "\nb3BlbnNzaC1rZXktdjEAAAAA\nAAAAB3NzaC1lZDI1NTE5"
# Built at runtime so no token-shaped literal lives in the repo (INVARIANTS: op:// refs only).
TG_TOKEN = "123456789" + ":" + "AAH" + "x" * 32
TG_CHAT = "-1001234567890"
OK = {"ok": True}


def tg_http_error(code, description="", retry_after=None):
    """A urllib HTTPError carrying a Telegram JSON body (as the real API sends it)."""
    import io
    import urllib.error
    body = {"ok": False, "error_code": code, "description": description}
    if retry_after is not None:
        body["parameters"] = {"retry_after": retry_after}
    return urllib.error.HTTPError(
        "https://api.telegram.org/bot%s/sendMessage" % TG_TOKEN, code, "x", {},
        io.BytesIO(json.dumps(body).encode()))


def tg_notifier(qdir, sender):
    """A one-channel Telegram notifier; ``sender(url, form)`` fakes the HTTPS call."""
    return notify.Notifier([notify.TelegramChannel(TG_TOKEN, TG_CHAT, None, qdir, sender=sender)])


def tg_title(form):
    return form["text"].split("\n", 1)[0].replace("[URGENT] ", "", 1)


def tg_body(form):
    return form["text"].split("\n", 1)[1]


def agent(**over):
    base = {
        "schema": 1, "host": "alpha", "verb": "update", "status": "updated",
        "reason": None, "packages": 3, "changes": [{"name": "openssl", "from": "1", "to": "2"}],
        "reboot_required": False, "job": None, "started": "2026-10-30T20:00:00Z",
        "ended": "2026-10-30T20:05:00Z", "log_tail": "ok",
    }
    base.update(over)
    return base


def line(obj):
    return json.dumps(obj)


class SchemaTest(unittest.TestCase):
    def test_valid_output_is_accepted_and_host_comes_from_the_master(self):
        ent, why = schema.parse_agent_output(line(agent(host="evil")), "alpha", "update")
        self.assertIsNone(why)
        self.assertEqual(ent["status"], "updated")
        self.assertEqual(ent["host"], "alpha")
        self.assertEqual(ent["packages"], 3)

    def test_history_epoch_is_optional_and_validated(self):
        entry, reason = schema.parse_agent_output(line(agent(verb="report", history_epoch="2")), "alpha", "report")
        self.assertIsNone(reason)
        self.assertEqual(entry["history_epoch"], "2")
        self.assertIn("history_epoch=2", report.render_terminal({"hosts": [entry]}))
        self.assertIn(r"history\_epoch=2", report.render_markdown({"hosts": [entry]}))
        for bad in (2, "0002", "2\n", "token-looking-value"):
            entry, reason = schema.parse_agent_output(line(agent(verb="report", history_epoch=bad)), "alpha", "report")
            self.assertIsNone(entry)
            self.assertIn("history_epoch", reason)

    def test_invalid_fixtures_are_rejected(self):
        bad = [
            "", "not json", "[]", "{}", line(agent(schema=2)), line(agent(status="exploded")),
            # master-only statuses can never be claimed by an agent
            line(agent(status="offline")), line(agent(status="held")),
            line(agent(packages="3")), line(agent(packages=True)),
            line(agent(job="x; rm -rf /")), line(agent(job="$(id)")),
            line(agent(changes="nope")), line(agent(changes=[{"name": 1}])),
            line(agent(reboot_required="yes")),
            line(agent()) + "\n" + line(agent()),
            "x" * 200000,
        ]
        for text in bad:
            ent, why = schema.parse_agent_output(text, "alpha", "update")
            self.assertIsNone(ent, msg=text[:60])
            self.assertTrue(why)

    def test_failed_entry_and_master_entry_shapes(self):
        f = schema.failed_entry("alpha", "update", "invalid agent output", "2026-10-30T21:00:00Z")
        self.assertEqual((f["schema"], f["status"], f["host"]), (1, "failed", "alpha"))
        m = schema.master_entry("alpha", "update", "offline", "peer down", "2026-10-29T10:00:00Z",
                                "2026-10-30T21:00:00Z", "2026-10-30T21:00:00Z")
        self.assertEqual(m["last_seen"], "2026-10-29T10:00:00Z")
        with self.assertRaises(ValueError):
            schema.master_entry("alpha", "update", "updated", "", None, "", "")

    def test_control_characters_and_secrets_are_scrubbed(self):
        ent, _ = schema.parse_agent_output(
            line(agent(log_tail="\x1b[31mred\x1b[0m\n" + FAKE_TOKEN, reason="bad\x07 " + FAKE_JWT)),
            "alpha", "update")
        blob = json.dumps(ent)
        self.assertNotIn("\x1b", blob)
        self.assertNotRegex(blob, SECRET_GREP)

    def test_log_tail_capped_to_20_lines(self):
        ent, _ = schema.parse_agent_output(
            line(agent(log_tail="\n".join("l%d" % i for i in range(60)))), "alpha", "update")
        self.assertLessEqual(len(ent["log_tail"].splitlines()), 20)

    def test_vocabulary_matches_spec(self):
        self.assertEqual(set(schema.AGENT_STATUSES), {
            "started", "running", "updated", "up-to-date", "degraded", "failed", "busy",
            "skipped", "unsupported"})
        self.assertEqual(set(schema.MASTER_STATUSES), {"offline", "unreachable", "timeout", "held"})


class MaskTest(unittest.TestCase):
    def test_patterns(self):
        cases = [
            "https://user:p/ss@w0rd@host.example/path",
            "https://user:pa@ss@host/x",
            PEM_TRUNC,
            PEM_TRUNC + "\n" + PEM_END + "\nafter",
            "Authorization: Bearer " + FAKE_TOKEN,
            "token " + FAKE_TOKEN, FAKE_JWT, "password=hunter2 next",
        ]
        for text in cases:
            out = schema.mask_secrets(text)
            self.assertNotRegex(out, SECRET_GREP, msg=text)
            self.assertNotIn("hunter2", out)
            self.assertNotIn("p/ss", out)
            self.assertNotIn("pa@ss", out)
            self.assertNotIn("b3BlbnNz", out)

    def test_harmless_text_untouched(self):
        self.assertEqual(schema.mask_secrets("openssl 3.0.13 -> 3.0.15 on host"), "openssl 3.0.13 -> 3.0.15 on host")

    def test_text_after_complete_pem_is_kept(self):
        out = schema.mask_secrets(PEM_TRUNC + "\n" + PEM_END + "\nafter")
        self.assertIn("after", out)


class StateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "fleet"
        self.REDACTED-HOST = fstate.State(self.root, "REDACTED-HOST")
        self.REDACTED-HOST = fstate.State(self.root, "REDACTED-HOST")

    def _entry(self, host, status="updated", started="2026-10-30T20:00:00Z"):
        return {"host": host, "status": status, "reason": None, "packages": 1,
                "reboot_required": False, "last_seen": None, "started": started, "ended": started}

    def test_files_are_private(self):
        self.REDACTED-HOST.append_history("20261030T2000Z-REDACTED-HOST", self._entry("a"))
        self.REDACTED-HOST.set_last_success("a", "2026-10-30T20:00:00Z")
        self.REDACTED-HOST.add_hold("a", "why", "2026-12-01")
        for p in list(self.root.glob("*.json*")):
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600, p.name)
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)

    def test_history_merge_dedups_run_id_host(self):
        rid = "20261030T2000Z-REDACTED-HOST"
        self.REDACTED-HOST.append_history(rid, self._entry("a"))
        self.REDACTED-HOST.append_history(rid, self._entry("a"))  # duplicate
        self.REDACTED-HOST.append_history("20261030T2100Z-REDACTED-HOST", self._entry("a"))
        merged = self.REDACTED-HOST.history()
        self.assertEqual(len(merged), 2)
        self.assertEqual({r["master"] for r in merged}, {"REDACTED-HOST", "REDACTED-HOST"})

    def test_each_master_writes_only_its_own_files(self):
        self.REDACTED-HOST.append_history("20261030T2000Z-REDACTED-HOST", self._entry("a"))
        self.assertTrue((self.root / "history-REDACTED-HOST.jsonl").exists())
        self.assertFalse((self.root / "history-REDACTED-HOST.jsonl").exists())

    def test_retention_purges_history_and_runs_but_never_last_success(self):
        old = NOW - timedelta(days=40)
        old_id = old.strftime("%Y%m%dT%H%MZ") + "-REDACTED-HOST"
        new_id = (NOW - timedelta(days=2)).strftime("%Y%m%dT%H%MZ") + "-REDACTED-HOST"
        self.REDACTED-HOST.append_history(old_id, self._entry("a", started=fstate.iso(old)))
        self.REDACTED-HOST.append_history(new_id, self._entry("a", started=fstate.iso(NOW - timedelta(days=2))))
        self.REDACTED-HOST.set_last_success("a", fstate.iso(old))
        for rid in (old_id, new_id):
            d = self.REDACTED-HOST.run_dir(rid)
            (d / "raw").mkdir(parents=True, exist_ok=True)
            (d / "report.json").write_text("{}")
        self.REDACTED-HOST.purge(NOW, days=31)
        ids = {r["run_id"] for r in self.REDACTED-HOST.history()}
        self.assertEqual(ids, {new_id})
        self.assertFalse(self.REDACTED-HOST.run_dir(old_id).exists())
        self.assertTrue(self.REDACTED-HOST.run_dir(new_id).exists())
        self.assertEqual(self.REDACTED-HOST.last_success()["a"], fstate.iso(old))

    def test_stale_alert_survives_history_purge_40_days(self):
        old = NOW - timedelta(days=40)
        self.REDACTED-HOST.append_history(old.strftime("%Y%m%dT%H%MZ") + "-REDACTED-HOST",
                                    self._entry("a", started=fstate.iso(old)))
        self.REDACTED-HOST.set_last_success("a", fstate.iso(old))
        self.REDACTED-HOST.purge(NOW, days=31)
        self.assertEqual(self.REDACTED-HOST.history(), [])
        stale = report.stale_hosts(self.REDACTED-HOST.last_success(), NOW, days=30)
        self.assertEqual([s[0] for s in stale], ["a"])
        self.assertGreaterEqual(stale[0][2], 40)
        fresh = report.stale_hosts({"a": fstate.iso(NOW - timedelta(days=3))}, NOW, days=30)
        self.assertEqual(fresh, [])

    def test_last_success_merge_keeps_latest(self):
        self.REDACTED-HOST.set_last_success("a", "2026-10-01T00:00:00Z")
        self.REDACTED-HOST.set_last_success("a", "2026-10-20T00:00:00Z")
        self.assertEqual(self.REDACTED-HOST.last_success()["a"], "2026-10-20T00:00:00Z")

    def test_hold_expiry_and_unhold_wins_across_masters(self):
        self.REDACTED-HOST.add_hold("a", "maintenance", "2026-11-30")
        self.assertIn("a", self.REDACTED-HOST.active_holds(NOW))
        self.REDACTED-HOST.lift_hold("a")  # lift written by the OTHER master
        self.assertNotIn("a", self.REDACTED-HOST.active_holds(NOW + timedelta(seconds=5)))
        self.REDACTED-HOST.add_hold("b", "short", "2026-10-29")
        self.assertNotIn("b", self.REDACTED-HOST.active_holds(NOW))  # expired

    def test_new_hold_after_unhold_applies_again(self):
        t0 = datetime(2026, 10, 30, 10, 0, 0, tzinfo=timezone.utc)
        s = fstate.State(self.root, "REDACTED-HOST", now=lambda: t0)
        s.add_hold("a", "one", "2026-12-01")
        s2 = fstate.State(self.root, "REDACTED-HOST", now=lambda: t0 + timedelta(minutes=1))
        s2.lift_hold("a")
        s3 = fstate.State(self.root, "REDACTED-HOST", now=lambda: t0 + timedelta(minutes=2))
        s3.add_hold("a", "two", "2026-12-01")
        self.assertEqual(s3.active_holds(t0 + timedelta(minutes=3))["a"]["reason"], "two")

    def test_last_run_started(self):
        self.assertIsNone(self.REDACTED-HOST.last_run_started())
        self.REDACTED-HOST.append_history("20261001T0000Z-REDACTED-HOST", self._entry("a", started="2026-10-01T00:00:00Z"))
        self.REDACTED-HOST.append_history("20261015T0000Z-REDACTED-HOST", self._entry("a", started="2026-10-15T00:00:00Z"))
        self.assertEqual(self.REDACTED-HOST.last_run_started(), datetime(2026, 10, 15, tzinfo=timezone.utc))


FLEET = """\
hosts:
  alpha:
    tailnet_name: alpha
    site: dijon
    kind: chezmoi-linux
    critical: false
    ssh_user: j
  beta:
    tailnet_name: beta
    site: nice
    kind: omv
    critical: false
    ssh_user: j
"""


class ReportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "fleet"
        self.st = fstate.State(self.root, "REDACTED-HOST")
        self.data = inv.parse_yaml_subset(FLEET)

    def _entries(self):
        a = schema.parse_agent_output(
            line(agent(log_tail="line\n" + PEM_TRUNC + "\n" + FAKE_TOKEN, reboot_required=True)),
            "alpha", "update")[0]
        h = schema.master_entry("beta", "update", "held", "maintenance until 2026-11-30", None,
                                "2026-10-30T21:00:00Z", "2026-10-30T21:00:00Z")
        o = schema.master_entry("gone", "update", "offline", "peer down", "2026-10-20T08:00:00Z",
                                "2026-10-30T21:00:00Z", "2026-10-30T21:00:00Z")
        return [a, h, o]

    def _write(self):
        rep = report.build_report("20261030T2100Z-REDACTED-HOST", "REDACTED-HOST", "site=dijon",
                                  "2026-10-30T21:00:00Z", "2026-10-30T21:05:00Z", self._entries())
        raw = {e["host"]: {"json": e, "log": (e.get("log_tail") or "") + "\nstderr " + FAKE_JWT}
               for e in rep["hosts"]}
        report.write_run(self.st, rep, raw, ["start " + FAKE_TOKEN, "done"])
        return rep

    def test_summary_line(self):
        s = report.summary_line(self._entries())
        self.assertIn("1 ✅", s)
        self.assertIn("1 offline", s)
        self.assertIn("1 held", s)
        self.assertIn("1 reboot", s)

    def test_held_and_offline_visible_in_every_rendering(self):
        rep = self._write()
        for text in (report.render_terminal(rep, self.data), report.render_markdown(rep, self.data)):
            self.assertIn("held", text)
            self.assertIn("maintenance", text)
            self.assertIn("offline", text)
            self.assertIn("2026-10-20T08:00:00Z", text)  # last connection date

    def test_run_directory_layout_and_secret_free(self):
        self._write()
        run = self.st.run_dir("20261030T2100Z-REDACTED-HOST")
        for name in ("report.json", "report.md", "run.log", "raw/alpha.json", "raw/alpha.log"):
            self.assertTrue((run / name).is_file(), name)
        for p in run.rglob("*"):
            mode = stat.S_IMODE(p.stat().st_mode)
            self.assertEqual(mode, 0o700 if p.is_dir() else 0o600, str(p))
            if p.is_file():
                self.assertNotRegex(p.read_text(), SECRET_GREP, str(p))
        # equivalent of: grep -rE <secret patterns> runs/  => empty
        hits = [p for p in self.root.rglob("*") if p.is_file() and SECRET_GREP.search(p.read_text())]
        self.assertEqual(hits, [])
        self.assertEqual(json.loads((run / "report.json").read_text())["schema"], 1)

    def test_report_last_logs_and_changes(self):
        self._write()
        rid, rep = report.latest_run(self.st)
        self.assertEqual(rid, "20261030T2100Z-REDACTED-HOST")
        self.assertEqual(rep["master"], "REDACTED-HOST")
        self.assertIn("line", report.host_logs(self.st, "alpha"))
        self.assertNotRegex(report.host_logs(self.st, "alpha"), SECRET_GREP)
        ch = report.host_changes(self.st, "alpha", None)
        self.assertIn("openssl", ch)
        self.assertEqual(report.host_changes(self.st, "alpha", datetime(2026, 12, 1, tzinfo=timezone.utc)), "")

    def test_latest_run_spans_masters(self):
        self._write()
        other = fstate.State(self.root, "REDACTED-HOST")
        rep = report.build_report("20261031T0100Z-REDACTED-HOST", "REDACTED-HOST", "", "2026-10-31T01:00:00Z",
                                  "2026-10-31T01:01:00Z", [])
        report.write_run(other, rep, {}, [])
        self.assertEqual(report.latest_run(self.st)[0], "20261031T0100Z-REDACTED-HOST")

    def test_host_logs_rejects_path_tricks(self):
        self._write()
        with self.assertRaises(ValueError):
            report.host_logs(self.st, "../../etc/passwd")


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.qdir = Path(self._tmp.name) / "telegram-queue"
        self.sent = []
        self.up = True

        def sender(url, form):
            if not self.up:
                raise OSError("telegram down")
            self.sent.append((url, dict(form)))
            return OK

        self.n = tg_notifier(self.qdir, sender)

    def test_send_ok(self):
        self.n.send(notify.message("fleet REDACTED-HOST : ok", 2, ["ok"], "body"))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][1]["disable_notification"], "true")   # priority 2: silent
        self.assertEqual(self.sent[0][1]["text"], "fleet REDACTED-HOST : ok\nbody")
        self.assertEqual(self.n.pending(), [])

    def test_queue_when_down_then_flushed_in_order_after_recovery(self):
        self.up = False
        for i in range(3):
            self.n.send(notify.message("t%d" % i, 4, ["failed"], "b%d " % i + FAKE_TOKEN))
        self.assertEqual(len(self.n.pending()), 3)
        for p in self.qdir.iterdir():
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertNotRegex(p.read_text(), SECRET_GREP)  # token never persisted
        self.up = True
        self.n.send(notify.message("t3", 2, ["ok"], "b3"))
        self.assertEqual([tg_title(s[1]) for s in self.sent], ["t0", "t1", "t2", "t3"])
        self.assertEqual(self.n.pending(), [])

    def test_still_down_keeps_queue(self):
        self.up = False
        self.n.send(notify.message("a", 2, ["ok"], "b"))
        self.assertEqual(self.n.flush(), 0)
        self.assertEqual(len(self.n.pending()), 1)

    def test_token_is_only_in_the_request_url(self):
        self.n.send(notify.message("a", 2, ["ok"], "b"))
        self.assertEqual(self.sent[0][0], "https://api.telegram.org/bot%s/sendMessage" % TG_TOKEN)
        self.assertNotIn(TG_TOKEN.split(":")[1], json.dumps(self.sent[0][1]))

    def test_six_event_types_priorities_and_tags(self):
        ok = [schema.parse_agent_output(line(agent()), "alpha", "update")[0]]
        bad = ok + [schema.failed_entry("beta", "update", "boom", "2026-10-30T21:00:00Z")]
        deg = [schema.parse_agent_output(line(agent(status="degraded")), "alpha", "update")[0]]
        got = {
            "ok": notify.summary_message("REDACTED-HOST", ok),
            "failed": notify.summary_message("REDACTED-HOST", bad),
            "degraded": notify.summary_message("REDACTED-HOST", deg),
            "stale": notify.stale_message("REDACTED-HOST", [("zeta", "2026-09-01T00:00:00Z", 59)]),
            "not_back": notify.not_back_message("REDACTED-HOST", "REDACTED-HOST"),
            "refused": notify.refused_message("REDACTED-HOST", "alpha"),
            "pull": notify.pull_message("REDACTED-HOST", "alpha", "3 packages"),
            "reminder": notify.reminder_message("REDACTED-HOST", 15),
        }
        prio = {k: v["priority"] for k, v in got.items()}
        self.assertEqual(prio, {"ok": 2, "failed": 4, "degraded": 4, "stale": 4, "not_back": 5,
                                "refused": 5, "pull": 2, "reminder": 3})
        self.assertEqual(got["ok"]["tags"], ["ok"])
        self.assertIn("failed", got["failed"]["tags"])
        self.assertIn("degraded", got["degraded"]["tags"])
        self.assertEqual(got["not_back"]["tags"], ["reboot"])
        self.assertEqual(got["refused"]["tags"], ["refused"])
        self.assertEqual(got["pull"]["tags"], ["pull"])
        self.assertEqual(got["reminder"]["tags"], ["reminder"])
        self.assertTrue(got["ok"]["title"].startswith("fleet REDACTED-HOST : "))
        for m in got.values():
            self.assertLessEqual(len(m["body"].splitlines()), 20)

    def test_body_never_has_log_tail_or_secret(self):
        e = schema.parse_agent_output(line(agent(status="failed", log_tail="RAWTAIL " + FAKE_TOKEN,
                                                 reason="r " + FAKE_JWT)), "alpha", "update")[0]
        m = notify.summary_message("REDACTED-HOST", [e])
        self.assertNotIn("RAWTAIL", m["body"])
        self.assertNotRegex(json.dumps(m), SECRET_GREP)

    def test_body_capped_at_20_lines(self):
        es = [schema.failed_entry("h%d" % i, "update", "x", "2026-10-30T21:00:00Z") for i in range(50)]
        self.assertLessEqual(len(notify.summary_message("d", es)["body"].splitlines()), 20)

    def test_non_latin1_title_is_sent_verbatim(self):
        title = "fleet REDACTED-HOST : 24 ✅ · 1 ❌"
        self.assertTrue(self.n.send(notify.message(title, 3, ["ok"], "b")))
        self.assertEqual(tg_title(self.sent[0][1]), title)


class ReminderTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "fleet"
        self.st = fstate.State(self.root, "REDACTED-HOST")
        self.sent = []
        self.n = tg_notifier(self.root / "q", lambda url, form: (self.sent.append(form), OK)[1])

    def _hist(self, days_ago):
        t = NOW - timedelta(days=days_ago)
        self.st.append_history(t.strftime("%Y%m%dT%H%MZ") + "-REDACTED-HOST", {
            "host": "a", "status": "updated", "reason": None, "packages": 1, "reboot_required": False,
            "last_seen": None, "started": fstate.iso(t), "ended": fstate.iso(t)})

    def test_reminder_after_14_days(self):
        self._hist(20)
        self.assertTrue(notify.reminder_check(self.st, self.n, NOW))
        # priority 3: notifies (not silent), not urgent
        self.assertNotIn("disable_notification", self.sent[0])
        self.assertIn("no fleet up for", tg_title(self.sent[0]))
        self.assertFalse(self.sent[0]["text"].startswith("[URGENT]"))

    def test_no_reminder_when_recent(self):
        self._hist(5)
        self.assertFalse(notify.reminder_check(self.st, self.n, NOW))
        self.assertEqual(self.sent, [])

    def test_reminder_when_never_run(self):
        self.assertTrue(notify.reminder_check(self.st, self.n, NOW))


class TimerUnitsTest(unittest.TestCase):
    def test_units_exist_and_open_no_connection(self):
        d = ROOT / "dot_config/systemd/user"
        svc = (d / "fleet-reminder.service").read_text()
        tmr = (d / "fleet-reminder.timer").read_text()
        self.assertIn("ExecStart=%h/.local/bin/fleet reminder", svc)
        self.assertIn("OnCalendar=daily", tmr)
        self.assertIn("Unit=fleet-reminder.service", tmr)
        self.assertNotIn("ssh", svc.lower().replace("fleet_ssh", ""))


class ReviewSchemaTest(unittest.TestCase):
    """Review fixes: masking of structures, hostile JSON, key=value coverage, strict fields."""

    SECRET = "s3cr3tvalue"

    def test_report_json_and_raw_roundtrip_as_valid_json_with_secrets_masked(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = fstate.State(Path(tmp) / "fleet", "REDACTED-HOST")
            ent, why = schema.parse_agent_output(
                line(agent(reason="password=x", log_tail="token: x\nline2")), "alpha", "update")
            self.assertIsNone(why)
            rep = report.build_report("20261030T2100Z-REDACTED-HOST", "REDACTED-HOST", "t", "a", "b", [ent])
            run = report.write_run(st, rep, {"alpha": {"json": ent, "log": "token: x"}}, ["password=x"])
            back = json.loads((run / "report.json").read_text())
            raw = json.loads((run / "raw" / "alpha.json").read_text())
            self.assertEqual(back["hosts"][0]["reason"], "password=[MASKED]")
            self.assertEqual(back["hosts"][0]["log_tail"], "token: [MASKED]\nline2")
            self.assertEqual(raw["log_tail"], "token: [MASKED]\nline2")
            self.assertIsNotNone(report.read_report(st, "20261030T2100Z-REDACTED-HOST"))

    def test_report_json_is_valid_even_if_an_unmasked_secret_reaches_write_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = fstate.State(Path(tmp) / "fleet", "REDACTED-HOST")
            e = {"host": "alpha", "status": "failed", "reason": 'password=x", "k": 1', "last_seen": None}
            rep = report.build_report("20261030T2100Z-REDACTED-HOST", "REDACTED-HOST", "t", "a", "b", [e])
            run = report.write_run(st, rep, {"alpha": {"json": e, "log": ""}}, [])
            json.loads((run / "report.json").read_text())
            json.loads((run / "raw" / "alpha.json").read_text())

    def test_mask_data_masks_strings_recursively_without_touching_structure(self):
        out = schema.mask_data({"a": ["password=x", 3, None, True], "b": {"c": "token: y"}})
        self.assertEqual(out, {"a": ["password=[MASKED]", 3, None, True], "b": {"c": "token: [MASKED]"}})

    def test_hostile_nesting_is_rejected_not_a_crash(self):
        for text in ("[" * 60000, '{"a":' + "[" * 60000, "{" * 60000, "[1]", " 5", '"x"'):
            ent, why = schema.parse_agent_output(text, "alpha", "update")
            self.assertIsNone(ent, msg=text[:20])
            self.assertTrue(why)

    def test_key_value_secrets_of_every_shape_are_masked(self):
        s = self.SECRET
        cases = [
            "DB_PASSWORD=" + s, "access_token=" + s, "AWS_SECRET_ACCESS_KEY=" + s,
            "client_secret=" + s, '"password": "%s"' % s, "'passwd': '%s'" % s,
            "export API_KEY=" + s, "secret: " + s, "my-token = " + s,
        ]
        for text in cases:
            out = schema.mask_secrets(text)
            self.assertNotIn(s, out, msg=text)
            self.assertIn(schema.MASK, out)

    def test_quoted_json_secret_keeps_json_valid(self):
        out = schema.mask_secrets('{"password": "%s", "n": 1}' % self.SECRET)
        self.assertEqual(json.loads(out)["n"], 1)

    def _assert_masked(self, text, gone, kept=()):
        out = schema.mask_secrets(text)
        for g in gone:
            self.assertNotIn(g, out, msg=text)
        for k in kept:
            self.assertIn(k, out, msg=text)
        return out

    def test_quoted_value_with_space_and_comma_is_fully_masked(self):
        self._assert_masked('password="ab,cd ef" next=1', ["ab", "cd", "ef"], ["next=1"])

    def test_single_quoted_value_with_semicolon_and_space_is_fully_masked(self):
        self._assert_masked("token='x;y z' ok", ["x;y", "y", "z"], ["ok"])

    def test_quoted_value_containing_the_other_quote_is_fully_masked(self):
        self._assert_masked('DB_PASSWORD="a\'b;c"', ["a'b", "b;c", "c"], [schema.MASK])
        self._assert_masked("secret='a\"b,c'", ['a"b', "b,c"], [schema.MASK])

    def test_json_style_pair_masks_only_its_own_value(self):
        out = self._assert_masked('{"password": "p,q r", "user": "bob"}', ["p,q", "q r"], ["user", "bob"])
        self.assertEqual(json.loads(out)["user"], "bob")

    def test_unterminated_quote_masks_to_end_of_line(self):
        self._assert_masked('password="abc def', ["abc", "def"])
        self._assert_masked("pw token='abc def\nnext line", ["abc", "def"], ["next line"])

    def test_unquoted_value_is_masked_through_commas(self):
        self._assert_masked("password=abc,def", ["abc", "def"])

    def test_url_userinfo_with_slash_and_at_in_password(self):
        self._assert_masked("https://u:p/a@b@host/x", ["p/a@b"], ["host/x"])

    def test_truncated_pem_body_is_masked(self):
        self._assert_masked(PEM_TRUNC, ["b3BlbnNzaC1", "AAAAB3NzaC1lZDI1"])

    def test_tokens_and_jwt_still_masked(self):
        for text in ("tk_" + "a1B2c3D4e5F6g7H8i9J0k1L2", ("NT" + "FY_tk_") + "a1B2c3D4e5F6g7H8i9J0k1L2",
                     "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk"):
            self.assertNotRegex(schema.mask_secrets(text), SECRET_GREP, msg=text)
            self.assertIn(schema.MASK, schema.mask_secrets(text))

    def test_legacy_tk_token_masked_when_embedded(self):
        for text in (("NT" + "FY_") + FAKE_TOKEN, "x" + FAKE_TOKEN, "a_b" + FAKE_TOKEN + "z", FAKE_TOKEN):
            out = schema.mask_secrets(text)
            self.assertNotRegex(out, SECRET_GREP, msg=text)
            self.assertNotIn("a1B2c3D4", out)

    def test_url_userinfo_token_masked_but_plain_user_kept(self):
        out = schema.mask_secrets("https://ghp_abcdefghijklmnopqrstuvwx@github.com/o/r")
        self.assertNotIn("ghp_abcdef", out)
        self.assertIn("@github.com/o/r", out)
        self.assertEqual(schema.mask_secrets("ssh://git@github.com/o/r"), "ssh://git@github.com/o/r")

    def test_control_chars_stripped_before_masking_so_splitting_cannot_hide_a_secret(self):
        for text in ("pass\x00word=" + self.SECRET, "tok\x1ben=%s" % self.SECRET, "pass​word=" + self.SECRET,
                     "pass‮word=" + self.SECRET):
            out = schema.clean_text(text)
            self.assertNotIn(self.SECRET, out, msg=repr(text))

    def test_surrogates_and_line_separators_are_cleaned(self):
        out = schema.clean_text("a\ud800b c d‮e‏f⁦g")
        out.encode("utf-8")   # must not raise
        for ch in (" ", " ", "‮", "‏", "⁦", "\ud800"):
            self.assertNotIn(ch, out)
        schema.clean_text("\ud83d", multiline=True).encode("utf-8")

    def test_masking_is_linear_on_big_inputs(self):
        import time as _t
        started = _t.time()
        schema.mask_secrets("a" * 65000)
        schema.mask_secrets("a-" * 32000 + "=")
        self.assertLess(_t.time() - started, 3)

    def test_escaped_quotes_and_glued_tails_are_fully_masked(self):
        out = schema.mask_secrets('password="ab\\"cd ef" next=1')
        for leak in ("ab", "cd", "ef"):
            self.assertNotIn(leak, out)
        self.assertIn("next=1", out)
        out = schema.mask_secrets("secret='ab\\'cd ef' ok")
        for leak in ("cd", "ef"):
            self.assertNotIn(leak, out)
        self.assertIn("ok", out)
        out = schema.mask_secrets('token="ab"cd tail')
        self.assertNotIn("ab", out)
        self.assertNotIn("cd", out)
        self.assertIn("tail", out)
        self.assertNotIn("cd", schema.mask_secrets("token='ab'cd;x"))
        out = schema.mask_secrets('{"password": "p\\"q r", "user": "bob"}')
        self.assertNotIn("q r", out)
        self.assertIn('"user": "bob"', out)

    def test_masking_hostile_quoted_input_is_fast(self):
        import time as _t
        for text in ('password="' + '\\"' * 30000, "token=" + '"a' * 30000):
            started = _t.time()
            schema.mask_secrets(text)
            self.assertLess(_t.time() - started, 0.5)

    def test_verb_must_match_the_requested_verb(self):
        ent, why = schema.parse_agent_output(line(agent(verb="report")), "alpha", "update")
        self.assertIsNone(ent)
        ent, _ = schema.parse_agent_output(line(agent(verb="update")), "alpha", "update")
        self.assertIsNotNone(ent)
        obj = agent()
        del obj["verb"]
        self.assertIsNotNone(schema.parse_agent_output(line(obj), "alpha", "update")[0])

    def test_strict_field_types_and_ranges(self):
        bad = [
            agent(schema=True), agent(schema=1.0), agent(schema="1"),
            agent(packages=100001), agent(packages=1.5),
            agent(health_after={"disk_free_pct": {"/": 101}}),
            agent(health_after={"disk_free_pct": {"/": -1}}),
            agent(health_after={"disk_free_pct": {"/": 12.5}}),
            agent(health_after={"disk_free_pct": {"/": True}}),
        ]
        for obj in bad:
            ent, why = schema.parse_agent_output(line(obj), "alpha", "update")
            self.assertIsNone(ent, msg=str(obj)[:80])
            self.assertTrue(why)
        ok, _ = schema.parse_agent_output(line(agent(health_after={"disk_free_pct": {"/": 0, "/data": 100}},
                                                     packages=100000)), "alpha", "update")
        self.assertIsNotNone(ok)

    def test_names_with_trailing_newline_are_not_safe(self):
        self.assertIsNone(report.SAFE_HOST.fullmatch("alpha\n"))
        self.assertIsNone(schema.SAFE_JOB.fullmatch("job\n"))
        self.assertIsNone(fstate.RUN_ID.fullmatch("20261030T2100Z-REDACTED-HOST\n"))
        with self.assertRaises(ValueError):
            fstate.State(Path("/nonexistent-x"), "REDACTED-HOST\n")
        with self.assertRaises(ValueError):
            report.host_logs(fstate.State(Path(tempfile.mkdtemp()), "d"), "alpha\n")


class ReviewReportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "fleet"
        self.st = fstate.State(self.root, "REDACTED-HOST")

    def _run(self, rid, report_obj=None, raw=None):
        d = self.st.run_dir(rid)
        fstate.make_private_dir(d / "raw")
        if report_obj is not None:
            fstate.write_private(d / "report.json", json.dumps(report_obj))
        for name, text in (raw or {}).items():
            fstate.write_private(d / "raw" / name, text)

    def test_host_changes_skips_malformed_entries(self):
        self._run("20261030T2100Z-REDACTED-HOST", raw={"alpha.json": json.dumps(
            {"changes": [1, "x", None, {"name": "ok", "from": "1", "to": "2"}, {"x": 1}]})})
        self._run("20261030T2101Z-REDACTED-HOST", raw={"alpha.json": json.dumps([1, 2])})
        self._run("20261030T2102Z-REDACTED-HOST", raw={"alpha.json": json.dumps({"changes": "nope"})})
        self._run("20261030T2103Z-REDACTED-HOST", raw={"alpha.json": "{broken"})
        text = report.host_changes(self.st, "alpha", None)
        self.assertIn("ok  1 -> 2", text)

    def test_list_runs_text_survives_malformed_reports(self):
        self._run("20261030T2100Z-REDACTED-HOST", {"hosts": "nope"})
        self._run("20261030T2101Z-REDACTED-HOST", {"hosts": [1, None, {"status": "updated"}, {"host": "a"}]})
        self._run("20261030T2102Z-REDACTED-HOST", [1])
        self._run("20261030T2103Z-REDACTED-HOST", {})
        out = report.list_runs_text(self.st)
        self.assertEqual(len(out.strip().splitlines()), 4)

    def test_render_survives_malformed_hosts(self):
        rep = {"master": "m", "run_id": "r", "hosts": [1, {"status": "updated"}, {"host": "a", "status": "failed"}]}
        self.assertIn("a", report.render_terminal(rep))
        self.assertIn("a", report.render_markdown(rep))

    def test_run_id_is_validated_before_any_path_is_built(self):
        for bad in ("../x", "20261030T2100Z-d/../../x", "20261030T2100Z-a..b", "20261030T2100Z-d\n", ""):
            with self.assertRaises(ValueError, msg=bad):
                self.st.run_dir(bad)
            if bad:
                with self.assertRaises(ValueError, msg=bad):
                    report.host_logs(self.st, "alpha", bad)

    def test_markdown_cells_escape_agent_text(self):
        e = {"host": "alpha", "status": "failed",
             "reason": "[click](http://evil) <b>x</b> ![i](u) a*b*c `c` _u_ \\ |", "last_seen": None}
        rep = report.build_report("r", "m", "[sel](x)", "s", "e", [e])
        md = report.render_markdown(rep)
        row = [ln for ln in md.splitlines() if ln.startswith("| alpha")][0]
        for raw in ("[click]", "<b>", "![i]", "a*b", "`c`", "_u_"):
            self.assertNotIn(raw, row)
        self.assertEqual(row.count("|") - row.count("\\|"), 5)   # only the real column separators
        self.assertNotIn("[sel](x)", md)

    def test_modes_of_every_state_file_and_directory(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        st = fstate.State(Path(self._tmp.name) / "a" / "b" / "fleet", "REDACTED-HOST")
        e = schema.master_entry("alpha", "update", "held", "r", None, "s", "e")
        rid = "20261030T2100Z-REDACTED-HOST"
        rep = report.build_report(rid, "REDACTED-HOST", "", "s", "e", [e])
        report.write_run(st, rep, {"alpha": {"json": e, "log": "x"}}, ["l"])
        st.append_history(rid, e)
        st.set_last_success("alpha", "2026-10-30T20:00:00Z")
        st.add_hold("alpha", "why", "2026-12-01")

        def down(*a):
            raise OSError("down")

        n = tg_notifier(st.root / "telegram-queue", down)
        n.send(notify.message("t", 2, [], "b"))
        seen = 0
        for p in [st.root] + list(st.root.rglob("*")):
            mode = stat.S_IMODE(p.stat().st_mode)
            self.assertEqual(mode, 0o700 if p.is_dir() else 0o600, str(p))
            seen += 1
        self.assertGreaterEqual(seen, 12)


class ReviewNotifyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.qdir = Path(self._tmp.name) / "q"
        self.sent = []
        self.fail = None

        def sender(url, form):
            if self.fail is not None:
                raise self.fail
            self.sent.append(tg_body(form))
            return OK

        self.n = tg_notifier(self.qdir, sender)

    def _http(self, code):
        return tg_http_error(code, "Bad Request: x" if code == 400 else "")

    def test_permanent_http_4xx_is_quarantined_and_does_not_block_the_queue(self):
        for code in (400, 413, 422):
            self.fail = self._http(code)
            self.assertFalse(self.n.send(notify.message("bad", 2, [], "b")))
            self.fail = None
            self.assertTrue(self.n.send(notify.message("good", 2, [], "g%d" % code)))
            self.assertEqual(self.n.pending(), [])
        self.assertEqual(len(list(self.qdir.glob("*.bad"))), 3)

    def test_queued_message_rejected_with_4xx_is_quarantined_then_next_is_sent(self):
        self.fail = OSError("down")
        self.n.send(notify.message("one", 2, [], "b1"))
        self.n.send(notify.message("two", 2, [], "b2"))
        self.assertEqual(len(self.n.pending()), 2)
        calls = []
        outer = self

        def sender(url, form):
            calls.append(tg_body(form))
            if tg_body(form) == "b1":
                raise outer._http(413)
            return OK

        self.n.channels[0].sender = sender
        self.assertEqual(self.n.flush(), 1)
        self.assertEqual(calls, ["b1", "b2"])
        self.assertEqual(self.n.pending(), [])
        self.assertEqual(len(list(self.qdir.glob("*.bad"))), 1)

    def test_transient_http_statuses_and_http_exceptions_keep_the_queue(self):
        import http.client
        # 429 also keeps the queue but pauses sending: covered by TelegramChannelTest.
        for exc in (self._http(500), self._http(503), self._http(401), self._http(403), self._http(404),
                    self._http(408), OSError("down"), http.client.BadStatusLine("x"),
                    http.client.IncompleteRead(b"")):
            self.fail = exc
            self.assertFalse(self.n.send(notify.message("t", 2, [], "b")), msg=repr(exc))
            self.fail = None
            self.assertEqual(len(self.n.pending()), 1, msg=repr(exc))
            self.assertEqual(self.n.flush(), 1)

    def test_corrupt_queue_files_are_quarantined_without_exception(self):
        self.qdir.mkdir(parents=True)
        (self.qdir / "0001.json").write_text("{not json")
        (self.qdir / "0002.json").write_text(json.dumps({"title": "only"}))
        (self.qdir / "0003.json").write_text(json.dumps([1, 2]))
        (self.qdir / "0004.json").write_text(json.dumps({"title": 1, "body": ["x"], "priority": "p"}))
        self.assertTrue(self.n.send(notify.message("ok", 2, [], "fine")))
        self.assertEqual(self.sent, ["fine"])
        self.assertEqual(len(list(self.qdir.glob("*.bad"))), 4)
        self.assertEqual(self.n.pending(), [])

    def test_the_removed_url_constructor_is_refused(self):
        # Notifier(url, topic, token, queue) built the removed push channel: it must fail loud.
        with self.assertRaises(TypeError):
            notify.Notifier("https://push.invalid")
        with self.assertRaises(TypeError):
            notify.Notifier("https://push.invalid", "fleet", FAKE_TOKEN, self.qdir)
        self.assertFalse(self.qdir.exists())


class Review3Test(unittest.TestCase):
    """Review round 3: redirects, key-based masking, log sanitizing, ReDoS, queue locking."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "fleet"
        self.st = fstate.State(self.root, "REDACTED-HOST")
        self.qdir = Path(self._tmp.name) / "q"

    def _serve(self, handler):
        import http.server
        import threading
        srv = http.server.HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def _servers(self):
        import http.server
        seen = []

        class Target(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        tport = self._serve(Target)

        class Redirector(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:%d%s" % (tport, self.path))
                self.end_headers()

            def log_message(self, *a):
                pass

        return self._serve(Redirector), seen

    def test_redirect_is_refused_and_the_token_url_never_follows_it(self):
        rport, seen = self._servers()

        def real_sender_to_local_redirector(url, form):
            # The real sender (no-redirect opener), pointed at a local server that answers 302.
            local = "http://127.0.0.1:%d/bot%s/sendMessage" % (rport, TG_TOKEN)
            return notify.telegram_sender(local, form)

        n = tg_notifier(self.qdir, real_sender_to_local_redirector)
        self.assertFalse(n.send(notify.message("t", 2, [], "b")))
        self.assertEqual(seen, [])                                  # the redirect target never saw it
        self.assertEqual(n.pending(), [])
        self.assertEqual(len(list(self.qdir.glob("*.bad"))), 1)

    def test_3xx_is_permanent(self):
        for code in (301, 302, 303, 307, 308):
            def sender(url, form, _c=code):
                raise tg_http_error(_c)
            n = tg_notifier(self.qdir, sender)
            self.assertFalse(n.send(notify.message("t", 2, [], "b")), msg=code)
            self.assertEqual(n.pending(), [], msg=code)
        self.assertEqual(len(list(self.qdir.glob("*.bad"))), 5)

    def test_mask_data_masks_values_of_secret_keys(self):
        item = {"password": "hunter2", "token": "x", "detail": "ok", "db_password": "p",
                "Access_Token": 12345, "api-key": "k", "empty_secret": "", "nested": [{"passphrase": "z"}]}
        out = schema.mask_data(item)
        self.assertEqual(out["detail"], "ok")
        for key in ("password", "token", "db_password", "Access_Token", "api-key"):
            self.assertEqual(out[key], "[MASKED]", key)
        self.assertEqual(out["empty_secret"], "")
        self.assertEqual(out["nested"][0]["passphrase"], "[MASKED]")
        self.assertEqual(list(schema.mask_data({"pass\u00adword": "hunter2"}).values()), ["[MASKED]"])

    def test_raw_json_masks_secret_keys(self):
        rep = report.build_report("20261030T2100Z-REDACTED-HOST", "REDACTED-HOST", "", "s", "e", [])
        raw = {"alpha": {"json": agent(password="hunter2", token="x", detail="ok"), "log": ""}}
        run = report.write_run(self.st, rep, raw, [])
        text = (run / "raw" / "alpha.json").read_text()
        self.assertNotIn("hunter2", text)
        data = json.loads(text)
        self.assertEqual((data["password"], data["token"], data["detail"]), ("[MASKED]", "[MASKED]", "ok"))

    def test_raw_log_ansi_split_secret_is_masked_on_write_and_read(self):
        log = "x tk_abc\x1b[0mdefghijklmnopqrstuvwx y\x07\x00"
        rep = report.build_report("20261030T2100Z-REDACTED-HOST", "REDACTED-HOST", "", "s", "e", [])
        run = report.write_run(self.st, rep, {"alpha": {"json": {}, "log": log}}, [])
        written = (run / "raw" / "alpha.log").read_text()
        self.assertNotIn("\x1b", written)
        self.assertNotIn("defghij", written)
        (run / "raw" / "alpha.log").write_text(log)
        out = report.host_logs(self.st, "alpha", "20261030T2100Z-REDACTED-HOST")
        self.assertNotIn("\x1b", out)
        self.assertNotIn("defghij", out)
        self.assertIn("[MASKED]", out)

    def test_raw_log_is_bounded(self):
        rep = report.build_report("20261030T2100Z-REDACTED-HOST", "REDACTED-HOST", "", "s", "e", [])
        run = report.write_run(self.st, rep, {"alpha": {"json": {}, "log": "a" * (report.MAX_RAW_LOG * 3)}}, [])
        self.assertLessEqual(len((run / "raw" / "alpha.log").read_bytes()), report.MAX_RAW_LOG + 1)
        (run / "raw" / "alpha.log").write_text("b" * (report.MAX_RAW_LOG * 3))
        self.assertLessEqual(len(report.host_logs(self.st, "alpha", "20261030T2100Z-REDACTED-HOST")),
                             report.MAX_RAW_LOG)

    def test_redos_inputs_are_fast(self):
        import time
        for text in ("a://b:" * 10000, "BEGIN " * 10000):
            t0 = time.monotonic()
            schema.mask_secrets(text)
            self.assertLess(time.monotonic() - t0, 0.5, msg=text[:12])
        self.assertNotIn("p/w@x", schema.mask_secrets("postgres://u:p/w@x@db/x"))
        self.assertNotIn("AAAA", schema.mask_secrets(PEM_TRUNC))

    def test_newline_in_title_travels_in_the_form_body_with_the_real_sender(self):
        # No header is built from the title any more: the text is a urlencoded form field.
        import http.server
        import urllib.parse
        got = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                got.append(urllib.parse.parse_qs(raw.decode()))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok": true}')

            def log_message(self, *a):
                pass

        port = self._serve(H)
        local = "http://127.0.0.1:%d/bot%s/sendMessage" % (port, TG_TOKEN)
        n = tg_notifier(self.qdir, lambda url, form: notify.telegram_sender(local, form))
        self.assertTrue(n.send({"title": "a\nb", "priority": 3, "tags": [], "body": "x"}))
        self.assertEqual(got[0]["text"], ["a\nb\nx"])
        self.assertEqual(n.pending(), [])

    def test_valid_message_rejects_infinite_priority(self):
        self.assertFalse(notify.valid_message({"title": "t", "body": "b", "priority": float("inf")}))
        self.assertFalse(notify.valid_message({"title": "t", "body": "b", "priority": float("nan")}))
        self.assertTrue(notify.valid_message({"title": "t", "body": "b", "priority": 3}))

    def test_infinity_priority_in_queue_file_is_quarantined(self):
        self.qdir.mkdir(parents=True)
        (self.qdir / "0001.json").write_text('{"title": "t", "body": "b", "priority": Infinity}')
        n = tg_notifier(self.qdir, lambda url, form: OK)
        self.assertEqual(n.flush(), 0)
        self.assertEqual(len(list(self.qdir.glob("*.bad"))), 1)

    def test_host_status_line_keeps_status_when_host_looks_secret(self):
        msg = notify.summary_message("REDACTED-HOST", [
            {"host": "secret-nas", "status": "failed", "reason": "token=abc123"},
            {"host": "token-box", "status": "updated"}])
        self.assertIn("secret-nas: failed", msg["body"])
        self.assertIn("token-box: updated", msg["body"])
        self.assertNotIn("abc123", msg["body"])

        def down(*a):
            raise OSError("down")
        n = tg_notifier(self.qdir, down)
        n.send(msg)
        queued = json.loads(n.pending()[0].read_text())
        self.assertIn("secret-nas: failed", queued["body"])
        self.assertNotIn("abc123", queued["body"])
        self.assertNotIn(FAKE_TOKEN, notify.message("t", 2, [], "x " + FAKE_TOKEN)["body"])

    def test_rendered_report_masks_per_field_and_cell_ending_in_token_keeps_pipe(self):
        e = [{"host": "alpha", "status": "failed", "reason": "boom token:"},
             {"host": "beta", "status": "failed", "reason": "password=hunter2 " + FAKE_TOKEN}]
        rep = report.build_report("20261030T2100Z-REDACTED-HOST", "REDACTED-HOST", "all", "s", "e", e)
        md = report.render_markdown(rep)
        row = [ln for ln in md.splitlines() if ln.startswith("| alpha")][0]
        self.assertTrue(row.endswith("boom token: |"), row)
        for text in (md, report.render_terminal(rep)):
            self.assertNotIn("hunter2", text)
            self.assertNotIn(FAKE_TOKEN, text)
        rep["hosts"][0]["reason"] = "api_key=zzz"
        rep["hosts"][0]["last_seen"] = "token=qqq"
        out = report.render_markdown(rep) + report.render_terminal(rep)
        self.assertNotIn("zzz", out)
        self.assertNotIn("qqq", out)

    def test_parse_agent_output_never_raises(self):
        orig = schema._build
        self.addCleanup(setattr, schema, "_build", orig)

        def boom(*a):
            raise RuntimeError("x")

        schema._build = boom
        ent, why = schema.parse_agent_output(line(agent()), "alpha", "update")
        self.assertIsNone(ent)
        self.assertIn("invalid agent output", why)

    def test_soft_hyphen_and_tag_chars_cannot_split_a_keyword(self):
        for sep in ("\u00ad", "\u061c", "\u180e", "\ufe0f", "\U000e0041"):
            out = schema.clean_text("pass%sword=hunter2" % sep)
            self.assertNotIn("hunter2", out, msg=repr(sep))

    def test_concurrent_flushes_send_each_message_once(self):
        import threading
        import time
        for round_no in range(20):
            qdir = Path(self._tmp.name) / ("race%d" % round_no)
            sent = []
            lock = threading.Lock()

            def sender(url, form):
                time.sleep(0.002)
                with lock:
                    sent.append(tg_body(form))
                return OK

            def down(*a):
                raise OSError("down")

            seed = tg_notifier(qdir, down)
            for i in range(5):
                seed.send(notify.message("t%d" % i, 2, [], "m%d" % i))
            self.assertEqual(len(seed.pending()), 5)
            errors = []

            def run(n):
                try:
                    n.flush()
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=run, args=(
                tg_notifier(qdir, sender),))
                for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            self.assertEqual(sorted(sent), ["m0", "m1", "m2", "m3", "m4"], msg="round %d" % round_no)


# ------------------------------------------------------------------ Telegram transport



class TelegramChannelTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.qdir = Path(self._tmp.name) / "telegram-queue"
        self.calls = []          # (url, form)
        self.script = []         # per-call outcome: dict to return, or exception to raise
        self.now = NOW

        def sender(url, form):
            self.calls.append((url, dict(form)))
            out = self.script.pop(0) if self.script else {"ok": True, "result": {}}
            if isinstance(out, BaseException):
                raise out
            return out

        self.sender = sender
        self.ch = self.make()

    def make(self, thread="7"):
        return notify.TelegramChannel(TG_TOKEN, TG_CHAT, thread, self.qdir, sender=self.sender,
                                      clock=lambda: self.now)

    def msg(self, title="fleet REDACTED-HOST : ok", prio=3, body="body"):
        return notify.message(title, prio, ["ok"], body)

    def test_form_url_and_default_sender_contract(self):
        self.assertTrue(self.ch.send(self.msg("T", 3, "B")))
        url, form = self.calls[0]
        self.assertEqual(url, "https://api.telegram.org/bot%s/sendMessage" % TG_TOKEN)
        self.assertEqual(form["chat_id"], TG_CHAT)
        self.assertEqual(form["message_thread_id"], "7")
        self.assertEqual(form["text"], "T\nB")
        self.assertEqual(form["disable_web_page_preview"], "true")
        self.assertNotIn("disable_notification", form)
        self.assertNotIn("parse_mode", form)

    def test_no_thread_means_no_message_thread_id(self):
        self.ch = self.make(thread=None)
        self.ch.send(self.msg())
        self.assertNotIn("message_thread_id", self.calls[0][1])

    def test_priority_low_is_silent_and_high_is_urgent(self):
        self.ch.send(self.msg("T", 2, "B"))
        self.assertEqual(self.calls[0][1]["disable_notification"], "true")
        self.assertFalse(self.calls[0][1]["text"].startswith("[URGENT]"))
        self.ch.send(self.msg("T", 5, "B"))
        self.assertTrue(self.calls[1][1]["text"].startswith("[URGENT] T"))
        self.assertNotIn("disable_notification", self.calls[1][1])
        self.ch.send(self.msg("T", 4, "B"))
        self.assertFalse(self.calls[2][1]["text"].startswith("[URGENT]"))

    def test_text_is_capped_at_3900(self):
        self.ch.send({"title": "t" * 200, "priority": 5, "tags": [], "body": "b" * 6000})
        self.assertLessEqual(len(self.calls[0][1]["text"]), 3900)

    def test_success_leaves_the_queue_empty(self):
        self.assertTrue(self.ch.send(self.msg()))
        self.assertEqual(self.ch.pending(), [])

    def test_429_queues_and_writes_retry_after_then_respects_it(self):
        self.script = [{"ok": False, "error_code": 429, "parameters": {"retry_after": 30}}]
        self.assertFalse(self.ch.send(self.msg("one")))
        self.assertEqual(len(self.ch.pending()), 1)
        marker = self.qdir / ".retry-after"
        self.assertEqual(int(marker.read_text().strip()), int(NOW.timestamp()) + 30)
        self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o600)
        n = len(self.calls)
        self.assertFalse(self.ch.send(self.msg("two")))      # still cooling down: no call at all
        self.assertEqual(len(self.calls), n)
        self.assertEqual(self.ch.flush(), 0)
        self.assertEqual(len(self.calls), n)
        self.assertEqual(len(self.ch.pending()), 2)
        self.now = NOW + timedelta(seconds=31)
        self.assertEqual(self.ch.flush(), 2)
        self.assertEqual(self.ch.pending(), [])

    def test_429_via_http_error_and_retry_after_is_bounded(self):
        self.script = [tg_http_error(429, "Too Many Requests", retry_after=999999)]
        self.assertFalse(self.ch.send(self.msg()))
        self.assertEqual(int((self.qdir / ".retry-after").read_text()), int(NOW.timestamp()) + 3600)
        self.assertEqual(len(self.ch.pending()), 1)

    def test_400_thread_not_found_resends_to_general_with_prefix(self):
        self.script = [{"ok": False, "error_code": 400,
                        "description": "Bad Request: message thread not found"}]
        self.assertTrue(self.ch.send(self.msg("T", 3, "B")))
        self.assertEqual(len(self.calls), 2)
        self.assertIn("message_thread_id", self.calls[0][1])
        self.assertNotIn("message_thread_id", self.calls[1][1])
        self.assertTrue(self.calls[1][1]["text"].startswith("[sujet fleet introuvable] T"))
        self.assertEqual(self.ch.pending(), [])

    def test_400_thread_twice_is_quarantined(self):
        gone = tg_http_error(400, "Bad Request: message thread not found")
        self.script = [gone, tg_http_error(400, "Bad Request: message thread not found")]
        self.assertFalse(self.ch.send(self.msg()))
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.ch.pending(), [])
        self.assertEqual(len(list(self.qdir.glob("*.bad"))), 1)

    def test_other_400_is_quarantined_without_resend(self):
        self.script = [tg_http_error(400, "Bad Request: chat not found")]
        self.assertFalse(self.ch.send(self.msg()))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(list(self.qdir.glob("*.bad"))), 1)
        self.assertEqual(self.ch.pending(), [])

    def test_transient_failures_keep_the_message_queued(self):
        import http.client
        for exc in (tg_http_error(401), tg_http_error(403), tg_http_error(404), tg_http_error(408),
                    tg_http_error(500), tg_http_error(502), OSError("down"),
                    http.client.BadStatusLine("x"), {"ok": False, "error_code": 401}):
            self.script = [exc]
            self.assertFalse(self.ch.send(self.msg()))
            self.assertEqual(len(self.ch.pending()), 1, msg=type(exc).__name__)
            self.assertEqual(self.ch.flush(), 1)

    def test_401_keeps_the_queue_so_a_rotated_token_heals_it(self):
        self.script = [tg_http_error(401, "Unauthorized")]
        self.ch.send(self.msg("one"))
        self.script = [tg_http_error(401, "Unauthorized")]
        self.ch.send(self.msg("two"))
        self.assertEqual(len(self.ch.pending()), 2)
        self.assertEqual(self.ch.flush(), 2)

    def test_queue_never_holds_token_url_or_chat_id_and_is_private(self):
        self.script = [OSError("down"), tg_http_error(400, "Bad Request: chat not found")]
        self.ch.send(self.msg("leak " + TG_TOKEN, 5, "body " + TG_TOKEN))
        self.ch.send(self.msg("two"))
        self.script = [tg_http_error(429, "x", retry_after=5)]
        self.ch.flush()
        files = [p for p in self.qdir.iterdir() if p.is_file()]
        self.assertTrue(files)
        for p in files:
            text = p.read_text()
            for needle in (TG_TOKEN, "api.telegram.org", TG_CHAT, "bot" + TG_TOKEN.split(":")[0]):
                self.assertNotIn(needle, text, msg=p.name)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600, msg=p.name)
        self.assertEqual(stat.S_IMODE(self.qdir.stat().st_mode), 0o700)

    def test_errors_never_expose_the_url_or_token(self):
        class Boom(Exception):
            pass

        for exc in (Boom("https://api.telegram.org/bot%s/sendMessage" % TG_TOKEN),
                    tg_http_error(500), OSError("https://api.telegram.org/bot%s/x" % TG_TOKEN)):
            self.script = [exc]
            self.assertFalse(self.ch.send(self.msg()))        # no exception escapes
            blob = repr(self.ch.last_error) + str(self.ch.last_error) + repr(self.ch)
            self.assertNotIn(TG_TOKEN, blob)
            self.assertNotIn("api.telegram.org", blob)
            self.assertNotIn(TG_TOKEN, repr(vars(self.ch).get("queue_dir")))
            self.ch.flush()

    def test_default_sender_raises_only_sanitised_errors(self):
        class Opener:
            def open(self, req, timeout=None):
                raise tg_http_error(429, "Too Many Requests", retry_after=12)

        orig = notify._TG_OPENER
        notify._TG_OPENER = Opener()
        try:
            with self.assertRaises(notify.TelegramError) as ctx:
                notify.telegram_sender("https://api.telegram.org/bot%s/sendMessage" % TG_TOKEN,
                                       {"chat_id": TG_CHAT, "text": "x"})
        finally:
            notify._TG_OPENER = orig
        err = ctx.exception
        self.assertEqual((err.code, err.retry_after), (429, 12))
        self.assertNotIn(TG_TOKEN, str(err) + repr(err))
        self.assertIsNone(err.__cause__)
        self.assertIsNone(err.__context__)

    def test_categories_match_agent_alert(self):
        self.assertEqual(notify.CATEGORIES, ("fleet", "agents", "chezmoi", "media"))

    def test_no_redirect_opener_for_telegram(self):
        self.assertTrue(any(isinstance(h, notify._NoRedirect) for h in notify._TG_OPENER.handlers))


class NotifierMultiChannelTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        # The Notifier stays backend-agnostic: two independent channels (here two Telegram
        # channels with their own queues, e.g. two chats) are fanned out to separately.
        self.other_calls, self.tg_calls = [], []
        self.other_up = True

        def other_sender(url, form):
            if not self.other_up:
                raise OSError("down")
            self.other_calls.append(form["text"])
            return OK

        def tg_sender(url, form):
            self.tg_calls.append(form["text"])
            return OK

        self.other = notify.TelegramChannel(TG_TOKEN, TG_CHAT, None, self.root / "other-queue",
                                            sender=other_sender)
        self.tg = notify.TelegramChannel(TG_TOKEN, TG_CHAT, None, self.root / "telegram-queue",
                                         sender=tg_sender)

    def test_broadcasts_to_every_channel(self):
        n = notify.Notifier([self.other, self.tg])
        self.assertTrue(n.send(notify.message("t", 3, [], "b")))
        self.assertEqual(self.other_calls, ["t\nb"])
        self.assertEqual(self.tg_calls, ["t\nb"])

    def test_a_failing_channel_does_not_block_the_other_and_result_is_false(self):
        self.other_up = False
        n = notify.Notifier([self.other, self.tg])
        self.assertFalse(n.send(notify.message("t", 3, [], "b")))
        self.assertEqual(self.tg_calls, ["t\nb"])
        self.assertEqual(len(self.other.pending()), 1)
        self.assertEqual(self.tg.pending(), [])
        self.assertEqual(len(n.pending()), 1)
        self.other_up = True
        self.assertEqual(n.flush(), 1)
        self.assertEqual(n.pending(), [])

    def test_a_channel_that_raises_is_contained_and_never_leaks(self):
        class Bad:
            def send(self, msg):
                raise RuntimeError("https://api.telegram.org/bot%s/sendMessage" % TG_TOKEN)

            def flush(self):
                raise RuntimeError(TG_TOKEN)

            def pending(self):
                return []

        n = notify.Notifier([Bad(), self.tg])
        self.assertFalse(n.send(notify.message("t", 3, [], "b")))
        self.assertEqual(self.tg_calls, ["t\nb"])
        n.flush()
        self.assertNotIn(TG_TOKEN, repr(n.errors) + str(n.errors))
        self.assertEqual(n.errors[0], "RuntimeError")

    def test_reminder_check_accepts_a_multi_channel_notifier(self):
        st = fstate.State(self.root / "st", "REDACTED-HOST")
        n = notify.Notifier([self.other, self.tg])
        self.assertTrue(notify.reminder_check(st, n, now=NOW))
        self.assertEqual(len(self.tg_calls), 1)

    def test_flock_queue_two_threads_deliver_each_message_once(self):
        import threading
        sent = []
        lock = threading.Lock()

        def sender(url, form):
            with lock:
                sent.append(form["text"])
            return {"ok": True}

        down = {"v": True}

        def flaky(url, form):
            if down["v"]:
                raise OSError("down")
            return sender(url, form)

        seed = notify.TelegramChannel(TG_TOKEN, TG_CHAT, None, self.root / "tq", sender=flaky)
        for i in range(5):
            seed.send({"title": "m%d" % i, "priority": 3, "tags": [], "body": ""})
        down["v"] = False
        chans = [notify.TelegramChannel(TG_TOKEN, TG_CHAT, None, self.root / "tq", sender=sender)
                 for _ in range(2)]
        threads = [threading.Thread(target=c.flush) for c in chans]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(s.strip() for s in sent), ["m%d" % i for i in range(5)])


class ResolveTelegramTest(unittest.TestCase):
    CFG = {"token_ref": "op://Infra/Telegram/bot-token", "chat_ref": "op://Infra/Telegram/chat-id",
           "thread_ref": "op://Infra/Telegram/thread-fleet"}

    def runner(self, values):
        self.asked = []

        def run(args):
            self.asked.append(args[-1])
            v = values.get(args[-1])
            if v is None:
                raise OSError("op failed")
            return v + "\n"

        return run

    def test_env_overrides_win_and_op_is_not_called(self):
        env = {"FLEET_TELEGRAM_TOKEN": TG_TOKEN, "FLEET_TELEGRAM_CHAT_ID": TG_CHAT,
               "FLEET_TELEGRAM_THREAD_ID": "12"}
        got, why = notify.resolve_telegram(self.CFG, env, self.runner({}))
        self.assertEqual(got, {"token": TG_TOKEN, "chat_id": TG_CHAT, "thread_id": "12"})
        self.assertEqual(why, "")
        self.assertEqual(self.asked, [])

    def test_op_read_of_the_three_references(self):
        run = self.runner({self.CFG["token_ref"]: TG_TOKEN, self.CFG["chat_ref"]: TG_CHAT,
                           self.CFG["thread_ref"]: "5"})
        got, _ = notify.resolve_telegram(self.CFG, {}, run)
        self.assertEqual(got["thread_id"], "5")
        self.assertEqual(sorted(self.asked), sorted(self.CFG.values()))

    def test_thread_is_optional(self):
        run = self.runner({self.CFG["token_ref"]: TG_TOKEN, self.CFG["chat_ref"]: TG_CHAT})
        got, _ = notify.resolve_telegram(self.CFG, {}, run)
        self.assertEqual(got["thread_id"], "")

    def test_invalid_values_give_none_and_a_reason_without_the_value(self):
        cases = [
            ({"FLEET_TELEGRAM_TOKEN": "123456:short", "FLEET_TELEGRAM_CHAT_ID": TG_CHAT}, "123456:short"),
            ({"FLEET_TELEGRAM_TOKEN": TG_TOKEN, "FLEET_TELEGRAM_CHAT_ID": "-4242"}, "-4242"),
            ({"FLEET_TELEGRAM_TOKEN": TG_TOKEN, "FLEET_TELEGRAM_CHAT_ID": TG_CHAT,
              "FLEET_TELEGRAM_THREAD_ID": "12ab"}, "12ab"),
        ]
        for env, secret in cases:
            got, why = notify.resolve_telegram(self.CFG, env, self.runner({}))
            self.assertIsNone(got)
            self.assertTrue(why)
            self.assertNotIn(secret, why)
            self.assertNotIn(TG_TOKEN, why)

    def test_missing_config_or_failed_op_gives_none(self):
        self.assertIsNone(notify.resolve_telegram({}, {}, self.runner({}))[0])
        self.assertIsNone(notify.resolve_telegram(self.CFG, {}, self.runner({}))[0])
        self.assertIsNone(notify.resolve_telegram(self.CFG, {}, None)[0])


class TelegramMaskingTest(unittest.TestCase):
    def test_bare_token_url_and_json_are_masked(self):
        for text in (
            "token is " + TG_TOKEN + " ok",
            "https://api.telegram.org/bot%s/sendMessage" % TG_TOKEN,
            json.dumps({"url": "https://api.telegram.org/bot%s/x" % TG_TOKEN, "n": 1}),
        ):
            out = schema.mask_secrets(text)
            self.assertNotIn(TG_TOKEN, out)
            self.assertNotIn(TG_TOKEN.split(":")[1], out)
            self.assertIn("[MASKED]", out)
            out = schema.mask_secrets(text, keyval=False)
            self.assertNotIn(TG_TOKEN.split(":")[1], out)

    def test_timestamps_are_not_masked(self):
        for text in ("12:34:56", "2026-11-24T17:57:00", "at 2026-11-24T17:57:00Z uptime 100:23:45"):
            self.assertEqual(schema.mask_secrets(text), text)

    def test_legacy_tk_token_is_still_masked(self):
        self.assertNotIn(FAKE_TOKEN, schema.mask_secrets("x " + FAKE_TOKEN))


class ReviewFixRound1Test(unittest.TestCase):
    """Round-1 review fixes: no exception chaining of token-bearing errors, bounded op output,
    Notifier edge cases."""

    def _sender_error(self, raiser):
        import traceback

        class Opener:
            def open(self, req, timeout=None):
                raiser()

        orig = notify._TG_OPENER
        notify._TG_OPENER = Opener()
        try:
            with self.assertRaises(notify.TelegramError) as ctx:
                notify.telegram_sender("https://api.telegram.org/bot%s/sendMessage" % TG_TOKEN,
                                       {"chat_id": TG_CHAT, "text": "x"})
        finally:
            notify._TG_OPENER = orig
        exc = ctx.exception
        self.assertIsNone(exc.__context__)
        self.assertIsNone(exc.__cause__)
        blob = repr(exc) + str(exc) + "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        self.assertNotIn(TG_TOKEN, blob)
        self.assertNotIn("api.telegram.org", blob)
        return exc

    def test_sender_http_error_has_no_context(self):
        def raiser():
            raise tg_http_error(429, "slow", retry_after=5)
        exc = self._sender_error(raiser)
        self.assertEqual((exc.code, exc.retry_after), (429, 5))

    def test_sender_network_error_has_no_context(self):
        import urllib.error

        def raiser():
            raise urllib.error.URLError("https://api.telegram.org/bot%s/x" % TG_TOKEN)
        self.assertEqual(self._sender_error(raiser).code, 0)

    def test_sender_unreadable_reply_has_no_context(self):
        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):
                return b"\xff not json"

        class Opener:
            def open(self, req, timeout=None):
                return Resp()

        orig = notify._TG_OPENER
        notify._TG_OPENER = Opener()
        try:
            with self.assertRaises(notify.TelegramError) as ctx:
                notify.telegram_sender("https://x/bot" + TG_TOKEN, {})
        finally:
            notify._TG_OPENER = orig
        self.assertIsNone(ctx.exception.__context__)
        self.assertIsNone(ctx.exception.__cause__)

    def test_op_runner_caps_stdout(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        fake = Path(d) / "fakeop"
        fake.write_text("#!/bin/sh\nhead -c 200000 /dev/zero | tr '\\0' 'A'\n")
        fake.chmod(0o755)
        out = notify.default_op_runner(["op", "read", "op://Infra/X/y"], {"FLEET_OP": str(fake)})
        self.assertLessEqual(len(out), 4096)
        self.assertGreater(len(out), 0)

    def test_op_runner_failure_raises_oserror(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        fake = Path(d) / "fakeop"
        fake.write_text("#!/bin/sh\necho secret\nexit 1\n")
        fake.chmod(0o755)
        with self.assertRaises(OSError):
            notify.default_op_runner(["op", "read", "op://Infra/X/y"], {"FLEET_OP": str(fake)})

    def test_empty_notifier_getattr_raises_attribute_error(self):
        n = notify.Notifier([])
        with self.assertRaises(AttributeError):
            n.token
        self.assertFalse(hasattr(n, "token"))

    def test_setting_sender_does_not_overwrite_a_telegram_sender(self):
        with tempfile.TemporaryDirectory() as d:
            tg_sender = lambda url, form: {"ok": True}  # noqa: E731
            tg = notify.TelegramChannel(TG_TOKEN, TG_CHAT, None, Path(d) / "tq", sender=tg_sender)
            n = notify.Notifier([tg])
            n.sender = lambda *a: None
            self.assertIs(tg.sender, tg_sender)

    def test_errors_are_bounded(self):
        class Boom:
            def send(self, msg):
                raise RuntimeError("x")

            def flush(self):
                raise RuntimeError("x")

        n = notify.Notifier([Boom()])
        for _ in range(200):
            n.send({})
        self.assertLessEqual(len(n.errors), 50)

    def test_transient_failure_on_thread_resend_stays_queued(self):
        with tempfile.TemporaryDirectory() as d:
            script = [tg_http_error(400, "Bad Request: message thread not found"),
                      tg_http_error(500, "boom")]

            def sender(url, form):
                raise script.pop(0)

            ch = notify.TelegramChannel(TG_TOKEN, TG_CHAT, "7", Path(d) / "tq", sender=sender)
            self.assertFalse(ch.send(notify.message("T", 3, [], "B")))
            self.assertEqual(len(ch.pending()), 1)
            self.assertEqual(list((Path(d) / "tq").glob("*.bad")), [])


TG_REFS = [
    "op://Infra/Telegram/bot-token",
    "op://Infra/Telegram/chat-id",
    "op://Infra/Telegram/thread-fleet",
]


class SecretReaderBase(unittest.TestCase):
    """Fake ``secret-read`` executables: they log argv/stdin and never touch a network."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(
            lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True)
        )
        self.addCleanup(notify.clear_secret_cache)
        notify.clear_secret_cache()
        self.argv_log = self.tmp / "argv.log"
        self.stdin_log = self.tmp / "stdin.log"

    def script(self, name, body):
        path = self.tmp / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
        return str(path)

    def fake_secret_read(self, results, rc=0):
        """Single mode: echoes a value. Batch mode: logs stdin, prints the JSON, exits rc."""
        payload = self.tmp / "batch.json"
        payload.write_text(json.dumps(results))
        return self.script(
            "secret-read",
            'echo "$#:$*" >> %s\nif [ "$1" = "--batch" ]; then cat >> %s; cat %s; exit %d; fi\n'
            'echo "single-value"\n' % (self.argv_log, self.stdin_log, payload, rc),
        )

    def calls(self):
        return self.argv_log.read_text().splitlines() if self.argv_log.exists() else []


class SecretRunnerOrder(SecretReaderBase):
    def test_secret_read_override_receives_exactly_the_reference(self):
        fake = self.fake_secret_read({})
        out = notify.default_op_runner(
            ["op", "read", "op://Infra/X/y"],
            {"FLEET_SECRET_READ": fake, "FLEET_OP": "/nonexistent"},
        )
        self.assertEqual(out.strip(), "single-value")
        self.assertEqual(self.calls(), ["1:op://Infra/X/y"])

    def test_fleet_op_receives_read_and_the_reference(self):
        fake = self.script("fakeop", 'echo "$#:$*" >> %s\necho v\n' % self.argv_log)
        notify.default_op_runner(
            ["op", "read", "op://Infra/X/y"], {"FLEET_OP": fake, "HOME": str(self.tmp)}
        )
        self.assertEqual(self.calls(), ["2:read op://Infra/X/y"])

    def test_default_binary_under_home_when_no_override(self):
        (self.tmp / ".local/bin").mkdir(parents=True)
        fake = self.fake_secret_read({})
        os.replace(fake, str(self.tmp / ".local/bin/secret-read"))
        out = notify.default_op_runner(
            ["op", "read", "op://Infra/X/y"], {"HOME": str(self.tmp)}
        )
        self.assertEqual(out.strip(), "single-value")
        self.assertEqual(self.calls(), ["1:op://Infra/X/y"])

    def test_path_lookup_when_nothing_else(self):
        from unittest import mock
        fake = Path(self.fake_secret_read({}))
        home = self.tmp / "emptyhome"
        home.mkdir()
        path = str(fake.parent) + os.pathsep + os.environ.get("PATH", "")
        with mock.patch.dict(os.environ, {"PATH": path}):
            out = notify.default_op_runner(["op", "read", "op://Infra/X/y"], {"HOME": str(home)})
        self.assertEqual(out.strip(), "single-value")

    def test_failure_message_has_no_reference_or_value(self):
        fake = self.script("secret-read", "echo leaked-value\nexit 3\n")
        with self.assertRaises(OSError) as ctx:
            notify.default_op_runner(
                ["op", "read", "op://Infra/Secret/ref"], {"FLEET_SECRET_READ": fake}
            )
        self.assertNotIn("op://", str(ctx.exception))
        self.assertNotIn("leaked-value", str(ctx.exception))

    def test_output_cap_applies_to_secret_read(self):
        fake = self.script("secret-read", "head -c 200000 /dev/zero | tr '\\0' 'A'\n")
        out = notify.default_op_runner(
            ["op", "read", "op://Infra/X/y"], {"FLEET_SECRET_READ": fake}
        )
        self.assertLessEqual(len(out), notify.OP_OUTPUT_CAP)

    def test_timeout_constant_is_40_and_kills_a_sleeper(self):
        self.assertEqual(notify.SECRET_TIMEOUT, 40)
        fake = self.script("secret-read", "exec sleep 30\n")
        orig = notify.SECRET_TIMEOUT
        notify.SECRET_TIMEOUT = 0.3
        self.addCleanup(setattr, notify, "SECRET_TIMEOUT", orig)
        with self.assertRaises(OSError):
            notify.default_op_runner(
                ["op", "read", "op://Infra/X/y"], {"FLEET_SECRET_READ": fake}
            )


class SecretRefValidation(SecretReaderBase):
    BAD = [
        "op://Infra/X/y\n--evil",
        "op://Infra/X y",
        "--batch",
        "-op://Infra/X/y",
        "op://",
        "op://Infra/X/y\n",
        "",
    ]

    def test_runner_rejects_invalid_refs_without_calling_anything(self):
        fake = self.fake_secret_read({})
        for bad in self.BAD:
            with self.assertRaises(OSError) as ctx:
                notify.default_op_runner(["op", "read", bad], {"FLEET_SECRET_READ": fake})
            self.assertNotIn("op://", str(ctx.exception))
        self.assertEqual(self.calls(), [])

    def test_prefetch_drops_invalid_refs_from_stdin_and_marks_them_failed(self):
        good = TG_REFS[0]
        fake = self.fake_secret_read({good: {"ok": True, "value": "v0"}})
        env = {"FLEET_SECRET_READ": fake}
        notify.prefetch_secrets([good, "op://Infra/X/y\n--evil", "-x"], env)
        self.assertEqual(self.stdin_log.read_text().split(), [good])
        self.assertEqual(notify.default_op_runner(["op", "read", good], env).strip(), "v0")
        with self.assertRaises(OSError):
            notify.default_op_runner(["op", "read", "-x"], env)
        self.assertEqual(self.calls(), ["1:--batch"])

    def test_prefetch_with_only_invalid_refs_makes_no_call(self):
        fake = self.fake_secret_read({})
        notify.prefetch_secrets(["op://a\nb"], {"FLEET_SECRET_READ": fake})
        self.assertEqual(self.calls(), [])

    def test_stdin_closed_when_write_raises(self):
        closed = []

        class Stdin:
            def write(self, _):
                raise BrokenPipeError()

            def close(self):
                closed.append(True)

        class Proc:
            stdin = Stdin()
            stdout = None

            def __init__(self, *a, **k):
                pass

            def poll(self):
                return 0

            def wait(self):
                return 0

            def kill(self):
                pass

        orig = notify.subprocess.Popen
        notify.subprocess.Popen = Proc
        self.addCleanup(setattr, notify.subprocess, "Popen", orig)
        notify._run_capped(["x"], 10, b"data")
        self.assertEqual(closed, [True])


class SecretPrefetch(SecretReaderBase):
    def env(self, fake):
        return {"FLEET_SECRET_READ": fake}

    def test_one_batch_call_no_ref_or_value_in_argv_then_served_from_cache(self):
        results = {r: {"ok": True, "value": "v%d" % i} for i, r in enumerate(TG_REFS)}
        fake = self.fake_secret_read(results)
        env = self.env(fake)
        notify.prefetch_secrets(TG_REFS + [TG_REFS[0]], env)
        self.assertEqual(self.calls(), ["1:--batch"])
        self.assertEqual(sorted(self.stdin_log.read_text().split()), sorted(TG_REFS))
        for i, ref in enumerate(TG_REFS):
            self.assertEqual(
                notify.default_op_runner(["op", "read", ref], env).strip(), "v%d" % i
            )
        self.assertEqual(self.calls(), ["1:--batch"])  # still exactly one call

    def test_cache_is_in_memory_only_and_cleared(self):
        fake = self.fake_secret_read({TG_REFS[0]: {"ok": True, "value": "v0"}})
        notify.prefetch_secrets(TG_REFS[:1], self.env(fake))
        notify.clear_secret_cache()
        notify.default_op_runner(["op", "read", TG_REFS[0]], self.env(fake))
        self.assertEqual(
            self.calls(), ["1:--batch", "1:" + TG_REFS[0]]
        )  # unit read: cache gone

    def test_missing_reference_fails_only_its_consumer(self):
        ha = "op://Infra/Fleet/ha-site-token"
        results = {r: {"ok": True, "value": "v"} for r in TG_REFS}
        results[ha] = {"ok": False, "reason": "not-found"}
        fake = self.fake_secret_read(results, rc=4)
        env = self.env(fake)
        notify.prefetch_secrets(TG_REFS + [ha], env)
        with self.assertRaises(OSError) as ctx:
            notify.default_op_runner(["op", "read", ha], env)
        self.assertNotIn("op://", str(ctx.exception))
        for ref in TG_REFS:
            self.assertEqual(
                notify.default_op_runner(["op", "read", ref], env).strip(), "v"
            )
        self.assertEqual(
            self.calls(), ["1:--batch"]
        )  # no unit read for a batch reference

    def test_global_failure_marks_every_reference_without_retry(self):
        fake = self.fake_secret_read({}, rc=3)
        env = self.env(fake)
        notify.prefetch_secrets(TG_REFS, env)
        for ref in TG_REFS:
            with self.assertRaises(OSError):
                notify.default_op_runner(["op", "read", ref], env)
        self.assertEqual(self.calls(), ["1:--batch"])

    def test_invalid_json_is_a_global_failure(self):
        fake = self.script("secret-read", "cat >/dev/null\necho 'not json'\n")
        notify.prefetch_secrets(TG_REFS, self.env(fake))
        with self.assertRaises(OSError):
            notify.default_op_runner(["op", "read", TG_REFS[0]], self.env(fake))

    def test_fleet_op_override_skips_the_batch(self):
        fake = self.script("fakeop", 'echo "$*" >> %s\necho v\n' % self.argv_log)
        env = {"FLEET_OP": fake}
        notify.prefetch_secrets(TG_REFS, env)
        self.assertEqual(self.calls(), [])
        self.assertEqual(
            notify.default_op_runner(["op", "read", TG_REFS[0]], env).strip(), "v"
        )
        self.assertEqual(self.calls(), ["read " + TG_REFS[0]])

    def test_no_references_no_call(self):
        fake = self.fake_secret_read({})
        notify.prefetch_secrets([], self.env(fake))
        self.assertEqual(self.calls(), [])

    def test_timeout_kills_a_sleeping_batch(self):
        fake = self.script("secret-read", "exec sleep 30\n")
        orig = notify.SECRET_TIMEOUT
        notify.SECRET_TIMEOUT = 0.3
        self.addCleanup(setattr, notify, "SECRET_TIMEOUT", orig)
        notify.prefetch_secrets(TG_REFS, self.env(fake))
        with self.assertRaises(OSError):
            notify.default_op_runner(["op", "read", TG_REFS[0]], self.env(fake))

    def test_output_cap_64k_is_a_global_failure(self):
        fake = self.script(
            "secret-read", "cat >/dev/null\nhead -c 200000 /dev/zero | tr '\\0' 'A'\n"
        )
        notify.prefetch_secrets(TG_REFS, self.env(fake))
        with self.assertRaises(OSError):
            notify.default_op_runner(["op", "read", TG_REFS[0]], self.env(fake))


class RunPrefetch(SecretReaderBase):
    """One secret-read call per run, whatever the consumers (Telegram, OPNsense, Home Assistant)."""

    DATA = {
        "telegram": {
            "token_ref": TG_REFS[0],
            "chat_ref": TG_REFS[1],
            "thread_ref": TG_REFS[2],
        },
        "hosts": {
            "fw": {"kind": "opnsense"},
            "ha1": {"kind": "homeassistant"},
            "l1": {"kind": "chezmoi-linux"},
        },
        "api": {
            "fw": {
                "url": "https://fw",
                "key_ref": "op://Infra/Fleet/opnsense-api-key",
                "secret_ref": "op://Infra/Fleet/opnsense-api-secret",
            },
            "ha1": {"url": "https://ha", "token_ref": "op://Infra/Fleet/ha-site-token"},
            "ha2": {
                "url": "https://ha2",
                "token_ref": "op://Infra/Fleet/ha-other-token",
            },
        },
    }

    def results(self):
        res = {
            TG_REFS[0]: {"ok": True, "value": TG_TOKEN},
            TG_REFS[1]: {"ok": True, "value": TG_CHAT},
            TG_REFS[2]: {"ok": True, "value": "7"},
        }
        res["op://Infra/Fleet/opnsense-api-key"] = {"ok": True, "value": "k"}
        res["op://Infra/Fleet/opnsense-api-secret"] = {"ok": True, "value": "s"}
        res["op://Infra/Fleet/ha-site-token"] = {"ok": True, "value": "t"}
        return res

    def test_refs_are_those_of_the_targets_plus_telegram(self):
        import orchestrate

        refs = orchestrate.run_secret_refs(self.DATA, {}, ["fw", "ha1", "l1"])
        self.assertEqual(
            sorted(refs),
            sorted(
                TG_REFS
                + [
                    "op://Infra/Fleet/opnsense-api-key",
                    "op://Infra/Fleet/opnsense-api-secret",
                    "op://Infra/Fleet/ha-site-token",
                ]
            ),
        )

    def test_env_overrides_drop_the_telegram_references(self):
        import orchestrate

        env = {
            "FLEET_TELEGRAM_TOKEN": "x",
            "FLEET_TELEGRAM_CHAT_ID": "y",
            "FLEET_TELEGRAM_THREAD_ID": "1",
        }
        self.assertEqual(orchestrate.run_secret_refs(self.DATA, env, ["l1"]), [])

    def test_one_call_serves_telegram_opnsense_and_ha(self):
        import api_opnsense
        import orchestrate

        fake = self.fake_secret_read(self.results())
        env = {"FLEET_SECRET_READ": fake}
        orchestrate.prefetch_run_secrets(self.DATA, env, ["fw", "ha1", "l1"])
        runner = lambda a: notify.default_op_runner(a, env)  # noqa: E731
        settings, why = notify.resolve_telegram(self.DATA["telegram"], {}, runner)
        self.assertIsNotNone(settings, why)
        ctx = api_opnsense.ApiContext(env=env)
        self.assertEqual(
            api_opnsense.read_secret(ctx, "op://Infra/Fleet/opnsense-api-key"), "k"
        )
        self.assertEqual(
            api_opnsense.read_secret(ctx, "op://Infra/Fleet/ha-site-token"), "t"
        )
        self.assertEqual(self.calls(), ["1:--batch"])

    def test_failed_batch_is_still_one_call(self):
        import api_opnsense
        import orchestrate

        fake = self.fake_secret_read({}, rc=3)
        env = {"FLEET_SECRET_READ": fake}
        orchestrate.prefetch_run_secrets(self.DATA, env, ["fw", "ha1"])
        for ref in TG_REFS:
            with self.assertRaises(OSError):
                notify.default_op_runner(["op", "read", ref], env)
        with self.assertRaises(api_opnsense.ApiError):
            api_opnsense.read_secret(
                api_opnsense.ApiContext(env=env), "op://Infra/Fleet/ha-site-token"
            )
        self.assertEqual(self.calls(), ["1:--batch"])

    def test_missing_ha_token_skips_ha_but_telegram_alert_goes_out(self):
        import api_opnsense
        import orchestrate

        res = self.results()
        res["op://Infra/Fleet/ha-site-token"] = {"ok": False, "reason": "not-found"}
        fake = self.fake_secret_read(res, rc=4)
        env = {"FLEET_SECRET_READ": fake}
        orchestrate.prefetch_run_secrets(self.DATA, env, ["fw", "ha1"])
        with self.assertRaises(api_opnsense.ApiError) as ctx:
            api_opnsense.read_secret(
                api_opnsense.ApiContext(env=env), "op://Infra/Fleet/ha-site-token"
            )
        self.assertNotIn("op://", str(ctx.exception))
        runner = lambda a: notify.default_op_runner(a, env)  # noqa: E731
        settings, why = notify.resolve_telegram(self.DATA["telegram"], {}, runner)
        self.assertIsNotNone(settings, why)
        calls = []
        ch = notify.TelegramChannel(
            settings["token"],
            settings["chat_id"],
            settings["thread_id"],
            self.tmp / "tq",
            sender=lambda url, form: calls.append(form) or {"ok": True},
        )
        self.assertTrue(ch.send(notify.message("T", 4, [], "B")))
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.calls(), ["1:--batch"])

    def test_no_reference_in_play_makes_no_call(self):
        import orchestrate

        fake = self.fake_secret_read({})
        data = {"hosts": {"l1": {"kind": "chezmoi-linux"}}}
        orchestrate.prefetch_run_secrets(data, {"FLEET_SECRET_READ": fake}, ["l1"])
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
