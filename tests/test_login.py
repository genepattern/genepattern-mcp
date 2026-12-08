"""
Tests for the browser login (genepattern_mcp/login.py) against a fake GenePattern that implements
/oauth2/auth (as if the user were already signed in), /oauth2/token and /config/user.

    python -m unittest discover -s tests -v
"""
import base64
import hashlib
import io
import json
import os
import re
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from genepattern_mcp import login as gplogin

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeGP(BaseHTTPRequestHandler):
    codes = {}         # code -> (challenge, redirect_uri, client_id)
    deny = False       # /auth redirects back with error=access_denied
    token_status = 200
    seen_token_forms = []
    issued = []

    def log_message(self, *args):
        pass

    def _json(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/gp/rest/v1/oauth2/auth":
            ru = q["redirect_uri"]
            assert re.match(r"^http://127\.0\.0\.1:\d+/callback$", ru), ru
            assert q["response_type"] == "code" and q["code_challenge_method"] == "S256"
            if FakeGP.deny:
                return self._redirect(ru + "?" + urlencode({"error": "access_denied",
                                                           "error_description": "not allowed", "state": q["state"]}))
            code = secrets.token_urlsafe(16)
            FakeGP.codes[code] = (q["code_challenge"], ru, q["client_id"])
            return self._redirect(ru + "?" + urlencode({"code": code, "state": q["state"]}))
        if url.path == "/gp/rest/v1/config/user":
            if self.headers.get("Authorization") in ["Bearer " + t for t in FakeGP.issued]:
                return self._json(200, {"result": "alice"})
            return self._json(401, {"error": "login required"})
        self._json(404, {})

    def do_POST(self):
        url = urlparse(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        if url.path != "/gp/rest/v1/oauth2/token":
            return self._json(404, {})
        f = {k: v[0] for k, v in parse_qs(body).items()}
        FakeGP.seen_token_forms.append(f)
        if FakeGP.token_status != 200:
            return self._json(FakeGP.token_status, {"error": "invalid_grant", "error_description": "code expired"})
        entry = FakeGP.codes.pop(f.get("code"), None)
        if entry is None or f.get("grant_type") != "authorization_code":
            return self._json(400, {"error": "invalid_grant", "error_description": "bad code"})
        challenge, ru, client = entry
        computed = base64.urlsafe_b64encode(hashlib.sha256(f.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
        if computed != challenge or ru != f.get("redirect_uri") or client != f.get("client_id"):
            return self._json(400, {"error": "invalid_grant", "error_description": "mismatch"})
        token = "tok-" + secrets.token_urlsafe(24)
        FakeGP.issued.append(token)
        self._json(200, {"access_token": token, "token_type": "Bearer", "expires_in": 86400})


def browser(url, before=None):
    """What the browser does: follow GenePattern's redirect to the loopback listener."""
    if before:
        before(url)
    r = requests.get(url, allow_redirects=False, timeout=10)
    assert r.status_code == 302, r.status_code
    requests.get(r.headers["Location"], timeout=10)


class LoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gp = ThreadingHTTPServer(("127.0.0.1", 0), FakeGP)
        threading.Thread(target=cls.gp.serve_forever, daemon=True).start()
        cls.gp_url = f"http://127.0.0.1:{cls.gp.server_address[1]}/gp"

    @classmethod
    def tearDownClass(cls):
        cls.gp.shutdown()
        cls.gp.server_close()

    def setUp(self):
        FakeGP.codes.clear()
        FakeGP.deny = False
        FakeGP.token_status = 200
        FakeGP.seen_token_forms.clear()
        FakeGP.issued.clear()
        self.stored = []

    def run_login(self, before=None, timeout=20):
        """login() with the browser simulated and the keychain replaced; returns (user, output)."""
        out = io.StringIO()

        def fake_open(url):
            threading.Thread(target=browser, args=(url, before), daemon=True).start()
            return True

        def fake_store(service, account, token, keychain_file=None):
            self.stored.append((service, account, token))
            return "the test keychain"

        with mock.patch("webbrowser.open", fake_open), mock.patch.object(gplogin, "store_token", fake_store):
            user = gplogin.login(self.gp_url, "genepattern-test", "tester", timeout=timeout, out=out)
        return user, out.getvalue()

    # ---- the flow

    def test_sign_in_stores_the_token(self):
        user, output = self.run_login()
        self.assertEqual(user, "alice")
        self.assertEqual(len(self.stored), 1)
        service, account, token = self.stored[0]
        self.assertEqual((service, account), ("genepattern-test", "tester"))
        self.assertEqual(token, FakeGP.issued[0])
        self.assertNotIn(token, output)
        form = FakeGP.seen_token_forms[0]
        self.assertEqual(form["client_id"], "genepattern-mcp")
        self.assertNotIn(form["code"], output)
        self.assertIn("Signed in to GenePattern as alice", output)

    def test_a_request_with_the_wrong_state_is_ignored(self):
        def stray_request(url):
            ru = parse_qs(urlparse(url).query)["redirect_uri"][0]
            r = requests.get(ru + "?" + urlencode({"code": "attacker-code", "state": "wrong"}), timeout=10)
            self.assertEqual(r.status_code, 400)
            self.assertEqual(requests.get(ru.replace("/callback", "/other"), timeout=10).status_code, 404)
        user, _ = self.run_login(before=stray_request)
        self.assertEqual(user, "alice")
        self.assertNotEqual(FakeGP.seen_token_forms[0]["code"], "attacker-code")

    def test_refused_sign_in(self):
        FakeGP.deny = True
        with self.assertRaises(gplogin.LoginError) as e:
            self.run_login()
        self.assertIn("not allowed", str(e.exception))
        self.assertEqual(self.stored, [])

    def test_token_exchange_failure(self):
        FakeGP.token_status = 400
        with self.assertRaises(gplogin.LoginError) as e:
            self.run_login()
        self.assertIn("code expired", str(e.exception))
        self.assertEqual(self.stored, [])

    def test_idle_connections_dont_block_the_callback(self):
        idle = []

        def open_idle_connections(url):
            port = urlparse(parse_qs(urlparse(url).query)["redirect_uri"][0]).port
            for _ in range(3):  # like a browser's spare connections: connect, send nothing
                idle.append(socket.create_connection(("127.0.0.1", port)))
        try:
            start = time.monotonic()
            user, _ = self.run_login(before=open_idle_connections, timeout=20)
            self.assertEqual(user, "alice")
            self.assertLess(time.monotonic() - start, gplogin.CONNECTION_TIMEOUT)
        finally:
            for s in idle:
                s.close()

    def test_timeout_with_an_idle_connection(self):
        def fake_open(url):
            port = urlparse(parse_qs(urlparse(url).query)["redirect_uri"][0]).port
            self.idle = socket.create_connection(("127.0.0.1", port))
            return True
        start = time.monotonic()
        try:
            with mock.patch("webbrowser.open", fake_open):
                with self.assertRaises(gplogin.LoginError):
                    gplogin.login(self.gp_url, "genepattern-test", "tester", timeout=1, out=io.StringIO())
        finally:
            self.idle.close()
        self.assertLess(time.monotonic() - start, 5)

    def test_a_browser_that_blocks_doesnt_stop_the_sign_in(self):
        # text-mode browsers (lynx, w3m): webbrowser.open() returns only when the browser exits
        release = threading.Event()

        def blocking_open(url):
            threading.Thread(target=browser, args=(url,), daemon=True).start()
            release.wait(30)
            return True
        stored = []
        try:
            with mock.patch("webbrowser.open", blocking_open), \
                    mock.patch.object(gplogin, "store_token", lambda *a, **k: stored.append(a) or "test"):
                user = gplogin.login(self.gp_url, "genepattern-test", "tester", timeout=20, out=io.StringIO())
        finally:
            release.set()
        self.assertEqual(user, "alice")
        self.assertEqual(len(stored), 1)

    def test_timeout_with_a_browser_that_blocks(self):
        release = threading.Event()
        start = time.monotonic()
        try:
            with mock.patch("webbrowser.open", lambda url: release.wait(30)):
                with self.assertRaises(gplogin.LoginError):
                    gplogin.login(self.gp_url, "genepattern-test", "tester", timeout=1, out=io.StringIO())
        finally:
            release.set()
        self.assertLess(time.monotonic() - start, 5)

    def test_timeout(self):
        with mock.patch("webbrowser.open", lambda url: True):
            with self.assertRaises(gplogin.LoginError) as e:
                gplogin.login(self.gp_url, "genepattern-test", "tester", timeout=1, out=io.StringIO())
        self.assertIn("No sign-in within", str(e.exception))

    # ---- helpers

    def test_pkce_pair(self):
        verifier, challenge = gplogin.pkce_pair()
        self.assertRegex(verifier, r"^[A-Za-z0-9\-._~]{43,128}$")
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(challenge, expected)
        self.assertNotEqual(gplogin.pkce_pair()[0], verifier)

    def test_default_keychain_name(self):
        name = gplogin.default_keychain_name
        self.assertRegex(name("https://ittest4.burnham.org/gp"), r"^genepattern-ittest4\.burnham\.org-[0-9a-f]{12}$")
        # the same server written differently: the same entry
        self.assertEqual(name("https://GP.Example.org:443/gp/"), name("https://gp.example.org/gp"))
        # different servers never share an entry, including the cases from review
        urls = ["https://gp.example.org/gp", "https://gp.other.org/gp", "https://gp.example.org:8443/gp",
                "https://gp.example.org/test/gp", "https://gp.example.org/a/b", "https://gp.example.org/a-b",
                "http://gp.example.org/gp", "http://gp.example.org:443/gp", "https://gp.example.org:80/gp",
                "http://127.0.0.1:8080/gp", "http://[::1]:8080/gp"]
        names = [name(u) for u in urls]
        self.assertEqual(len(set(names)), len(urls), names)
        for n in names:
            self.assertRegex(n, gplogin._SAFE_FOR_SECURITY.pattern)

    # ---- the command line, in a separate process

    def test_command_line_never_shows_the_token_or_code(self):
        tmp = tempfile.mkdtemp()
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": ROOT, "HOME": tmp}
        if sys.platform == "darwin":
            env["PATH"] = fake_security(tmp) + os.pathsep + env["PATH"]
        else:
            # a stand-in keyring module, ahead of any installed one: keyring is optional
            env["PYTHONPATH"] = fake_keyring_module(tmp) + os.pathsep + env["PYTHONPATH"]
            env["FAKE_KEYRING_FILE"] = os.path.join(tmp, "keyring.json")
        proc = subprocess.Popen([sys.executable, "-m", "genepattern_mcp.login", "--genepattern", self.gp_url,
                                 "--no-browser", "--keychain-name", "genepattern-cli", "--account", "tester",
                                 "--timeout", "20"],
                                env=env, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        url = None
        for line in proc.stderr:
            m = re.search(r"(http://\S+/oauth2/auth\?\S+)", line)
            if m:
                url = m.group(1)
                break
        self.assertIsNotNone(url)
        browser(url)
        stdout, stderr_rest = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, stderr_rest)
        self.assertIn("Signed in to GenePattern as alice", stderr_rest)
        token = FakeGP.issued[0]
        code = FakeGP.seen_token_forms[0]["code"]
        for text in (stdout, stderr_rest):
            self.assertNotIn(token, text)
            self.assertNotIn(code, text)
        if sys.platform == "darwin":
            with open(os.path.join(tmp, "security-calls.json")) as f:
                calls = json.load(f)
            self.assertTrue(all(token not in " ".join(c["argv"]) for c in calls))   # never on a command line
            self.assertIn(token, calls[0]["stdin"])                                # only on stdin
            self.assertIn('-s "genepattern-cli"', calls[0]["stdin"])
        else:
            self.assertEqual(json.load(open(env["FAKE_KEYRING_FILE"]))["genepattern-cli/tester"], token)

    def test_command_line_needs_a_server(self):
        out = subprocess.run([sys.executable, "-m", "genepattern_mcp.login"], cwd=ROOT,
                             env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": ROOT},
                             capture_output=True, text=True, timeout=30)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("GENEPATTERN_URL", out.stderr)

    # ---- storage

    @unittest.skipUnless(sys.platform == "darwin", "macOS storage")
    def test_macos_storage_refuses_odd_characters(self):
        with self.assertRaises(gplogin.LoginError):
            gplogin.store_token('svc" -w "x', "tester", "tok")
        with self.assertRaises(gplogin.LoginError):
            gplogin.store_token("svc", "tester", "tok\nadd-generic-password")

    def test_keyring_storage(self):
        stored = {}
        fake = types.SimpleNamespace(set_password=lambda s, a, t: stored.__setitem__((s, a), t),
                                     get_password=lambda s, a: stored.get((s, a)))
        with mock.patch.object(sys, "platform", "linux"), mock.patch.dict(sys.modules, {"keyring": fake}):
            self.assertEqual(gplogin.store_token("svc", "tester", "tok-1"), "the system keychain")
        self.assertEqual(stored, {("svc", "tester"): "tok-1"})


def fake_security(tmp):
    """A `security` stand-in that records its argv and stdin, and remembers added passwords."""
    bindir = os.path.join(tmp, "bin")
    os.makedirs(bindir)
    path = os.path.join(bindir, "security")
    with open(path, "w") as f:
        f.write(textwrap.dedent(f"""\
            #!{sys.executable}
            import json, os, re, sys
            calls_file = {os.path.join(tmp, "security-calls.json")!r}
            store_file = {os.path.join(tmp, "security-store.json")!r}
            calls = json.load(open(calls_file)) if os.path.exists(calls_file) else []
            store = json.load(open(store_file)) if os.path.exists(store_file) else {{}}
            stdin = sys.stdin.read() if sys.argv[1:2] == ["-i"] else ""
            calls.append({{"argv": sys.argv[1:], "stdin": stdin}})
            json.dump(calls, open(calls_file, "w"))
            if sys.argv[1:2] == ["-i"]:
                m = re.search(r'-a "([^"]+)" -s "([^"]+)" -w "([^"]+)"', stdin)
                store[m.group(1) + "/" + m.group(2)] = m.group(3)
                json.dump(store, open(store_file, "w"))
            elif sys.argv[1] == "find-generic-password":
                a = sys.argv[sys.argv.index("-a") + 1]
                s = sys.argv[sys.argv.index("-s") + 1]
                if a + "/" + s not in store:
                    sys.exit(44)
                print(store[a + "/" + s])
            """))
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return bindir


def fake_keyring_module(tmp):
    """A `keyring` module stand-in that keeps passwords in a JSON file (for the non-macOS
    command-line test), so the test doesn't need the optional keyring package."""
    moddir = os.path.join(tmp, "mods")
    os.makedirs(os.path.join(moddir, "keyring"))
    with open(os.path.join(moddir, "keyring", "__init__.py"), "w") as f:
        f.write(textwrap.dedent("""\
            import json, os
            def _load():
                p = os.environ["FAKE_KEYRING_FILE"]
                return json.load(open(p)) if os.path.exists(p) else {}
            def set_password(service, username, password):
                d = _load(); d[service + "/" + username] = password
                json.dump(d, open(os.environ["FAKE_KEYRING_FILE"], "w"))
            def get_password(service, username):
                return _load().get(service + "/" + username)
            """))
    return moddir


if __name__ == "__main__":
    unittest.main()
