#!/usr/bin/env bash
# Run one phase of the action with the runner's python3, isolated from the workspace (-I).
set -euo pipefail
if ! command -v python3 >/dev/null 2>&1 \
  || ! python3 -I -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] <= (3, 14) else 1)'; then
  echo "::error title=TallyLock release check::Add actions/setup-python before this step: TallyLock needs Python 3.11 to 3.14."
  exit 5
fi
exec python3 -I "$(dirname "${BASH_SOURCE[0]}")/tallylock_action.py" "$@"
