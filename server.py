#!/usr/bin/env python3
"""
Start scripts written for genepattern-mcp 1.x run `python server.py --transport stdio --genepattern URL
...`. This wrapper keeps them working for one release; new setups use `genepattern-mcp serve` (see
README). It reads the 1.x options, refuses the ones 2.0 no longer supports, and starts the server.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from genepattern_mcp.cli import run_server, serve_parser, settings_from  # noqa: E402


def _true(value):
    return str(value).lower() in ("true", "1", "yes")


def main(argv=None):
    p = argparse.ArgumentParser(description="genepattern-mcp 1.x-compatible start (use `genepattern-mcp serve`)")
    p.add_argument("--genepattern", "-g")
    p.add_argument("--key", "-k", help="a token (better: GENEPATTERN_KEY or the keychain; a command line is "
                                       "visible to other processes)")
    p.add_argument("--auth-handler", "-a")
    p.add_argument("--transport", "-t", default=os.getenv("FASTMCP_TRANSPORT", "stdio"))
    p.add_argument("--port", "-p")
    p.add_argument("--host", "-H")
    p.add_argument("--local-files", "-l")
    p.add_argument("--read-only", "-r", default=os.getenv("READ_ONLY", "False"))
    p.add_argument("--install-module", default=os.getenv("INSTALL_MODULE_ENABLED", "False"))
    p.add_argument("--log-level")
    p.add_argument("--keychain-name")
    p.add_argument("--ca-bundle")
    a = p.parse_args(argv)

    if a.transport != "stdio":
        p.error(f"genepattern-mcp 2.0 runs over stdio only (got --transport {a.transport}). "
                "For the HTTP server, use the 1.x branch.")
    handler = a.auth_handler or os.getenv("AUTH_HANDLER")
    if handler and not handler.endswith("EnvAuthHandler"):
        p.error(f"--auth-handler {handler} isn't available in 2.0; use the 1.x branch.")
    if _true(a.install_module):
        p.error("install_module isn't in 2.0 yet (it returns in 2.3 with --admin-tools); use the 1.x branch.")
    if a.local_files and _true(a.local_files):
        print("Note: 2.0 has no local file tools; --local-files is ignored.", file=sys.stderr)

    env = dict(os.environ)
    if a.key:
        env["GENEPATTERN_KEY"] = a.key
    serve_args = []
    for opt, value in (("--genepattern", a.genepattern), ("--keychain-name", a.keychain_name),
                       ("--ca-bundle", a.ca_bundle), ("--log-level", a.log_level)):
        if value:
            serve_args += [opt, value]
    if _true(a.read_only):
        serve_args.append("--read-only")
    run_server(settings_from(serve_parser().parse_args(serve_args), env))


if __name__ == "__main__":
    main()
