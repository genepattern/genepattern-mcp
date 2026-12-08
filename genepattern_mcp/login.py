"""
Get a GenePattern token through the browser, with no GenePattern password, and keep it in the
system keychain.

    python -m genepattern_mcp.login --genepattern https://YOUR.GENEPATTERN.SERVER/gp

How it works (OAuth 2.0 authorization code with PKCE, for apps on the user's computer, RFC 8252):

1. Listen on http://127.0.0.1:<random port>/callback, and open the browser at GenePattern's
   /rest/v1/oauth2/auth with a PKCE S256 challenge and a random state.
2. GenePattern signs the user in if needed (its own login page, or whatever sign-in the server
   uses, such as Okta), then sends the browser back to the listener with a one-time code.
3. Check the state, exchange the code and the PKCE verifier at /rest/v1/oauth2/token, check the
   token with /rest/v1/config/user, and store it in the keychain.

The token is never printed or logged. On macOS it is written with the `security` tool, given on its
standard input (never on a command line, where other processes could see it); elsewhere with the
`keyring` package. The MCP server's start script reads it from there, e.g.
    export GENEPATTERN_KEY="$(security find-generic-password -a "$USER" -s genepattern-myserver -w)"

Needs GenePattern v3.9_12072026_b442 or later.
"""
import argparse
import base64
import getpass
import hashlib
import html
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import requests

CLIENT_ID = "genepattern-mcp"
CALLBACK_PATH = "/callback"
HTTP_TIMEOUT = 30
# seconds the listener waits for an accepted connection to send its request
CONNECTION_TIMEOUT = 10
# what may go into a `security -i` command line between double quotes without escaping
_SAFE_FOR_SECURITY = re.compile(r"^[A-Za-z0-9._@~+/=:-]+$")


class LoginError(Exception):
    """A login failure, with a message for the user (never containing a token or code)."""


# ---- PKCE and the authorization request

def pkce_pair():
    """A PKCE code verifier (86 unreserved characters) and its S256 challenge."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


def authorize_url(gp_url, redirect_uri, state, challenge):
    return f"{gp_url}/rest/v1/oauth2/auth?" + urlencode({
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })


# ---- the loopback listener

_PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>GenePattern sign-in</title></head>
<body style="font-family: sans-serif; margin: 3em;"><h2>{title}</h2><p>{text}</p></body></html>"""


class _CallbackServer(ThreadingHTTPServer):
    """Accepts one redirect to /callback carrying the expected state; ignores everything else.

    Each connection is handled in its own thread, with a read timeout, so a connection that never
    sends a request (browsers open spare ones) can't hold up the real callback or the deadline.
    """
    daemon_threads = True

    def __init__(self, state):
        super().__init__(("127.0.0.1", 0), _CallbackHandler)
        self.expected_state = state
        self.result = None  # {"code": ...} or {"error": ..., "error_description": ...}
        self.done = threading.Event()
        self._lock = threading.Lock()

    def finish_with(self, result):
        """Record the first result; False if there already was one."""
        with self._lock:
            if self.result is not None:
                return False
            self.result = result
            self.done.set()
            return True

    @property
    def redirect_uri(self):
        return f"http://127.0.0.1:{self.server_address[1]}{CALLBACK_PATH}"


class _CallbackHandler(BaseHTTPRequestHandler):
    timeout = CONNECTION_TIMEOUT  # socket timeout for reading the request

    def log_message(self, *args):
        # the default logs each request line to stderr, which would show the code
        pass

    def _page(self, status, title, text):
        body = _PAGE.format(title=html.escape(title), text=html.escape(text)).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path != CALLBACK_PATH:
            return self._page(404, "Not found", "")
        if self.server.result is not None:
            return self._page(400, "Already done", "This sign-in has already finished. You can close this tab.")
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if not secrets.compare_digest(q.get("state", ""), self.server.expected_state):
            # not our request (or a stale tab): refuse it and keep waiting for the real one
            return self._page(400, "Sign-in not recognised",
                              "This doesn't match the sign-in started from your terminal. Close this tab and try again.")
        if "error" in q:
            result = {"error": q["error"], "error_description": q.get("error_description", "")}
            page = (400, "Sign-in failed", f"GenePattern refused the sign-in: {q.get('error_description') or q['error']}")
        elif not q.get("code"):
            result = {"error": "no_code", "error_description": "GenePattern sent no code"}
            page = (400, "Sign-in failed", "GenePattern sent no code.")
        else:
            result = {"code": q["code"]}
            page = (200, "Signed in to GenePattern", "You can close this tab and go back to the terminal.")
        if not self.server.finish_with(result):
            return self._page(400, "Already done", "This sign-in has already finished. You can close this tab.")
        self._page(*page)


def wait_for_callback(server, timeout):
    """Serve the listener until a matching redirect arrives or timeout seconds pass."""
    serving = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    serving.start()
    try:
        if not server.done.wait(timeout):
            raise LoginError(f"No sign-in within {int(timeout)} seconds. Run the command again.")
        return server.result
    finally:
        server.shutdown()


# ---- talking to GenePattern

def exchange_code(gp_url, code, verifier, redirect_uri, verify):
    try:
        r = requests.post(f"{gp_url}/rest/v1/oauth2/token", timeout=HTTP_TIMEOUT, verify=verify,
                          headers={"Accept": "application/json"},
                          data={"grant_type": "authorization_code", "code": code, "code_verifier": verifier,
                                "client_id": CLIENT_ID, "redirect_uri": redirect_uri})
    except requests.RequestException as e:
        raise LoginError(f"Could not reach GenePattern to finish the sign-in: {type(e).__name__}")
    if r.status_code != 200:
        raise LoginError(f"GenePattern refused the sign-in (HTTP {r.status_code}): {_error_text(r)}")
    try:
        token = r.json().get("access_token")
    except ValueError:
        token = None
    if not token:
        raise LoginError("GenePattern's answer had no access token.")
    return token


def check_token(gp_url, token, verify):
    """The user ID the token belongs to."""
    try:
        r = requests.get(f"{gp_url}/rest/v1/config/user", timeout=HTTP_TIMEOUT, verify=verify,
                         headers={"Accept": "application/json", "Authorization": f"Bearer {token}"})
        if r.status_code == 200:
            user = r.json().get("result")
            if user:
                return user
    except (requests.RequestException, ValueError):
        pass
    raise LoginError("GenePattern issued a token but didn't accept it. Try again.")


def _error_text(r):
    try:
        j = r.json()
        return str(j.get("error_description") or j.get("error") or "")[:200]
    except ValueError:
        return ""


# ---- the keychain

def canonical_server(gp_url):
    """scheme://host:port/path, lower-case scheme and host, the port always given, no trailing slash."""
    u = urlparse(gp_url)
    scheme = u.scheme.lower()
    port = u.port or {"https": 443, "http": 80}.get(scheme)
    return f"{scheme}://{(u.hostname or '').lower()}:{port}/{u.path.strip('/')}"


def default_keychain_name(gp_url):
    """genepattern-<host>-<digest>: the host name to read, and 12 hex digits of the SHA-256 of the
    whole canonical address (scheme, host, port, path), so different servers never share an entry
    (a start script reading one server's entry must not get another server's token)."""
    digest = hashlib.sha256(canonical_server(gp_url).encode("utf-8")).hexdigest()[:12]
    host = re.sub(r"[^a-z0-9.-]+", "-", (urlparse(gp_url).hostname or "server").lower())
    return f"genepattern-{host}-{digest}"


def store_token(service, account, token, keychain_file=None):
    """Store the token as a generic password (service, account). Returns where it went."""
    if sys.platform == "darwin" and shutil.which("security"):
        return _store_macos(service, account, token, keychain_file)
    if keychain_file:
        raise LoginError("--keychain-file works only on macOS.")
    try:
        import keyring
        keyring.set_password(service, account, token)
        if keyring.get_password(service, account) != token:
            raise LoginError("The keychain didn't keep the token.")
    except ImportError:
        raise LoginError("Storing the token needs the keyring package: pip install keyring")
    except LoginError:
        raise
    except Exception as e:  # keyring.errors.* (e.g. no backend available)
        raise LoginError(f"Could not store the token in the keychain: {type(e).__name__}: {e}")
    return "the system keychain"


def _store_macos(service, account, token, keychain_file):
    for what, value in (("keychain name", service), ("account", account), ("token", token)):
        if not _SAFE_FOR_SECURITY.match(value):
            raise LoginError(f"Unexpected characters in the {what}; not storing it.")
    target = f' "{keychain_file}"' if keychain_file else ""
    if keychain_file and '"' in keychain_file:
        raise LoginError("Unexpected characters in --keychain-file.")
    # `security -i` reads commands from stdin, so the token never appears in a process listing
    command = f'add-generic-password -U -a "{account}" -s "{service}" -w "{token}"{target}\n'
    out = subprocess.run(["security", "-i"], input=command, capture_output=True, text=True, timeout=60)
    check = subprocess.run(["security", "find-generic-password", "-a", account, "-s", service, "-w"]
                           + ([keychain_file] if keychain_file else []),
                           capture_output=True, text=True, timeout=60)
    if check.returncode != 0 or check.stdout.strip() != token:
        detail = (out.stderr or check.stderr).replace(token, "<token>").strip()[:200]
        raise LoginError(f"Could not store the token in the keychain. {detail}")
    return keychain_file or "the login keychain"


# ---- the command

def _open_browser(url):
    try:
        webbrowser.open(url)
    except Exception:
        pass


def login(gp_url, keychain_name, account, verify=True, timeout=300, open_browser=True, keychain_file=None,
          out=sys.stderr):
    """Run the whole sign-in. Returns the GenePattern user ID."""
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(32)
    server = _CallbackServer(state)
    try:
        url = authorize_url(gp_url, server.redirect_uri, state, challenge)
        print("Sign in to GenePattern in your browser.", file=out)
        print(f"If no browser window opens, open this address:\n\n    {url}\n", file=out, flush=True)
        if open_browser:
            # in its own thread: with a text-mode browser (lynx, w3m) open() doesn't return until
            # the browser exits, and the listener and the deadline must already be running by then
            threading.Thread(target=_open_browser, args=(url,), daemon=True).start()
        result = wait_for_callback(server, timeout)
    finally:
        server.server_close()
    if "error" in result:
        raise LoginError(f"GenePattern refused the sign-in: {result.get('error_description') or result['error']}")
    token = exchange_code(gp_url, result["code"], verifier, server.redirect_uri, verify)
    user = check_token(gp_url, token, verify)
    where = store_token(keychain_name, account, token, keychain_file)
    print(f"Signed in to GenePattern as {user}. The token is saved in {where} as {keychain_name} "
          f"(account {account}). It lasts one day; run this again when it expires.", file=out, flush=True)
    return user


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m genepattern_mcp.login",
                                description="Sign in to GenePattern in the browser and keep a token in the keychain.")
    p.add_argument("--genepattern", "-g", default=os.getenv("GENEPATTERN_URL"),
                   help="GenePattern server URL, including /gp (env GENEPATTERN_URL)")
    p.add_argument("--keychain-name", help="keychain entry (service) name; default genepattern-<server host name>-<code>, "
                        "where the code is derived from the whole server address")
    p.add_argument("--account", default=None, help="keychain account name; default your login name")
    p.add_argument("--ca-bundle", default=os.getenv("GENEPATTERN_CA_BUNDLE"),
                   help="CA certificate file for a server with an internal CA (env GENEPATTERN_CA_BUNDLE; "
                        "REQUESTS_CA_BUNDLE also works)")
    p.add_argument("--timeout", type=int, default=300, help="seconds to wait for the sign-in (default 300)")
    p.add_argument("--no-browser", action="store_true", help="don't open a browser; just print the address")
    p.add_argument("--keychain-file", help=argparse.SUPPRESS)  # macOS: a keychain other than the default (tests)
    a = p.parse_args(argv)
    if not a.genepattern:
        p.error("give the GenePattern server URL with --genepattern or GENEPATTERN_URL")
    gp_url = a.genepattern.rstrip("/")
    u = urlparse(gp_url)
    if u.scheme not in ("http", "https") or not u.hostname:
        p.error("the GenePattern URL must start with https:// (or http://) and include /gp")
    if u.scheme == "http" and u.hostname not in ("127.0.0.1", "localhost", "::1"):
        print("Warning: the server URL is http, not https; the token will cross the network unencrypted.",
              file=sys.stderr)
    try:
        login(gp_url, a.keychain_name or default_keychain_name(gp_url), a.account or getpass.getuser(),
              verify=a.ca_bundle or True, timeout=a.timeout, open_browser=not a.no_browser,
              keychain_file=a.keychain_file)
    except LoginError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
