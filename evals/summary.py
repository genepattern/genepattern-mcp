"""Prints each case's score with and without the skill, from two `claude plugin eval --json` files.
The skill-used grader only records whether the skill was loaded; it's left out of the scores."""
import json
import sys

MARKER = "skill-used"


def score(run):
    graders = [g for g in run.get("graders", []) if g.get("scored") and g["name"] != MARKER]
    total = sum(g.get("weight", 1) for g in graders)
    return sum(g.get("weight", 1) for g in graders if g["passed"]) / total if total else 0.0


def cases(path):
    with open(path) as f:
        data = json.load(f)
    out = {}
    for case in data["cases"]:
        runs = case["arms"]["with"]
        failed = sorted({g["name"] for r in runs for g in r.get("graders", [])
                         if g.get("scored") and not g["passed"] and g["name"] != MARKER})
        errors = sorted({r["error"] for r in runs if r.get("error")})
        used = sum(any(g["name"] == MARKER and g["passed"] for g in r.get("graders", [])) for r in runs)
        out[case["name"]] = (sum(score(r) for r in runs) / len(runs) if runs else 0.0, failed + errors,
                             sum(r.get("costUsd") or 0 for r in runs), f"{used}/{len(runs)}")
    return out


with_skill, without = cases(sys.argv[1]), cases(sys.argv[2])
cost = 0.0
print(f"{'case':34} {'with':>5} {'loaded':>7} {'without':>8}   graders failed with the skill")
for name, (w, failed, c1, used) in with_skill.items():
    wo, _, c2, _ = without.get(name, (float("nan"), [], 0, ""))
    cost += c1 + c2
    print(f"{name:34} {w:5.2f} {used:>7} {wo:8.2f}   {', '.join(failed) or '-'}")
print("loaded: runs with the skill available that loaded it")
print(f"agent cost: ${cost:.2f} (the graders' judge cost not included)")
