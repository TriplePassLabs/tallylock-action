#!/usr/bin/env bash
# T-2: the hash-pinned install of the newest TallyLock this action ships works on this runner and Python; a copy with
# TallyLock's own hashes changed fails.
set -euo pipefail
work="${RUNNER_TEMP:?}/t2"
rm -rf "$work" && mkdir -p "$work"
req=$(python3 test/harness.py newest-requirements)
expected=$(basename "$req" .txt)
python -m venv "$work/good"
"$work/good/bin/python" -m pip install --disable-pip-version-check --require-hashes --only-binary :all: --no-deps -r "$req"
version=$("$work/good/bin/tallylock" --version)
test "tallylock-$version" = "$expected"
echo "PASS T-2 hashed install on $(python --version): tallylock $version"
# Change the first four hex digits of every hash of TallyLock itself.
awk '/^[a-z]/ {own = /^tallylock==/} own {gsub(/sha256:..../, "sha256:0000")} {print}' "$req" > "$work/hashes-changed.txt"
test "$(diff "$req" "$work/hashes-changed.txt" | grep -c '^>')" -ge 1
python -m venv "$work/bad"
if "$work/bad/bin/python" -m pip install --disable-pip-version-check --require-hashes --only-binary :all: --no-deps \
  -r "$work/hashes-changed.txt" > "$work/bad.log" 2>&1; then
  echo "FAIL T-2 the install with TallyLock's hashes changed succeeded"
  exit 1
fi
grep -q "DO NOT MATCH THE HASHES" "$work/bad.log"
echo "PASS T-2 the install with TallyLock's hashes changed fails"
