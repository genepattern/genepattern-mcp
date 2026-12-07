"""
End-to-end tests: start server.py as a real MCP server (stdio and streamable-http) against a
small fake GenePattern REST server, and check the tools offered, their annotations, that the
token reaches GenePattern but never the logs, and get-token.py.

    python -m unittest discover -s tests -v
"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "server.py")
TOKEN = "secret-token-4f2a9c"


class FakeGenePattern(BaseHTTPRequestHandler):
    """Answers the few REST calls the tests make and records what it received."""
    seen = []  # (method, path, Authorization header, body)

    def log_message(self, *args):
        pass

    def _reply(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _record(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        FakeGenePattern.seen.append((self.command, self.path, self.headers.get("Authorization"), body))
        return body

    def do_GET(self):
        self._record()
        path = urlparse(self.path).path
        if path == "/gp/rest/v1/config/user":
            auth = self.headers.get("Authorization")
            if not auth:
                return self._reply(401, {"error": "login required"})
            return self._reply(200, {"result": "alice"})
        if path == "/gp/rest/v1/tasks/all.json":
            return self._reply(200, {"all_modules": [{"name": "ConvertLineEndings", "lsid": "urn:x:1"}]})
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

    query_only = False


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gp = ThreadingHTTPServer(("127.0.0.1", 0), FakeGenePattern)
        threading.Thread(target=cls.gp.serve_forever, daemon=True).start()
        cls.gp_url = f"http://127.0.0.1:{cls.gp.server_address[1]}/gp"

    @classmethod
    def tearDownClass(cls):
        cls.gp.shutdown()
        cls.gp.server_close()

    def setUp(self):
        FakeGenePattern.seen.clear()
        FakeGenePattern.query_only = False

    # ---- helpers

    def stdio(self, *args, key=TOKEN, call=None):
        """Start the server over stdio; return (tools by name, result of `call` or None, stderr)."""
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": ROOT}
        if key:
            env["GENEPATTERN_KEY"] = key
        errlog = tempfile.TemporaryFile("w+")
        params = StdioServerParameters(command=sys.executable,
                                       args=[SERVER, "--transport", "stdio", "--genepattern", self.gp_url, *args],
                                       env=env)

        async def run():
            async with stdio_client(params, errlog=errlog) as (r, w):
                async with ClientSession(r, w) as session:
                    await session.initialize()
                    tools = {t.name: t for t in (await session.list_tools()).tools}
                    result = await session.call_tool(call[0], call[1]) if call else None
                    return tools, result
        tools, result = asyncio.run(asyncio.wait_for(run(), 60))
        errlog.seek(0)
        stderr = errlog.read()
        errlog.close()
        return tools, result, stderr

    # ---- tool lists and annotations

    def test_default_tools_and_annotations(self):
        tools, _, _ = self.stdio()
        self.assertEqual(len(tools), 51)
        self.assertNotIn("install_module", tools)
        for name, tool in tools.items():
            self.assertIsNotNone(tool.annotations, name)
            self.assertIsNotNone(tool.annotations.readOnlyHint, name)
        self.assertTrue(tools["get_job_status"].annotations.readOnlyHint)
        self.assertFalse(tools["add_job"].annotations.readOnlyHint)
        self.assertFalse(tools["add_job"].annotations.destructiveHint)
        for name in ("delete_job", "delete_jobs", "delete_file_or_directory", "terminate_job", "set_job_permissions"):
            self.assertTrue(tools[name].annotations.destructiveHint, name)
        self.assertTrue(tools["get_task_documentation"].annotations.openWorldHint)
        for name in ("rename_file", "move_file", "unpin_module", "delete_job_tag"):
            self.assertTrue(tools[name].annotations.destructiveHint, name)
        for name in ("add_job", "create_directory", "copy_file", "add_job_tag"):
            self.assertFalse(tools[name].annotations.destructiveHint, name)

    def test_read_only_mode(self):
        tools, _, _ = self.stdio("--read-only", "True")
        self.assertTrue(all(t.annotations.readOnlyHint for t in tools.values()))
        for name in ("add_job", "delete_job", "set_job_permissions", "upload_file", "accept_task_eula"):
            self.assertNotIn(name, tools)
        self.assertIn("get_job_status", tools)
        self.assertIn("get_all_tasks", tools)

    def test_install_module_only_when_enabled(self):
        tools, _, _ = self.stdio("--install-module", "True")
        self.assertIn("install_module", tools)
        self.assertFalse(tools["install_module"].annotations.readOnlyHint)
        tools, _, _ = self.stdio("--install-module", "True", "--read-only", "True")
        self.assertNotIn("install_module", tools)

    def test_local_files_off(self):
        tools, _, _ = self.stdio("--local-files", "False")
        for name in ("upload_file", "upload_whole_file", "download_job_results"):
            self.assertNotIn(name, tools)

    def test_server_url_required(self):
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": ROOT}
        out = subprocess.run([sys.executable, SERVER, "--transport", "stdio"], env=env, stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=30)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("GENEPATTERN_URL", out.stderr)
        self.assertEqual(out.stdout, "")

    # ---- requests, token handling and logging

    def test_token_sent_to_genepattern_but_not_logged(self):
        _, result, stderr = self.stdio("--log-level", "DEBUG", call=("get_current_user_id", {}))
        self.assertFalse(result.isError, result)
        self.assertIn("alice", result.content[0].text)
        self.assertIn(("GET", "/gp/rest/v1/config/user", f"Bearer {TOKEN}", ""), FakeGenePattern.seen)
        self.assertIn("/v1/config/user", stderr)       # DEBUG logging works...
        self.assertNotIn(TOKEN, stderr)                # ...without the token
        self.assertNotIn("alice", stderr)              # ...or response contents

    def test_no_token_no_authorization_header(self):
        _, result, _ = self.stdio(key=None, call=("get_all_tasks", {}))
        self.assertFalse(result.isError, result)
        self.assertEqual([s[2] for s in FakeGenePattern.seen], [None])

    def start_http_server(self, transport, *args, extra_env=None):
        port = free_port()
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": ROOT, **(extra_env or {})}
        errlog = tempfile.TemporaryFile("w+")
        proc = subprocess.Popen([sys.executable, SERVER, "--transport", transport, "--host", "127.0.0.1",
                                 "--port", str(port), "--genepattern", self.gp_url, *args],
                                env=env, stdout=subprocess.DEVNULL, stderr=errlog)
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.2)
        return proc, port, errlog

    def test_debug_logging_keeps_results_out_of_sdk_logs(self):
        # At DEBUG the MCP SDK's SSE transport logs whole messages; --log-level must not turn that on.
        proc, port, errlog = self.start_http_server("sse", "--log-level", "DEBUG", extra_env={"GENEPATTERN_KEY": TOKEN})
        try:
            async def run():
                async with sse_client(f"http://127.0.0.1:{port}/sse") as (r, w):
                    async with ClientSession(r, w) as session:
                        await session.initialize()
                        return await session.call_tool("get_current_user_id", {})
            result = asyncio.run(asyncio.wait_for(run(), 60))
            self.assertIn("alice", result.content[0].text)
        finally:
            proc.terminate()
            proc.wait(10)
        errlog.seek(0)
        stderr = errlog.read()
        errlog.close()
        self.assertIn("/v1/config/user", stderr)   # our DEBUG log is on
        self.assertNotIn("alice", stderr)          # but no results...
        self.assertNotIn(TOKEN, stderr)            # ...and no token

    def test_streamable_http_uses_each_requests_token(self):
        port = free_port()
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": ROOT}
        proc = subprocess.Popen([sys.executable, SERVER, "--transport", "streamable-http", "--host", "127.0.0.1",
                                 "--port", str(port), "--genepattern", self.gp_url,
                                 "--auth-handler", "genepattern_mcp._shared.HeaderAuthHandler"],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.time() + 30
            while time.time() < deadline:
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=1).close()
                    break
                except OSError:
                    time.sleep(0.2)

            async def run(token):
                async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http, \
                        streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http) as (r, w, _):
                    async with ClientSession(r, w) as session:
                        await session.initialize()
                        return await session.call_tool("get_current_user_id", {})
            for token in ("user-one-token", "user-two-token"):
                result = asyncio.run(asyncio.wait_for(run(token), 60))
                self.assertFalse(result.isError, result)
            auths = [s[2] for s in FakeGenePattern.seen if s[1] == "/gp/rest/v1/config/user"]
            self.assertEqual(auths, ["Bearer user-one-token", "Bearer user-two-token"])
        finally:
            proc.terminate()
            proc.wait(10)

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
