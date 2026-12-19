"""Static checks of the action files (part of T-1).

- every input default in action.yml, store/action.yml and attach/action.yml equals the table in the script;
- each step reads inputs only through env: TL_<NAME>: ${{ inputs.<name> }}, and the token only where needed;
- no ${{ }} expression inside any run: script of the action files or the workflows;
- every remote uses: is pinned to a full 40-hex commit with a version comment;
- the check's outputs equal the outputs the script sets, and the README tables list the same inputs and
  outputs with the same defaults.
Usage: python3 test/static_check.py
"""
import importlib.util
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
          "attach/action.yml": action.ATTACH_INPUTS}
TOKEN_STEPS = {"check": {"baseline", "restore", "gate"}, "store": {"merge"}, "attach": {"recheck", "release"}}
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

for path in [ROOT/"action.yml", ROOT/"store"/"action.yml", ROOT/"attach"/"action.yml",
             *sorted((ROOT/".github"/"workflows").glob("*.yml"))]:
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
    text = readme.read_text()
    for name, table in TABLES.items():
        heading = {"action.yml": "### Inputs of the check", "store/action.yml": "### Inputs of store",
                   "attach/action.yml": "### Inputs of attach"}[name]
        section = text[text.index(heading):] if heading in text else ""
        section = section[:section.index("\n#", 1)] if "\n#" in section[1:] else section
        rows = dict(re.findall(r"^\| `([a-z-]+)` \| (?:`([^`]*)`|\(empty\)|`\$\{\{ github\.token \}\}`) \|", section,
                               re.M))
        expected = {**table, "token": ""}
        check(set(rows) == set(expected) and all(rows[key] == value for key, value in table.items()),
              f"README: {heading[4:]} lists every input with its default")
    section = text[text.index("### Outputs of the check"):] if "### Outputs of the check" in text else ""
    listed = re.findall(r"^\| `([a-z-]+)` \|", section[:section.index("\n#", 1)] if section else "", re.M)
    check(listed == [name for name, _ in outputs], "README: the outputs table lists every output in order")

print(f"static checks: {len(failures)} failed")
sys.exit(1 if failures else 0)
