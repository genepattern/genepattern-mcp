"""
Tests for the 2.0 server: start it as a real MCP server over stdio (`python -m genepattern_mcp serve`
and the 1.x-compatible server.py) against a small fake GenePattern, and check its tools and their
annotations, whoami, token handling (environment, keychain, re-reading after a new login), error
messages, logging, an internal CA, and get-token.py.

    python -m unittest discover -s tests -v
"""
import asyncio
import datetime
import ipaddress
import json
import os
import shlex
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from argparse import Namespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import fake_store, keychain_env  # noqa: E402

from genepattern_mcp.app import TOOL_KINDS, ToolRegistry, create_server  # noqa: E402
from genepattern_mcp.auth import TokenAuth  # noqa: E402
from genepattern_mcp.cli import serve_parser, settings_from  # noqa: E402
from genepattern_mcp.client import GenePatternClient, GenePatternError  # noqa: E402
from genepattern_mcp.settings import Settings  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "secret-token-4f2a9c"
DISK = {"numProcessingJobs": 2, "maxSimultaneousJobs": 100, "aboveQuota": False, "diskQuota": None,
        "diskUsageTotal": {"displayValue": "1.5 GB", "numBytes": 1610612736}, "userId": "alice"}
TOMCAT_401 = "<html><head><title>Apache Tomcat/5.5.17 - Error report</title></head><body><h1>HTTP Status 401</h1></body></html>"


class FakeGenePattern(BaseHTTPRequestHandler):
    """Answers the REST calls the server makes, as GenePattern b444 does, and records them."""
    seen = []            # (method, path, Authorization header, body)
    valid = {TOKEN}      # tokens it accepts
    broken = set()       # paths that answer 500
    query_only = False   # /oauth2/token reads only query parameters (servers before b442)

    def log_message(self, *args):
        pass

    def _reply(self, status, body, ctype="application/json"):
        data = (json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _record(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        FakeGenePattern.seen.append((self.command, self.path, self.headers.get("Authorization"), body))
        return body

    def do_GET(self):
        self._record()
        path = urlparse(self.path).path
        if path in FakeGenePattern.broken:
            return self._reply(500, "<html><body>Internal error</body></html>", "text/html")
        auth = self.headers.get("Authorization", "")
        if not (auth.startswith("Bearer ") and auth[7:] in FakeGenePattern.valid):
            return self._reply(401, TOMCAT_401, "text/html;charset=utf-8")
        if path == "/gp/rest/v1/config/user":
            return self._reply(200, {"result": "alice"})
        if path == "/gp/rest/v1/config/admin":
            return self._reply(200, {"result": False})
        if path == "/gp/rest/v1/config/gp-version":
            return self._reply(200, {"result": "3.9.11"})
        if path == "/gp/rest/v1/disk":
            return self._reply(200, DISK)
        if path == "/gp/rest/v1/config/system-message":
            if "text/html" not in self.headers.get("Accept", ""):
                return self._reply(406, "<html>Not Acceptable</html>", "text/html")
            return self._reply(200, "<p>Maintenance <b>Friday</b> 9&amp;10am</p>", "text/html")
        self._reply(404, {"error": "not found"})

    def do_POST(self):
        body = self._record()
        url = urlparse(self.path)
        if url.path == "/gp/rest/v1/oauth2/token":
            form = parse_qs(body) or parse_qs(url.query)
            if FakeGenePattern.query_only and not url.query:
                return self._reply(400, {"error": "unsupported_grant_type", "error_description": "unknown grant_type"})
            if form.get("grant_type") == ["password"] and form.get("password") == ["pw"]:
                return self._reply(200, {"access_token": "tok-from-gp", "token_type": "Bearer", "expires_in": 86400})
            return self._reply(400, {"error": "invalid_grant"})
        self._reply(404, {"error": "not found"})


def make_ca(tmp):
    """A CA and a certificate for 127.0.0.1 signed by it; returns (ca file, cert file, key file)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test Internal CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
          .not_valid_after(now + datetime.timedelta(days=2))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                       crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    paths = [os.path.join(tmp, n) for n in ("ca.crt", "server.crt", "server.key")]
    with open(paths[0], "wb") as f:
        f.write(ca.public_bytes(serialization.Encoding.PEM))
    with open(paths[1], "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(paths[2], "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    return paths


def start(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gp = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeGenePattern))
        cls.gp_url = f"http://127.0.0.1:{cls.gp.server_address[1]}/gp"
        cls.tmp = tempfile.mkdtemp()
        cls.ca_file, cert, key = make_ca(cls.tmp)
        cls.gps = ThreadingHTTPServer(("127.0.0.1", 0), FakeGenePattern)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        cls.gps.socket = ctx.wrap_socket(cls.gps.socket, server_side=True)
        start(cls.gps)
        cls.gps_url = f"https://127.0.0.1:{cls.gps.server_address[1]}/gp"

    @classmethod
    def tearDownClass(cls):
        for s in (cls.gp, cls.gps):
            s.shutdown()
            s.server_close()

    def setUp(self):
        FakeGenePattern.seen.clear()
        FakeGenePattern.valid = {TOKEN}
        FakeGenePattern.broken = set()
        FakeGenePattern.query_only = False

    # ---- helpers

    def base_env(self, key=TOKEN, **extra):
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": ROOT, "HOME": self.tmp}
        if key:
            env["GENEPATTERN_KEY"] = key
        env.update(extra)
        return env

    def session(self, *args, env=None, calls=(), between=None, script=None):
        """Start the server over stdio; return (tools by name, [results of calls], stderr).
        between(i) runs before call i (from the second on)."""
        env = env if env is not None else self.base_env()
        cmd = [os.path.join(ROOT, script)] if script else ["-m", "genepattern_mcp", "serve"]
        errlog = tempfile.TemporaryFile("w+")
        params = StdioServerParameters(command=sys.executable, args=[*cmd, *args], env=env, cwd=ROOT)

        async def run():
            async with stdio_client(params, errlog=errlog) as (r, w):
                async with ClientSession(r, w) as session:
                    init = await session.initialize()
                    tools = {t.name: t for t in (await session.list_tools()).tools}
                    results = []
                    for i, (name, arguments) in enumerate(calls):
                        if i and between:
                            between(i)
                        results.append(await session.call_tool(name, arguments))
                    return init, tools, results
        init, tools, results = asyncio.run(asyncio.wait_for(run(), 60))
        errlog.seek(0)
        stderr = errlog.read()
        errlog.close()
        self.init = init
        return tools, results, stderr

    def gp_args(self, url=None):
        return ["--genepattern", url or self.gp_url]

    # ---- tools

    def test_tools_and_annotations(self):
        tools, _, _ = self.session(*self.gp_args())
        self.assertEqual(set(tools), {"whoami", "find_modules", "describe_module", "list_jobs", "get_job",
                                      "read_job_output", "run_module", "cancel_job", "upload_local_file"})
        for name, tool in tools.items():
            self.assertIsNotNone(tool.annotations, name)
            self.assertIsNotNone(tool.annotations.readOnlyHint, name)
            self.assertIsNotNone(tool.outputSchema, name)   # structured results
        for name in tools:   # none reaches outside GenePattern
            self.assertFalse(tools[name].annotations.openWorldHint, name)
            self.assertEqual(tools[name].annotations.readOnlyHint, name not in ("run_module", "cancel_job",
                                                                                    "upload_local_file"), name)
        self.assertFalse(tools["run_module"].annotations.destructiveHint)
        self.assertTrue(tools["cancel_job"].annotations.destructiveHint)
        self.assertNotIn("ctx", tools["get_job"].inputSchema["properties"])
        self.assertNotIn("ctx", tools["run_module"].inputSchema["properties"])
        tools, _, _ = self.session(*self.gp_args(), "--read-only")
        self.assertNotIn("run_module", tools)
        self.assertNotIn("cancel_job", tools)
        self.assertIn("whoami", self.init.instructions)

    def test_every_tool_has_a_kind_and_read_only_filters(self):
        server = create_server(Settings(genepattern_url=self.gp_url, token=TOKEN))
        self.assertTrue(server.tool_kinds)
        self.assertTrue(set(server.tool_kinds.values()) <= set(TOOL_KINDS))
        settings = Settings(genepattern_url=self.gp_url, read_only=True)
        registry = ToolRegistry(create_server(settings), settings)

        def run_something() -> str:
            """A write tool."""
            return "x"

        def look() -> str:
            """A read tool."""
            return "x"
        registry.add("write", run_something)
        registry.add("read", look)
        self.assertEqual(registry.kinds, {"look": "read"})
        with self.assertRaises(ValueError):
            registry.add("dangerous", look)

    def test_whoami(self):
        _, (result,), _ = self.session(*self.gp_args(), calls=[("whoami", {})])
        self.assertFalse(result.isError, result)
        w = result.structuredContent
        self.assertEqual(w["user"], "alice")
        self.assertEqual(w["admin"], False)
        self.assertEqual(w["server"], self.gp_url)
        self.assertEqual(w["genepattern_version"], "3.9.11")
        self.assertEqual((w["running_jobs"], w["max_simultaneous_jobs"]), (2, 100))
        self.assertEqual(w["disk_used"], "1.5 GB")
        self.assertIsNone(w["disk_quota"])
        self.assertEqual(w["system_message"], "Maintenance Friday 9&10am")
        self.assertEqual(w["notes"], [])
        self.assertIn(("GET", "/gp/rest/v1/config/user", f"Bearer {TOKEN}", ""), FakeGenePattern.seen)

    def test_whoami_reports_what_it_could_not_read(self):
        FakeGenePattern.broken = {"/gp/rest/v1/disk"}
        _, (result,), _ = self.session(*self.gp_args(), calls=[("whoami", {})])
        self.assertFalse(result.isError, result)
        w = result.structuredContent
        self.assertEqual(w["user"], "alice")
        self.assertIsNone(w["max_simultaneous_jobs"])
        self.assertEqual(len(w["notes"]), 1)
        self.assertIn("disk", w["notes"][0])
        self.assertIn("HTTP 500", w["notes"][0])

    # ---- tokens and messages

    def test_token_reaches_genepattern_but_never_the_log(self):
        _, (result,), stderr = self.session(*self.gp_args(), "--log-level", "DEBUG", calls=[("whoami", {})])
        self.assertFalse(result.isError, result)
        self.assertIn("/v1/config/user", stderr)          # our DEBUG log works...
        self.assertNotIn(TOKEN, stderr)                   # ...without the token
        self.assertNotIn("alice", stderr)                 # ...or results
        self.assertNotIn("1.5 GB", stderr)

    def test_expired_environment_token(self):
        _, (result,), _ = self.session(*self.gp_args(), env=self.base_env(key="old-token"), calls=[("whoami", {})])
        self.assertTrue(result.isError)
        text = result.content[0].text
        self.assertIn("GENEPATTERN_KEY", text)
        self.assertIn("Remove that token", text)            # a new login alone wouldn't replace it
        self.assertIn("genepattern-mcp login", text)
        self.assertNotIn("Tomcat", text)

    def test_keychain_token_and_a_new_login_without_restarting(self):
        tmp = tempfile.mkdtemp()
        fake_store(tmp, "tester", "genepattern-test", "expired-token")
        env = keychain_env(tmp, self.base_env(key=None))

        def new_login(i):
            fake_store(tmp, "tester", "genepattern-test", TOKEN)   # what `genepattern-mcp login` does
        _, (first, second), stderr = self.session(
            *self.gp_args(), "--keychain-name", "genepattern-test", "--account", "tester", env=env,
            calls=[("whoami", {}), ("whoami", {})], between=new_login)
        self.assertTrue(first.isError)
        self.assertIn("login has expired", first.content[0].text)
        self.assertIn("--keychain-name genepattern-test", first.content[0].text)
        self.assertFalse(second.isError, second)
        self.assertEqual(second.structuredContent["user"], "alice")
        self.assertNotIn(TOKEN, stderr)

    def test_no_token_anywhere(self):
        env = keychain_env(tempfile.mkdtemp(), self.base_env(key=None))
        _, (result,), _ = self.session(*self.gp_args(), "--keychain-name", "genepattern-none",
                                       "--account", "tester", env=env, calls=[("whoami", {})])
        self.assertTrue(result.isError)
        self.assertIn("Not signed in", result.content[0].text)
        self.assertIn("genepattern-mcp login --genepattern", result.content[0].text)
        self.assertIn("--account tester", result.content[0].text)   # login writes where serve reads
        self.assertEqual([s[2] for s in FakeGenePattern.seen], [None])   # no Authorization header sent

    def test_first_login_while_the_server_runs(self):
        tmp = tempfile.mkdtemp()
        env = keychain_env(tmp, self.base_env(key=None))

        def first_login(i):
            fake_store(tmp, "tester", "genepattern-first", TOKEN)
        _, (before, after), _ = self.session(
            *self.gp_args(), "--keychain-name", "genepattern-first", "--account", "tester", env=env,
            calls=[("whoami", {}), ("whoami", {})], between=first_login)
        self.assertIn("Not signed in", before.content[0].text)
        self.assertFalse(after.isError, after)
        self.assertEqual(after.structuredContent["user"], "alice")

    def test_login_command_keeps_account_and_ca_bundle(self):
        ca = os.path.join(self.tmp, "my certs", "internal ca.crt")
        os.makedirs(os.path.dirname(ca), exist_ok=True)
        open(ca, "w").close()
        s = Settings(genepattern_url=self.gp_url, keychain_name="genepattern-x", keychain_account="tester",
                     ca_bundle=ca)
        args = shlex.split(s.login_command())
        self.assertEqual(args[:2], ["genepattern-mcp", "login"])
        self.assertEqual(args[args.index("--account") + 1], "tester")
        self.assertEqual(args[args.index("--ca-bundle") + 1], ca)
        self.assertEqual(args[args.index("--keychain-name") + 1], "genepattern-x")
        plain = Settings(genepattern_url=self.gp_url, keychain_name="genepattern-x")
        self.assertNotIn("--account", plain.login_command())   # the default account needs no option
        self.assertNotIn("--ca-bundle", plain.login_command())

    def test_token_auth_rereads_the_keychain_once_after_a_401(self):
        reads = []
        tokens = iter(["expired-token", TOKEN])

        def read_token(service, account):
            reads.append((service, account))
            return next(tokens)
        settings = Settings(genepattern_url=self.gp_url, keychain_name="genepattern-x", keychain_account="tester")
        client = GenePatternClient(settings, TokenAuth(settings, read_token=read_token))

        async def run():
            try:
                return await client.current_user()
            finally:
                await client.aclose()
        self.assertEqual(asyncio.run(run()), "alice")
        self.assertEqual(reads, [("genepattern-x", "tester")] * 2)

    def test_unreachable_server(self):
        settings = Settings(genepattern_url="http://127.0.0.1:9/gp", token=TOKEN, connect_timeout=2)
        client = GenePatternClient(settings, TokenAuth(settings))

        async def run():
            try:
                return await client.current_user()
            finally:
                await client.aclose()
        with self.assertRaises(GenePatternError) as e:
            asyncio.run(run())
        self.assertIn("Couldn't connect", str(e.exception))

    # ---- an internal certificate authority

    def test_internal_ca(self):
        _, (result,), _ = self.session(*self.gp_args(self.gps_url), calls=[("whoami", {})])
        self.assertTrue(result.isError)
        self.assertIn("--ca-bundle", result.content[0].text)
        _, (result,), _ = self.session(*self.gp_args(self.gps_url), "--ca-bundle", self.ca_file, calls=[("whoami", {})])
        self.assertFalse(result.isError, result)
        # the 1.x setup guide's start script sets REQUESTS_CA_BUNDLE
        _, (result,), _ = self.session(*self.gp_args(self.gps_url), env=self.base_env(REQUESTS_CA_BUNDLE=self.ca_file),
                                       calls=[("whoami", {})])
        self.assertFalse(result.isError, result)

    def test_ca_bundle_precedence(self):
        other = os.path.join(self.tmp, "other.crt")
        open(other, "w").close()
        args = serve_parser().parse_args(["--genepattern", self.gp_url])
        s = settings_from(args, {"GENEPATTERN_CA_BUNDLE": self.ca_file, "REQUESTS_CA_BUNDLE": other, "SSL_CERT_FILE": other})
        self.assertEqual(s.ca_bundle, self.ca_file)
        s = settings_from(args, {"REQUESTS_CA_BUNDLE": self.ca_file, "SSL_CERT_FILE": other})
        self.assertEqual(s.ca_bundle, self.ca_file)
        s = settings_from(serve_parser().parse_args(["--genepattern", self.gp_url, "--ca-bundle", other]),
                          {"GENEPATTERN_CA_BUNDLE": self.ca_file})
        self.assertEqual(s.ca_bundle, other)
        with self.assertRaises(SystemExit) as e:
            settings_from(serve_parser().parse_args(["--genepattern", self.gp_url, "--ca-bundle", "/nonexistent.crt"]), {})
        self.assertIn("doesn't exist", str(e.exception))

    def test_settings_from_environment(self):
        s = settings_from(Namespace(genepattern=None, keychain_name=None, account=None, ca_bundle=None,
                                    read_only=False, log_level=None, local_dir=None),
                          {"GENEPATTERN_URL": "https://gp.example.org/gp/", "GENEPATTERN_KEY": "k",
                           "GENEPATTERN_READ_ONLY": "true", "GENEPATTERN_KEYCHAIN_NAME": "genepattern-mine",
                           "GENEPATTERN_LOCAL_DIR": os.pathsep.join([ROOT, "", os.path.join(ROOT, "tests")])})
        self.assertEqual(s.genepattern_url, "https://gp.example.org/gp")
        self.assertEqual(s.token.get_secret_value(), "k")
        self.assertNotIn("'k'", repr(s))                  # the token isn't shown in reprs
        self.assertTrue(s.read_only)
        self.assertEqual(s.keychain_entry, "genepattern-mine")
        self.assertEqual(s.local_dirs, (os.path.realpath(ROOT), os.path.realpath(os.path.join(ROOT, "tests"))))
        s = settings_from(serve_parser().parse_args(["--genepattern", self.gp_url, "--local-dir", ROOT]),
                          {"GENEPATTERN_LOCAL_DIR": "/nonexistent"})    # the option wins over the environment
        self.assertEqual(s.local_dirs, (os.path.realpath(ROOT),))
        with self.assertRaises(SystemExit) as e:
            settings_from(serve_parser().parse_args(["--genepattern", self.gp_url, "--local-dir", "/nonexistent"]), {})
        self.assertIn("--local-dir folder /nonexistent doesn't exist", str(e.exception))

    # ---- the command line

    def test_serve_needs_a_server_url(self):
        out = subprocess.run([sys.executable, "-m", "genepattern_mcp", "serve"], env=self.base_env(), cwd=ROOT,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("GENEPATTERN_URL", out.stderr)
        self.assertEqual(out.stdout, "")

    def test_commands(self):
        out = subprocess.run([sys.executable, "-m", "genepattern_mcp", "login", "--help"], env=self.base_env(),
                             cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0)
        self.assertIn("genepattern-mcp login", out.stdout)
        out = subprocess.run([sys.executable, "-m", "genepattern_mcp", "frobnicate"], env=self.base_env(), cwd=ROOT,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 2)
        self.assertIn("serve", out.stderr)

    def test_1x_start_script_still_works(self):
        # the setup guide's start script: server.py --transport stdio --genepattern URL --local-files False
        _, (result,), _ = self.session("--transport", "stdio", *self.gp_args(), "--local-files", "False",
                                       script="server.py", calls=[("whoami", {})])
        self.assertFalse(result.isError, result)
        self.assertEqual(result.structuredContent["user"], "alice")
        tools, _, _ = self.session("--transport", "stdio", *self.gp_args(), "--read-only", "True", script="server.py")
        self.assertTrue(all(t.annotations.readOnlyHint for t in tools.values()))

    def test_1x_options_2_0_does_not_support(self):
        for args, expect in ((["--transport", "streamable-http"], "stdio only"),
                             (["--install-module", "True"], "install_module"),
                             (["--auth-handler", "genepattern_mcp._shared.HeaderAuthHandler"], "1.x branch")):
            out = subprocess.run([sys.executable, os.path.join(ROOT, "server.py"), *self.gp_args(), *args],
                                 env=self.base_env(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(out.returncode, 0, args)
            self.assertIn(expect, out.stderr, args)

    # ---- get-token.py

    def run_get_token(self, password_arg=True, stdin=None):
        args = [sys.executable, os.path.join(ROOT, "get-token.py"), "-s", self.gp_url, "-u", "alice"]
        if password_arg:
            args += ["-p", "pw"]
        return subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=30)

    def test_get_token_sends_body_and_prints_clean_export(self):
        out = self.run_get_token()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('export GENEPATTERN_KEY="tok-from-gp"\n', out.stdout)
        method, path, _, body = FakeGenePattern.seen[0]
        self.assertEqual(path, "/gp/rest/v1/oauth2/token")      # no password in the URL
        self.assertIn("password=pw", body)

    def test_get_token_falls_back_to_query_for_older_servers(self):
        FakeGenePattern.query_only = True
        out = self.run_get_token()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('export GENEPATTERN_KEY="tok-from-gp"', out.stdout)
        self.assertEqual(len(FakeGenePattern.seen), 2)


if __name__ == "__main__":
    unittest.main()
