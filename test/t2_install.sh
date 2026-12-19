#!/usr/bin/env bash
# T-2: the hash-pinned install works on this runner and Python; a copy with one hash changed fails.
set -euo pipefail
req=requirements/tallylock-0.2.0b2.txt
work="${RUNNER_TEMP:?}/t2"
rm -rf "$work" && mkdir -p "$work"
python -m venv "$work/good"
"$work/good/bin/python" -m pip install --disable-pip-version-check --require-hashes --only-binary :all: --no-deps -r "$req"
version=$("$work/good/bin/tallylock" --version)
test "$version" = 0.2.0b2
echo "PASS T-2 hashed install on $(python --version): tallylock $version"
# Change the first hex digit of the TallyLock wheel's hash (93549e97...), the file pip picks.
sed 's/sha256:93549e97/sha256:03549e97/' "$req" > "$work/one-hash-changed.txt"
test "$(grep -c 'sha256:03549e97' "$work/one-hash-changed.txt")" = 1
python -m venv "$work/bad"
if "$work/bad/bin/python" -m pip install --disable-pip-version-check --require-hashes --only-binary :all: --no-deps \
  -r "$work/one-hash-changed.txt" > "$work/bad.log" 2>&1; then
  echo "FAIL T-2 the install with one hash changed succeeded"
  exit 1
fi
grep -q "DO NOT MATCH THE HASHES" "$work/bad.log"
echo "PASS T-2 the install with one hash changed fails"
