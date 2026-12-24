"""An eval whose results are written down in app/model.json, for the tests of the noise rule and the comment.

That file stands for what is tested, so it does not lie beside this one. It holds "fail" (cases that fail in every run),
"flaky" (cases that fail when the seed is odd), "score", "failed_cost" (what a failed case costs, 0.001 when it is not
there), "weak" ([10, 6]: the first ten cases, and each of them fails in one of six runs) and "no_answer" (cases that
--cases writes down as an error). evals/names.json holds the case names. No network.
FIXTURE_FAIL, a JSON list of case names, makes more cases fail: a re-run of one commit can then give another result, as
a flaky model does. FIXTURE_BAD_SEED names the seed of one very bad run, in which only the first nine cases can pass.
FIXTURE_CRASH, or "crash" in the file, ends every run before it writes anything. A JSON list of seeds ends those only.
--plain prints a score line instead of writing a DeepEval test run, and --cases writes results.jsonl, one line a case.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", required=True)
    parser.add_argument("--out", default=".deepeval/.latest_run_full.json")
    parser.add_argument("--plain", action="store_true")
    parser.add_argument("--cases", action="store_true")
    parser.add_argument("--other", action="store_true", help="changes nothing but the command")
    args = parser.parse_args()
    model = json.loads((HERE.parent/"app"/"model.json").read_text(encoding="utf-8"))
    crash = model.get("crash") or json.loads(os.environ.get("FIXTURE_CRASH", "0"))
    if crash and (not isinstance(crash, list) or int(args.seed) in crash):
        sys.exit("the eval crashed")
    if args.plain:
        # A little noise that depends on the seed only: 0.000, 0.002 or 0.004.
        print(f"tallylock: score={model['score'] + int(args.seed) % 3 * 0.002:.3f}")
        return 0
    names = json.loads((HERE/"names.json").read_text(encoding="utf-8"))
    failing = {*model["fail"], *json.loads(os.environ.get("FIXTURE_FAIL", "[]"))}
    if int(args.seed) % 2:
        failing |= set(model["flaky"])
    many, step = model.get("weak", (0, 1))
    failing |= {name for place, name in enumerate(names[:many]) if (int(args.seed) + place) % step == 0}
    if args.seed == os.environ.get("FIXTURE_BAD_SEED"):
        failing |= set(names[9:])
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    run = f"{commit[:12]} seed {args.seed} run {os.environ.get('GITHUB_RUN_ID')}.{os.environ.get('GITHUB_RUN_ATTEMPT')}"
    if args.cases:
        lost = model.get("no_answer", [])
        lines = [json.dumps({"case": name, "run": run, **(
            {"error": "timed out"} if name in lost else {"pass": name not in failing})}) for name in names]
        Path("results.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 0
    rows = []
    for order, name in enumerate(names):
        ok = name not in failing
        rows.append({
            "name": name, "input": f"case {order}", "actualOutput": "yes" if ok else "no", "expectedOutput": "yes",
            "tokenCost": 0.001 if ok else model.get("failed_cost", 0.001), "flaky": False, "success": ok,
            "order": order, "runDuration": 0.0, "evaluationCost": 0.0,
            "metricsData": [{"name": "Exact Match", "threshold": 1.0, "success": ok, "score": 1.0 if ok else 0.0,
                             "strictMode": False, "flaky": False, "evaluationCost": 0.0}]})
    passed = sum(row["success"] for row in rows)
    print(f"{passed} of {len(names)} cases passed (seed {args.seed}).")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "testCases": rows, "conversationalTestCases": [], "metricsScores": [], "identifier": f"fixture {run}",
        "testPassed": passed, "testFailed": len(names) - passed, "runDuration": 0.0, "evaluationCost": 0.0}),
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
