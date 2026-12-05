#!/usr/bin/env python3
"""Repository guard rails for 1Password references (Sprint 5 of onepassword-connect).

Rules, all checked on tracked and untracked-but-not-ignored files (so the guard also
works before a commit), excluding docs/tasks/ and docs/session-learnings.md:

* `Private` vault references only in a small allowlist of personal-desktop files.
* No reference to the admin vault; the bare word only in a few files.
* No `Infra` reference to a Varonis item.
* No Telegram bot token, 1Password Connect token or service-account token format.
* The three `op_backend` values appear in the files that own that vocabulary.

Failure messages name `file:line` and the rule, never the matched text. Test fixtures
build every forbidden pattern by concatenation so this file does not trip its own rules.

Python 3.9 compatible, stdlib only. Run from any directory.
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXCLUDES = (":!docs/tasks", ":!docs/session-learnings.md")

ADMIN_VAULT = (
    "Infra" + "-Admin"
)  # concatenated: the word is only allowed in a few files

PRIVATE_ALLOW = frozenset(
    (
        ".chezmoi.toml.tmpl",
        ".chezmoiscripts/03-configure/run_once_configure-gpg.sh.tmpl",
        ".chezmoiscripts/03-configure/run_onchange_after_generate-secrets.sh.tmpl",
        "CLAUDE.md",
        "README.md",
        "docs/GENERATED_CONFIG.md",
        "docs/ONBOARDING.md",
        "docs/ONEPASSWORD_ITEMS.md",
        "docs/SECRETS.md",
        "dot_aictx/agents/dotfiles-engineer.md",
        "dot_config/isync/private_mbsyncrc.tmpl",
        "dot_config/msmtp/private_config.tmpl",
        "dot_config/nushell/config.nu",
        "dot_config/nvim/README.md",
        "dot_local/bin/README.md",
        "dot_local/bin/executable_agent-host-setup",
        "dot_local/bin/executable_dotfiles-generated-config",
        "dot_local/bin/executable_secret-read",
        "dot_shell_common/aliases.sh",
        "scripts/test_generated_config.py",
        "scripts/test_livesync_settings.py",
        "scripts/test_secret_read.py",
        "scripts/test_secret_refs.py",
    )
)

ADMIN_WORD_ALLOW = frozenset(
    (
        "dot_local/bin/executable_secret-read",
        "scripts/test_secret_read.py",
        "scripts/test_secret_refs.py",
        "docs/SECRETS.md",
        "docs/ONEPASSWORD_ITEMS.md",
        "CLAUDE.md",
    )
)


class Rule(object):
    """One line-level rule: a regex, optional case folding, files where a hit is allowed."""

    def __init__(self, name, pattern, ignore_case=False, allow=frozenset()):
        self.name = name
        self.pattern = pattern
        self.ignore_case = ignore_case
        self.allow = allow
        self.regex = re.compile(pattern, re.IGNORECASE if ignore_case else 0)


RULES = {
    "private-vault": Rule(
        "private-vault-outside-allowlist",
        r"op://Private|vault[ =\"]+Private",
        True,
        PRIVATE_ALLOW,
    ),
    "admin-ref": Rule("admin-vault-reference", "op://" + ADMIN_VAULT, True),
    "admin-word": Rule(
        "admin-vault-word-outside-allowlist",
        # not preceded by a word char or hyphen: the vendored agent `windows-infra-admin` is no vault
        r"(^|[^A-Za-z0-9-])" + ADMIN_VAULT,
        True,
        ADMIN_WORD_ALLOW,
    ),
    "varonis": Rule("varonis-item-in-infra", r"op://Infra/[^\"'/]*varonis", True),
    "telegram-token": Rule("telegram-token-format", r"[0-9]{6,}:[A-Za-z0-9_-]{30,}"),
    "connect-token": Rule("connect-token-format", r"eyJ[A-Za-z0-9_.=-]{97,}"),
    "service-account-token": Rule(
        "service-account-token-format", r"ops_eyJ[A-Za-z0-9_.=-]{20,}"
    ),
}


def check_lines(rule, path, lines):
    """Violations ('path:line: rule') for the given lines; path is the repo-relative label."""
    if path in rule.allow:
        return []
    return [
        "%s:%d: %s" % (path, number, rule.name)
        for number, line in enumerate(lines, 1)
        if rule.regex.search(line)
    ]


def scan_file(rule, path, label=None):
    """Same function for the repo and for temp files: read `path`, report under `label`."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return check_lines(rule, label or path, handle.read().splitlines())


def candidate_files(rule):
    """Files that may match, prefiltered by git grep (list args, no shell)."""
    cmd = ["git", "-C", REPO, "grep", "--untracked", "-lIE"]
    if rule.ignore_case:
        cmd.append("-i")
    cmd += ["-e", rule.pattern, "--", "."] + list(EXCLUDES)
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode not in (0, 1):
        raise RuntimeError("git grep failed (exit %d)" % proc.returncode)
    return [p for p in proc.stdout.decode("utf-8", "replace").splitlines() if p]


def scan_repo(rule):
    found = []
    for rel in candidate_files(rule):
        path = os.path.join(REPO, rel)
        if not os.path.exists(path):  # deleted in the working tree, not yet staged
            continue
        found += scan_file(rule, path, rel)
    return found


def write_temp(test, content):
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".txt", delete=False, encoding="utf-8"
    )
    test.addCleanup(os.unlink, handle.name)
    with handle:
        handle.write(content)
    return handle.name


class RuleCase(unittest.TestCase):
    def assert_repo_clean(self, key):
        self.assertEqual(scan_repo(RULES[key]), [])

    def assert_injection_fails(self, key, line):
        """A temp file with `line` on line 2, scanned by the repo's function under a
        label that is not allowlisted, fails naming file:line and the rule, not the value."""
        rule = RULES[key]
        path = write_temp(self, "harmless\n%s\n" % line)
        label = "scripts/injected-fixture.txt"
        found = scan_file(rule, path, label)
        self.assertEqual(found, ["%s:2: %s" % (label, rule.name)])
        self.assertNotIn(line.strip(), found[0])


class TestVaultRules(RuleCase):
    def test_no_varonis_in_infra(self):
        self.assert_repo_clean("varonis")
        self.assert_injection_fails(
            "varonis", "op://" + "Infra/LiveSync-" + "Varonis/password"
        )
        self.assert_injection_fails("varonis", "op://" + "Infra/" + "varonis-lab/x")
        self.assert_injection_fails("varonis", "op://" + "Infra/" + "Work Varonis/x")
        self.assert_injection_fails("varonis", "op://" + "Infra/" + "my varonis item/x")

    def test_varonis_outside_infra_is_not_this_rules_business(self):
        rule = RULES["varonis"]
        self.assertEqual(
            check_lines(rule, "x.txt", ["work_email = jsoyer@" + "varonis.com"]), []
        )
        self.assertEqual(
            check_lines(rule, "x.txt", ["op://Private/" + "Varonis/x"]), []
        )

    def test_no_infra_admin_ref(self):
        self.assert_repo_clean("admin-ref")
        self.assert_injection_fails("admin-ref", "op://" + ADMIN_VAULT + "/x/y")
        self.assert_injection_fails("admin-ref", "op://" + "infra-admin/x/y")
        self.assert_injection_fails("admin-ref", "op://" + "INFRA-ADMIN/x/y")

    def test_admin_ref_forbidden_even_in_allowlisted_files(self):
        rule = RULES["admin-ref"]
        for allowed in ADMIN_WORD_ALLOW:
            self.assertEqual(
                len(check_lines(rule, allowed, ["op://" + ADMIN_VAULT + "/x/y"])),
                1,
                allowed,
            )

    def test_admin_word_allowlist(self):
        self.assert_repo_clean("admin-word")
        self.assert_injection_fails("admin-word", "the " + ADMIN_VAULT + " vault")
        self.assert_injection_fails("admin-word", "the " + "INFRA-ADMIN" + " vault")
        self.assert_injection_fails("admin-word", "the " + "infra-admin" + " vault")
        rule = RULES["admin-word"]
        self.assertEqual(check_lines(rule, "x.md", ["**windows-infra-admin**"]), [])
        for allowed in ADMIN_WORD_ALLOW:
            self.assertEqual(
                check_lines(rule, allowed, ["the " + ADMIN_VAULT + " vault"]),
                [],
                allowed,
            )

    def test_private_allowlist(self):
        self.assert_repo_clean("private-vault")
        self.assert_injection_fails(
            "private-vault", "op://" + "Private/Telegram/bot-token"
        )
        self.assert_injection_fails(
            "private-vault", "op item get X --vault " + "Private"
        )
        self.assert_injection_fails("private-vault", "vault=" + "Private")
        rule = RULES["private-vault"]
        for allowed in PRIVATE_ALLOW:
            self.assertEqual(
                check_lines(rule, allowed, ["op://" + "Private/X/y"]), [], allowed
            )

    def test_private_guard_mutation_on_fleet_yml(self):
        """Re-introducing the Telegram token ref in fleet.yml must turn the guard red."""
        label = "dot_local/share/fleet/fleet.yml"
        real = os.path.join(REPO, label)
        rule = RULES["private-vault"]
        self.assertEqual(scan_file(rule, real, label), [])
        with open(real, "r", encoding="utf-8") as handle:
            original = handle.read()
        mutated = write_temp(
            self,
            original.rstrip("\n")
            + "\n  token_ref: op://"
            + "Private/Telegram/bot-token\n",
        )
        found = scan_file(rule, mutated, label)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith(label + ":"), found)
        self.assertIn(rule.name, found[0])
        self.assertNotIn("Telegram", found[0])

    def test_docs_tasks_are_excluded_from_the_scan(self):
        for rule in RULES.values():
            for rel in candidate_files(rule):
                self.assertFalse(
                    rel.startswith("docs/tasks/") or rel == "docs/session-learnings.md",
                    rel,
                )


class TestTokenFormats(RuleCase):
    def test_no_secret_formats_in_repo(self):
        for key in ("telegram-token", "connect-token", "service-account-token"):
            self.assert_repo_clean(key)

    def test_telegram_token_format_is_caught(self):
        self.assert_injection_fails(
            "telegram-token", "token: " + "123456789" + ":" + "A" * 35
        )

    def test_connect_jwt_format_is_caught(self):
        self.assert_injection_fails("connect-token", "e" + "yJ" + "a" * 120)
        self.assert_injection_fails(
            "connect-token", "e" + "yJhbGciOi.e" + "yJ" + "b" * 100 + ".sig"
        )

    def test_service_account_token_format_is_caught(self):
        self.assert_injection_fails(
            "service-account-token", "ops_" + "e" + "yJ" + "c" * 40
        )

    def test_short_look_alikes_are_not_tokens(self):
        self.assertEqual(
            check_lines(RULES["telegram-token"], "x", ["12:34", "1234567:short"]), []
        )
        self.assertEqual(
            check_lines(RULES["connect-token"], "x", ["e" + "yJhbGciOi"]), []
        )

    def test_allowlisted_files_do_not_exempt_token_formats(self):
        for key in ("telegram-token", "connect-token", "service-account-token"):
            self.assertEqual(RULES[key].allow, frozenset())


class TestOpBackendVocabulary(unittest.TestCase):
    OWNERS = (
        ".chezmoitemplates/op-backend",
        "dot_local/bin/executable_secret-read",
        ".chezmoi.toml.tmpl",
    )

    def test_op_backend_values_in_all_owners(self):
        for rel in self.OWNERS:
            with open(os.path.join(REPO, rel), "r", encoding="utf-8") as handle:
                text = handle.read()
            for value in ("auto", "connect", "cloud"):
                self.assertTrue(
                    '"%s"' % value in text or "'%s'" % value in text,
                    "%s: op_backend value %s missing" % (rel, value),
                )


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
