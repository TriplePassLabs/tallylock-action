"""Static checks of the action files (part of T-1).

- every input default in the four action files equals the table in the script;
- a policy option has the same default on the check, attach and comment;
- each step reads inputs only through env: TL_<NAME>: ${{ inputs.<name> }}, and the token only where needed;
- no ${{ }} expression inside any run: script of the action files or the workflows;
- every remote uses: is pinned to a full 40-hex commit with a version comment;
- the check's outputs equal the outputs the script sets, and the tables of docs/INPUTS.md list the same inputs
  and outputs with the same defaults;
- the README can be read in some minutes, and keeps every heading that another place links to;
- the documents pin every action to one full commit, and each job of the README's workflow has the permissions
  and the conditions the design needs;
- the CI runs each part of the two long tests, once;
- on a release tag of the action, the requirements files hold final versions of TallyLock only. A beta is fine on a
  branch and on a tag such as v2.0.0-beta.1. Try a tag before you push it:
  GITHUB_REF_TYPE=tag GITHUB_REF_NAME=v2.0.0 python3 test/static_check.py
Usage: python3 test/static_check.py
"""
import importlib.util
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT/"test"))
import harness  # noqa: E402

spec = importlib.util.spec_from_file_location("tallylock_action", ROOT/"scripts"/"tallylock_action.py")
action = importlib.util.module_from_spec(spec)
spec.loader.exec_module(action)

failures = []


def check(ok, message):
    print(("PASS " if ok else "FAIL ") + message)
    if not ok:
        failures.append(message)


TABLES = {"action.yml": action.CHECK_INPUTS, "store/action.yml": action.STORE_INPUTS,
          "attach/action.yml": action.ATTACH_INPUTS, "comment/action.yml": action.COMMENT_INPUTS}
TOKEN_STEPS = {"check": {"baseline", "restore", "look"}, "store": {"merge"}, "attach": {"recheck", "sign", "release"},
               "comment": {"resolve", "post"}}
check({(kind, phase) for kind, phases in TOKEN_STEPS.items() for phase in phases} == action.TOKEN_PHASES,
      "the steps with the token are the phases that may use it")
shared = {key: {table[key] for table in TABLES.values() if key in table} for key in {
    *action.POLICY_INPUTS, "ledger-branch", "name", "dataset", "lock", "tallylock-version"}}
check(all(len(values) == 1 for values in shared.values()),
      "an option that the check shares with attach, store or comment has one default")
check(all(set(action.POLICY_INPUTS) <= set(TABLES[name]) for name in (
    "action.yml", "attach/action.yml", "comment/action.yml")), "check, attach and comment take every policy option")
for name, table in TABLES.items():
    inputs, steps = harness.parse_action(ROOT/name)
    check({key: value for key, value in inputs.items() if key != "token"} == table and inputs.get("token", 1) is None,
          f"{name}: input defaults equal the script's table and token defaults to github.token")
    for step in steps:
        for key, input_name in step["env"]:
            check(key == "TL_" + input_name.upper().replace("-", "_"), f"{name}: {key} reads inputs.{input_name}")
        uses_token = any(input_name == "token" for _, input_name in step["env"])
        if "phase" in step:
            allowed = step["phase"] in TOKEN_STEPS[step["kind"]]
            check(uses_token == allowed, f"{name}: step {step['phase']} {'has' if uses_token else 'lacks'} the token")
    pre = next(step for step in steps if step.get("phase") == "pre")
    check({input_name for _, input_name in pre["env"]} == set(table), f"{name}: the pre step reads every input")

for path in [*(ROOT/name for name in TABLES), *sorted((ROOT/".github"/"workflows").glob("*.yml"))]:
    text = path.read_text()
    blocks, inside, indent = [], False, 0
    for line in text.splitlines():
        stripped = line.lstrip()
        if inside:
            if stripped and len(line) - len(stripped) <= indent:
                inside = False
            else:
                blocks.append(line)
                continue
        match = re.match(r"^(\s*)(?:- )?run: ?(.*)$", line)
        if match:
            indent = len(match.group(1))
            inside = match.group(2).strip() in ("|", ">", "|-", ">-")
            if not inside:
                blocks.append(match.group(2))
    rel = path.relative_to(ROOT)
    check(not any("${{" in line for line in blocks), f"{rel}: no expression inside run: scripts")
    for match in re.finditer(r"uses: ([^\s@]+)@(\S+)(.*)", text):
        target, ref, rest = match.groups()
        check(bool(re.fullmatch(r"[0-9a-f]{40}", ref)) and bool(re.match(r"\s*# v\d+\.\d+\.\d+$", rest)),
              f"{rel}: {target} pinned by commit with a version comment")

_, check_steps = harness.parse_action(ROOT/"action.yml")
ledger_upload = [step for step in check_steps if "ledger-artifact" in step["with"].get("name", "")]
check(len(ledger_upload) == 1 and ledger_upload[0]["with"].get("retention-days") == "1",
      "action.yml: the ledger artifact is kept for 1 day")

outputs = re.findall(r"^  ([a-z-]+):\n    description: .*\n    value: \$\{\{ steps\.final\.outputs\.([a-z-]+) \}\}",
                     (ROOT/"action.yml").read_text(), re.M)
source = (ROOT/"scripts"/"tallylock_action.py").read_text()
body = source[source.index("def check_outputs"):source.index("# Store (6.2).")]
set_keys = re.findall(r'"([a-z-]+)": ', body[body.index("values = {"):body.index("set_outputs(values)")])
check([name for name, _ in outputs] == set_keys and all(a == b for a, b in outputs),
      "action.yml outputs equal the outputs the check sets")

readme = ROOT/"README.md"
if readme.exists():
    text, tables = readme.read_text(), (ROOT/"docs"/"INPUTS.md").read_text()
    for name, table in TABLES.items():
        heading = {"action.yml": "## Inputs of the check", "store/action.yml": "## Inputs of store",
                   "attach/action.yml": "## Inputs of attach", "comment/action.yml": "## Inputs of comment"}[name]
        section = tables[tables.index(heading):] if heading in tables else ""
        section = section[:section.index("\n#", 1)] if "\n#" in section[1:] else section
        rows = dict(re.findall(r"^\| `([a-z-]+)` \| (?:`([^`]*)`|\(empty\)|`\$\{\{ github\.token \}\}`) \|", section,
                               re.M))
        expected = {**table, "token": ""}
        check(set(rows) == set(expected) and all(rows[key] == value for key, value in table.items()),
              f"docs/INPUTS.md: {heading[3:]} lists every input with its default")
    section = tables[tables.index("## Outputs of the check"):] if "## Outputs of the check" in tables else ""
    listed = re.findall(r"^\| `([a-z-]+)` \|", section[:section.index("\n#", 1)] if section else "", re.M)
    check(listed == [name for name, _ in outputs], "docs/INPUTS.md: the outputs table lists every output in order")
    blocks, pages = re.findall(r"```yaml\n(.*?)```", text, re.S), {
        str(path.relative_to(ROOT)): path.read_text() for path in sorted([*ROOT.glob("*.md"), *ROOT.glob("docs/*.md")])}
    pinned = ("README.md", "EVAL_TOOLS.md", "SIGNED_LABELS.md", "docs/RELEASES.md")
    shown = "".join(pages[name] for name in pinned)
    pins = set(re.findall(r"uses: TriplePassLabs/tallylock-action(?:/[a-z]+)?@(\S+ # \S+)", shown))
    check(len(pins) == 1 and bool(re.fullmatch(r"[0-9a-f]{40} # v2\.\d+\.\d+", min(pins))),
          f"the documents name one full commit of this action and its version ({pins})")
    check({name for name, page in pages.items() if "uses: TriplePassLabs/tallylock-action" in page} == {*pinned},
          "the documents with a pin of this action are those that the release of a version brings up to date")
    check(f"The eval runs {action.CHECK_INPUTS['repeat']} times for each push" in text,
          "README: the runs that it says you pay for are the default")
    files = {name: (ROOT/name).read_text() for name in TABLES}
    most = re.search(r"repeat must be a whole number from 1 to (\d+)\.", source).group(1)
    check(all(f"Runs per check, 1 to {most}, and at least 3" in where for where in (tables, files["action.yml"])),
          f"docs/INPUTS.md and action.yml say that repeat takes up to {most} runs, as the script does")
    said = "The share of your cases that may break outright without this check usually noticing."
    check(all(page.count(said) == ("min-detectable:" in page or page == tables) for page in (tables, *files.values())),
          "docs/INPUTS.md and the action files say the same about min-detectable")
    heads = {name: {re.sub(r"[^\w\- ]", "", head.lower()).strip().replace(" ", "-") for head in re.findall(
        r"^#+ (.+)$", re.sub(r"```.*?```", "", page, flags=re.S), re.M)} for name, page in pages.items()}
    lost = []
    for name, link in [(name, link) for name, page in pages.items() for link in re.findall(r"\]\(([^)]+)\)", page)]:
        # From another repository, from a comment or from the site: v2 points to these files too.
        far = re.match(r"https://github\.com/TriplePassLabs/tallylock-action(?:/blob/v2/|(?=#))(.*)", link)
        path, _, place = (far.group(1) if far else link).partition("#")
        if far or "://" not in link:
            target = (path or "README.md") if far else os.path.normpath(
                os.path.join(os.path.dirname(name), path)) if path else name
            if not (ROOT/target).exists() or place and place not in heads.get(target, ()):
                lost.append((name, link))
    check(not lost, f"every link inside this repository's documents has a target ({lost})")
    ours = [link.partition("#") for link in re.findall(r'\{OUR_PAGES\}([^"]+)"', source)]
    check(len(ours) > 1 and all(path in pages and (not place or place in heads[path]) for path, _, place in ours),
          f"every page that a comment links to is there ({ours})")
    # Five minutes of reading. These headings are linked from TallyLock's documents, or named in an older version's
    # files or messages, so they stay.
    words = len(text.split())
    check(words <= 3000, f"README: 3,000 words at most ({words})")
    promised = {"an-eval-that-prints-one-number", "baseline-branch", "check-a-release", "check-every-pull-request",
                "forks", "inputs-and-outputs", "limits", "merge-queue", "repository-settings", "required-checks",
                "security", "supply-chain", "what-changed-from-v1", "what-the-comment-says", "when-your-cases-change"}
    check(not promised - heads["README.md"], f"README: every heading that another place links to is there "
                                             f"({promised - heads['README.md']})")
    # People paste the sh blocks into a terminal. zsh, the shell of a Mac, takes no comment there: the words behind the
    # "#" go to the command. Outside quotes it reads [ ] and ? as a pattern for file names and a leading = as a path,
    # and outside single quotes ! as an earlier command and $name[ as a part of name.
    def pasted_badly(block):
        plain = re.sub(r"'[^']*'", "''", block)
        quoted = [part for part in re.findall(r'"[^"]*"', plain) if re.search(r"!|\$\w+\[", part)]
        return quoted + re.findall(r"^.*(?:(?:^|\s)[#=]|[][?!]).*$", re.sub(r'"[^"]*"', '""', plain), re.M)
    fences = [(name, kind, block) for name, page in pages.items() for kind, block in re.findall(
        r"^ *```(\S*)\n(.*?)^ *```$", page, re.S | re.M)]
    check({kind for _, kind, _ in fences} == {"sh", "yaml"}, "every block in the documents says that it is sh or yaml")
    bad = [(name, line) for name, kind, block in fences if kind == "sh" for line in pasted_badly(block)]
    check(not bad, f"every sh block can be pasted into zsh ({bad})")
    # Its reader holds a phone and did not install this. Everything after the first screens stands in a fold.
    page = pages["COMMENT.md"]
    words = len(page.partition("<details>")[0].split())
    check(words < 500 and page.count("<details><summary>") == page.count("\n</details>\n") == page.count("<details>"),
          f"COMMENT.md: under 500 words before the first fold ({words})")
    others = re.findall(r"uses: (?!TriplePassLabs/tallylock-action)\S+@(\S+)(.*)", shown)
    check(bool(others) and all(re.fullmatch(r"[0-9a-f]{40}", ref) and re.fullmatch(r" # v\d+\.\d+\.\d+", rest)
                               for ref, rest in others), "every other action in them is pinned by commit")
    first = blocks[0]
    jobs = {match.group(1): match.group(2) for match in re.finditer(
        r"^  ([a-z]+):\n(.*?)(?=^  [a-z]+:\n|\Z)", first[first.index("\njobs:\n") + 7:], re.M | re.S)}
    grants = {name: set(re.findall(r"^      ([a-z-]+: (?:read|write))$", body, re.M)) for name, body in jobs.items()}
    check(grants == {"check": {"contents: read", "actions: read"},
                     "comment": {"contents: read", "actions: read", "pull-requests: write"}},
          f"README: the pull request workflow's jobs have exactly the permissions of the design ({grants})")
    check("\npermissions: {}\n" in first and "edited" in first and "pull_request_target" not in first
          and "github.event_name == 'pull_request'" in jobs["comment"] and "!cancelled()" in jobs["comment"]
          and "if:" not in jobs["check"], "README: the pull request workflow runs on edited and always comments")
    check(all(f"\n  {event}:" in first for event in ("push", "schedule", "workflow_dispatch"))
          and bool(re.search(r"cron: '\d+ \d+ \d+ \* \*'", first)),
          "README: main records on every push, once a month, and by hand")
    check(all(jobs[name].count(f"\n          {line}\n") == 1 for name in ("check", "comment") for line in (
        "lock: evals/lock.json", "check-files: evals/", "baseline: branch"))
          and "check-result: ${{ needs.check.result }}" in jobs["comment"],
          "README: check and comment get the same lock, check-files and baseline, and comment gets the check's result")
    (release,) = [block for block in re.findall(r"```yaml\n(.*?)```", pages["docs/RELEASES.md"], re.S)
                  if "\njobs:\n" in block]
    check([block for block in blocks if "\njobs:\n" in block] == [first]
          and all(body.count("runs-on:") == body.count("timeout-minutes:") > 1 for body in (first, release)),
          "every job of the README's workflow and of the one for releases has a time limit")
    # What a newcomer copies has to run with a plain requirements.txt, and its eval is the README's.
    kept = [line for line in first.splitlines() if "requirements.txt" in line or line.lstrip().startswith((
        "lock:", "command:", "import:"))]
    check("--require-hashes" not in release and "`--require-hashes`" in pages["docs/RELEASES.md"]
          and all(line.strip().removeprefix("- ") in release for line in kept),
          f"docs/RELEASES.md: its workflow installs and runs the README's eval, and needs no hashes for it ({kept})")

    # The workflows for the eval tools are the README's, with other lines for the eval and the step for a missing key.
    step = next(block for block in re.findall(r"```yaml\n(.*?)```", pages["docs/FORKS.md"], re.S)
                if block.startswith("      - name: Stop when there is no key\n"))
    secret = "OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}"
    install = "- run: python -m pip install -r requirements.txt"
    for tool, before, more, command, source, file in (
            ("promptfoo", ["- uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0",
                           "node-version: '24'", "- run: npm install -g promptfoo@0.128.0"],
             ["PROMPTFOO_DISABLE_TELEMETRY: '1' # else promptfoo sends usage data to its makers"],
             '["promptfoo", "eval", "--no-cache", "-o", "results.json"]', "promptfoo-results-v1:results.json",
             "promptfooconfig.yaml"),
            ("DeepEval", [install],
             ["DEEPEVAL_TELEMETRY_OPT_OUT: 'YES' # else DeepEval sends usage data to its makers"],
             '["deepeval", "test", "run", "test_support.py"]', "deepeval-test-run-v2:.deepeval/.latest_run_full.json",
             "test_support.py"),
            ("Inspect AI", [install], [], '["sh", "eval.sh"]', "inspect-log-v1:inspect.json", "support.py")):
        part = harness.tool_part(pages["EVAL_TOOLS.md"], tool)
        flow = re.search(r"```yaml\n(name: .*?)```", part, re.S).group(1)
        gone = [line.strip() for line in first.splitlines() if line not in flow.splitlines()]
        new = [line.strip() for line in flow.replace(step, "").splitlines() if line not in first.splitlines()]
        check(flow.count(step) == 1 and flow.index(step) < flow.index("uses:") and gone == [
            "- run: python -m pip install -r evals/requirements.txt", "lock: evals/lock.json",
            """command: '["python", "evals/run_eval.py"]'""", "import: cases-jsonl-v1:results.jsonl",
            "# The files of your test. Leave out what you test, such as a prompt.", "check-files: evals/",
            "lock: evals/lock.json", "check-files: evals/"] and new == [
                *before, "env:", secret, *more, "lock: lock.json", f"command: '{command}'", f"import: {source}",
                f"dataset: {file}", "lock: lock.json", f"dataset: {file}"],
              f"EVAL_TOOLS.md: the workflow for {tool} is the README's, with other lines for the eval ({gone} {new})")
        check(flow.count("OPENAI_API_KEY") == 3 and "change the three places" in part and flow.count("secrets.") == 2,
              f"EVAL_TOOLS.md: a reader of the part for {tool} with another key changes three places")
        typed = re.findall(r"^   (tallylock run .*)$", part, re.M)
        words = " ".join(re.findall(r'"([^"]+)"', command))
        check(len(typed) == 1 and f"--dataset {file} --import {source} -- {words}" in typed[0]
              and f"tallylock lock new --profile {source.split(':')[0]} --cases-from {source.split(':')[1]} " in part,
              f"EVAL_TOOLS.md: {tool} runs on a computer as in the workflow ({typed})")
    ci = (ROOT/".github"/"workflows"/"test.yml").read_text(encoding="utf-8")
    check("uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0" in ci
          and "run: npm install -g promptfoo@0.128.0 #" in ci
          and "npm install -g promptfoo@0.128.0\n" in pages["EVAL_TOOLS.md"].split("```yaml\nname:")[0],
          "test.yml runs its commands with the same Node and the same promptfoo as the page")


# A part of a long test that no job names would never run in the CI.
ci = (ROOT/".github"/"workflows"/"test.yml").read_text(encoding="utf-8")
for test in ("tb_branch", "tc_comment"):
    text = (ROOT/"test"/f"{test}.py").read_text(encoding="utf-8")
    parts = re.findall(r'"([a-z]+)": ', re.search(r"^    parts = \{(.*?)\}", text, re.S | re.M).group(1))
    job = next(item for item in re.split(r"\n  (?=[a-z]+:\n)", ci) if f"test/{test}.py" in item)
    named = re.search(r"^        parts:\n((?:          - .*\n)+)", job, re.M).group(1).replace(" - ", " ").split()
    check(parts and sorted(named) == sorted(parts), f"test.yml runs each part of {test}.py once")


def shipped(folder):
    return {path.stem.removeprefix("tallylock-") for path in (ROOT/folder).glob("tallylock-*.txt")}


def refusal(tag, base, sign):
    """Why the action must not be released under a tag with these versions of TallyLock, or None."""
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        return None
    if not base or base != sign:
        return "each version needs a file in requirements/ and one in requirements/sign/"
    betas = sorted(version for version in base if not re.fullmatch(r"\d+(\.\d+)*", version))
    return f"not a final version: {', '.join(betas)}" if betas else None


final, beta = {"0.3.0"}, {"0.3.0b1"}
check([bool(refusal(*case)) for case in (
    ("v2.0.0", beta, beta), ("v2.0.0", final | beta, final | beta), ("v2.0.0", final, set()), ("v2.0.0", set(), set()),
    ("v2.0.0", final, final), ("v2.0.0-beta.1", beta, beta), ("", beta, beta))] == [True] * 4 + [False] * 3,
      "a release tag takes final versions of TallyLock only, each with a sign file; a branch takes a beta")
tag = os.environ.get("GITHUB_REF_NAME", "") if os.environ.get("GITHUB_REF_TYPE") == "tag" else ""
problem = refusal(tag, shipped("requirements"), shipped("requirements/sign"))
check(problem is None, f"the requirements files may be released as {tag or 'this branch'}: {problem or 'yes'}")

print(f"static checks: {len(failures)} failed")
sys.exit(1 if failures else 0)
