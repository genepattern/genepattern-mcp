#!/bin/sh
# Runs the skill's eval cases twice with `claude plugin eval`: with the skill, and without it (the
# Skill tool disallowed), both against mocked genepattern tools. No GenePattern server and no MCP
# server are started. (The "without" run warns that the skill-used grader cannot pass: expected.)
# Extra arguments go to both runs, e.g.  evals/run.sh --case run-asks-first --runs 1
set -eu
here=$(cd "$(dirname "$0")" && pwd)
rm -rf "$here/skills"
mkdir -p "$here/skills"
cp -R "$here/../skills/genepattern" "$here/skills/"     # a copy: eval plugins can't contain links
out="$here/cases/results/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out"
status=0
claude plugin eval "$here" --ablation none --no-publish --trust-plugin \
    --json "$out/with-skill.json" --report "$out/with-skill.html" "$@" || status=$?
claude plugin eval "$here" --ablation none --no-publish --trust-plugin --disallow-tools Skill \
    --json "$out/without-skill.json" --report "$out/without-skill.html" "$@" || status=$?
python3 "$here/summary.py" "$out/with-skill.json" "$out/without-skill.json"
exit $status
