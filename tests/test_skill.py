"""
The GenePattern skill (skills/genepattern) stays in step with the tools: its frontmatter is valid,
its links work, it mentions every tool, and every tool, argument or result field it names in
backticks exists. A renamed tool or field fails here instead of misleading the assistant.
"""
import asyncio
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from genepattern_mcp.app import create_server  # noqa: E402
from genepattern_mcp.settings import Settings  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "genepattern")

# job options the skill names: GenePattern's own names, not part of the tools' schemas
NOT_FIELDS = {"job.memory", "job.cpuCount", "job.queue", "job.walltime"}
# lowercase words in backticks that are neither tools nor fields: GCT's "na" description, and the
# job:<id>/<file> notation for an earlier job's output
LITERALS = {"na", "job"}


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return None
    fields = {}
    for line in m.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def squeeze(value):
    """The value with every run of whitespace in its strings made one space."""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, dict):
        return {k: squeeze(v) for k, v in value.items()}
    if isinstance(value, list):
        return [squeeze(v) for v in value]
    return value


def schema_names(schema, out):
    """Every property name in a JSON schema, nested ones and $defs included."""
    if isinstance(schema, dict):
        out.update((schema.get("properties") or {}).keys())
        for v in schema.values():
            schema_names(v, out)
    elif isinstance(schema, list):
        for v in schema:
            schema_names(v, out)
    return out


class SkillTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(SKILL, "SKILL.md"), encoding="utf-8") as f:
            cls.text = f.read()
        server = create_server(Settings(genepattern_url="https://gp.example.org/gp", token="t",
                                        local_dirs=[ROOT]))    # with --local-dir: every tool
        tools = asyncio.run(server.list_tools())
        cls.tools = {t.name for t in tools}
        cls.fields = set()
        for t in tools:
            schema_names(t.inputSchema, cls.fields)
            schema_names(t.outputSchema, cls.fields)

    def test_frontmatter(self):
        fm = frontmatter(self.text)
        self.assertIsNotNone(fm, "SKILL.md must start with --- frontmatter ---")
        self.assertEqual(fm.get("name"), "genepattern")
        self.assertRegex(fm["name"], r"^[a-z0-9-]{1,64}$")
        self.assertTrue(0 < len(fm.get("description", "")) <= 1024, len(fm.get("description", "")))
        self.assertNotRegex(fm["description"], r"[<>]")

    def test_mentions_every_tool(self):
        for name in sorted(self.tools):
            self.assertIn(f"`{name}`", self.text, f"SKILL.md doesn't mention the {name} tool")

    def test_names_in_backticks_exist(self):
        texts = [self.text]
        refs = os.path.join(SKILL, "references")
        for name in sorted(os.listdir(refs)):
            with open(os.path.join(refs, name), encoding="utf-8") as f:
                texts.append(f.read())
        for text in texts:
            for word in re.findall(r"`([a-z]+(?:_[a-z]+)*)(?=[`:])", text):
                self.assertTrue(word in self.tools or word in self.fields or word in LITERALS,
                                f"`{word}` is neither a tool, an argument nor a result field")
            for word in re.findall(r"`(job\.[A-Za-z]+)`", text):
                self.assertIn(word, NOT_FIELDS, f"unknown job option {word}")

    def test_eval_mocks_list_the_current_tools(self):
        """The evals' saved tool list (evals/cases/mocks/genepattern/_tools.json) matches the server's."""
        import json
        with open(os.path.join(ROOT, "evals", "cases", "mocks", "genepattern", "_tools.json"), encoding="utf-8") as f:
            saved = {t["name"]: t for t in json.load(f)["tools"]}
        server = create_server(Settings(genepattern_url="https://gp.example.org/gp", token="t"))
        current = {t.name: t.model_dump(mode="json", exclude_none=True, by_alias=True)
                   for t in asyncio.run(server.list_tools())}
        # whitespace only: Python 3.13 and later remove docstrings' indentation, earlier versions don't
        self.assertEqual(squeeze(saved), squeeze(current), "regenerate _tools.json (see evals/README.md)")

    def test_versions_agree(self):
        """The package, the plugin and its marketplace entry carry the same version."""
        import json
        import tomllib
        from genepattern_mcp import __version__
        with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
            package = tomllib.load(f)["project"]["version"]
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            plugin = json.load(f)["version"]
        with open(os.path.join(ROOT, ".claude-plugin", "marketplace.json"), encoding="utf-8") as f:
            listed = [p["version"] for p in json.load(f)["plugins"] if p["name"] == "genepattern"]
        self.assertEqual({package, __version__, plugin, *listed}, {package})

    def test_links_to_references_exist(self):
        for path in re.findall(r"\]\((references/[^)]+)\)", self.text):
            self.assertTrue(os.path.isfile(os.path.join(SKILL, path)), path)
        linked = set(re.findall(r"\]\(references/([^)]+)\)", self.text))
        self.assertEqual(linked, set(os.listdir(os.path.join(SKILL, "references"))),
                         "every reference file should be linked from SKILL.md")


if __name__ == "__main__":
    unittest.main()
