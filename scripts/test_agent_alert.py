#!/usr/bin/env python3
"""agent-alert: backend-agnostic push alerts (ntfy / Telegram) for the agent stacks.

A fake curl records argv, the --config stdin and the files the config refers to,
so we can assert payloads AND that no secret ever reaches argv (visible in `ps`).
Python 3.9-compatible, stdlib only.
"""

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
exit "${CURL_RC_NTFY:-${CURL_RC:-0}}"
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
NTFY_TOKEN = "tk_secretntfy"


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

    def test_ntfy_payload_and_priority_mapping(self):
        sb = self.box(
            'ALERT_NTFY_URL="https://ntfy.example/topic"\nALERT_NTFY_TOKEN="%s"\n'
            % NTFY_TOKEN
        )
        r = sb.run(
            "agent-alert",
            "--title",
            "Down",
            "--priority",
            "high",
            "--tags",
            "a,b",
            "hello",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        out = self.sent(sb)
        self.assertIn('url = "https://ntfy.example/topic"', out)
        self.assertIn('header = "Authorization: Bearer %s"' % NTFY_TOKEN, out)
        self.assertIn('header = "Title: Down"', out)
        self.assertIn('header = "Priority: urgent"', out)
        self.assertIn('header = "Tags: a,b"', out)
        self.assertEqual(self.body(sb), "hello")
        self.assert_no_secret(sb, r, NTFY_TOKEN)

    def test_legacy_orca_keys_are_honored(self):
        sb = self.box(
            'ORCA_ALERT_URL="https://ntfy.example/old"\nORCA_ALERT_TOKEN="%s"\n'
            % NTFY_TOKEN
        )
        r = sb.run("agent-alert", "--title", "T", "legacy")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = self.sent(sb)
        self.assertIn('url = "https://ntfy.example/old"', out)
        self.assertIn("Bearer %s" % NTFY_TOKEN, out)
        self.assert_no_secret(sb, r, NTFY_TOKEN)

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
        sb = self.box('ALERT_NTFY_URL="https://ntfy.example/t"\n')
        r = sb.run("agent-alert", "--title", "S", stdin="from stdin\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("from stdin", self.body(sb))

    def test_insecure_config_with_token_is_skipped(self):
        sb = self.box(
            'ALERT_NTFY_URL="https://ntfy.example/t"\nALERT_NTFY_TOKEN="%s"\n'
            % NTFY_TOKEN,
            mode=0o644,
        )
        r = sb.run("agent-alert", "msg")
        self.assertEqual(r.returncode, 0)
        self.assertIn("skipping", r.stderr)
        self.assertNotIn("curl", sb.calls())  # fell back to backend none
        self.assert_no_secret(sb, r, NTFY_TOKEN)

    def test_group_readable_config_without_token_is_fine(self):
        sb = self.box('ALERT_NTFY_URL="https://ntfy.example/t"\n', mode=0o644)
        self.assertEqual(sb.run("agent-alert", "msg").returncode, 0)
        self.assertIn("curl", sb.calls())

    def test_backend_none_is_journal_only(self):
        sb = self.box('ALERT_BACKEND="none"\nALERT_NTFY_URL="https://ntfy.example/t"\n')
        r = sb.run("agent-alert", "--title", "T", "quiet")
        self.assertEqual(r.returncode, 0)
        self.assertIn("quiet", r.stderr)
        self.assertNotIn("curl", sb.calls())

    def test_send_failure_is_soft_unless_strict(self):
        conf = 'ALERT_NTFY_URL="https://ntfy.example/t"\n'
        sb = self.box(conf, env={"CURL_RC": "22"})
        r = sb.run("agent-alert", "msg")
        self.assertEqual(r.returncode, 0)
        self.assertIn("failed to send", r.stderr)
        self.assertEqual(sb.run("agent-alert", "--strict", "msg").returncode, 1)
        self.assertEqual(sb.run("agent-alert", "--test").returncode, 1)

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
        for name in ("orca-health", "t3-health", "agents-update"):
            text = (BIN / ("executable_" + name)).read_text()
            self.assertIn('"$ALERT_BIN"', text, name)
            self.assertNotIn("curl", text.replace("curl.sh", ""), name)
            self.assertNotIn("ORCA_ALERT_URL", text, name)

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
        cleanup = (
            ROOT
            / ".chezmoiscripts/02-install/run_once_12-disable-macos-agent-stacks.sh.tmpl"
        ).read_text()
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
        # Work Mac (mac-pro): never deployed, wiped if already present; the
        # wipe lives inside the mac-pro-only branch of the cleanup script.
        mp = re.search(r'\{\{ if eq \$mp "mac-pro" \}\}(.*?)\n\{\{ end \}\}', ignore, re.S)
        self.assertIsNotNone(mp)
        self.assertIn(".local/bin/agent-alert", mp.group(1))
        branch = cleanup.split('{{ if eq .machine_profile "mac-pro" -}}', 1)[1]
        branch = branch.split("{{ end -}}", 1)[0]
        self.assertIn('"${HOME}/.local/bin/agent-alert"', branch)
        self.assertIn('"${HOME}/.config/agent-alert.conf"', branch)

    def test_work_mac_never_generates_telegram_config(self):
        gen = (
            ROOT / ".chezmoiscripts/03-configure/run_onchange_generate-secrets.sh.tmpl"
        ).read_text()
        guard = '{{ if ne (includeTemplate "machine-profile" .) "mac-pro" -}}'
        self.assertIn(guard, gen)
        after = gen.split(guard, 1)[1]
        self.assertIn("generated-config\" alert", after.split("{{ end -}}", 1)[0])

    def test_setup_scripts_point_to_configure(self):
        for name in ("t3-setup", "paseo-setup", "orca-setup"):
            self.assertIn(
                "agent-alert --configure",
                (BIN / ("executable_" + name)).read_text(),
                name,
            )


TG_CONF = (
    'ALERT_BACKEND="telegram"\nALERT_TELEGRAM_BOT_TOKEN="%s"\n'
    'ALERT_TELEGRAM_CHAT_ID="%s"\n' % (TG_TOKEN, CHAT)
)
BOTH_CONF = (
    'ALERT_BACKEND="ntfy,telegram"\nALERT_NTFY_URL="https://ntfy.example/t"\n'
    'ALERT_NTFY_TOKEN="%s"\nALERT_TELEGRAM_BOT_TOKEN="%s"\n'
    'ALERT_TELEGRAM_CHAT_ID="%s"\n' % (NTFY_TOKEN, TG_TOKEN, CHAT)
)


class AgentAlertMulti(AgentAlert):
    """Same sandbox, new behaviours (inherits helpers; its own tests re-run harmlessly)."""

    def nth(self, sb, n, ext):
        return (sb.stubs / ("curl.%d.%s" % (n, ext))).read_text()

    def n_calls(self, sb):
        p = sb.stubs / "curl.n"
        return int(p.read_text()) if p.exists() else 0

    # --- multi-backend ---------------------------------------------------------
    def test_two_backends_send_two_requests(self):
        sb = self.box(BOTH_CONF)
        r = sb.run("agent-alert", "--title", "T", "hi")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.n_calls(sb), 2)
        self.assertIn("ntfy.example", self.nth(sb, 1, "stdin"))
        self.assertIn("api.telegram.org", self.nth(sb, 2, "stdin"))
        self.assert_no_secret(sb, r, TG_TOKEN, NTFY_TOKEN)

    def test_ntfy_failure_does_not_block_telegram(self):
        sb = self.box(BOTH_CONF, env={"CURL_RC_NTFY": "22"})
        r = sb.run("agent-alert", "hi")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.n_calls(sb), 2)
        self.assertIn("api.telegram.org", self.nth(sb, 2, "stdin"))
        self.assertEqual(sb.run("agent-alert", "--strict", "hi").returncode, 1)

    def test_none_combined_is_ignored_and_unknown_warns(self):
        sb = self.box(BOTH_CONF.replace("ntfy,telegram", "none,bogus,telegram"))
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
    def test_tokens_in_title_and_message_are_masked_on_both_backends(self):
        leaked = "987654321" + ":" + "L" * 35
        sb = self.box(BOTH_CONF)
        r = sb.run(
            "agent-alert",
            "--title",
            "boom " + leaked,
            "see " + leaked + " and tk_abcdef123",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        for n in (1, 2):
            blob = (
                self.nth(sb, n, "stdin")
                + self.nth(sb, n, "body")
                + self.nth(sb, n, "argv")
            )
            self.assertNotIn(leaked, blob)
            self.assertNotIn("tk_abcdef123", blob)
        self.assertIn("[MASKED]", self.nth(sb, 1, "body"))
        self.assertIn("[MASKED]", self.nth(sb, 2, "body"))
        self.assertIn("Title: boom [MASKED]", self.nth(sb, 1, "stdin"))

    # --- --test ----------------------------------------------------------------
    def test_test_mode_line_per_backend(self):
        sb = self.box(BOTH_CONF + 'ALERT_TELEGRAM_THREAD_AGENTS="12"\n')
        r = sb.run("agent-alert", "--test", "--category", "agents")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(
            r.stderr,
            r"backend=ntfy config=\S+ category=agents chat=- thread=- result=ok",
        )
        self.assertIn("backend=telegram", r.stderr)
        self.assertIn("category=agents chat=…7890 thread=12 result=ok", r.stderr)
        self.assertNotIn(CHAT, r.stderr)
        self.assert_no_secret(sb, r, TG_TOKEN, NTFY_TOKEN)

    def test_test_mode_fails_when_one_backend_fails(self):
        sb = self.box(BOTH_CONF, env={"CURL_RC_TG": "22"})
        r = sb.run("agent-alert", "--test")
        self.assertEqual(r.returncode, 1)
        self.assertIn("result=ok", r.stderr)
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
    def test_configure_telegram_keeps_ntfy_and_writes_topics(self):
        sb = self.box()
        conf = sb.home / ".config/agent-alert.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text(
            'ALERT_BACKEND="ntfy"\nALERT_NTFY_URL="https://ntfy.example/t"\n'
            'ALERT_NTFY_TOKEN="%s"\n' % NTFY_TOKEN
        )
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
        self.assertIn('ALERT_BACKEND="ntfy,telegram"', text)
        self.assertIn('ALERT_NTFY_URL="https://ntfy.example/t"', text)
        self.assertIn('ALERT_NTFY_TOKEN="%s"' % NTFY_TOKEN, text)
        self.assertIn('ALERT_TELEGRAM_THREAD_FLEET="11"', text)
        self.assertNotIn("THREAD_AGENTS", text)
        self.assertIn('ALERT_TELEGRAM_THREAD_CHEZMOI="13"', text)
        self.assertTrue((conf.parent / "agent-alert.conf.bak").exists())
        self.assert_no_secret(sb, r, TG_TOKEN, NTFY_TOKEN)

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
        sb = self.box(
            'ALERT_BACKEND="ntfy,telegram"\nALERT_NTFY_URL="https://ntfy.example/t"\n'
            'ALERT_TELEGRAM_BOT_TOKEN="%s"\nALERT_TELEGRAM_CHAT_ID="%s"\n' % (TG_TOKEN, CHAT)
        )
        r = sb.run("agent-alert", "--title", 'say "hi" \\ \\" end', "msg")
        self.assertEqual(r.returncode, 0, r.stderr)
        for n in (1, 2):
            text = (sb.stubs / ("curl.%d.stdin" % n)).read_text()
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


if __name__ == "__main__":
    unittest.main()
