#!/usr/bin/env python3
"""secret-read: single 1Password read entry point (Connect REST + `op`).

Nothing here touches the real `op`, the real network or a real Connect server:
- `op` is a fake Python script in a sandbox PATH that records its argv and environ;
- Connect is a local fake HTTPS server (self-signed cert generated with openssl, TLS
  verification stays ON: the client trusts it through SECRET_READ_CA_FILE and the
  test-only SECRET_READ_CONNECT_ADDR keeps the URL host `fake.ts.net` valid);
- `agent-alert` is a fake that records its argv.

Timing scenarios use the reduced SECRET_READ_* env knobs so the suite stays fast;
the strict default constants are checked in unit tests only.
Python 3.9-compatible, stdlib only.
"""

import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock
from pathlib import Path

sys.dont_write_bytecode = True  # never leave __pycache__ next to deployed sources

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "dot_local" / "bin" / "executable_secret-read"

VALUE = "S3CRET-value-sentinel-1"
CONNECT_TOK = "CONNECT-token-sentinel-2"
SA_TOK = "SA-token-sentinel-3"
BODY_SENTINEL = "BODY-sentinel-4"
ADMIN_REF = "op://" + "Infra-Admin" + "/x/y"  # concatenated: no literal in the repo

ITEM_FIELDS = [
    {"id": "f1", "label": "bot-token", "value": VALUE, "type": "CONCEALED"},
    {"id": "f2", "label": "chat-id", "value": "123"},
    {"id": "f3", "label": "other", "value": "zzz", "section": {"id": "s1"}},
    {"id": "f4", "label": "no-value"},
]


def connect_item(title, fields=None):
    return {
        "id": "iid-" + title, "title": title, "vault": {"id": "vid-Infra"},
        "sections": [{"id": "s1", "label": "Extra"}],
        "fields": fields if fields is not None else ITEM_FIELDS,
    }


def op_item(title):
    """`op item get --format=json` flavour: same data, op-specific extras."""
    data = connect_item(title)
    data["fields"] = [dict(f, reference="op://x/y/z", purpose="NOTES") for f in ITEM_FIELDS]
    data["fields"][2]["section"] = {"id": "s1", "label": "Extra"}
    return data


EXPECTED_ITEM = {"fields": [
    {"label": "bot-token", "value": VALUE},
    {"label": "chat-id", "value": "123"},
    {"label": "other", "value": "zzz"},
]}

FAKE_OP = """#!{py}
import json, os, sys, time
d = os.environ["FAKE_OP_DIR"]
cfg = json.load(open(os.path.join(d, "cfg.json")))
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "env": dict(os.environ)}}) + "\\n")
if cfg.get("sleep"):
    time.sleep(cfg["sleep"])
if cfg.get("bg"):
    import subprocess
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(4)"], stdin=subprocess.DEVNULL)
a = sys.argv[1:]
if a[:1] == ["whoami"]:
    sys.exit(0 if cfg.get("whoami", True) else 1)
if a[:1] == ["read"]:
    v = cfg.get("values", {{}}).get(a[-1])
    if v is None:
        sys.stderr.write("[ERROR] isn't an item in vault\\n")
        sys.exit(1)
    sys.stdout.write(v)
    sys.exit(0)
if a[:2] == ["document", "get"]:
    vault = a[a.index("--vault") + 1]
    value = cfg.get("documents", {{}}).get(vault + "/" + a[2])
    if value is None:
        sys.stderr.write("[ERROR] isn't an item in vault\\n")
        sys.exit(1)
    sys.stdout.buffer.write(value.encode())
    sys.exit(0)
if a[:2] == ["item", "get"]:
    vault = a[a.index("--vault") + 1]
    it = cfg.get("items", {{}}).get(vault + "/" + a[2])
    if it is None:
        sys.stderr.write("[ERROR] isn't an item in vault\\n")
        sys.exit(1)
    sys.stdout.write(json.dumps(it))
    sys.exit(0)
sys.exit(1)
"""

FAKE_ALERT = """#!{py}
import json, os, sys
with open(os.path.join(os.environ["FAKE_ALERT_DIR"], "alerts.jsonl"), "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:],
                        "op_env": [k for k in os.environ if k.startswith("OP_")]}}) + "\\n")
sys.exit(int(os.environ.get("FAKE_ALERT_RC", "0")))
"""

CERT = {}


def setUpModule():
    if not shutil.which("openssl"):
        raise unittest.SkipTest("openssl not available to build the test certificate")
    d = tempfile.mkdtemp(prefix="secret-read-cert-")
    CERT["dir"] = d
    CERT["key"] = os.path.join(d, "key.pem")
    CERT["cert"] = os.path.join(d, "cert.pem")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
         "-nodes", "-keyout", CERT["key"], "-out", CERT["cert"], "-days", "2",
         "-subj", "/CN=fake.ts.net", "-addext", "subjectAltName=DNS:fake.ts.net"],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def tearDownModule():
    shutil.rmtree(CERT.get("dir", ""), ignore_errors=True)


def load_module():
    loader = importlib.machinery.SourceFileLoader("secret_read_under_test", str(SCRIPT))
    spec = importlib.util.spec_from_loader("secret_read_under_test", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Listener:
    """Raw TCP listener that counts connections and closes them at once (a Connect that is
    'up' at the TCP level but never speaks TLS) -- also serves as a connection counter."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.connections = 0
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.connections += 1
            conn.close()

    def close(self):
        self.sock.close()


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class FakeConnect:
    """Local HTTPS Connect: counts requests, can delay, redirect, or answer junk."""

    def __init__(self, items, token=CONNECT_TOK):
        self.items = items  # {vault name: {title: detail dict}}
        self.token = token
        self.delay = 0.0
        self.redirects = {}  # request number (1-based) -> (status, location)
        self.raw = None  # raw bytes to answer every request with (status 200)
        self.detail_404 = False
        self.document_files = [{"id": "testdoc", "name": "fleet.yml"}]
        self.requests = []
        self.auth = []
        self.lock = threading.Lock()
        self.stop_evt = threading.Event()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(CERT["cert"], CERT["key"])
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def setup(self):
                try:
                    self.request = ctx.wrap_socket(self.request, server_side=True)
                except OSError:
                    self.request.close()
                    raise
                super().setup()

            def finish(self):
                try:
                    super().finish()
                finally:
                    self.request.close()

            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.handle(self)

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True
            block_on_close = False

            def handle_error(self, *a):
                pass

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = "https://fake.ts.net:%d" % self.port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.stop_evt.set()
        self.server.shutdown()
        self.server.server_close()

    @staticmethod
    def _send(h, code, body, ctype="application/json"):
        h.send_response(code)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def handle(self, h):
        with self.lock:
            self.requests.append(h.path)
            n = len(self.requests)
            self.auth.append(h.headers.get("Authorization"))
        if self.delay:
            self.stop_evt.wait(self.delay)
        if n in self.redirects:
            code, loc = self.redirects[n]
            h.send_response(code)
            h.send_header("Location", loc)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        if self.raw is not None:
            return self._send(h, 200, self.raw)
        if h.path == "/heartbeat":
            return self._send(h, 200, b".", "text/plain")
        if h.headers.get("Authorization") != "Bearer " + self.token:
            return self._send(h, 401, json.dumps({"message": BODY_SENTINEL}).encode())
        u = urllib.parse.urlsplit(h.path)
        filt = (urllib.parse.parse_qs(u.query).get("filter") or [""])[0]
        m = re.fullmatch(r'\w+ eq "(.*)"', filt)
        name = m.group(1).replace('\\"', '"').replace("\\\\", "\\") if m else None
        parts = u.path.strip("/").split("/")
        if parts == ["v1", "vaults"]:
            out = [{"id": "vid-" + v, "name": v} for v in self.items if name in (None, v)]
            return self._send(h, 200, json.dumps(out).encode())
        vault = parts[2][4:] if len(parts) >= 3 else ""
        if len(parts) == 4 and parts[3] == "items" and vault in self.items:
            out = [{"id": "iid-" + t, "title": t} for t in self.items[vault] if name in (None, t)]
            return self._send(h, 200, json.dumps(out).encode())
        if len(parts) == 5 and vault in self.items:
            detail = self.items[vault].get(parts[4][4:])
            if detail is not None and not self.detail_404:
                return self._send(h, 200, json.dumps(detail).encode())
        if parts[:5] == ["v1", "vaults", "vid-Infra", "items", "iid-Fleet"]:
            if parts[5:] == ["files"]:
                return self._send(h, 200, json.dumps(self.document_files).encode())
            if parts[5:] == ["files", "testdoc", "content"]:
                return self._send(h, 200, DOCUMENT, "application/octet-stream")
        return self._send(h, 404, json.dumps({"status": 404, "message": BODY_SENTINEL}).encode())


class Result:
    def __init__(self, code, out, err, secs):
        self.code, self.out, self.err, self.secs = code, out, err, secs


class Box:
    """Sandbox: HOME, config dir, state dir, PATH with fake `op` and `agent-alert`."""

    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="secret-read-test-")
        self.home = os.path.join(self.tmp, "home")
        self.conf = os.path.join(self.tmp, "conf")
        self.state = os.path.join(self.tmp, "state")
        self.bin = os.path.join(self.tmp, "bin")
        self.opdir = os.path.join(self.tmp, "opdir")
        self.alertdir = os.path.join(self.tmp, "alertdir")
        for d in (self.home, self.conf, self.bin, self.opdir, self.alertdir):
            os.makedirs(d)
        for name, tpl in (("op", FAKE_OP), ("agent-alert", FAKE_ALERT)):
            p = os.path.join(self.bin, name)
            Path(p).write_text(tpl.format(py=sys.executable))
            os.chmod(p, 0o755)
        self.cfg = os.path.join(self.conf, "config")
        self.op_cfg()

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def config(self, backend="auto", host="", mode="none", alerts="1", raw=None):
        text = raw if raw is not None else (
            "OP_BACKEND=%s\nOP_CONNECT_HOST=%s\nOP_CLOUD_MODE=%s\nALERTS=%s\n"
            % (backend, host, mode, alerts))
        Path(self.cfg).write_text(text)

    def token(self, name="connect-token", value=CONNECT_TOK, mode=0o600):
        p = os.path.join(self.conf, name)
        Path(p).write_text(value)
        os.chmod(p, mode)
        return p

    def op_cfg(self, **kw):
        Path(self.opdir, "cfg.json").write_text(json.dumps(kw))

    def run(self, args, stdin="", env=None, timeout=90, *, binary=False):
        e = {
            "PATH": self.bin + ":/usr/bin:/bin", "HOME": self.home,
            "SECRET_READ_CONFIG": self.cfg, "SECRET_READ_STATE_DIR": self.state,
            "SECRET_READ_AGENT_ALERT": os.path.join(self.bin, "agent-alert"),
            "FAKE_OP_DIR": self.opdir, "FAKE_ALERT_DIR": self.alertdir,
            "SECRET_READ_TESTING": "1", "SECRET_READ_SESSION": "gui",
            "SECRET_READ_CA_FILE": CERT["cert"], "SECRET_READ_CONNECT_ADDR": "127.0.0.1",
        }
        e.update(env or {})
        t0 = time.monotonic()
        p = subprocess.run([sys.executable, str(SCRIPT)] + args,
                           input=stdin.encode() if binary else stdin, env=e,
                           capture_output=True, text=not binary, timeout=timeout)
        return Result(p.returncode, p.stdout, p.stderr, time.monotonic() - t0)

    def _jsonl(self, path):
        if not os.path.exists(path):
            return []
        return [json.loads(x) for x in Path(path).read_text().splitlines() if x]

    def op_calls(self):
        return self._jsonl(os.path.join(self.opdir, "calls.jsonl"))

    def alerts(self):
        return self._jsonl(os.path.join(self.alertdir, "alerts.jsonl"))

    def log(self):
        p = os.path.join(self.state, "secret-read.log")
        return Path(p).read_text() if os.path.exists(p) else ""

    def stamps(self):
        if not os.path.isdir(self.state):
            return []
        return [f for f in os.listdir(self.state) if f.startswith("alert-")]


class BoxCase(unittest.TestCase):
    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.cleanup)
        self._servers = []
        self.addCleanup(self._close_servers)

    def _close_servers(self):
        for s in self._servers:
            s.close()

    def connect(self, items=None, **kw):
        srv = FakeConnect(items if items is not None else {"Infra": {"Telegram": connect_item("Telegram")}}, **kw)
        self._servers.append(srv)
        return srv

    def listener(self):
        s = Listener()
        self._servers.append(s)
        return s

    def assert_clean(self, res, *sentinels):
        """No secret/token anywhere visible: stderr, journal, op argv, agent-alert argv."""
        blob = json.dumps([c["argv"] for c in self.box.op_calls()]) \
            + json.dumps([a["argv"] for a in self.box.alerts()]) + res.err + self.box.log()
        for s in sentinels:
            self.assertNotIn(s, blob)


REF = "op://Infra/Telegram/bot-token"
DOCUMENT = b"hosts:\r\n  sample-node:\r\n    # document bytes"


class TestUnits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_module()

    def test_default_constants(self):
        self.assertEqual(self.m.DEFAULT_CONNECT_TIMEOUT, 3)
        self.assertEqual(self.m.DEFAULT_OP_BUDGET, 15)

    def test_budget_formula(self):
        self.assertEqual([self.m.connect_budget(n) for n in (1, 2, 3, 10)], [9, 15, 20, 20])

    def test_url_validation(self):
        for ok in ("https://x.ts.net", "https://x.ts.net:8443", "https://a.b.ts.net/"):
            self.m.validate_host(ok)
        for bad in ("http://x.ts.net", "https://exemple.com", "https://100.63.0.1",
                    "https://100.128.0.1", "https://ts.net", "https://u:p@x.ts.net",
                    "https://x.ts.net/path", "ftp://x.ts.net", "https://x.ts.net.evil.com",
                    "https://[::1]", "https://100.100.1.2", "https://100.64.0.1:8443",
                    "https://127.0.0.1", "https://[fd7a:115c:a1e0::1]", "https://[::1]:443"):
            with self.assertRaises(self.m.BadUrl, msg=bad):
                self.m.validate_host(bad)

    def test_parse_ref(self):
        r = self.m.parse_ref("op://Infra/It em/Sec/fld", False)
        self.assertEqual((r.vault, r.item, r.section, r.field), ("Infra", "It em", "Sec", "fld"))
        r = self.m.parse_ref("op://Infra/It/fld", False)
        self.assertIsNone(r.section)
        r = self.m.parse_ref("op://Infra/It", True)
        self.assertEqual((r.vault, r.item, r.field), ("Infra", "It", None))
        for bad in ("Infra/It/f", "op://Infra/It", "op://Infra//f", "op://Infra/../f",
                    "op://Infra/It/f\x07", "op://a/b/c/d/e", "op://", "op://Infra/-x/f"):
            with self.assertRaises(self.m.RefError, msg=bad):
                self.m.parse_ref(bad, False)
        with self.assertRaises(self.m.RefError):
            self.m.parse_ref("op://Infra/It/f", True)

    def test_source_constraints(self):
        text = SCRIPT.read_text()
        self.assertIn("from __future__ import annotations", text)
        for pat in (r"CERT_NONE", r"check_hostname *= *False", r"shell *= *True",
                    r"^\s*match ", r"op://" + "Infra-Admin"):
            self.assertIsNone(re.search(pat, text, re.M), pat)
        for word in ("auto", "connect", "cloud", "Infra-Admin", "SECRET_READ_ALERT_INTERVAL",
                     "OP_SERVICE_ACCOUNT_TOKEN", "OP_BIOMETRIC_UNLOCK_ENABLED",
                     "SECRET_READ_CONNECT_TIMEOUT"):
            self.assertIn(word, text)
        import ast
        ast.parse(text)


class TestFailClosed(BoxCase):
    def test_unconfigured_variants(self):
        srv = self.connect()
        self.box.token()
        good_tail = "OP_CONNECT_HOST=%s\nOP_CLOUD_MODE=desktop\n" % srv.url
        variants = {
            "absent": None,
            "bogus": "OP_BACKEND=bogus\n" + good_tail,
            "no-equals": "OP_BACKEND=auto\nnonsense line\n" + good_tail,
            "missing-key": good_tail,
        }
        self.box.op_cfg(values={REF: VALUE})
        for name, text in variants.items():
            with self.subTest(name):
                if text is None:
                    if os.path.exists(self.box.cfg):
                        os.unlink(self.box.cfg)
                else:
                    Path(self.box.cfg).write_text(text)
                res = self.box.run([REF])
                self.assertEqual(res.code, 3)
                self.assertEqual(res.out, "")
                self.assertIn("reason=unconfigured", self.box.log())
        self.assertEqual(self.box.op_calls(), [])
        self.assertEqual(srv.requests, [])
        self.assertEqual(self.box.alerts(), [])


class TestConnect(BoxCase):
    def test_document_uses_file_endpoint_and_rejects_bad_file_metadata(self):
        srv = self.connect({"Infra": {"Fleet": dict(connect_item("Fleet"), category="DOCUMENT")}})
        self.box.token()
        self.box.config("connect", srv.url)
        command = ["--document", "op://Infra/Fleet"]
        result = self.box.run(command, binary=True)
        self.assertEqual((result.code, result.out), (0, DOCUMENT))
        self.assertTrue(srv.requests[-1].endswith("/files/testdoc/content"))
        for files in ([], [{"id": "../escape"}], [{"id": "one"}, {"id": "two"}]):
            with self.subTest(files=files):
                srv.document_files = files
                result = self.box.run(command)
                self.assertEqual((result.code, result.out), (3, ""))
                self.assertTrue(srv.requests[-1].endswith("/files"))

    def test_connect_ok(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (0, VALUE + "\n"))
        self.assertRegex(self.box.log(), r"backend=connect ref=op://Infra/Telegram/bot-token result=ok")
        self.assertEqual(srv.auth[0], "Bearer " + CONNECT_TOK)
        self.assert_clean(res, VALUE, CONNECT_TOK)

    def test_section_field(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        res = self.box.run(["op://Infra/Telegram/Extra/other"])
        self.assertEqual((res.code, res.out), (0, "zzz\n"))
        self.assertEqual(self.box.run(["op://Infra/Telegram/Nope/other"]).code, 4)

    def test_connect_down_fast_no_op(self):
        self.box.token()
        self.box.config("connect", "https://fake.ts.net:%d" % free_port(), mode="desktop")
        self.box.op_cfg(values={REF: VALUE})
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertLessEqual(res.secs, 4)
        self.assertEqual(self.box.op_calls(), [])
        self.assertEqual(len(self.box.alerts()), 1)
        self.assertIn("connect-down", Path(self.box.state, "alert-connect-down.stamp").name)
        self.box.run([REF])
        self.assertEqual(len(self.box.alerts()), 1)

    def test_alert_argv_shape_and_no_op_env(self):
        self.box.token()
        self.box.config("connect", "https://fake.ts.net:%d" % free_port())
        res = self.box.run([REF], env={"OP_CONNECT_TOKEN": "leak-x", "OP_SERVICE_ACCOUNT_TOKEN": "leak-y"})
        argv = self.box.alerts()[0]["argv"]
        self.assertEqual(argv[:4], ["--category", "fleet", "--title", "secret-read"])
        self.assertEqual(self.box.alerts()[0]["op_env"], [])
        self.assert_clean(res, VALUE, CONNECT_TOK, "leak-x", "leak-y")

    def test_not_found_no_fallback(self):
        srv = self.connect()
        self.box.token()
        self.box.config("auto", srv.url, mode="desktop")
        self.box.op_cfg(values={"op://Infra/Missing/f": VALUE})
        res = self.box.run(["op://Infra/Missing/f"])
        self.assertEqual((res.code, res.out), (4, ""))
        self.assertEqual(self.box.op_calls(), [])
        self.assertEqual(self.box.alerts(), [])
        srv.detail_404 = True
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (4, ""))
        self.assertEqual(self.box.op_calls(), [])
        self.assertNotIn(BODY_SENTINEL, res.out + res.err + self.box.log())

    def test_bad_token_falls_to_auth_failure(self):
        srv = self.connect()
        self.box.token(value="wrong-token")
        self.box.config("connect", srv.url)
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertIn("reason=auth", self.box.log())
        self.assertNotIn(BODY_SENTINEL, res.err + self.box.log())

    def test_bad_urls(self):
        self.box.token()
        self.box.op_cfg(values={REF: VALUE})
        for url in ("http://fake.ts.net", "https://exemple.com", "https://100.63.0.1"):
            for backend in ("connect", "auto"):
                with self.subTest(url=url, backend=backend):
                    self.box.config(backend, url, mode="desktop")
                    res = self.box.run([REF])
                    self.assertEqual((res.code, res.out), (2, ""))
                    self.assertIn("reason=bad-url", self.box.log())
        self.assertEqual(self.box.op_calls(), [])

    def test_ip_hosts_refused_with_ts_net_hint(self):
        self.box.token()
        self.box.op_cfg(values={REF: VALUE})
        for url in ("https://100.100.1.2", "https://[fd7a:115c:a1e0::1]", "https://127.0.0.1:8443"):
            for backend in ("connect", "auto"):
                with self.subTest(url=url, backend=backend):
                    self.box.config(backend, url, mode="desktop")
                    res = self.box.run([REF])
                    self.assertEqual((res.code, res.out), (2, ""))
                    self.assertIn("ts.net", res.err)
                    self.assertIn("reason=bad-url", self.box.log())
        self.assertEqual(self.box.op_calls(), [])

    def test_token_perms(self):
        srv = self.connect()
        self.box.config("connect", srv.url)
        self.box.token(mode=0o644)
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertIn("reason=token-perms", self.box.log())
        real = os.path.join(self.box.tmp, "real-token")
        Path(real).write_text(CONNECT_TOK)
        os.chmod(real, 0o600)
        link = os.path.join(self.box.conf, "connect-token")
        os.unlink(link)
        os.symlink(real, link)
        res = self.box.run([REF])
        self.assertEqual(res.code, 3)
        self.assertEqual(srv.requests, [])

    def test_item_identical_connect_and_op(self):
        srv = self.connect()
        self.box.token()
        self.box.op_cfg(items={"Infra/Telegram": op_item("Telegram")})
        self.box.config("connect", srv.url)
        via_connect = self.box.run(["--item", "op://Infra/Telegram"])
        self.box.config("cloud", mode="desktop")
        via_op = self.box.run(["--item", "op://Infra/Telegram"])
        self.assertEqual(via_connect.code, 0)
        self.assertEqual(via_connect.out, via_op.out)
        self.assertEqual(json.loads(via_connect.out), EXPECTED_ITEM)
        argv = self.box.op_calls()[0]["argv"]
        self.assertEqual(argv, ["item", "get", "Telegram", "--vault", "Infra", "--format=json", "--reveal"])

    def test_bad_responses(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        for name, raw in (("big", b"[" + b" " * (64 * 1024 + 10) + b"]"),
                          ("junk", ("not json " + BODY_SENTINEL).encode()),
                          ("wrong-type", b'{"a": 1}')):
            with self.subTest(name):
                srv.raw = raw
                res = self.box.run([REF])
                self.assertEqual((res.code, res.out), (3, ""))
                self.assertIn("reason=bad-response", self.box.log())
                self.assertNotIn(BODY_SENTINEL, res.err + self.box.log())

    def test_connect_redirect_refused(self):
        evil = self.listener()
        self.box.token()
        for pos in (1, 2, 3):
            for status in (302, 307):
                with self.subTest(pos=pos, status=status):
                    srv = self.connect()
                    srv.redirects = {pos: (status, "https://127.0.0.1:%d/x" % evil.port)}
                    self.box.config("connect", srv.url)
                    res = self.box.run([REF])
                    self.assertEqual((res.code, res.out), (3, ""))
                    self.assertIn("reason=bad-response", self.box.log())
                    self.assertEqual(len(srv.requests), pos)
        self.assertEqual(evil.connections, 0)

    def test_request_counts(self):
        items = {"Infra": {"Telegram": connect_item("Telegram"), "Fleet": connect_item("Fleet")}}
        srv = self.connect(items)
        self.box.token()
        self.box.config("connect", srv.url)
        self.assertEqual(self.box.run([REF]).code, 0)
        self.assertEqual(len(srv.requests), 3)
        srv.requests.clear()
        res = self.box.run(["--batch"], stdin=REF + "\nop://Infra/Fleet/chat-id\n")
        self.assertEqual(res.code, 0)
        self.assertEqual(len(srv.requests), 5)
        srv.requests.clear()
        refs = ["op://Infra/Telegram/bot-token", "op://Infra/Telegram/chat-id"] \
            + ["op://Infra/Fleet/chat-id", "op://Infra/Fleet/bot-token"] \
            + ["op://Infra/Telegram/Extra/other", "op://Infra/Fleet/Extra/other"] * 2 \
            + ["op://Infra/Telegram/f1", "op://Infra/Fleet/f2"]
        self.assertEqual(len(refs), 10)
        res = self.box.run(["--batch"], stdin="\n".join(refs) + "\n")
        self.assertEqual(res.code, 0)
        self.assertEqual(len(srv.requests), 5)


class TestTimings(BoxCase):
    def test_hang_default_timeout(self):
        srv = self.connect()
        srv.delay = 60
        self.box.token()
        self.box.config("connect", srv.url)
        res = self.box.run([REF])
        self.assertEqual(res.code, 3)
        self.assertGreaterEqual(res.secs, 2.5)
        self.assertLessEqual(res.secs, 9.5)
        self.assertIn("reason=timeout", self.box.log())
        self.assertEqual(len(srv.requests), 1)

    def test_slow_connect_within_budget_n1(self):
        srv = self.connect()
        srv.delay = 0.2
        self.box.token()
        self.box.config("auto", srv.url, mode="desktop")
        env = {"SECRET_READ_CONNECT_TIMEOUT": "0.3", "SECRET_READ_CONNECT_BUDGET": "0.9"}
        res = self.box.run([REF], env=env)
        self.assertEqual((res.code, res.out), (0, VALUE + "\n"))
        self.assertEqual(self.box.op_calls(), [])
        self.assertEqual(self.box.alerts(), [])

    def test_batch_n2_stays_on_connect_in_budget(self):
        items = {"Infra": {"Telegram": connect_item("Telegram"), "Fleet": connect_item("Fleet")}}
        srv = self.connect(items)
        srv.delay = 0.22  # 5 requests = 1.1 s of a scaled 1.5 s budget (2.5 s x 5 = 12.5 s of 15 s)
        self.box.token()
        self.box.config("auto", srv.url, mode="desktop")
        env = {"SECRET_READ_CONNECT_TIMEOUT": "0.5", "SECRET_READ_CONNECT_BUDGET": "1.5"}
        res = self.box.run(["--batch"], stdin=REF + "\nop://Infra/Fleet/chat-id\n", env=env)
        self.assertEqual(res.code, 0)
        self.assertEqual(self.box.op_calls(), [])
        self.assertEqual(self.box.alerts(), [])

    def test_batch_ten_items_capped_budget(self):
        names = ["It%d" % i for i in range(10)]
        srv = self.connect({"Infra": {n: connect_item(n) for n in names}})
        srv.delay = 0.1
        self.box.token()
        self.box.config("connect", srv.url)
        env = {"SECRET_READ_CONNECT_TIMEOUT": "0.3", "SECRET_READ_CONNECT_BUDGET": "2.0"}
        res = self.box.run(["--batch"], stdin="\n".join("op://Infra/%s/chat-id" % n for n in names), env=env)
        data = json.loads(res.out)
        self.assertLessEqual(res.secs, 3.5)
        self.assertEqual(res.code, 4)
        reasons = [v.get("reason") for v in data.values() if not v["ok"]]
        self.assertIn("timeout", reasons)
        self.assertTrue(any(v["ok"] for v in data.values()))
        self.assertLessEqual(len(srv.requests), 21)

    def test_op_killed_on_budget(self):
        self.box.config("cloud", mode="desktop")
        self.box.op_cfg(values={REF: VALUE}, sleep=60)
        res = self.box.run([REF], env={"SECRET_READ_OP_BUDGET": "1"})
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertLessEqual(res.secs, 2.5)
        self.assertIn("reason=timeout", self.box.log())

    def test_auto_worst_case_both_hang(self):
        srv = self.connect()
        srv.delay = 60
        self.box.token()
        self.box.config("auto", srv.url, mode="desktop")
        self.box.op_cfg(values={REF: VALUE}, sleep=60)
        env = {"SECRET_READ_CONNECT_TIMEOUT": "0.4", "SECRET_READ_CONNECT_BUDGET": "0.9",
               "SECRET_READ_OP_BUDGET": "1"}
        res = self.box.run([REF], env=env)
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertLessEqual(res.secs, 0.4 + 1 + 1.5)
        self.assertEqual(len(self.box.alerts()), 1)


class TestCloud(BoxCase):
    def test_document_uses_cli_without_appending_newline(self):
        self.box.config("cloud", "", mode="desktop")
        self.box.op_cfg(documents={"Infra/Fleet Inventory": "inventory without newline"})
        res = self.box.run(["--document", "op://Infra/Fleet Inventory"])
        self.assertEqual((res.code, res.out), (0, "inventory without newline"))
        self.assertEqual(self.box.op_calls()[-1]["argv"],
                         ["document", "get", "Fleet Inventory", "--vault", "Infra"])

    def test_auto_fallback_and_alert_interval(self):
        dead = self.listener()
        self.box.token()
        self.box.config("auto", "https://fake.ts.net:%d" % dead.port, mode="desktop")
        self.box.op_cfg(values={REF: VALUE})
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (0, VALUE + "\n"))
        self.assertRegex(self.box.log(), r"backend=cloud-desktop .*result=ok")
        self.assertEqual(len(self.box.alerts()), 1)
        self.assertIn("fallback", " ".join(self.box.alerts()[0]["argv"]))
        self.box.run([REF])
        self.assertEqual(len(self.box.alerts()), 1)
        self.box.run([REF], env={"SECRET_READ_ALERT_INTERVAL": "0"})
        self.assertEqual(len(self.box.alerts()), 2)
        self.assert_clean(res, VALUE, CONNECT_TOK)

    def test_auto_without_host_goes_cloud_silently(self):
        self.box.config("auto", "", mode="desktop")
        self.box.op_cfg(values={REF: VALUE})
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (0, VALUE + "\n"))
        self.assertEqual(self.box.alerts(), [])
        self.assertEqual(self.box.op_calls()[0]["argv"], ["read", "--no-newline", REF])

    def test_auto_missing_token_falls_back_with_journal_and_alert(self):
        srv = self.connect()
        self.box.config("auto", srv.url, mode="desktop")  # no connect-token file
        self.box.op_cfg(values={REF: VALUE})
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (0, VALUE + "\n"))
        self.assertRegex(self.box.log(), r"backend=connect .*result=fail reason=token-missing")
        self.assertRegex(self.box.log(), r"backend=cloud-desktop .*result=ok")
        self.assertEqual(len(self.box.alerts()), 1)
        self.assertIn("fallback", " ".join(self.box.alerts()[0]["argv"]))
        self.assertIn("token-missing", " ".join(self.box.alerts()[0]["argv"]))
        self.box.run([REF])  # rate limited: one per type per interval
        self.assertEqual(len(self.box.alerts()), 1)
        self.assertEqual(srv.requests, [])
        self.assert_clean(res, VALUE, CONNECT_TOK, self.box.conf)

    def test_auto_missing_token_cloud_down_raises_connect_down(self):
        srv = self.connect()
        self.box.config("auto", srv.url, mode="none")
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertEqual(len(self.box.alerts()), 1)
        self.assertIn("connect-down", " ".join(self.box.alerts()[0]["argv"]))

    def test_connect_mode_missing_token_unchanged(self):
        srv = self.connect()
        self.box.config("connect", srv.url, mode="desktop")
        self.box.op_cfg(values={REF: VALUE})
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertIn("reason=auth", self.box.log())
        self.assertEqual(self.box.op_calls(), [])

    def test_alerts_disabled(self):
        self.box.token()
        self.box.op_cfg(values={REF: VALUE})
        for backend in ("auto", "connect"):
            self.box.config(backend, "https://fake.ts.net:%d" % free_port(), mode="desktop", alerts="0")
            self.box.run([REF])
        self.assertEqual(self.box.alerts(), [])
        self.assertEqual(self.box.stamps(), [])

    def test_missing_agent_alert_and_failing_agent_alert(self):
        self.box.token()
        self.box.config("connect", "https://fake.ts.net:%d" % free_port())
        res = self.box.run([REF], env={"SECRET_READ_AGENT_ALERT": "/nonexistent/agent-alert"})
        self.assertEqual(res.code, 3)
        self.assertEqual(self.box.stamps(), [])
        res = self.box.run([REF], env={"FAKE_ALERT_RC": "1"})
        self.assertEqual(res.code, 3)

    def test_env_isolation_desktop_and_sa(self):
        self.box.op_cfg(values={REF: VALUE})
        leak = {"OP_CONNECT_HOST": "https://leak.ts.net", "OP_CONNECT_TOKEN": "leak-c",
                "OP_SERVICE_ACCOUNT_TOKEN": "leak-sa", "OP_SESSION_x": "sess",
                "OP_CONNECT_FOO": "leak-foo", "OP_ACCOUNT": "acct"}
        self.box.config("cloud", mode="desktop")
        self.assertEqual(self.box.run([REF], env=leak).code, 0)
        env = self.box.op_calls()[-1]["env"]
        for k in ("OP_CONNECT_HOST", "OP_CONNECT_TOKEN", "OP_SERVICE_ACCOUNT_TOKEN", "OP_CONNECT_FOO"):
            self.assertNotIn(k, env)
        self.assertEqual(env["OP_ACCOUNT"], "acct")
        self.assertEqual(env["OP_SESSION_x"], "sess")
        self.box.token("service-account-token", SA_TOK)
        self.box.token("connect-token", CONNECT_TOK)
        self.box.config("cloud", mode="service-account")
        res = self.box.run([REF], env=leak)
        self.assertEqual(res.code, 0)
        call = self.box.op_calls()[-1]
        self.assertEqual(call["env"]["OP_SERVICE_ACCOUNT_TOKEN"], SA_TOK)
        self.assertNotIn("OP_CONNECT_TOKEN", call["env"])
        self.assertNotIn("OP_CONNECT_HOST", call["env"])
        self.assertEqual([k for k in call["env"] if k.startswith("OP_")], ["OP_SERVICE_ACCOUNT_TOKEN"])
        self.assertNotIn(CONNECT_TOK, json.dumps(call))
        self.assertRegex(self.box.log(), r"backend=cloud-sa ")
        self.assert_clean(res, VALUE, SA_TOK, CONNECT_TOK)

    def test_service_account_token_perms(self):
        self.box.op_cfg(values={REF: VALUE})
        self.box.token("service-account-token", SA_TOK, mode=0o640)
        self.box.config("cloud", mode="service-account")
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertIn("reason=token-perms", self.box.log())
        self.assertEqual(self.box.op_calls(), [])

    def test_vault_rules(self):
        srv = self.connect({"Infra": {"Telegram": connect_item("Telegram")},
                            "Private": {"Telegram": connect_item("Telegram")}})
        self.box.token()
        self.box.token("service-account-token", SA_TOK)
        self.box.op_cfg(values={"op://Private/x/y": VALUE, "op://Other/x/y": VALUE, ADMIN_REF: VALUE})
        self.box.config("auto", srv.url, mode="service-account")
        for ref in (ADMIN_REF, "op://Autre/x/y", "op://Private/x/y"):
            with self.subTest(ref=ref):
                res = self.box.run([ref])
                self.assertEqual((res.code, res.out), (2, ""))
        self.assertEqual(srv.requests, [])
        self.assertEqual(self.box.op_calls(), [])
        self.assertIn("reason=refused-vault", self.box.log())
        self.box.config("connect", srv.url, mode="desktop")
        self.assertEqual(self.box.run(["op://Private/x/y"]).code, 2)
        self.box.config("auto", srv.url, mode="desktop")
        res = self.box.run(["op://Private/x/y"])
        self.assertEqual((res.code, res.out), (0, VALUE + "\n"))
        self.assertEqual(srv.requests, [])
        self.assertEqual(len(self.box.op_calls()), 1)

    def test_vault_rules_before_config(self):
        os.path.exists(self.box.cfg) and os.unlink(self.box.cfg)
        self.assertEqual(self.box.run([ADMIN_REF]).code, 2)
        self.assertEqual(self.box.op_calls(), [])

    def test_op_not_found_is_code_4(self):
        self.box.config("cloud", mode="desktop")
        res = self.box.run(["op://Infra/Missing/f"])
        self.assertEqual((res.code, res.out), (4, ""))
        self.assertEqual(self.box.stamps(), [])

    def test_op_override_binary(self):
        alt = os.path.join(self.box.tmp, "alt-op")
        shutil.copy(os.path.join(self.box.bin, "op"), alt)
        os.chmod(alt, 0o755)
        os.unlink(os.path.join(self.box.bin, "op"))
        self.box.config("cloud", mode="desktop")
        self.box.op_cfg(values={REF: VALUE})
        res = self.box.run([REF], env={"SECRET_READ_OP": alt})
        self.assertEqual((res.code, res.out), (0, VALUE + "\n"))


class TestHardening(BoxCase):
    """Review fixes: test knobs need the opt-in, config perms, clamps, guard, TOCTOU, pumps."""

    def _prod(self, args, env=None):
        e = {"SECRET_READ_TESTING": ""}
        e.update(env or {})
        return self.box.run(args, env=e)

    def test_knobs_ignored_without_opt_in(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        # Reference point: the same setup is served with the opt-in.
        self.assertEqual(self.box.run([REF]).code, 0)
        srv.requests.clear()
        res = self._prod([REF])
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertEqual(srv.requests, [])  # CA_FILE / CONNECT_ADDR ignored: real resolution, no hit
        self.assertNotIn(CONNECT_TOK, res.err + self.box.log())

    def test_op_override_ignored_without_opt_in(self):
        alt = os.path.join(self.box.tmp, "alt-op")
        shutil.copy(os.path.join(self.box.bin, "op"), alt)
        os.chmod(alt, 0o755)
        os.unlink(os.path.join(self.box.bin, "op"))
        self.box.config("cloud", mode="service-account")
        self.box.token("service-account-token", SA_TOK)
        self.box.op_cfg(values={REF: VALUE})
        res = self._prod([REF], {"SECRET_READ_OP": alt})
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertEqual(self.box.op_calls(), [])  # the fake at SECRET_READ_OP never ran
        self.assert_clean(res, SA_TOK)

    def test_agent_alert_ignored_without_opt_in(self):
        self.box.token()
        self.box.config("connect", "https://fake.ts.net:%d" % free_port())
        res = self._prod([REF], {"PATH": "/usr/bin:/bin"})
        self.assertEqual(res.code, 3)
        self.assertEqual(self.box.alerts(), [])  # override ignored, not on PATH
        self.assertEqual(self.box.stamps(), [])

    def test_test_knob_gate(self):
        m = load_module()
        names = ("SECRET_READ_CA_FILE", "SECRET_READ_CONNECT_ADDR", "SECRET_READ_OP",
                 "SECRET_READ_AGENT_ALERT", "SECRET_READ_SESSION")
        env = dict.fromkeys(names, "x")
        with mock.patch.dict(os.environ, env):
            os.environ.pop("SECRET_READ_TESTING", None)
            self.assertEqual([m.test_knob(n) for n in names], [None] * 5)
            self.assertEqual(m.detect_session() in ("gui", "terminal", "none"), True)
            os.environ["SECRET_READ_TESTING"] = "yes"
            self.assertEqual([m.test_knob(n) for n in names], [None] * 5)
            os.environ["SECRET_READ_TESTING"] = "1"
            self.assertEqual([m.test_knob(n) for n in names], ["x"] * 5)

    def test_connect_addr_must_be_loopback_even_with_opt_in(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        for addr in ("10.1.2.3", "fake.ts.net", "8.8.8.8", "not-an-ip"):
            with self.subTest(addr=addr):
                res = self.box.run([REF], env={"SECRET_READ_CONNECT_ADDR": addr})
                self.assertEqual((res.code, res.out), (3, ""))
        self.assertEqual(srv.requests, [])
        res = self.box.run([REF], env={"SECRET_READ_CONNECT_ADDR": "127.0.0.1"})
        self.assertEqual(res.code, 0)

    def test_loopback_helper(self):
        m = load_module()
        self.assertTrue(all(m._is_loopback(a) for a in ("127.0.0.1", "127.9.9.9", "::1")))
        self.assertFalse(any(m._is_loopback(a) for a in ("10.0.0.1", "0.0.0.0", "x", "::2")))

    def test_config_permissions_fail_closed(self):
        srv = self.connect()
        self.box.token()
        self.box.op_cfg(values={REF: VALUE})
        self.box.config("auto", srv.url, mode="desktop")
        os.chmod(self.box.cfg, 0o644)  # readable by others is fine
        self.assertEqual(self.box.run([REF]).code, 0)
        for mode in (0o664, 0o602, 0o666):
            with self.subTest(mode=oct(mode)):
                os.chmod(self.box.cfg, mode)
                srv.requests.clear()
                res = self.box.run([REF])
                self.assertEqual((res.code, res.out), (3, ""))
                self.assertIn("reason=unconfigured", self.box.log())
                self.assertEqual(srv.requests, [])
        os.chmod(self.box.cfg, 0o600)
        real = os.path.join(self.box.tmp, "real-config")
        os.replace(self.box.cfg, real)
        os.symlink(real, self.box.cfg)
        self.assertEqual(self.box.run([REF]).code, 3)
        self.assertEqual(srv.requests, [])

    def test_clamps(self):
        m = load_module()
        env = {"SECRET_READ_CONNECT_TIMEOUT": "100", "SECRET_READ_CONNECT_BUDGET": "999",
               "SECRET_READ_OP_BUDGET": "500"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual((m.connect_timeout(), m.connect_budget_override(), m.op_budget()),
                             (3.0, 20.0, 15.0))
        env = {"SECRET_READ_CONNECT_TIMEOUT": "0.5", "SECRET_READ_CONNECT_BUDGET": "2",
               "SECRET_READ_OP_BUDGET": "1.5"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual((m.connect_timeout(), m.connect_budget_override(), m.op_budget()),
                             (0.5, 2.0, 1.5))
        env = {"SECRET_READ_CONNECT_TIMEOUT": "nan", "SECRET_READ_CONNECT_BUDGET": "-1",
               "SECRET_READ_OP_BUDGET": "junk"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual((m.connect_timeout(), m.connect_budget_override(), m.op_budget()),
                             (3.0, None, 15.0))

    def test_non_ascii_token_no_traceback(self):
        srv = self.connect()
        p = os.path.join(self.box.conf, "connect-token")
        Path(p).write_bytes(("t\u00f6k-" + CONNECT_TOK).encode("utf-8"))
        os.chmod(p, 0o600)
        self.box.config("connect", srv.url)
        res = self.box.run([REF])
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertNotIn("Traceback", res.err)
        self.assertNotIn(CONNECT_TOK, res.err + self.box.log())
        self.assertIn("reason=token-invalid", self.box.log())
        self.assertEqual(srv.requests, [])
        Path(p).write_bytes(b"ab\x07cd")
        self.assertEqual(self.box.run([REF]).code, 3)
        self.assertEqual(srv.requests, [])

    def test_install_token_rejects_non_ascii(self):
        res = self.box.run(["--install-token", "connect"], stdin="t\u00f6k" + CONNECT_TOK)
        self.assertEqual((res.code, res.out), (2, ""))
        self.assertNotIn(CONNECT_TOK, res.err)
        self.assertFalse(os.path.exists(os.path.join(self.box.conf, "connect-token")))

    def test_bad_ca_file_no_traceback(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        bad = os.path.join(self.box.tmp, "bad-ca.pem")
        Path(bad).write_text("not a certificate " + CONNECT_TOK)
        res = self.box.run([REF], env={"SECRET_READ_CA_FILE": bad})
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertNotIn("Traceback", res.err)
        self.assertRegex(res.err, r"internal error \(\w+\)")
        self.assertNotIn(CONNECT_TOK, res.err)

    def test_guarded_main_reports_class_only(self):
        m = load_module()
        m.main = lambda argv=None: (_ for _ in ()).throw(ValueError("SENTINEL-" + CONNECT_TOK))
        buf = io.StringIO()
        with mock.patch.object(sys, "stderr", buf):
            code = m.guarded_main([])
        self.assertEqual(code, 3)
        self.assertIn("ValueError", buf.getvalue())
        self.assertNotIn("SENTINEL", buf.getvalue())

    def test_op_background_holder_is_a_failure(self):
        self.box.config("cloud", mode="desktop")
        self.box.op_cfg(values={REF: VALUE}, bg=True)
        res = self.box.run([REF], env={"SECRET_READ_OP_BUDGET": "5"})
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertIn("reason=bad-response", self.box.log())

    def test_alert_stamp_symlink_not_followed(self):
        self.box.token()
        self.box.config("connect", "https://fake.ts.net:%d" % free_port())
        os.makedirs(self.box.state, mode=0o700)
        victim = os.path.join(self.box.tmp, "victim")
        Path(victim).write_text("keep")
        os.utime(victim, (1, 1))
        os.symlink(victim, os.path.join(self.box.state, "alert-connect-down.stamp"))
        self.assertEqual(self.box.run([REF], env={"SECRET_READ_ALERT_INTERVAL": "0"}).code, 3)
        self.assertEqual(Path(victim).read_text(), "keep")
        self.assertEqual(int(os.stat(victim).st_mtime), 1)


class TestBatch(BoxCase):
    REFS = [REF, "op://Infra/Telegram/chat-id", "op://Infra/Telegram/Extra/other"]

    def test_three_ok(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        res = self.box.run(["--batch"], stdin="\n".join(self.REFS) + "\n\n" + REF + "\n")
        self.assertEqual(res.code, 0)
        data = json.loads(res.out)
        self.assertEqual(list(data), self.REFS)
        self.assertEqual(data[REF], {"ok": True, "value": VALUE})
        self.assertTrue(all(v["ok"] for v in data.values()))

    def test_connect_down_single_attempt_then_cloud_one_alert(self):
        dead = self.listener()
        self.box.token()
        self.box.config("auto", "https://fake.ts.net:%d" % dead.port, mode="desktop")
        self.box.op_cfg(values={REF: VALUE, self.REFS[1]: "123", self.REFS[2]: "zzz"})
        res = self.box.run(["--batch"], stdin="\n".join(self.REFS))
        self.assertEqual(res.code, 0)
        self.assertLessEqual(dead.connections, 1)
        self.assertTrue(all(v["ok"] for v in json.loads(res.out).values()))
        self.assertEqual(len(self.box.alerts()), 1)
        self.assertEqual(len(self.box.op_calls()), 3)
        self.assert_clean(res, VALUE, CONNECT_TOK, "zzz")

    def test_partial(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        refs = [REF, "op://Infra/Telegram/nope", "op://Infra/Telegram/chat-id"]
        res = self.box.run(["--batch"], stdin="\n".join(refs))
        self.assertEqual(res.code, 4)
        data = json.loads(res.out)
        self.assertEqual(data[refs[0]], {"ok": True, "value": VALUE})
        self.assertEqual(data[refs[1]], {"ok": False, "reason": "not-found"})
        self.assertEqual(data[refs[2]], {"ok": True, "value": "123"})
        self.assertNotIn("value", data[refs[1]])
        self.assertNotIn(BODY_SENTINEL, res.out + res.err + self.box.log())

    def test_all_fail_and_all_refused(self):
        self.box.token()
        self.box.config("connect", "https://fake.ts.net:%d" % free_port())
        res = self.box.run(["--batch"], stdin="\n".join(self.REFS))
        self.assertEqual(res.code, 3)
        self.assertEqual({v["reason"] for v in json.loads(res.out).values()}, {"unreachable"})
        res = self.box.run(["--batch"], stdin=ADMIN_REF + "\nop://Autre/a/b\n")
        self.assertEqual(res.code, 2)
        self.assertEqual({v["reason"] for v in json.loads(res.out).values()}, {"refused-vault"})

    def test_all_not_found_is_code_4(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        refs = ["op://Infra/Telegram/nope", "op://Infra/Telegram/nada"]
        res = self.box.run(["--batch"], stdin="\n".join(refs))
        self.assertEqual(res.code, 4)
        self.assertEqual({v["reason"] for v in json.loads(res.out).values()}, {"not-found"})

    def test_mixed_not_found_and_other_failure_keeps_code_3(self):
        srv = self.connect()
        self.box.token()
        self.box.config("connect", srv.url)
        res = self.box.run(["--batch"], stdin="op://Infra/Telegram/nope\n" + ADMIN_REF)
        self.assertEqual(res.code, 3)
        self.assertEqual({v["reason"] for v in json.loads(res.out).values()},
                         {"not-found", "refused-vault"})

    def test_limits_and_usage(self):
        self.box.config("cloud", mode="desktop")
        too_many = "\n".join("op://Infra/I%d/f" % i for i in range(65))
        self.assertEqual(self.box.run(["--batch"], stdin=too_many).code, 2)
        self.assertEqual(self.box.run(["--batch", REF]).code, 2)
        self.assertEqual(self.box.run([]).code, 2)
        self.assertEqual(self.box.run(["--backend", "bogus", REF]).code, 2)
        self.assertEqual(self.box.run(["not-a-ref"]).code, 2)


class TestInstallTokenAndStatus(BoxCase):
    def test_install_token(self):
        res = self.box.run(["--install-token", "connect"], stdin=CONNECT_TOK + "\n\n")
        self.assertEqual((res.code, res.out), (0, "token installed: connect\n"))
        p = os.path.join(self.box.conf, "connect-token")
        self.assertEqual(Path(p).read_text(), CONNECT_TOK)
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        self.assertNotIn(CONNECT_TOK, res.err)
        res = self.box.run(["--install-token", "service-account"], stdin=SA_TOK)
        self.assertEqual(res.out, "token installed: service-account\n")
        self.assertTrue(os.path.exists(os.path.join(self.box.conf, "service-account-token")))
        self.assertEqual(os.listdir(self.box.conf).count(".token"), 0)

    def test_install_token_creates_private_dir_and_rejects_bad(self):
        fresh = os.path.join(self.box.tmp, "fresh", "secret-read")
        env = {"SECRET_READ_CONFIG": os.path.join(fresh, "config")}
        self.assertEqual(self.box.run(["--install-token", "connect"], stdin=CONNECT_TOK, env=env).code, 0)
        self.assertEqual(stat.S_IMODE(os.stat(fresh).st_mode), 0o700)
        for bad in ("", "\n", "has space", "a\x00b", "x" * 4097):
            with self.subTest(bad=bad[:10]):
                res = self.box.run(["--install-token", "service-account"], stdin=bad, env=env)
                self.assertEqual(res.code, 2)
                self.assertEqual(res.out, "")
        self.assertFalse(os.path.exists(os.path.join(fresh, "service-account-token")))

    def test_status(self):
        srv = self.connect()
        self.box.token()
        self.box.config("auto", srv.url, mode="desktop")
        self.box.run([REF])
        res = self.box.run(["--status"])
        self.assertEqual(res.code, 0)
        kv = dict(line.split("=", 1) for line in res.out.splitlines())
        self.assertEqual(kv["backend"], "auto")
        self.assertEqual(kv["connect_host"], srv.url)
        self.assertEqual(kv["connect"], "ok")
        self.assertEqual(kv["cloud"], "desktop")
        self.assertEqual(kv["session"], "gui")
        self.assertEqual(kv["token_connect"], "present")
        self.assertEqual(kv["token_service_account"], "missing")
        self.assertIn("result=", kv["last"])
        self.assertNotIn(CONNECT_TOK, res.out + res.err)
        self.assertIn("/heartbeat", srv.requests)

    def test_status_variants(self):
        self.box.config("connect", "https://fake.ts.net:%d" % free_port())
        self.box.token(mode=0o644)
        kv = dict(ln.split("=", 1) for ln in self.box.run(["--status"]).out.splitlines())
        self.assertEqual(kv["token_connect"], "bad-perms")
        self.assertEqual(kv["connect"], "unconfigured")
        self.box.token()
        kv = dict(ln.split("=", 1) for ln in self.box.run(["--status"]).out.splitlines())
        self.assertEqual(kv["connect"], "unreachable")
        srv = self.connect()
        self.box.token(value="wrong")
        self.box.config("connect", srv.url)
        kv = dict(ln.split("=", 1) for ln in self.box.run(["--status"]).out.splitlines())
        self.assertEqual(kv["connect"], "auth")
        os.unlink(self.box.cfg)
        res = self.box.run(["--status"])
        self.assertEqual(res.code, 0)
        self.assertIn("backend=unconfigured", res.out)


class TestJournal(BoxCase):
    def test_modes_and_rotation(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        self.box.config("cloud", mode="desktop")
        self.box.op_cfg(values={REF: VALUE})
        env_state = os.path.join(self.box.tmp, "fresh-state")
        env = {"SECRET_READ_STATE_DIR": env_state}
        self.assertEqual(self.box.run([REF], env=env).code, 0)
        log = os.path.join(env_state, "secret-read.log")
        self.assertEqual(stat.S_IMODE(os.stat(env_state).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(log).st_mode), 0o600)
        Path(log).write_text("x" * (256 * 1024))
        self.assertEqual(self.box.run([REF], env=env).code, 0)
        rotated = log + ".1"
        self.assertTrue(os.path.exists(rotated))
        self.assertEqual(stat.S_IMODE(os.stat(rotated).st_mode), 0o600)
        self.assertLess(os.path.getsize(log), 4096)
        self.assertRegex(Path(log).read_text(), r"^\d{4}-\d\d-\d\dT[\d:]+Z backend=cloud-desktop ref=")


class TestSessions(BoxCase):
    def setUp(self):
        super().setUp()
        self.box.config("cloud", mode="desktop")
        self.box.op_cfg(values={REF: VALUE})

    def test_terminal_forced(self):
        res = self.box.run([REF], env={"SECRET_READ_SESSION": "terminal",
                                       "OP_BIOMETRIC_UNLOCK_ENABLED": "true", "OP_SESSION_x": "s"})
        self.assertEqual((res.code, res.out), (0, VALUE + "\n"))
        calls = self.box.op_calls()
        self.assertEqual(calls[0]["argv"], ["whoami"])
        self.assertEqual(calls[1]["env"]["OP_BIOMETRIC_UNLOCK_ENABLED"], "false")
        self.assertEqual(calls[1]["env"]["OP_SESSION_x"], "s")
        self.assertIn("session=terminal", self.box.log())

    def test_terminal_signin_required(self):
        self.box.op_cfg(values={REF: VALUE}, whoami=False)
        res = self.box.run([REF], env={"SECRET_READ_SESSION": "terminal"})
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertIn("op signin", res.err)
        self.assertIn("reason=signin-required", self.box.log())
        self.assertEqual([c["argv"] for c in self.box.op_calls()], [["whoami"]])

    def test_gui(self):
        res = self.box.run([REF], env={"SECRET_READ_SESSION": "gui"})
        self.assertEqual(res.code, 0)
        calls = self.box.op_calls()
        self.assertEqual(len(calls), 1)
        self.assertNotIn("OP_BIOMETRIC_UNLOCK_ENABLED", calls[0]["env"])
        res = self.box.run([REF], env={"SECRET_READ_SESSION": "gui", "OP_BIOMETRIC_UNLOCK_ENABLED": "true"})
        self.assertEqual(self.box.op_calls()[-1]["env"]["OP_BIOMETRIC_UNLOCK_ENABLED"], "true")

    def test_forced_none(self):
        res = self.box.run([REF], env={"SECRET_READ_SESSION": "none"})
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertIn("reason=no-session", self.box.log())
        self.assertEqual(self.box.op_calls(), [])

    def test_real_none_without_controlling_terminal(self):
        env = dict(os.environ, PATH=self.box.bin + ":/usr/bin:/bin", HOME=self.box.home,
                   SECRET_READ_CONFIG=self.box.cfg, SECRET_READ_STATE_DIR=self.box.state,
                   SECRET_READ_AGENT_ALERT=os.path.join(self.box.bin, "agent-alert"),
                   FAKE_OP_DIR=self.box.opdir, FAKE_ALERT_DIR=self.box.alertdir,
                   SECRET_READ_TESTING="1")
        env.pop("SECRET_READ_SESSION", None)
        p = subprocess.run([sys.executable, str(SCRIPT), REF], env=env, start_new_session=True,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual((p.returncode, p.stdout), (3, ""))
        self.assertIn("reason=no-session", self.box.log())
        self.assertEqual(self.box.op_calls(), [])

    def test_auto_none_session_served_by_connect(self):
        srv = self.connect()
        self.box.token()
        self.box.config("auto", srv.url, mode="desktop")
        res = self.box.run([REF], env={"SECRET_READ_SESSION": "none"})
        self.assertEqual((res.code, res.out), (0, VALUE + "\n"))
        self.assertEqual(self.box.op_calls(), [])
        self.assertEqual(self.box.alerts(), [])

    def test_auto_none_session_after_connect_failure_alerts(self):
        self.box.token()
        self.box.config("auto", "https://fake.ts.net:%d" % free_port(), mode="desktop")
        res = self.box.run([REF], env={"SECRET_READ_SESSION": "none"})
        self.assertEqual((res.code, res.out), (3, ""))
        self.assertEqual(self.box.op_calls(), [])
        self.assertEqual(len(self.box.alerts()), 1)
        self.assertIn("connect-down", " ".join(self.box.alerts()[0]["argv"]))

    def test_real_terminal_under_pty_with_ssh(self):
        try:
            import pty
        except ImportError:
            self.skipTest("no pty")
        env = {"PATH": self.box.bin + ":/usr/bin:/bin", "HOME": self.box.home,
               "SECRET_READ_CONFIG": self.box.cfg, "SECRET_READ_STATE_DIR": self.box.state,
               "SECRET_READ_AGENT_ALERT": os.path.join(self.box.bin, "agent-alert"),
               "FAKE_OP_DIR": self.box.opdir, "FAKE_ALERT_DIR": self.box.alertdir,
               "SECRET_READ_TESTING": "1",
               "SSH_CONNECTION": "1.2.3.4 1 5.6.7.8 22", "OP_BIOMETRIC_UNLOCK_ENABLED": "true",
               "OP_SESSION_x": "s"}
        pid, fd = pty.fork()
        if pid == 0:
            try:
                os.execve(sys.executable, [sys.executable, str(SCRIPT), REF], env)
            finally:
                os._exit(127)
        out = b""
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.WEXITSTATUS(status), 0)
        self.assertIn(VALUE, out.decode())
        calls = self.box.op_calls()
        self.assertEqual(calls[0]["argv"], ["whoami"])
        self.assertEqual(calls[-1]["env"]["OP_BIOMETRIC_UNLOCK_ENABLED"], "false")
        self.assertEqual(calls[-1]["env"]["OP_SESSION_x"], "s")


if __name__ == "__main__":
    unittest.main()
