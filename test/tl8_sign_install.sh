#!/usr/bin/env bash
# T-L8: the hash-pinned sign file installs on this runner and Python, the installed TallyLock verifies a production
# signed label offline, and tallylock-version still lists only the base files in requirements/.
set -euo pipefail
req=requirements/sign/tallylock-0.2.0.txt
work="${RUNNER_TEMP:?}/tl8"
rm -rf "$work" && mkdir -p "$work"
python -m venv "$work/sign"
"$work/sign/bin/python" -m pip install --disable-pip-version-check --require-hashes --only-binary :all: --no-deps -r "$req"
"$work/sign/bin/python" -m pip check
version=$("$work/sign/bin/tallylock" --version)
test "$version" = 0.2.0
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
assert (version, Path(path).relative_to(Path.cwd())) == ("0.2.0", Path("requirements/tallylock-0.2.0.txt")), path
try:
    action.requirements_file("sign")
except action.Stop as stop:
    message = stop.message or ""
else:
    raise SystemExit("FAIL T-L8 an unknown version was accepted")
assert message.endswith("ships: 0.2.0b2, 0.2.0b3, 0.2.0."), message
print("PASS T-L8 tallylock-version lists only the base files: 0.2.0b2, 0.2.0b3, 0.2.0")
PY
