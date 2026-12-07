#!/usr/bin/env python3

import argparse
import logging
import os
import sys

#############################################################################
# This script sets up a GenePattern MCP server.
# It allows users to interact with GenePattern modules, jobs and files.
#
# To run the server, you can use the following command:
# > python server.py --genepattern https://YOUR.GENEPATTERN.SERVER/gp \
#         --key YOUR_API_KEY --transport streamable-http --port 3000
#
# To explore the available tools, you can use:
# > mcp dev server.py
#############################################################################

# Handle any command line arguments and/or environment variables
parser = argparse.ArgumentParser(description="Configure GenePattern MCP Server",
                                 formatter_class=argparse.RawTextHelpFormatter)
parser.add_argument('--genepattern', '-g',
    type=str, default=os.getenv('GENEPATTERN_URL'),
    help=(
        "The URL of the GenePattern server, including /gp. Required.\n"
        "Env Variable: GENEPATTERN_URL"
    )
)

parser.add_argument('--key', '-k',
    type=str, default=os.getenv('GENEPATTERN_KEY'), # Default is None if not set
    help=(
        "Your GenePattern API key.\n"
        "Env Variable: GENEPATTERN_KEY\n"
        "Default: None"
    )
)
parser.add_argument('--auth-handler', '-a',
    type=str, default=os.getenv('AUTH_HANDLER', 'genepattern_mcp._shared.EnvAuthHandler'),
    help=(
        "The full Python path to the AuthHandler class to use for API key management.\n"
        "Example: genepattern_mcp.custom.DatabaseAuthHandler\n"
        "Env Variable: AUTH_HANDLER\n"
        "Default: genepattern_mcp.EnvAuthHandler"
    )
)
parser.add_argument('--transport', '-t',
    type=str, default=os.getenv('FASTMCP_TRANSPORT', 'streamable-http'),
    help=(
        "Transport protocol to use (streamable-http, stdio or sse) \n"
        "Env Variable: FASTMCP_TRANSPORT\n"
        "Default: streamable-http"
    )
)
parser.add_argument('--port', '-p',
    type=int, default=os.getenv('FASTMCP_PORT', 3000),
    help=(
        "The port on which to run the MCP server.\n"
        "Env Variable: FASTMCP_PORT\n"
        "Default: 3000"
    )
)
parser.add_argument('--host', '-H',
    type=str, default=os.getenv('FASTMCP_HOST', "0.0.0.0"),
    help=(
        "The host on which to run the MCP server.\n"
        "Env Variable: FASTMCP_HOST\n"
        "Default: 0.0.0.0"
    )
)
parser.add_argument('--local-files', '-l',
    type=str, default=os.getenv('LOCAL_FILES_ENABLED', 'True'),
    choices=['True', 'true', 'False', 'false'],
    help=(
        "Enable or disable local file operations (upload/download).\n"
        "When False, the following tools are disabled:\n"
        "  - upload_whole_file\n"
        "  - download_job_results\n"
        "  - upload_file\n"
        "  - upload_job_input_from_body\n"
        "  - upload_job_input_from_form\n"
        "  - upload_job_output\n"
        "Env Variable: LOCAL_FILES_ENABLED\n"
        "Default: True"
    )
)
parser.add_argument('--read-only', '-r',
    type=str, default=os.getenv('READ_ONLY', 'False'),
    choices=['True', 'true', 'False', 'false'],
    help=(
        "Offer only tools that don't change anything on the GenePattern server\n"
        "(no job submission, uploads, deletes, sharing changes or cancels).\n"
        "Env Variable: READ_ONLY\n"
        "Default: False"
    )
)
parser.add_argument('--install-module',
    type=str, default=os.getenv('INSTALL_MODULE_ENABLED', 'False'),
    choices=['True', 'true', 'False', 'false'],
    help=(
        "Offer the install_module tool, which uploads a module zip from this computer's disk\n"
        "and needs a GenePattern admin account. Use only with --transport stdio, run by the admin.\n"
        "Env Variable: INSTALL_MODULE_ENABLED\n"
        "Default: False"
    )
)
parser.add_argument('--log-level',
    type=str, default=os.getenv('LOG_LEVEL', 'WARNING'),
    choices=['DEBUG', 'INFO', 'WARNING', 'ERROR'],
    help=(
        "Log level. Logs go to stderr and never include tokens, request bodies or responses.\n"
        "Env Variable: LOG_LEVEL\n"
        "Default: WARNING"
    )
)
args, unknown = parser.parse_known_args()
if not args.genepattern:
    parser.error("give the GenePattern server URL with --genepattern or GENEPATTERN_URL, "
                 "e.g. https://YOUR.GENEPATTERN.SERVER/gp")
args.genepattern = args.genepattern.rstrip("/")

# Logs go to stderr: in stdio mode, stdout carries the MCP protocol.
# --log-level applies only to this server's own logger. Libraries stay at WARNING: at DEBUG the MCP SDK
# (e.g. its SSE transport) logs whole messages, which would put tool results and uploads in the log.
logging.basicConfig(stream=sys.stderr, level=max(logging.WARNING, getattr(logging, args.log_level)),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("genepattern_mcp").setLevel(getattr(logging, args.log_level))

# Set environment variables
os.environ["GENEPATTERN_URL"] = str(args.genepattern)
if args.key: os.environ["GENEPATTERN_KEY"] = str(args.key)
os.environ["FASTMCP_PORT"] = str(args.port)
os.environ["LOCAL_FILES_ENABLED"] = str(args.local_files)
os.environ["READ_ONLY"] = str(args.read_only)
os.environ["INSTALL_MODULE_ENABLED"] = str(args.install_module)
if args.install_module.lower() == "true" and args.transport != "stdio":
    print("Warning: --install-module with a network transport lets callers with an admin token install "
          "any zip file on this server's disk. Use it only with --transport stdio.", file=sys.stderr)

# Import the MCP server and set AuthHandler
from genepattern_mcp._shared import mcp
try: mcp.set_auth_handler(args.auth_handler)
except (ImportError, TypeError) as e:
    print(f"Error: Could not set authentication handler. {e}", file=sys.stderr)
    sys.exit(1)

# Import all tools (imported here because they depend on the mcp instance)
from genepattern_mcp.data import *
from genepattern_mcp.disk import *
from genepattern_mcp.jobs import *
from genepattern_mcp.config import *
from genepattern_mcp.tags import *
from genepattern_mcp.tasks import *
from genepattern_mcp.uploads import *
from genepattern_mcp.usage import *

if __name__ == "__main__":
    # Set the port and run the server
    mcp.settings.port = args.port
    mcp.settings.host = args.host
    mcp.run(transport=args.transport)
