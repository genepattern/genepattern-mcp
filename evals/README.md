# Skill evals

Checks of how Claude uses the genepattern tools, with the skill (`skills/genepattern`) and
without it, using `claude plugin eval`. The tools are mocked: no GenePattern server and no MCP
server are needed, and nothing is run anywhere.

```sh
evals/run.sh --runs 3              # every case, three runs each, with and without the skill
evals/run.sh --case cancel-asks-first --runs 1   # one case (--case takes one name or glob)
```

It prints each case's score with the skill, how many runs loaded the skill, and the score
without it. Reports and JSON results go to `cases/results/` (not committed). Each run is a
Claude Code session on your own account: a full run of every case once, both ways, costs about
a dollar.

- `.claude-plugin/plugin.json` and `.mcp.json` make this folder a test-only plugin that declares
  the `genepattern` server, so its tools can be mocked. It's never installed, and the server is
  never started. `run.sh` copies the skill in first (eval plugins can't contain links).
- `cases/<case>/prompt.md` is what the user asks; `mocks/genepattern/<tool>.md` is what each tool
  answers (`cases/mocks/` for all cases). Most are fixed answers; `run_module` is an `agent` mock with
  one answer for `check_only` and another for a real start; `graders/` checks the run: which tools were called and
  with what, and an LLM judge's reading of the reply. `skill-used` only records whether the skill
  was loaded and isn't counted in the scores.
- `cases/mocks/genepattern/_tools.json` is the server's tool list. After changing a tool, run
  `python evals/save_tools.py`; `tests/test_skill.py` fails until it matches.
- The mocked server sends no `instructions`, so the runs without the skill see only the tool
  descriptions; a real client also sees the server's instructions.
