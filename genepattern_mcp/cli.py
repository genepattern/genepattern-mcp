"""
The genepattern-mcp command:

    genepattern-mcp serve --genepattern https://gp.example.org/gp [--keychain-name NAME] [--ca-bundle FILE]
                          [--local-dir DIR ...] [--read-only] [--log-level LEVEL]
    genepattern-mcp login --genepattern https://gp.example.org/gp [--keychain-name NAME] [--ca-bundle FILE]
    genepattern-mcp folders {list,add,remove} [FOLDER ...]

`serve` runs the MCP server over stdio (stdout carries the protocol; logs go to stderr). It uses the
token in GENEPATTERN_KEY if set, else the one `login` stored in the keychain.
"""
import argparse
import logging
import os
import sys
from typing import List, Mapping, Optional

from pydantic import ValidationError

from . import __version__
from .settings import Settings

log = logging.getLogger("genepattern_mcp")

# libraries that log headers or whole messages at DEBUG: kept at WARNING whatever --log-level says
QUIET_LOGGERS = ("httpx", "httpcore", "mcp", "urllib3", "anyio")

USAGE = """usage: genepattern-mcp {serve,login,folders} [options]

  serve    run the MCP server (over stdio) for one GenePattern server
  login    sign in to GenePattern in the browser and keep a token in the keychain
  folders  list, add or remove the folders the assistant may upload files from (counts at once)

Run `genepattern-mcp <command> --help` for the options."""


def configure_logging(level: str):
    """Logs go to stderr. --log-level applies only to this server's logger: never tokens, request
    bodies or responses."""
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log.setLevel(getattr(logging, level))
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def serve_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="genepattern-mcp serve",
                                description="Run the GenePattern MCP server over stdio.")
    p.add_argument("--genepattern", "-g", help="GenePattern server URL, including /gp (env GENEPATTERN_URL)")
    p.add_argument("--keychain-name",
                   help="keychain entry holding the token, as given to `genepattern-mcp login` "
                        "(env GENEPATTERN_KEYCHAIN_NAME; default genepattern-<server host name>-<code>)")
    p.add_argument("--account", help="keychain account name (default: your login name)")
    p.add_argument("--ca-bundle",
                   help="CA certificate file for a server with an internal CA (env GENEPATTERN_CA_BUNDLE; "
                        "REQUESTS_CA_BUNDLE and SSL_CERT_FILE also work)")
    p.add_argument("--local-dir", action="append", metavar="DIR",
                   help="a folder on this computer whose files the assistant may upload to your GenePattern "
                        "Files tab (upload_local_file); repeat for more folders. Folders saved with "
                        "`genepattern-mcp folders add` count too, and can be added while the server runs "
                        f"(env GENEPATTERN_LOCAL_DIR, folders separated by '{os.pathsep}')")
    p.add_argument("--read-only", action="store_true",
                   help="offer only tools that change nothing on the server (env GENEPATTERN_READ_ONLY=true)")
    p.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                   help="this server's log level (env LOG_LEVEL; default WARNING). Logs go to stderr and "
                        "never include tokens, request bodies or results")
    return p


def _flag(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def settings_from(args: argparse.Namespace, env: Mapping[str, str]) -> Settings:
    """Settings from parsed `serve` options, falling back to the environment."""
    values = {
        "genepattern_url": args.genepattern or env.get("GENEPATTERN_URL"),
        "token": env.get("GENEPATTERN_KEY") or None,
        "keychain_name": args.keychain_name or env.get("GENEPATTERN_KEYCHAIN_NAME") or None,
        "ca_bundle": (args.ca_bundle or env.get("GENEPATTERN_CA_BUNDLE") or env.get("REQUESTS_CA_BUNDLE")
                      or env.get("SSL_CERT_FILE") or None),
        "read_only": args.read_only or _flag(env.get("GENEPATTERN_READ_ONLY")),
        "local_dirs": args.local_dir or [d for d in (env.get("GENEPATTERN_LOCAL_DIR") or "").split(os.pathsep)
                                         if d.strip()],
        "log_level": args.log_level or env.get("LOG_LEVEL") or "WARNING",
    }
    if args.account:
        values["keychain_account"] = args.account
    if not values["genepattern_url"]:
        raise SystemExit("genepattern-mcp serve: give the GenePattern server URL with --genepattern or "
                         "GENEPATTERN_URL, e.g. https://gp.example.org/gp")
    try:
        return Settings(**values)
    except ValidationError as e:
        problems = "; ".join(err["msg"].removeprefix("Value error, ") for err in e.errors())
        raise SystemExit(f"genepattern-mcp serve: {problems}")


def run_server(settings: Settings):
    """Run the server over stdio until the client disconnects."""
    configure_logging(settings.log_level)
    from .app import create_server
    from .auth import TokenAuth
    auth = TokenAuth(settings)
    if auth.uses_keychain:
        log.info("using the token in keychain entry %s", settings.keychain_entry)
    mcp = create_server(settings, auth=auth)
    mcp.run("stdio")


def serve(argv: List[str], env: Mapping[str, str] = os.environ):
    run_server(settings_from(serve_parser().parse_args(argv), env))


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE, file=sys.stderr if not argv else sys.stdout)
        return 2 if not argv else 0
    if argv[0] in ("-V", "--version"):
        print(f"genepattern-mcp {__version__}")
        return 0
    command, rest = argv[0], argv[1:]
    if command == "serve":
        serve(rest)
        return 0
    if command == "login":
        from .login import main as login_main
        return login_main(rest, prog="genepattern-mcp login")
    if command == "folders":
        from .folders import main as folders_main
        return folders_main(rest)
    print(f"genepattern-mcp: unknown command {command!r}\n\n{USAGE}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
