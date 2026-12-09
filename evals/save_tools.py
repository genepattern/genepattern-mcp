"""Writes the server's tool list to cases/mocks/genepattern/_tools.json, for the mocked tools.
Run it after changing a tool:  python evals/save_tools.py"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from genepattern_mcp.app import create_server  # noqa: E402
from genepattern_mcp.settings import Settings  # noqa: E402

server = create_server(Settings(genepattern_url="https://gp.example.org/gp", token="t"))
tools = [t.model_dump(mode="json", exclude_none=True, by_alias=True) for t in asyncio.run(server.list_tools())]
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases", "mocks", "genepattern", "_tools.json")
with open(path, "w", encoding="utf-8") as f:
    f.write(json.dumps({"tools": tools}, indent=1) + "\n")
print(f"wrote {len(tools)} tools to {path}")
