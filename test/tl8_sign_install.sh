#!/usr/bin/env bash
# T-L8: the hash-pinned sign file installs on this runner and Python, the installed TallyLock verifies a production
# signed label offline, and tallylock-version still lists only the base files in requirements/.
set -euo pipefail
newest=$(basename "$(python3 test/harness.py newest-requirements)")
req="requirements/sign/$newest"
work="${RUNNER_TEMP:?}/tl8"
rm -rf "$work" && mkdir -p "$work"
python -m venv "$work/sign"
"$work/sign/bin/python" -m pip install --disable-pip-version-check --require-hashes --only-binary :all: --no-deps -r "$req"
"$work/sign/bin/python" -m pip check
version=$("$work/sign/bin/tallylock" --version)
test "tallylock-$version.txt" = "$newest"
echo "PASS T-L8 hashed install of the sign file on $(python --version): tallylock $version"
# The production label recorded for TallyLock's own vectors (prod-github-builder), against the bundled root.
code=0
"$work/sign/bin/tallylock" label verify test/fixture/label/receipt.tallylock.json test/fixture/label/label.sigstore.json \
  --github TriplePassLabs/tallylock-action-demo --json > "$work/verify.json" || code=$?
test "$code" = 0
grep -q '"state": *"signed"' "$work/verify.json"
grep -q '"commit_binding": *"matched"' "$work/verify.json"
echo "PASS T-L8 label verify --github TriplePassLabs/tallylock-action-demo exits 0, signed, commit binding matched"
python3 - <<'PY'
import importlib.util
from pathlib import Path
spec = importlib.util.spec_from_file_location("tallylock_action", Path("scripts/tallylock_action.py"))
action = importlib.util.module_from_spec(spec)
spec.loader.exec_module(action)
version, path = action.requirements_file("")
assert Path(path).parent == Path.cwd()/"requirements", path


def refusal(value):
    try:
        action.requirements_file(value)
    except action.Stop as stop:
        return stop.message or ""
    raise SystemExit(f"FAIL T-L8 the version {value} was accepted")


names = sorted((item.stem[len("tallylock-"):] for item in Path("requirements").glob("tallylock-*.txt")),
               key=action.version_key)
assert refusal("sign").endswith(f"ships: {', '.join(names)}."), refusal("sign")
assert "needs TallyLock 0.3.0 or later" in refusal("0.2.0"), refusal("0.2.0")
print(f"PASS T-L8 tallylock-version lists only the base files: {', '.join(names)}")
PY
