#!/usr/bin/env python3
"""gh-app-token / git-credential-ghapp: JWT signature, token flow, cache, helper silence.

Nothing here reaches GitHub: `curl` is a fake script in a sandbox PATH that answers the two
App endpoints with canned JSON, and the RSA key is generated on the fly with openssl.
Python 3.9-compatible, stdlib only.
"""

import base64
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKEN_BIN = ROOT / "dot_local/bin/executable_gh-app-token"
HELPER_BIN = ROOT / "dot_local/bin/executable_git-credential-ghapp"
WRAPPER_BIN = ROOT / "dot_local/bin/executable_gh-app"
HAVE_OPENSSL = shutil.which("openssl") is not None

FAKE_CURL = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_CURL_LOG"
[ -n "${FAKE_CURL_FAIL:-}" ] && exit 22
case "$*" in
  *access_tokens*) echo '{"token":"ghs_fake","expires_at":"2099-01-01T00:00:00Z"}' ;;
  *installations*) echo '[{"id":7,"account":{"login":"Jsoyer"}},{"id":9,"account":{"login":"noxys-eu"}}]' ;;
esac
"""


def b64url_decode(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@unittest.skipUnless(HAVE_OPENSSL, "openssl is required")
class GhAppTokenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gh-app-token-test."))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "curl.log"
        self.key = self.tmp / "key.pem"
        self.pub = self.tmp / "pub.pem"
        subprocess.run(["openssl", "genrsa", "-out", str(self.key), "2048"],
                       check=True, capture_output=True)
        subprocess.run(["openssl", "rsa", "-in", str(self.key), "-pubout", "-out", str(self.pub)],
                       check=True, capture_output=True)
        curl = self.bin / "curl"
        curl.write_text(FAKE_CURL)
        curl.chmod(curl.stat().st_mode | stat.S_IXUSR)
        self.env = {
            "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
            "HOME": str(self.home),
            "GH_APP_ID": "12345",
            "GH_APP_KEY_FILE": str(self.key),
            "FAKE_CURL_LOG": str(self.log),
        }

    def run_tool(self, tool, *args, stdin=None, env=None):
        return subprocess.run(["bash", str(tool), *args], input=stdin, text=True,
                              capture_output=True, env=env or self.env)

    def test_jwt_is_a_valid_rs256_signature_with_the_app_id(self):
        out = self.run_tool(TOKEN_BIN, "--print-jwt")
        self.assertEqual(out.returncode, 0, out.stderr)
        header, payload, sig = out.stdout.strip().split(".")
        self.assertEqual(json.loads(b64url_decode(header)), {"alg": "RS256", "typ": "JWT"})
        claims = json.loads(b64url_decode(payload))
        self.assertEqual(claims["iss"], "12345")
        self.assertLess(claims["exp"] - claims["iat"], 660)  # GitHub rejects > 10 minutes
        sigfile = self.tmp / "sig.bin"
        sigfile.write_bytes(b64url_decode(sig))
        ok = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(self.pub), "-signature", str(sigfile)],
            input=("%s.%s" % (header, payload)).encode(), capture_output=True)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

    def test_token_flow_resolves_owner_case_insensitively_and_caches(self):
        first = self.run_tool(TOKEN_BIN, "jsoyer")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout.strip(), "ghs_fake")
        self.assertIn("installations/7/access_tokens", self.log.read_text())
        cache = self.home / ".cache/gh-app-token/jsoyer.json"
        self.assertEqual(stat.S_IMODE(cache.stat().st_mode), 0o600)
        calls = len(self.log.read_text().splitlines())
        # Second call must not touch the network, even if curl would now fail.
        env = dict(self.env, FAKE_CURL_FAIL="1")
        second = self.run_tool(TOKEN_BIN, "jsoyer", env=env)
        self.assertEqual(second.stdout.strip(), "ghs_fake")
        self.assertEqual(len(self.log.read_text().splitlines()), calls)

    def test_expired_cache_is_refreshed(self):
        cache = self.home / ".cache/gh-app-token"
        cache.mkdir(parents=True)
        (cache / "noxys-eu.json").write_text(json.dumps({"token": "old", "expires": 1}))
        out = self.run_tool(TOKEN_BIN, "noxys-eu")
        self.assertEqual(out.stdout.strip(), "ghs_fake")
        self.assertIn("installations/9/access_tokens", self.log.read_text())

    def test_owner_without_installation_fails(self):
        out = self.run_tool(TOKEN_BIN, "someone-else")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("not installed", out.stderr)

    def test_invalid_owner_and_missing_config_are_refused(self):
        self.assertNotEqual(self.run_tool(TOKEN_BIN, "a/b").returncode, 0)
        env = {k: v for k, v in self.env.items() if k != "GH_APP_ID"}
        self.assertNotEqual(self.run_tool(TOKEN_BIN, "jsoyer", env=env).returncode, 0)
        env = dict(self.env, GH_APP_KEY_FILE=str(self.tmp / "missing.pem"))
        self.assertNotEqual(self.run_tool(TOKEN_BIN, "jsoyer", env=env).returncode, 0)

    def test_app_id_falls_back_to_file_and_environment_wins(self):
        env = {k: v for k, v in self.env.items() if k != "GH_APP_ID"}
        cfg = self.home / ".config" / "gh-app"
        cfg.mkdir(parents=True)
        (cfg / "app-id").write_text("6324663\n")
        out = self.run_tool(TOKEN_BIN, "--print-jwt", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        payload = out.stdout.strip().split(".")[1]
        payload += "=" * (-len(payload) % 4)
        self.assertEqual(json.loads(base64.urlsafe_b64decode(payload))["iss"], "6324663")
        out = self.run_tool(TOKEN_BIN, "--print-jwt")  # env GH_APP_ID=12345 wins
        payload = out.stdout.strip().split(".")[1]
        payload += "=" * (-len(payload) % 4)
        self.assertEqual(json.loads(base64.urlsafe_b64decode(payload))["iss"], "12345")

    def test_garbage_app_id_file_is_refused(self):
        env = {k: v for k, v in self.env.items() if k != "GH_APP_ID"}
        cfg = self.home / ".config" / "gh-app"
        cfg.mkdir(parents=True)
        (cfg / "app-id").write_text('1"; rm -rf /\n')
        out = self.run_tool(TOKEN_BIN, "--print-jwt", env=env)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("alphanumeric", out.stderr)

    def test_helper_is_silent_without_app_config_so_git_falls_through(self):
        # The managed .gitconfig chains this helper before `gh auth git-credential`:
        # without an App ID/key it must print nothing and exit 0 so git tries the next helper.
        env = {k: v for k, v in self.env.items() if k not in ("GH_APP_ID", "GH_APP_KEY_FILE")}
        out = self.run_tool(HELPER_BIN, "get", stdin="protocol=https\nhost=github.com\npath=jsoyer/x\n\n", env=env)
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stdout, "")

    def make_helper_dir(self):
        d = self.tmp / "helper"
        d.mkdir()
        shutil.copy(str(HELPER_BIN), str(d / "git-credential-ghapp"))
        shutil.copy(str(TOKEN_BIN), str(d / "gh-app-token"))
        for f in d.iterdir():
            f.chmod(0o755)
        return d / "git-credential-ghapp"

    def test_helper_answers_for_github_only(self):
        helper = self.make_helper_dir()
        ask = "protocol=https\nhost=github.com\npath=jsoyer/homelab\n\n"
        out = self.run_tool(helper, "get", stdin=ask)
        self.assertEqual(out.stdout, "username=x-access-token\npassword=ghs_fake\n")
        other = self.run_tool(helper, "get", stdin="protocol=https\nhost=gitlab.com\npath=x/y\n\n")
        self.assertEqual(other.stdout, "")
        unknown = self.run_tool(helper, "get", stdin="host=github.com\npath=nobody/repo\n\n")
        self.assertEqual((unknown.returncode, unknown.stdout), (0, ""))
        store = self.run_tool(helper, "store", stdin=ask)
        self.assertEqual((store.returncode, store.stdout), (0, ""))

    def test_scripts_never_print_or_log_the_private_key(self):
        text = TOKEN_BIN.read_text() + HELPER_BIN.read_text()
        self.assertNotIn("BEGIN", text)
        self.assertNotIn("GITHUB_TOKEN", text)
        self.assertNotIn("GH_TOKEN", text)


class GhAppWrapperTest(unittest.TestCase):
    """gh-app: owner detection and token hand-off, with fake gh and gh-app-token."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gh-app-wrapper-test."))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.dir = self.tmp / "bin"
        self.dir.mkdir()
        shutil.copy(str(WRAPPER_BIN), str(self.dir / "gh-app"))
        (self.dir / "gh-app-token").write_text('#!/bin/sh\necho "token-for-$1"\n')
        (self.dir / "gh").write_text(
            '#!/bin/sh\necho "GH_TOKEN=$GH_TOKEN args=$*"\n')
        for f in self.dir.iterdir():
            f.chmod(0o755)
        self.env = {"PATH": str(self.dir) + os.pathsep + os.environ["PATH"],
                    "HOME": str(self.tmp)}

    def run_wrapper(self, *args, cwd=None):
        return subprocess.run([str(self.dir / "gh-app"), *args], capture_output=True,
                              text=True, env=self.env, cwd=str(cwd or self.tmp))

    def test_owner_from_repo_flag_forms(self):
        for args in (["-R", "noxys-eu/x", "issue", "list"], ["--repo", "noxys-eu/x", "issue", "list"],
                     ["issue", "list", "--repo=noxys-eu/x"]):
            out = self.run_wrapper(*args)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertTrue(out.stdout.startswith("GH_TOKEN=token-for-noxys-eu args="), out.stdout)
            self.assertIn("issue list", out.stdout)

    def test_owner_from_origin_remote(self):
        for url, owner in (("https://github.com/jsoyer/homelab", "jsoyer"),
                           ("git@github.com:noxys-eu/y.git", "noxys-eu")):
            repo = self.tmp / owner
            repo.mkdir(exist_ok=True)
            subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
            subprocess.run(["git", "remote", "add", "origin", url], cwd=str(repo), check=True)
            out = self.run_wrapper("pr", "list", cwd=repo)
            self.assertTrue(out.stdout.startswith("GH_TOKEN=token-for-%s " % owner), out.stdout)

    def test_unknown_owner_is_refused_and_token_not_exported(self):
        out = self.run_wrapper("pr", "list")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("-R owner/repo", out.stderr)
        self.assertNotIn("export GH_TOKEN", WRAPPER_BIN.read_text())


if __name__ == "__main__":
    unittest.main()
