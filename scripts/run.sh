#!/usr/bin/env bash
# Run one phase of the action, isolated from the workspace (-I).
# The first phase (pre) runs the python3 found on PATH and records its absolute path and SHA-256. Every later
# phase runs that recorded interpreter, after checking its SHA-256, and makes no PATH lookup: an eval in the check
# job must not be able to put its own python3 in front of the action's later steps.
set -euo pipefail
here=${BASH_SOURCE[0]%/*}
kind=${1:?kind} phase=${2:?phase}
if [ "$phase" = pre ]; then
  if ! command -v python3 >/dev/null 2>&1 \
    || ! python3 -I -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] <= (3, 14) else 1)'; then
    echo "::error title=TallyLock release check::Add actions/setup-python before this step: TallyLock needs Python 3.11 to 3.14."
    exit 5
  fi
  exec python3 -I "$here/tallylock_action.py" "$@"
fi
name=${TL_NAME:-release}
[[ "$name" =~ ^[a-z0-9][a-z0-9-]{0,31}$ ]] || name=invalid
record="${RUNNER_TEMP:?}/tallylock/$kind-$name/interpreter"
if [ ! -f "$record" ]; then
  echo "::error title=TallyLock release check::The first step of this action did not record its Python interpreter."
  exit 5
fi
{ IFS= read -r python; IFS= read -r expected; } < "$record"
actual=$(/usr/bin/sha256sum -- "$python")
if [ "${actual%% *}" != "$expected" ]; then
  echo "::error title=TallyLock release check::The Python interpreter changed after the first step of this action, so the step stopped."
  exit 5
fi
exec "$python" -I "$here/tallylock_action.py" "$@"
