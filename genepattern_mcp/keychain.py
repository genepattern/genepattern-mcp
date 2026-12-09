"""
The system keychain, where the browser login stores the GenePattern token and the MCP server reads
it: a generic password named by a service (the keychain entry name) and an account.

On macOS it uses the `security` tool, the same tool a start script uses to read the token, so the
keychain never asks for permission. Writing gives the token on the tool's standard input, never on a
command line, where other processes could see it. Elsewhere it uses the optional `keyring` package.
"""
import hashlib
import re
import shutil
import subprocess
import sys
from urllib.parse import urlparse

# what may go into a `security -i` command line between double quotes without escaping
_SAFE_FOR_SECURITY = re.compile(r"^[A-Za-z0-9._@~+/=:-]+$")
_SECURITY_NOT_FOUND = 44  # `security find-generic-password` exit status when there's no such entry


class KeychainError(Exception):
    """A keychain failure, with a message for the user (never containing a token)."""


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


def _use_security():
    return sys.platform == "darwin" and shutil.which("security") is not None


def store_token(service, account, token, keychain_file=None):
    """Store the token as a generic password (service, account). Returns where it went."""
    if _use_security():
        return _store_macos(service, account, token, keychain_file)
    if keychain_file:
        raise KeychainError("--keychain-file works only on macOS.")
    try:
        import keyring
        keyring.set_password(service, account, token)
        if keyring.get_password(service, account) != token:
            raise KeychainError("The keychain didn't keep the token.")
    except ImportError:
        raise KeychainError("Storing the token needs the keyring package: pip install keyring")
    except KeychainError:
        raise
    except Exception as e:  # keyring.errors.* (e.g. no backend available)
        raise KeychainError(f"Could not store the token in the keychain: {type(e).__name__}: {e}")
    return "the system keychain"


def read_token(service, account, keychain_file=None):
    """The token stored as (service, account), or None if there's no such entry."""
    if _use_security():
        out = subprocess.run(["security", "find-generic-password", "-a", account, "-s", service, "-w"]
                             + ([keychain_file] if keychain_file else []),
                             capture_output=True, text=True, timeout=60)
        if out.returncode == 0:
            return out.stdout.strip() or None
        if out.returncode == _SECURITY_NOT_FOUND:
            return None
        raise KeychainError(f"Could not read the keychain entry {service}: {out.stderr.strip()[:200]}")
    try:
        import keyring
    except ImportError:
        raise KeychainError("Reading the token from the keychain needs the keyring package: pip install keyring")
    try:
        return keyring.get_password(service, account)
    except Exception as e:
        raise KeychainError(f"Could not read the keychain entry {service}: {type(e).__name__}: {e}")


def _store_macos(service, account, token, keychain_file):
    for what, value in (("keychain name", service), ("account", account), ("token", token)):
        if not _SAFE_FOR_SECURITY.match(value):
            raise KeychainError(f"Unexpected characters in the {what}; not storing it.")
    target = f' "{keychain_file}"' if keychain_file else ""
    if keychain_file and '"' in keychain_file:
        raise KeychainError("Unexpected characters in --keychain-file.")
    # `security -i` reads commands from stdin, so the token never appears in a process listing
    command = f'add-generic-password -U -a "{account}" -s "{service}" -w "{token}"{target}\n'
    out = subprocess.run(["security", "-i"], input=command, capture_output=True, text=True, timeout=60)
    check = subprocess.run(["security", "find-generic-password", "-a", account, "-s", service, "-w"]
                           + ([keychain_file] if keychain_file else []),
                           capture_output=True, text=True, timeout=60)
    if check.returncode != 0 or check.stdout.strip() != token:
        detail = (out.stderr or check.stderr).replace(token, "<token>").strip()[:200]
        raise KeychainError(f"Could not store the token in the keychain. {detail}")
    return keychain_file or "the login keychain"
