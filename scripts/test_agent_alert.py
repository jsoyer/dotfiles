#!/usr/bin/env python3
"""agent-alert: backend-agnostic push alerts (Telegram) for the agent stacks.

A fake curl records argv, the --config stdin and the files the config refers to,
so we can assert payloads AND that no secret ever reaches argv (visible in `ps`).
Python 3.9-compatible, stdlib only.
"""

import os
import re
import shutil
import stat
import unittest

from test_t3_paseo import LOGGER, BIN, ROOT, SandboxCase

FAKE_CURL = (
    LOGGER
    + r"""
# Records every call as curl.<n>.{argv,stdin,body}; curl.{argv,stdin,body} = last call.
n=$(cat "$STUB_DIR/curl.n" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "$STUB_DIR/curl.n"
echo "$*" > "$STUB_DIR/curl.argv"
cat > "$STUB_DIR/curl.stdin"
: > "$STUB_DIR/curl.body"
for f in $(sed -n 's/^data[-a-z]* = ".*@\(\/[^"]*\)"$/\1/p' "$STUB_DIR/curl.stdin"); do
  cat "$f" >> "$STUB_DIR/curl.body"
done
cp "$STUB_DIR/curl.argv" "$STUB_DIR/curl.$n.argv"
cp "$STUB_DIR/curl.stdin" "$STUB_DIR/curl.$n.stdin"
cp "$STUB_DIR/curl.body" "$STUB_DIR/curl.$n.body"
if grep -q 'api.telegram.org' "$STUB_DIR/curl.stdin"; then
  rc="${CURL_RC_TG:-${CURL_RC:-0}}"
  t=$(cat "$STUB_DIR/curl.tgn" 2>/dev/null || echo 0); t=$((t+1)); echo "$t" > "$STUB_DIR/curl.tgn"
  code=200
  if [ -n "$TG_SEQ" ]; then code=$(echo "$TG_SEQ" | tr , ' ' | cut -d' ' -f"$t"); fi
  out=""
  while [ $# -gt 0 ]; do if [ "$1" = "-o" ]; then out="$2"; fi; shift; done
  if [ -n "$out" ] && [ -n "$TG_BODY" ]; then printf '%s' "$TG_BODY" > "$out"; fi
  [ "$rc" = 0 ] && printf '%s' "$code"
  exit "$rc"
fi
exit "${CURL_RC:-0}"
"""
)

BSD_STAT = (
    "#!/bin/sh\n"
    '[ "$1" = "-c" ] && { echo "stat: illegal option -- c" >&2; exit 1; }\n'
    '[ "$1" = "-f" ] && [ "$2" = "%%Lp" ] && exec %s -c %%a "$3"\n'
    "exit 1\n"
)

# Built at runtime so no token-shaped literal lives in the repo (invariant).
TG_TOKEN = "123456789" + ":" + "SECRET" + "x" * 30
CHAT = "-1001234567890"
# The removed push backend, built at runtime so the end-of-backend grep stays empty.
REMOVED = "nt" + "fy"
LEGACY_TOKEN = "tk_" + "secretlegacy"
LEGACY_URL_KEY = "ALERT_%s_URL" % REMOVED.upper()
LEGACY_TOKEN_KEY = "ALERT_%s_TOKEN" % REMOVED.upper()

TG_CONF = (
    'ALERT_BACKEND="telegram"\nALERT_TELEGRAM_BOT_TOKEN="%s"\n'
    'ALERT_TELEGRAM_CHAT_ID="%s"\n' % (TG_TOKEN, CHAT)
)


class AgentAlert(SandboxCase):
    def box(self, conf=None, mode=0o600, env=None):
        sb = self.sandbox(extra_env=env)
        (sb.stubs / "curl").write_text(FAKE_CURL)
        (sb.stubs / "curl").chmod(0o755)
        if conf is not None:
            path = sb.tmp / "alert.conf"
            path.write_text(conf)
            path.chmod(mode)
            sb.env["AGENT_ALERT_CONF"] = str(path)
        return sb

    @staticmethod
    def argv(sb):
        return (sb.stubs / "curl.argv").read_text()

    @staticmethod
    def sent(sb):
        return (sb.stubs / "curl.stdin").read_text()

    @staticmethod
    def body(sb):
        return (sb.stubs / "curl.body").read_text()

    def assert_no_secret(self, sb, r, *secrets):
        seen = (
            (sb.stubs / "curl.argv").read_text()
            if (sb.stubs / "curl.argv").exists()
            else ""
        )
        for s in secrets:
            self.assertNotIn(s, seen, "secret leaked into curl argv")
            self.assertNotIn(s, r.stdout + r.stderr, "secret printed")

    def test_legacy_push_keys_fail_loud_and_send_nothing(self):
        # Removed backend: a host still configured only for it must not lose the
        # alert silently: ERROR in the journal, message printed, nothing sent.
        for conf in (
            '%s="https://push.example/t"\n%s="%s"\n'
            % (LEGACY_URL_KEY, LEGACY_TOKEN_KEY, LEGACY_TOKEN),
            'ORCA_ALERT_URL="https://push.example/old"\nORCA_ALERT_TOKEN="%s"\n'
            % LEGACY_TOKEN,
            'ALERT_BACKEND="%s"\n' % REMOVED,
        ):
            sb = self.box(conf)
            r = sb.run("agent-alert", "--title", "T", "legacy msg")
            self.assertEqual(r.returncode, 0, conf)
            self.assertIn("ERROR: no usable alert backend", r.stderr, conf)
            self.assertIn("legacy msg", r.stderr, conf)
            self.assertNotIn("curl", sb.calls(), conf)
            self.assert_no_secret(sb, r, LEGACY_TOKEN)
            self.assertEqual(sb.run("agent-alert", "--strict", "m").returncode, 1, conf)

    def test_legacy_orca_conf_is_not_read_but_reported(self):
        sb = self.box()
        legacy = sb.tmp / "orca-alert.conf"
        legacy.write_text('ORCA_ALERT_URL="https://push.example/old"\n')
        legacy.chmod(0o600)
        sb.env["AGENT_ALERT_LEGACY_CONF"] = str(legacy)
        r = sb.run("agent-alert", "msg")
        self.assertEqual(r.returncode, 0)
        self.assertIn("ERROR: no usable alert backend", r.stderr)
        self.assertIn("orca-alert.conf", r.stderr)
        self.assertNotIn("curl", sb.calls())

    def test_unreadable_system_conf_is_reported_not_silent(self):
        # A user-level caller (agents-update, chezmoi-autoupdate) on a host where
        # only the root-only /etc/agent-alert.conf exists must not fall to
        # backend=none quietly: it is told which config it is missing.
        if os.geteuid() == 0:
            self.skipTest("root reads mode 000 files")
        sb = self.box()
        system = sb.tmp / "agent-alert.conf"
        system.write_text(TG_CONF)
        system.chmod(0o000)
        sb.env["AGENT_ALERT_SYSTEM_CONF"] = str(system)
        r = sb.run("agent-alert", "--title", "T", "lost msg")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ERROR: %s not readable by" % system, r.stderr)
        self.assertIn("alert NOT delivered", r.stderr)
        self.assertIn("dotfiles-generated-config alert", r.stderr)
        self.assertIn("agent-alert --configure", r.stderr)
        self.assertIn("lost msg", r.stderr)
        self.assertNotIn("curl", sb.calls())
        self.assertEqual(sb.run("agent-alert", "--strict", "m").returncode, 1)

    def test_unreadable_system_conf_is_fine_when_the_user_conf_works(self):
        if os.geteuid() == 0:
            self.skipTest("root reads mode 000 files")
        sb = self.box()
        system = sb.tmp / "agent-alert.conf"
        system.write_text(TG_CONF)
        system.chmod(0o000)
        sb.env["AGENT_ALERT_SYSTEM_CONF"] = str(system)
        user = sb.home / ".config/agent-alert.conf"
        user.parent.mkdir(parents=True)
        user.write_text(TG_CONF)
        user.chmod(0o600)
        r = sb.run("agent-alert", "msg")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("not readable", r.stderr)
        self.assertIn("api.telegram.org", self.sent(sb))

    def test_no_config_at_all_stays_quiet(self):
        # Nothing configured anywhere is an explicit choice (journal only), not an error.
        sb = self.box()
        sb.env["AGENT_ALERT_SYSTEM_CONF"] = str(sb.tmp / "absent.conf")
        r = sb.run("agent-alert", "msg")
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("ERROR", r.stderr)

    def test_telegram_payload(self):
        sb = self.box(
            'ALERT_BACKEND="telegram"\nALERT_TELEGRAM_BOT_TOKEN="%s"\n'
            'ALERT_TELEGRAM_CHAT_ID="%s"\n' % (TG_TOKEN, CHAT)
        )
        r = sb.run("agent-alert", "--title", "Orca down", "line one")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = self.sent(sb)
        self.assertIn(
            'url = "https://api.telegram.org/bot%s/sendMessage"' % TG_TOKEN, out
        )
        self.assertIn('data-urlencode = "chat_id=%s"' % CHAT, out)
        body = self.body(sb)
        self.assertRegex(body, r"^\[.+\] Orca down\nline one$")
        self.assert_no_secret(sb, r, TG_TOKEN)

    def test_telegram_text_truncated(self):
        sb = self.box(
            'ALERT_BACKEND="telegram"\nALERT_TELEGRAM_BOT_TOKEN="%s"\n'
            'ALERT_TELEGRAM_CHAT_ID="%s"\n' % (TG_TOKEN, CHAT)
        )
        r = sb.run("agent-alert", "x" * 6000)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLessEqual(len(self.body(sb)), 3900)

    def test_message_from_stdin(self):
        sb = self.box(TG_CONF)
        r = sb.run("agent-alert", "--title", "S", stdin="from stdin\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("from stdin", self.body(sb))

    def test_insecure_config_with_token_is_skipped(self):
        sb = self.box(TG_CONF, mode=0o644)
        r = sb.run("agent-alert", "msg")
        self.assertEqual(r.returncode, 0)
        self.assertIn("skipping", r.stderr)
        self.assertNotIn("curl", sb.calls())  # fell back to backend none
        self.assert_no_secret(sb, r, TG_TOKEN)

    def test_group_readable_config_without_token_is_fine(self):
        # Token from the environment, the file itself holds no secret.
        sb = self.box(
            'ALERT_BACKEND="telegram"\nALERT_TELEGRAM_CHAT_ID="%s"\n' % CHAT,
            mode=0o644,
            env={"ALERT_TELEGRAM_BOT_TOKEN": TG_TOKEN},
        )
        self.assertEqual(sb.run("agent-alert", "msg").returncode, 0)
        self.assertIn("curl", sb.calls())

    def test_backend_none_is_journal_only(self):
        sb = self.box('ALERT_BACKEND="none"\nALERT_TELEGRAM_CHAT_ID="%s"\n' % CHAT)
        r = sb.run("agent-alert", "--title", "T", "quiet")
        self.assertEqual(r.returncode, 0)
        self.assertIn("quiet", r.stderr)
        self.assertNotIn("curl", sb.calls())

    def test_send_failure_is_soft_unless_strict(self):
        sb = self.box(TG_CONF, env={"CURL_RC": "22"})
        r = sb.run("agent-alert", "msg")
        self.assertEqual(r.returncode, 0)
        self.assertIn("failed to send", r.stderr)
        self.assertEqual(sb.run("agent-alert", "--strict", "msg").returncode, 1)
        self.assertEqual(sb.run("agent-alert", "--test").returncode, 1)

    def test_report_classifies_delivery(self):
        for config, env, code, fields in [
            (TG_CONF, {}, 0, "ok backend=telegram reason=-"),
            (TG_CONF, {"TG_SEQ": "503"}, 1, "fail backend=telegram reason=http-503"),
            (TG_CONF, {"CURL_RC": "7"}, 1, "fail backend=telegram reason=network"),
            ('ALERT_BACKEND="none"\n', {}, 1, "fail backend=none reason=no-backend"),
        ]:
            with self.subTest(fields=fields):
                run = self.box(config, env=env).run("agent-alert", "--report", "message")
                self.assertEqual(run.returncode, code)
                self.assertEqual(run.stderr.splitlines()[-1], "alert result=" + fields)

    def test_test_mode_reports_backend_without_secrets(self):
        sb = self.box(
            'ALERT_BACKEND="telegram"\nALERT_TELEGRAM_BOT_TOKEN="%s"\n'
            'ALERT_TELEGRAM_CHAT_ID="%s"\n' % (TG_TOKEN, CHAT)
        )
        r = sb.run("agent-alert", "--test")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("backend=telegram", r.stderr)
        self.assert_no_secret(sb, r, TG_TOKEN)

    def test_configure_writes_0600_telegram_config(self):
        sb = self.box()
        r = sb.run("agent-alert", "--configure", stdin="telegram\n%s\n%s\n\n\n\n\n" % (TG_TOKEN, CHAT))
        self.assertEqual(r.returncode, 0, r.stderr)
        conf = sb.home / ".config/agent-alert.conf"
        self.assertEqual(stat.S_IMODE(conf.stat().st_mode), 0o600)
        text = conf.read_text()
        self.assertIn('ALERT_BACKEND="telegram"', text)
        self.assertIn('ALERT_TELEGRAM_CHAT_ID="%s"' % CHAT, text)
        self.assert_no_secret(sb, r, TG_TOKEN)
        # The written file is picked up without AGENT_ALERT_CONF.
        sb.env.pop("AGENT_ALERT_CONF", None)
        r = sb.run("agent-alert", "--test")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("api.telegram.org", self.sent(sb))

    def test_configure_rejects_malformed_input(self):
        sb = self.box()
        r = sb.run("agent-alert", "--configure", stdin="telegram\nnot a token\n%s\n" % CHAT)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(
            (sb.home / ".config/agent-alert.conf").exists()
            and "not a token" in (sb.home / ".config/agent-alert.conf").read_text()
        )


class Routing(unittest.TestCase):
    def test_callers_use_agent_alert_not_their_own_curl(self):
        for name in ("t3-health", "agents-update"):
            text = (BIN / ("executable_" + name)).read_text()
            self.assertIn('"$ALERT_BIN"', text, name)
            self.assertNotIn("curl", text.replace("curl.sh", ""), name)
            self.assertNotIn("ORCA_ALERT_URL", text, name)

    def test_agent_alert_sends_telegram_only(self):
        # Ported from the removed test_orca_headless.py (Orca retired
        # 2026-12-02): token on curl's stdin, never argv; legacy root file and
        # ORCA_ALERT_* keys are only reported (fail loud), never sent.
        alert = (BIN / "executable_agent-alert").read_text()
        self.assertIn("api.telegram.org/bot%s/sendMessage", alert)
        self.assertIn("--config -", alert)
        self.assertNotIn("Authorization: Bearer", alert)
        self.assertIn("ORCA_ALERT", alert)
        self.assertIn("/etc/orca-alert.conf", alert)
        self.assertIn(
            'SYSTEM_CONF="${AGENT_ALERT_SYSTEM_CONF:-/etc/agent-alert.conf}"', alert
        )
        self.assertIn('"$SYSTEM_CONF"; do', alert)  # last config read

    def test_paseo_health_routes_through_agent_alert(self):
        # The health script is generated inline by paseo-setup (#71 design).
        text = (BIN / "executable_paseo-setup").read_text()
        self.assertIn("ALERT_BIN=\"/usr/local/bin/agent-alert\"", text)
        self.assertIn("--priority high --tags rotating_light", text)
        self.assertIn("install -m 0755 \"$SRC_ALERT\" \"$ALERT_BIN\"", text)
        self.assertNotIn("ORCA_ALERT_URL", text)
        self.assertNotIn('-H "Title:', text)
        # 2-misses-then-restart behaviour from #71 is preserved.
        self.assertIn("if (( fails >= 2 ))", text)

    def test_agent_alert_deploys_on_macos_but_not_windows(self):
        ignore = (ROOT / ".chezmoiignore.tmpl").read_text()
        # Gone from the "not linux" block, still ignored on Windows.
        m = re.search(
            r'\{\{ if ne \.chezmoi\.os "linux" \}\}(.*?)\n\{\{ end \}\}', ignore, re.S
        )
        self.assertIsNotNone(m)
        self.assertNotIn(".local/bin/agent-alert", m.group(1))
        win = re.findall(
            r'\{\{-? ?if eq \.chezmoi\.os "windows" \}\}(.*?)\{\{ ?-? ?end', ignore, re.S
        )
        self.assertTrue(
            any(".local/bin/agent-alert\n" in b for b in win),
            "agent-alert must stay ignored on windows",
        )
        # Work Mac (mac-pro): never deployed.
        mp = re.search(r'\{\{ if eq \$mp "mac-pro" \}\}(.*?)\n\{\{ end \}\}', ignore, re.S)
        self.assertIsNotNone(mp)
        self.assertIn(".local/bin/agent-alert", mp.group(1))

    def test_work_mac_never_generates_telegram_config(self):
        gen = (
            ROOT / ".chezmoiscripts/03-configure/run_after_generate-secrets.sh.tmpl"
        ).read_text()
        guard = '{{ if ne (includeTemplate "machine-profile" .) "mac-pro" -}}'
        self.assertIn(guard, gen)
        after = gen.split(guard, 1)[1]
        self.assertIn("generated-config\" alert", after.split("{{ end -}}", 1)[0])

    def test_setup_scripts_point_to_configure(self):
        for name in ("t3-setup", "paseo-setup"):
            self.assertIn(
                "agent-alert --configure",
                (BIN / ("executable_" + name)).read_text(),
                name,
            )


# Telegram plus the removed backend still listed (a not yet reconfigured host).
MIXED_CONF = (
    'ALERT_BACKEND="%s,telegram"\n%s="https://push.example/t"\n'
    '%s="%s"\nALERT_TELEGRAM_BOT_TOKEN="%s"\n'
    'ALERT_TELEGRAM_CHAT_ID="%s"\n'
    % (REMOVED, LEGACY_URL_KEY, LEGACY_TOKEN_KEY, LEGACY_TOKEN, TG_TOKEN, CHAT)
)


class AgentAlertMulti(AgentAlert):
    """Same sandbox, new behaviours (inherits helpers; its own tests re-run harmlessly)."""

    def nth(self, sb, n, ext):
        return (sb.stubs / ("curl.%d.%s" % (n, ext))).read_text()

    def n_calls(self, sb):
        p = sb.stubs / "curl.n"
        return int(p.read_text()) if p.exists() else 0

    # --- multi-backend ---------------------------------------------------------
    def test_removed_backend_warns_and_telegram_still_sends(self):
        sb = self.box(MIXED_CONF)
        r = sb.run("agent-alert", "--title", "T", "hi")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("unknown ALERT_BACKEND entry: %s" % REMOVED, r.stderr)
        self.assertIn("removed or unsupported", r.stderr)
        self.assertEqual(self.n_calls(sb), 1)
        self.assertIn("api.telegram.org", self.sent(sb))
        self.assertNotIn("push.example", self.sent(sb))
        self.assert_no_secret(sb, r, TG_TOKEN, LEGACY_TOKEN)
        # --strict flags the stale config even though Telegram delivered.
        self.assertEqual(sb.run("agent-alert", "--strict", "hi").returncode, 1)

    def test_none_combined_is_ignored_and_unknown_warns(self):
        sb = self.box(TG_CONF.replace('"telegram"', '"none,bogus,telegram"', 1))
        r = sb.run("agent-alert", "hi")
        self.assertEqual(r.returncode, 0)
        self.assertIn("unknown ALERT_BACKEND entry: bogus", r.stderr)
        self.assertEqual(self.n_calls(sb), 1)
        self.assertIn("api.telegram.org", self.sent(sb))

    def test_default_backend_telegram_when_only_telegram_keys(self):
        sb = self.box(TG_CONF.replace('ALERT_BACKEND="telegram"\n', ""))
        self.assertEqual(sb.run("agent-alert", "hi").returncode, 0)
        self.assertIn("api.telegram.org", self.sent(sb))

    # --- categories and topics -------------------------------------------------
    def test_category_selects_topic(self):
        sb = self.box(
            TG_CONF + 'ALERT_TELEGRAM_THREAD_CHEZMOI="7"\nALERT_TELEGRAM_THREAD_ID="3"\n'
        )
        r = sb.run("agent-alert", "--category", "chezmoi", "hi")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('data-urlencode = "message_thread_id=7"', self.sent(sb))

    def test_default_topic_then_general(self):
        sb = self.box(TG_CONF + 'ALERT_TELEGRAM_THREAD_ID="3"\n')
        sb.run("agent-alert", "--category", "media", "hi")
        self.assertIn("message_thread_id=3", self.sent(sb))
        sb = self.box(TG_CONF)
        sb.run("agent-alert", "hi")
        self.assertNotIn("message_thread_id", self.sent(sb))

    def test_livesync_topic_chain(self):
        # livesync: own topic, then the agents topic, then the default, then General.
        def thread(extra, env=None):
            sb = self.box(TG_CONF + extra, env=env)
            r = sb.run("agent-alert", "--category", "livesync", "hi")
            self.assertEqual(r.returncode, 0, r.stderr)
            return self.sent(sb)

        full = (
            'ALERT_TELEGRAM_THREAD_LIVESYNC="5"\nALERT_TELEGRAM_THREAD_AGENTS="6"\n'
            'ALERT_TELEGRAM_THREAD_ID="3"\n'
        )
        self.assertIn("message_thread_id=5", thread(full))
        self.assertIn(
            "message_thread_id=6",
            thread('ALERT_TELEGRAM_THREAD_AGENTS="6"\nALERT_TELEGRAM_THREAD_ID="3"\n'),
        )
        self.assertIn("message_thread_id=8", thread("", env={"TG_THREAD_LIVESYNC": "8"}))
        self.assertIn("message_thread_id=9", thread("", env={"TG_THREAD_AGENTS": "9"}))
        self.assertIn("message_thread_id=3", thread('ALERT_TELEGRAM_THREAD_ID="3"\n'))
        self.assertNotIn("message_thread_id", thread(""))
        # An invalid livesync id is ignored with General, not rerouted to agents.
        sb = self.box(TG_CONF + 'ALERT_TELEGRAM_THREAD_LIVESYNC="abc"\nALERT_TELEGRAM_THREAD_AGENTS="6"\n')
        r = sb.run("agent-alert", "--category", "livesync", "hi")
        self.assertIn("invalid telegram topic", r.stderr)
        self.assertNotIn("message_thread_id", self.sent(sb))

    def test_other_categories_do_not_fall_back_to_agents(self):
        sb = self.box(TG_CONF + 'ALERT_TELEGRAM_THREAD_AGENTS="6"\n')
        sb.run("agent-alert", "--category", "media", "hi")
        self.assertNotIn("message_thread_id", self.sent(sb))

    def test_bogus_category_exits_2_and_sends_nothing(self):
        sb = self.box(TG_CONF)
        r = sb.run("agent-alert", "--category", "bogus", "hi")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.n_calls(sb), 0)

    def test_invalid_topic_is_ignored_with_warning(self):
        sb = self.box(TG_CONF + 'ALERT_TELEGRAM_THREAD_FLEET="abc"\n')
        r = sb.run("agent-alert", "--category", "fleet", "hi")
        self.assertEqual(r.returncode, 0)
        self.assertIn("invalid telegram topic", r.stderr)
        self.assertNotIn("message_thread_id", self.sent(sb))

    def test_tg_env_fallbacks_never_win(self):
        # Q5 / D14: TG_CHAT_ID and TG_THREAD_<CAT> only fill absent ALERT_* keys.
        conf = 'ALERT_BACKEND="telegram"\nALERT_TELEGRAM_BOT_TOKEN="%s"\n' % TG_TOKEN
        sb = self.box(conf, env={"TG_CHAT_ID": CHAT, "TG_THREAD_AGENTS": "9"})
        r = sb.run("agent-alert", "hi")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("chat_id=%s" % CHAT, self.sent(sb))
        self.assertIn("message_thread_id=9", self.sent(sb))
        sb = self.box(
            conf
            + 'ALERT_TELEGRAM_CHAT_ID="-1009999999"\nALERT_TELEGRAM_THREAD_AGENTS="4"\n',
            env={"TG_CHAT_ID": CHAT, "TG_THREAD_AGENTS": "9"},
        )
        sb.run("agent-alert", "hi")
        self.assertIn("chat_id=-1009999999", self.sent(sb))
        self.assertIn("message_thread_id=4", self.sent(sb))
        # Same validation as the primary keys.
        sb = self.box(conf, env={"TG_CHAT_ID": "12345"})
        r = sb.run("agent-alert", "--strict", "hi")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.n_calls(sb), 0)

    def test_invalid_chat_id_sends_nothing(self):
        for bad in ("42", "-1001", "@channel", "-100abc"):
            sb = self.box(TG_CONF.replace(CHAT, bad))
            r = sb.run("agent-alert", "--strict", "hi")
            self.assertEqual(r.returncode, 1, bad)
            self.assertEqual(self.n_calls(sb), 0, bad)
            self.assertNotIn(bad, r.stderr + r.stdout)

    # --- Telegram payload ------------------------------------------------------
    def test_priority_high_urgent_prefix_low_silent(self):
        sb = self.box(TG_CONF)
        sb.run("agent-alert", "--priority", "high", "--title", "Down", "m")
        self.assertRegex(self.body(sb), r"^\[.+\] \[URGENT\] Down\nm$")
        self.assertNotIn("disable_notification", self.sent(sb))
        sb = self.box(TG_CONF)
        sb.run("agent-alert", "--priority", "low", "m")
        self.assertIn("disable_notification=true", self.sent(sb))
        self.assertIn("disable_web_page_preview=true", self.sent(sb))
        self.assertNotIn("parse_mode", self.sent(sb))

    def test_topic_not_found_resends_to_general_once(self):
        sb = self.box(
            TG_CONF + 'ALERT_TELEGRAM_THREAD_MEDIA="5"\n',
            env={
                "TG_SEQ": "400,200",
                "TG_BODY": '{"description":"Bad Request: message thread not found"}',
            },
        )
        r = sb.run("agent-alert", "--category", "media", "--title", "T", "hi")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.n_calls(sb), 2)
        self.assertIn("message_thread_id=5", self.nth(sb, 1, "stdin"))
        self.assertNotIn("message_thread_id", self.nth(sb, 2, "stdin"))
        self.assertTrue(
            self.nth(sb, 2, "body").startswith("[sujet media introuvable] ")
        )
        self.assertNotIn("thread not found", r.stderr + r.stdout)

    def test_other_400_is_not_retried(self):
        sb = self.box(
            TG_CONF + 'ALERT_TELEGRAM_THREAD_MEDIA="5"\n',
            env={
                "TG_SEQ": "400",
                "TG_BODY": '{"description":"Bad Request: chat not found"}',
            },
        )
        r = sb.run("agent-alert", "--strict", "--category", "media", "hi")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.n_calls(sb), 1)
        self.assertNotIn("chat not found", r.stderr + r.stdout)

    # --- token filter ----------------------------------------------------------
    def test_tokens_in_title_and_message_are_masked(self):
        leaked = "987654321" + ":" + "L" * 35
        sb = self.box(TG_CONF)
        r = sb.run(
            "agent-alert",
            "--title",
            "boom " + leaked,
            "see " + leaked + " and tk_abcdef123",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        blob = self.nth(sb, 1, "stdin") + self.nth(sb, 1, "body") + self.nth(sb, 1, "argv")
        self.assertNotIn(leaked, blob)
        self.assertNotIn("tk_abcdef123", blob)
        self.assertRegex(self.nth(sb, 1, "body"), r"^\[.+\] boom \[MASKED\]\nsee \[MASKED\] and \[MASKED\]$")

    # --- --test ----------------------------------------------------------------
    def test_test_mode_line_per_backend(self):
        sb = self.box(TG_CONF + 'ALERT_TELEGRAM_THREAD_AGENTS="12"\n')
        r = sb.run("agent-alert", "--test", "--category", "agents")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stderr, r"backend=telegram config=\S+ category=agents")
        self.assertIn("category=agents chat=…7890 thread=12 result=ok", r.stderr)
        self.assertNotIn(CHAT, r.stderr)
        self.assert_no_secret(sb, r, TG_TOKEN)

    def test_test_mode_fails_when_the_backend_fails(self):
        sb = self.box(TG_CONF, env={"CURL_RC_TG": "22"})
        r = sb.run("agent-alert", "--test")
        self.assertEqual(r.returncode, 1)
        self.assertIn("result=fail", r.stderr)
        self.assertIn("thread=general", r.stderr)

    # --- stat portability ------------------------------------------------------
    def bsd_stat(self, sb):
        stub = sb.stubs / "stat"
        stub.write_text(BSD_STAT % shutil.which("stat"))
        stub.chmod(0o755)

    def test_bsd_stat_0600_config_is_read(self):
        sb = self.box(TG_CONF, mode=0o600)
        self.bsd_stat(sb)
        r = sb.run("agent-alert", "hi")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("skipping", r.stderr)
        self.assertIn("api.telegram.org", self.sent(sb))

    def test_bsd_stat_0644_token_config_is_skipped(self):
        sb = self.box(TG_CONF, mode=0o644)
        self.bsd_stat(sb)
        r = sb.run("agent-alert", "hi")
        self.assertIn("skipping", r.stderr)
        self.assertEqual(self.n_calls(sb), 0)
        self.assert_no_secret(sb, r, TG_TOKEN)

    def test_unknown_permissions_treated_as_unsafe(self):
        sb = self.box(TG_CONF, mode=0o600)
        (sb.stubs / "stat").write_text("#!/bin/sh\nexit 1\n")
        (sb.stubs / "stat").chmod(0o755)
        r = sb.run("agent-alert", "hi")
        self.assertIn("skipping", r.stderr)
        self.assertEqual(self.n_calls(sb), 0)

    # --- configure -------------------------------------------------------------
    def test_configure_telegram_drops_legacy_keys_and_writes_topics(self):
        sb = self.box()
        conf = sb.home / ".config/agent-alert.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text(MIXED_CONF)
        conf.chmod(0o600)
        sb.env.pop("AGENT_ALERT_CONF", None)
        r = sb.run(
            "agent-alert",
            "--configure",
            stdin="telegram\n%s\n%s\n11\n\n13\n\n" % (TG_TOKEN, CHAT),
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(stat.S_IMODE(conf.stat().st_mode), 0o600)
        text = conf.read_text()
        self.assertIn('ALERT_BACKEND="telegram"\n', text)
        self.assertNotIn(REMOVED, text.lower())
        self.assertNotIn(LEGACY_TOKEN, text)
        self.assertIn('ALERT_TELEGRAM_THREAD_FLEET="11"', text)
        self.assertNotIn("THREAD_AGENTS", text)
        self.assertIn('ALERT_TELEGRAM_THREAD_CHEZMOI="13"', text)
        bak = conf.parent / "agent-alert.conf.bak"
        self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)
        self.assert_no_secret(sb, r, TG_TOKEN, LEGACY_TOKEN)

    def test_configure_offers_only_telegram_or_none(self):
        sb = self.box()
        r = sb.run("agent-alert", "--configure", stdin="%s\n" % REMOVED)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unknown backend", r.stderr)
        self.assertIn("[telegram/none]", r.stdout)

    def test_configure_validates_token_chat_and_topic(self):
        short = "123456:SECRET-short"
        for stdin in (
            "telegram\n%s\n%s\n\n\n\n\n" % (short, CHAT),
            "telegram\n%s\n-42\n\n\n\n\n" % TG_TOKEN,
            "telegram\n%s\n%s\nabc\n\n\n\n" % (TG_TOKEN, CHAT),
        ):
            sb = self.box()
            r = sb.run("agent-alert", "--configure", stdin=stdin)
            self.assertNotEqual(r.returncode, 0, stdin)
            self.assertFalse((sb.home / ".config/agent-alert.conf").exists(), stdin)
            self.assert_no_secret(sb, r, TG_TOKEN, short)


    # ---- review round 1
    def _tg_box(self):
        return self.box(
            'ALERT_BACKEND="telegram"\nALERT_TELEGRAM_BOT_TOKEN="%s"\n'
            'ALERT_TELEGRAM_CHAT_ID="%s"\n' % (TG_TOKEN, CHAT)
        )

    def test_truncation_never_splits_a_utf8_character(self):
        for unit in ("€", "é", "\U0001F600"):
            for pad in range(0, 4):
                sb = self._tg_box()
                r = sb.run("agent-alert", "a" * pad + unit * 4000)
                self.assertEqual(r.returncode, 0, r.stderr)
                raw = (sb.stubs / "curl.body").read_bytes()
                raw.decode("utf-8")  # raises when a character was split
                self.assertLessEqual(len(raw), 3900)
                self.assertGreater(len(raw), 3800)

    def test_truncation_is_byte_wise_under_a_utf8_locale(self):
        # The caller's locale must not leak into cap_text (bash 3.2 ignores a
        # `local LC_ALL`; the function runs in a subshell with LC_ALL exported).
        for unit in ("\u20ac", "\U0001F600"):
            sb = self._tg_box()
            sb.env.update({"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})
            r = sb.run("agent-alert", "b" + unit * 4000)
            self.assertEqual(r.returncode, 0, r.stderr)
            raw = (sb.stubs / "curl.body").read_bytes()
            raw.decode("utf-8")
            self.assertLessEqual(len(raw), 3900)
            self.assertGreater(len(raw), 3800)

    def test_cap_text_exports_the_c_locale_in_a_subshell(self):
        text = (BIN / "executable_agent-alert").read_text()
        start = text.index("cap_text() (")
        body = text[start : text.index("\n)\n", start)]
        self.assertIn("export LC_ALL=C", body)
        self.assertNotIn("local LC_ALL", body)

    def test_configure_backup_is_0600(self):
        sb = self.box()
        conf = sb.home / ".config/agent-alert.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text('ALERT_TELEGRAM_BOT_TOKEN="%s"\n' % TG_TOKEN)
        conf.chmod(0o644)
        r = sb.run(
            "agent-alert", "--configure",
            stdin="telegram\n%s\n%s\n\n\n\n\n" % (TG_TOKEN, CHAT),
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        bak = conf.with_name(conf.name + ".bak")
        self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(conf.stat().st_mode), 0o600)

    def test_system_configure_re_execs_sudo_with_an_absolute_path(self):
        import os
        import subprocess

        if os.geteuid() == 0:
            self.skipTest("needs a non-root caller")
        sb = self.box()
        (sb.stubs / "sudo").write_text('#!/bin/sh\necho "sudo $*" >> "$STUB_LOG"\n')
        (sb.stubs / "sudo").chmod(0o755)
        subprocess.run(
            ["bash", "executable_agent-alert", "--configure", "--system"],
            env=sb.env, cwd=str(BIN), input="none\n",
            capture_output=True, text=True, timeout=60,
        )
        line = [x for x in sb.calls().splitlines() if x.startswith("sudo")][0]
        self.assertIn(" -E %s/executable_agent-alert " % BIN, line)

    def test_title_with_quote_and_backslash_keeps_curl_config_well_formed(self):
        line_re = re.compile(r'^[a-z-]+ = "(?:[^"\\]|\\.)*"$')
        sb = self.box(TG_CONF)
        r = sb.run("agent-alert", "--title", 'say "hi" \\ \\" end', "msg")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = (sb.stubs / "curl.1.stdin").read_text()
        for line in text.splitlines():
            self.assertRegex(line, line_re)


class Bash32Portability(unittest.TestCase):
    FORBIDDEN = [
        r"declare\s+-A",
        r"\bmapfile\b",
        r"\breadarray\b",
        r"\$\{[A-Za-z_]+,,\}",
        r"\$\{[A-Za-z_]+\^\^\}",
        r"&>>",
        r"\|&",
    ]

    def test_no_bash4_constructs(self):
        text = (BIN / "executable_agent-alert").read_text()
        for pat in self.FORBIDDEN:
            self.assertIsNone(re.search(pat, text), "bash 3.2 incompatible: " + pat)

    def test_stat_c_never_alone(self):
        text = (BIN / "executable_agent-alert").read_text()
        self.assertIn("stat -c", text)
        self.assertIn("stat -f", text)

    def test_never_polls_telegram(self):
        text = (BIN / "executable_agent-alert").read_text()
        self.assertNotIn("get" + "Updates", text)  # split: the repo-wide invariant greps the name
        self.assertNotIn("set" + "Webhook", text)

    def test_contract_literals_present(self):
        text = (BIN / "executable_agent-alert").read_text()
        for lit in (
            "-100[0-9]{5,}",
            "[0-9]{1,10}",
            "[0-9]{6,}:[A-Za-z0-9_-]{30,}",
            "MASKED",
        ):
            self.assertIn(lit, text)
        for cat in ("fleet", "agents", "chezmoi", "media"):
            self.assertRegex(text, r"\b%s\b" % cat)


SUDO_STUB = (
    "#!/bin/sh\n"
    'echo "sudo $*" >> "$STUB_LOG"\n'
    '[ "$1" = "-n" ] && shift\n'
    'exec "$@"\n'
)
# Drops -o/-g (the test user is not root) and runs the real install.
INSTALL_STUB = (
    "#!/bin/sh\n"
    'echo "install $*" >> "$STUB_LOG"\n'
    'a=""; while [ $# -gt 0 ]; do case "$1" in -o|-g) shift ;; *) a="$a $1" ;; esac; shift; done\n'
    "exec %s $a\n"
)


class InstallSystem(SandboxCase):
    box = AgentAlert.box
    assert_no_secret = AgentAlert.assert_no_secret

    def setup_box(self, conf=TG_CONF, mode=0o600, with_sudo=True):
        sb = self.box()
        system = sb.tmp / "etc-agent-alert.conf"
        sb.env["AGENT_ALERT_SYSTEM_CONF"] = str(system)
        user = sb.home / ".config/agent-alert.conf"
        user.parent.mkdir(parents=True)
        if conf is not None:
            user.write_text(conf)
            user.chmod(mode)
        if with_sudo:
            (sb.stubs / "sudo").write_text(SUDO_STUB)
            (sb.stubs / "install").write_text(INSTALL_STUB % shutil.which("install"))
            for n in ("sudo", "install"):
                (sb.stubs / n).chmod(0o755)
        else:
            (sb.stubs / "sudo").unlink()
        return sb, user, system

    def test_installs_0600_via_sudo_install_and_prints_no_secret(self):
        sb, user, system = self.setup_box()
        r = sb.run("agent-alert", "--install-system")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(system.read_text(), TG_CONF)
        self.assertEqual(stat.S_IMODE(system.stat().st_mode), 0o600)
        self.assertIn("sudo -n install -m 0600 -o root -g root", sb.calls())
        self.assert_no_secret(sb, r, TG_TOKEN)
        self.assertNotIn("curl", sb.calls())

    def test_idempotent_noop_when_identical(self):
        sb, user, system = self.setup_box()
        self.assertEqual(sb.run("agent-alert", "--install-system").returncode, 0)
        before = sb.calls().count("install ")
        r = sb.run("agent-alert", "--install-system")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already up to date", r.stdout + r.stderr)
        self.assertEqual(sb.calls().count("install "), before)
        self.assertEqual(list(sb.tmp.glob("etc-agent-alert.conf.bak-*")), [])

    def test_backs_up_a_different_system_file_first(self):
        sb, user, system = self.setup_box()
        system.write_text('ALERT_BACKEND="none"\n')
        system.chmod(0o600)
        r = sb.run("agent-alert", "--install-system")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(system.read_text(), TG_CONF)
        baks = list(sb.tmp.glob("etc-agent-alert.conf.bak-*"))
        self.assertEqual(len(baks), 1)
        self.assertEqual(baks[0].read_text(), 'ALERT_BACKEND="none"\n')
        self.assertEqual(stat.S_IMODE(baks[0].stat().st_mode), 0o600)

    def refused(self, sb, system):
        r = sb.run("agent-alert", "--install-system")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertFalse(system.exists())
        self.assertNotIn("install -m", sb.calls())
        self.assert_no_secret(sb, r, TG_TOKEN)
        return r

    def test_refuses_group_readable_source(self):
        sb, user, system = self.setup_box(mode=0o640)
        self.assertIn("chmod 600", self.refused(sb, system).stderr)

    def test_refuses_missing_source(self):
        sb, user, system = self.setup_box(conf=None)
        self.assertIn("not found", self.refused(sb, system).stderr)

    def test_refuses_source_without_token_or_chat(self):
        for conf in (
            'ALERT_TELEGRAM_CHAT_ID="%s"\n' % CHAT,
            'ALERT_TELEGRAM_BOT_TOKEN="%s"\n' % TG_TOKEN,
            'ALERT_TELEGRAM_BOT_TOKEN=""\nALERT_TELEGRAM_CHAT_ID="%s"\n' % CHAT,
            'ALERT_TELEGRAM_BOT_TOKEN="%s"\nALERT_TELEGRAM_CHAT_ID=""\n' % TG_TOKEN,
        ):
            with self.subTest(conf=conf.splitlines()[0][:30]):
                sb, user, system = self.setup_box(conf=conf)
                self.assertIn("ALERT_TELEGRAM", self.refused(sb, system).stderr)

    def test_accepts_tg_chat_id_fallback(self):
        conf = 'ALERT_TELEGRAM_BOT_TOKEN="%s"\nTG_CHAT_ID="%s"\n' % (TG_TOKEN, CHAT)
        sb, user, system = self.setup_box(conf=conf)
        self.assertEqual(sb.run("agent-alert", "--install-system").returncode, 0)
        self.assertEqual(system.read_text(), conf)

    def test_honours_agent_alert_conf(self):
        sb, user, system = self.setup_box(conf=None)
        other = sb.tmp / "other.conf"
        other.write_text(TG_CONF)
        other.chmod(0o600)
        sb.env["AGENT_ALERT_CONF"] = str(other)
        self.assertEqual(sb.run("agent-alert", "--install-system").returncode, 0)
        self.assertEqual(system.read_text(), TG_CONF)

    def test_refuses_without_sudo_when_not_root(self):
        if os.geteuid() == 0:
            self.skipTest("root needs no sudo")
        sb, user, system = self.setup_box(with_sudo=False)
        r = sb.run("agent-alert", "--install-system")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertFalse(system.exists())

    def test_help_documents_it_and_unknown_flag_still_rejected(self):
        sb, user, system = self.setup_box()
        self.assertIn("--install-system", sb.run("agent-alert", "--help").stdout)
        self.assertEqual(sb.run("agent-alert", "--install-systm").returncode, 2)


if __name__ == "__main__":
    unittest.main()
