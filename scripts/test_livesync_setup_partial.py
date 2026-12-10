#!/usr/bin/env python3
"""livesync-setup: partial first-sync marker, --reset-partial, alert result capture,
journal diagnosis, and the alert_send contract shared by the three livesync scripts.

Same sandbox as test_livesync_daemon.py (fakes in a private PATH, temporary HOME, no
network, no systemd). Every fake secret starts with `TEST-`. Python 3.9 compatible.
"""

import json
import os
import re
import signal
import subprocess
import time
import unittest

import test_livesync_cli as C
import test_livesync_daemon as D

ISO = D.ISO
SCRIPTS = {
    "livesync": C.WRAP,
    "livesync-setup": C.SETUP,
    "livesync-update": C.BIN / "executable_livesync-update",
}

# the daemon test fake node, extended: failing fetches also leave the fetched files, and
# FAKE_FETCH_SLEEP keeps a fetch running until it is killed
NODE = D.NODE.replace(
    '      exit 1\n    fi\n    [ -n "${FAKE_FETCH_CHECK_LOCK',
    '      for f in ${FAKE_FETCH_FILES:-}; do mkdir -p "$(dirname "$vault/$f")"; echo x > "$vault/$f"; done\n'
    '      exit 1\n    fi\n    [ -n "${FAKE_FETCH_CHECK_LOCK',
).replace(
    "    exit 0 ;;\nesac",
    '    [ -n "${FAKE_FETCH_SLEEP:-}" ] && exec sleep "$FAKE_FETCH_SLEEP"\n    exit 0 ;;\nesac',
)
assert NODE != D.NODE and "FAKE_FETCH_SLEEP" in NODE and NODE.count("for f in") == 2


class PartialBase(D.DBase):
    def setUp(self):
        super().setUp()
        C.exe(self.box.tools / "node", NODE)
        self.box.write_settings("noxys")
        self.vault = self.box.vault / "noxys"
        self.db = self.box.share / "noxys/db"
        self.marker = self.box.state / "noxys.bootstrap-partial"

    def fetch_calls(self):
        return [ln for ln in self.box.lines() if " fetch " in ln]

    def interrupt(self, **extra):
        """Start a daemon setup whose fetch hangs, then SIGTERM it mid-fetch."""
        env = dict(
            FAKE_FETCH_FILES="notes/a.md", FAKE_FETCH_DB="1", FAKE_FETCH_SLEEP="30"
        )
        env.update(extra)
        p = self.box.popen(
            C.SETUP,
            "--instance",
            "noxys",
            "--mode",
            "daemon",
            "--vault",
            str(self.vault),
            LIVESYNC_ACTIVATE_WAIT="0",
            USER="tester",
            ACTIVEFILE=str(self.box.activefile),
            **env,
        )
        self.addCleanup(p.kill)
        for _ in range(200):
            if (self.vault / "notes/a.md").exists() and (
                self.db / "000001.ldb"
            ).exists():
                break
            time.sleep(0.05)
        else:
            self.fail("the fake fetch never produced its files")
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=20)
        return p.returncode, out, err

    def read_marker(self):
        return json.loads(self.marker.read_text())

    def write_marker(self, **override):
        env = self.box.cfg / "noxys/instance.env"
        if not env.exists():
            env.write_text('LIVESYNC_VAULT="%s"\nLIVESYNC_DB="%s"\n' % (self.vault, self.db))
        doc = {
            "started": "2026-12-07T10:00:00Z",
            "instance": "noxys",
            "vault": str(self.vault),
            "db": str(self.db),
            "db_preexisted": False,
            "vault_preexisting": [],
        }
        doc.update(override)
        self.box.state.mkdir(parents=True, exist_ok=True)
        self.marker.write_text(json.dumps(doc))
        return doc

    def reset(self, *extra, **env):
        return self.box.setup("--reset-partial", "noxys", *extra, **env)

    def tree(self, root):
        return sorted(
            os.path.relpath(os.path.join(r, n), str(root))
            for r, ds, fs in os.walk(str(root))
            for n in ds + fs
        )


class MarkerTest(PartialBase):
    def test_sigterm_during_the_fetch_leaves_a_marker_with_the_expected_fields(self):
        (self.vault / ".git").mkdir(parents=True)
        (self.vault / ".git/config").write_text("[core]\n")
        rc, _, err = self.interrupt()
        self.assertEqual(rc, 143, err)
        m = self.read_marker()
        self.assertEqual(m["instance"], "noxys")
        self.assertEqual(m["vault"], str(self.vault))
        self.assertEqual(m["db"], str(self.db))
        self.assertIs(m["db_preexisted"], False)
        self.assertEqual(m["vault_preexisting"], [".git", ".git/config"])
        self.assertRegex(m["started"], r"^%s$" % ISO)
        self.assertEqual(self.marker.stat().st_mode & 0o777, 0o600)
        self.assertFalse((self.box.state / "noxys.lock").exists())

    def test_rerun_prints_one_message_naming_the_reset_command_and_exits_4_without_node(
        self,
    ):
        self.assertEqual(self.interrupt()[0], 143)
        fetches = len(self.fetch_calls())
        before = self.tree(self.vault)
        rc, out, err = self.box.dsetup(FAKE_FETCH_FILES="notes/b.md")
        self.assertEqual(rc, 4, err)
        lines = err.strip().splitlines()
        self.assertEqual(len(lines), 1, err)
        self.assertIn("a first sync was interrupted", lines[0])
        self.assertIn("livesync-setup --reset-partial noxys", lines[0])
        self.assertNotIn("coffre non vide", err)
        self.assertEqual(len(self.fetch_calls()), fetches)
        self.assertEqual(self.tree(self.vault), before)

    def test_dry_run_reports_it_too(self):
        self.assertEqual(self.interrupt()[0], 143)
        rc, _, err = self.box.dsetup("noxys", "--dry-run")
        self.assertEqual(rc, 4, err)
        self.assertIn("--reset-partial noxys", err)

    def test_failed_fetch_also_leaves_the_marker(self):
        rc, _, err = self.box.dsetup(
            FAKE_FETCH_FAIL="1", FAKE_FETCH_DB="1", FAKE_FETCH_FILES="notes/a.md"
        )
        self.assertEqual(rc, 1, err)
        self.assertTrue(self.marker.exists())
        self.assertIn("livesync-setup --reset-partial noxys", err)
        self.assertNotIn("rm -" + "rf", err)
        self.assertTrue((self.vault / "notes/a.md").exists())

    def test_successful_fetch_removes_the_marker(self):
        rc, _, err = self.box.dsetup(FAKE_FETCH_FILES="Note.md", FAKE_FETCH_DB="1")
        self.assertEqual(rc, 0, err)
        self.assertFalse(self.marker.exists())

    def test_check_reports_bootstrap_partial(self):
        self.box.make_instance("noxys")
        self.assertIn("bootstrap_partial=no\n", self.box.setup("--check")[1])
        self.write_marker()
        self.assertIn("bootstrap_partial=yes\n", self.box.setup("--check")[1])


class ResetPartialTest(PartialBase):
    def populate(self, preexisting):
        """A vault holding preexisting entries plus what an interrupted fetch created."""
        for rel, body in preexisting.items():
            f = self.vault / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(body)
        return sorted(
            set(
                os.path.relpath(os.path.join(r, n), str(self.vault))
                for r, ds, fs in os.walk(str(self.vault))
                for n in ds + fs
            )
        )

    def new_files(self, *rels):
        for rel in rels:
            f = self.vault / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("fetched " + rel)

    def quarantine(self):
        found = sorted((self.box.share / "noxys").glob("reset-partial-*"))
        self.assertEqual(len(found), 1, found)
        return found[0]

    def test_after_an_interrupted_setup_only_what_the_fetch_created_goes(self):
        (self.vault / ".git").mkdir(parents=True)
        (self.vault / ".git/config").write_text("[core]\nrepositoryformatversion = 0\n")
        self.assertEqual(self.interrupt()[0], 143)
        rc, out, err = self.reset()
        self.assertEqual(rc, 0, err)
        self.assertEqual(
            (self.vault / ".git/config").read_text(),
            "[core]\nrepositoryformatversion = 0\n",
        )
        self.assertEqual(self.tree(self.vault), [".git", ".git/config"])
        q = self.quarantine()
        self.assertEqual((q / "notes/a.md").read_text(), "x\n")
        self.assertIn("1 entries moved to " + str(q), out)
        self.assertIn("check it, then delete it", out)
        self.assertFalse(self.db.exists(), "the database the fetch created is removed")
        self.assertFalse(self.marker.exists())
        self.assertFalse((self.box.state / "noxys.lock").exists())
        # the instance can be installed again
        rc, _, err = self.box.dsetup(FAKE_FETCH_FILES="Note.md", FAKE_FETCH_DB="1")
        self.assertEqual(rc, 0, err)

    def test_redirected_parent_keeps_the_marker_and_external_files(self):
        self.assertEqual(self.interrupt()[0], 143)
        parent = self.vault.parent
        parent.rename(parent.with_name("original-vaults"))
        elsewhere = self.box.root / "elsewhere"
        (elsewhere / "noxys").mkdir(parents=True)
        parent.symlink_to(elsewhere)
        note = elsewhere / "noxys/keep.md"
        note.write_text("keep")
        rc, _, err = self.reset()
        self.assertEqual(rc, 4, err)
        self.assertTrue(self.marker.exists())
        self.assertEqual(note.read_text(), "keep")

    def test_a_preexisting_note_is_never_removed(self):
        pre = self.populate(
            {
                "Existing.md": "my note\n",
                "Daily/2026.md": "daily\n",
                ".git/config": "[core]\n",
            }
        )
        self.new_files("notes/a.md", "Daily/new.md", "top.md")
        self.write_marker(vault_preexisting=pre)
        rc, out, err = self.reset()
        self.assertEqual(rc, 0, err)
        self.assertEqual((self.vault / "Existing.md").read_text(), "my note\n")
        self.assertEqual((self.vault / "Daily/2026.md").read_text(), "daily\n")
        self.assertEqual((self.vault / ".git/config").read_text(), "[core]\n")
        self.assertEqual(self.tree(self.vault), sorted(pre))
        q = self.quarantine()
        self.assertEqual(
            self.tree(q), ["Daily", "Daily/new.md", "notes", "notes/a.md", "top.md"]
        )
        self.assertIn("3 entries moved", out)

    def test_a_preexisting_database_directory_is_emptied_not_removed(self):
        self.db.mkdir(parents=True)
        (self.db / "000001.ldb").write_text("ldb")
        (self.db / "sub").mkdir()
        (self.db / "sub/x").write_text("x")
        self.write_marker(db_preexisted=True)
        rc, _, err = self.reset()
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.db.is_dir())
        self.assertEqual(os.listdir(str(self.db)), [])

    def test_symlinks_are_moved_and_never_followed(self):
        outside = self.box.root / "outside"
        outside.mkdir()
        (outside / "precious.md").write_text("precious")
        self.vault.mkdir(parents=True)
        os.symlink(str(outside), str(self.vault / "link"))
        self.write_marker()
        rc, _, err = self.reset()
        self.assertEqual(rc, 0, err)
        self.assertEqual((outside / "precious.md").read_text(), "precious")
        self.assertFalse(os.path.lexists(str(self.vault / "link")))
        self.assertTrue(os.path.islink(str(self.quarantine() / "link")))

    def test_dry_run_lists_and_changes_nothing(self):
        pre = self.populate({"Existing.md": "my note\n"})
        self.new_files("notes/a.md")
        self.db.mkdir(parents=True)
        (self.db / "000001.ldb").write_text("ldb")
        self.write_marker(vault_preexisting=pre)
        before = (self.tree(self.vault), self.tree(self.db), self.marker.read_text())
        rc, out, err = self.reset("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("would move notes/a.md", out)
        self.assertIn("would remove directory notes", out)
        self.assertEqual(
            (self.tree(self.vault), self.tree(self.db), self.marker.read_text()), before
        )
        self.assertEqual(list((self.box.share / "noxys").glob("reset-partial-*")), [])

    def test_no_marker_refuses_and_changes_nothing(self):
        self.populate({"Existing.md": "my note\n"})
        before = self.tree(self.vault)
        rc, _, err = self.reset()
        self.assertEqual(rc, 4, err)
        self.assertIn("nothing to reset", err)
        self.assertEqual(self.tree(self.vault), before)

    def test_missing_instance_env_refuses_reset(self):
        self.new_files("keep.md")
        self.write_marker()
        (self.box.cfg / "noxys/instance.env").unlink()
        rc, _, err = self.reset()
        self.assertEqual(rc, 4, err)
        self.assertIn("cannot confirm", err)
        self.assertTrue((self.vault / "keep.md").exists())
        self.assertTrue(self.marker.exists())

    def test_marker_vault_differing_from_instance_env_refuses(self):
        self.box.make_instance(
            "noxys", mode="daemon", vault_files=("Existing.md", "new.md"), db=False
        )
        self.write_marker(vault=str(self.box.vault / "elsewhere"))
        before = self.tree(self.vault)
        rc, _, err = self.reset()
        self.assertEqual(rc, 4, err)
        self.assertIn("does not match instance.env", err)
        self.assertEqual(self.tree(self.vault), before)
        self.assertTrue(self.marker.exists())

    def test_marker_db_differing_from_instance_env_refuses(self):
        self.box.make_instance("noxys", mode="daemon", vault_files=("new.md",), db=True)
        self.write_marker(db=str(self.box.root / "other-db"))
        rc, _, err = self.reset()
        self.assertEqual(rc, 4, err)
        self.assertTrue((self.db / "000001.ldb").exists())
        self.assertTrue((self.vault / "new.md").exists())

    def test_unsafe_or_broken_markers_refuse(self):
        self.vault.mkdir(parents=True)
        (self.vault / "keep.md").write_text("k")
        cases = {
            "wrong instance": dict(instance="elsewhere"),
            "relative vault": dict(vault="relative/vault"),
            "root vault": dict(vault="/"),
            "home vault": dict(vault=str(self.box.home)),
            "home ancestor": dict(vault=str(self.box.home.parent)),
            "db inside the vault": dict(db=str(self.vault / "db")),
            "missing field": dict(vault_preexisting=None),
            "bad preexisting path": dict(vault_preexisting=["../x"]),
            "db_preexisted not a bool": dict(db_preexisted="no"),
        }
        for label, override in cases.items():
            with self.subTest(label):
                doc = self.write_marker(
                    **{k: v for k, v in override.items() if v is not None}
                )
                if (
                    "vault_preexisting" in override
                    and override["vault_preexisting"] is None
                ):
                    del doc["vault_preexisting"]
                    self.marker.write_text(json.dumps(doc))
                rc, _, err = self.reset()
                self.assertEqual(rc, 4, err)
                self.assertEqual((self.vault / "keep.md").read_text(), "k")
                self.assertTrue(self.marker.exists())
        self.marker.write_text("{not json")
        rc, _, err = self.reset()
        self.assertEqual(rc, 4, err)
        self.assertEqual((self.vault / "keep.md").read_text(), "k")

    def test_an_active_unit_refuses(self):
        self.vault.mkdir(parents=True)
        (self.vault / "new.md").write_text("n")
        self.write_marker()
        self.box.set_active()
        rc, _, err = self.reset()
        self.assertEqual(rc, 4, err)
        self.assertIn("is active", err)
        self.assertTrue((self.vault / "new.md").exists())

    def test_a_busy_lock_exits_3_and_changes_nothing(self):
        self.vault.mkdir(parents=True)
        (self.vault / "new.md").write_text("n")
        self.write_marker()
        holder = subprocess.Popen(["sleep", "30"])
        self.addCleanup(holder.kill)
        lock = self.box.state / "noxys.lock"
        lock.mkdir()
        (lock / "pid").write_text("%d\n" % holder.pid)
        rc, _, err = self.reset(LIVESYNC_LOCK_WAIT="1")
        self.assertEqual(rc, 3, err)
        self.assertTrue((self.vault / "new.md").exists())
        self.assertTrue(self.marker.exists())

    def test_it_does_not_combine_with_other_modes(self):
        for extra in (
            ["--check"],
            ["--instance", "noxys"],
            ["--mode", "daemon"],
            ["--force"],
        ):
            with self.subTest(extra):
                self.assertEqual(
                    self.box.setup("--reset-partial", "noxys", *extra)[0], 2
                )
        self.assertEqual(self.box.setup("--reset-partial")[0], 2)
        self.assertEqual(self.box.setup("--reset-partial", "Bad Name")[0], 2)


class SetupAlertTest(D.DBase):
    def linger_alert(self, **extra):
        return self.box.dsetup(
            FAKE_LOGINCTL_RC="1",
            FAKE_SUDO_RC="1",
            FAKE_FETCH_FILES="Note.md",
            FAKE_FETCH_DB="1",
            **extra,
        )

    def setUp(self):
        super().setUp()
        self.box.write_settings("noxys")

    def test_a_failed_send_is_classified_in_the_state_log_and_leaks_no_token(self):
        C.exe(self.box.tools / "agent-alert", D.alert_fake(D.TOKEN_URL, 1))
        rc, out, err = self.linger_alert()
        self.assertEqual(rc, 1, err)  # the exit status is the linger one, unaffected
        log = (self.box.state / "noxys.log").read_text()
        self.assertRegex(
            log.strip().splitlines()[-1],
            r"^%s alert result=fail backend=unknown reason=unknown$" % ISO,
        )
        for blob in (log, out, err):
            self.assertNotIn("TEST-123456", blob)
            self.assertNotIn("telegram.org", blob)
        for path in self.box.home.rglob("*"):
            if path.is_file():
                self.assertNotIn(
                    "TEST-123456", path.read_text(errors="replace"), str(path)
                )

    def test_a_delivered_alert_is_logged_as_ok(self):
        rc, _, err = self.linger_alert()
        self.assertEqual(rc, 1, err)
        log = (self.box.state / "noxys.log").read_text()
        self.assertRegex(
            log.strip().splitlines()[-1],
            r"^%s alert result=ok backend=telegram reason=-$" % ISO,
        )


class SetupAlertMissingTest(D.DBase):
    alert = False

    def test_missing_agent_alert_is_visible(self):
        self.box.write_settings("noxys")
        rc, _, err = self.box.dsetup(
            FAKE_LOGINCTL_RC="1",
            FAKE_SUDO_RC="1",
            FAKE_FETCH_FILES="Note.md",
            FAKE_FETCH_DB="1",
        )
        self.assertEqual(rc, 1, err)
        log = (self.box.state / "noxys.log").read_text()
        self.assertRegex(
            log.strip().splitlines()[-1],
            r"^%s alert result=fail backend=none reason=no-backend$" % ISO,
        )


class SetupJournalTest(D.DBase):
    def inactive_setup(self, **extra):
        self.box.write_settings("noxys")
        return self.box.dsetup(
            FAKE_STAY_INACTIVE="1",
            FAKE_FETCH_FILES="Note.md",
            FAKE_FETCH_DB="1",
            **extra,
        )

    def test_volatile_journal_and_no_linger_are_named(self):
        rc, _, err = self.inactive_setup(
            LIVESYNC_JOURNAL_DIR=str(self.box.root / "nope"), FAKE_LINGER="no"
        )
        self.assertEqual(rc, 1, err)
        self.assertIn(
            "volatile journal (no %s): logs are lost at reboot"
            % (self.box.root / "nope"),
            err,
        )
        self.assertIn("linger off: the user journal and unit stop at logout", err)
        self.assertIn("see the state log: %s" % (self.box.state / "noxys.log"), err)

    def test_persistent_journal_with_linger_only_points_to_the_state_log(self):
        jd = self.box.root / "journal"
        jd.mkdir()
        rc, _, err = self.inactive_setup(
            LIVESYNC_JOURNAL_DIR=str(jd), FAKE_LINGER="yes"
        )
        self.assertEqual(rc, 1, err)
        self.assertNotIn("volatile", err)
        self.assertNotIn("linger off", err)
        self.assertIn("see the state log", err)

    def test_a_readable_journal_adds_nothing(self):
        C.exe(self.box.tools / "journalctl", "#!/bin/sh\necho 'a line'\n")
        rc, _, err = self.inactive_setup()
        self.assertEqual(rc, 1, err)
        self.assertNotIn("journal=empty", err)


class IsolatedInterpreterTest(PartialBase):
    def test_a_planted_json_py_in_the_cwd_never_runs(self):
        hostile = self.box.root / "hostile"
        hostile.mkdir()
        sentinel = self.box.root / "PWNED"
        (hostile / "json.py").write_text(
            "open(%r, 'w').write('x')\n" % str(sentinel)
        )
        rc, _, err = self.interrupt(cwd=str(hostile))
        self.assertEqual(rc, 143, err)
        self.assertTrue(self.marker.exists())
        rc, _, err = self.box.dsetup(cwd=str(hostile))
        self.assertEqual(rc, 4, err)
        self.assertNotIn("started unknown", err)
        rc, _, err = self.reset(cwd=str(hostile))
        self.assertEqual(rc, 0, err)
        self.assertFalse(self.marker.exists())
        self.assertFalse(sentinel.exists())


class SharedContractTest(unittest.TestCase):
    def body(self, path):
        m = re.search(r"^alert_send\(\) \{\n.*?^\}\n", path.read_text(), re.M | re.S)
        self.assertIsNotNone(m, path)
        return m.group(0)

    def test_alert_send_is_byte_identical_in_the_three_scripts(self):
        bodies = {name: self.body(p) for name, p in SCRIPTS.items()}
        self.assertEqual(
            len(set(bodies.values())), 1, "alert_send differs between the scripts"
        )

    def test_no_agent_alert_call_discards_its_output(self):
        for name, p in SCRIPTS.items():
            code = "\n".join(
                ln
                for ln in p.read_text().splitlines()
                if not ln.lstrip().startswith("#")
            )
            self.assertIsNone(re.search(r"agent-alert[^|]*>/dev/null 2>&1", code), name)
            self.assertIsNone(re.search(r"agent-alert[^|;]*&>/dev/null", code), name)

    def test_alert_send_never_writes_the_raw_output(self):
        body = self.body(C.WRAP)
        self.assertNotIn('"$err" >', body)
        self.assertNotIn('echo "$err"', body)
        self.assertNotIn("printf '%s\\n' \"$err\"", body)

    def test_the_test_is_wired_into_ci(self):
        self.assertIn("python3 scripts/test_livesync_setup_partial.py", C.VALIDATE)


if __name__ == "__main__":
    unittest.main()
