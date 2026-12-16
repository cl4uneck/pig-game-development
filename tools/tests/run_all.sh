#!/bin/sh
# Run every red/green test of tools/ and write the logs.
# Game repo layout (ADR-007): sh tools/tests/run_all.sh -> logs in .evidence/tests/ (not committed)
# Optional first argument: another log directory.
# Needs the tools venv with jsonschema: tools/.venv,
#   python3.13 -m venv tools/.venv && tools/.venv/bin/pip install -r tools/requirements.txt
# Partial delivery (#350): test_harness.py (needs the not yet moved tools/harness/review.schema.json and
# the cancelled other-vendor review rule) is not carried over; only red/green and accept_check tests run.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
TOOLS="$(cd "$HERE/.." && pwd)"
ROOT="$(cd "$TOOLS/.." && pwd)"
if [ -x "$TOOLS/.venv/bin/python" ]; then
  PY="$TOOLS/.venv/bin/python"; LOGS="${1:-$ROOT/.evidence/tests}"
else
  echo '{"tool":"run_all","error":"no venv: tools/.venv"}'; exit 2
fi
mkdir -p "$LOGS"
rc=0
"$PY" "$HERE/redgreen.py" --logs "$LOGS" || rc=1
"$PY" "$HERE/test_accept.py" --logs "$LOGS" || rc=1
echo "{\"tool\":\"run_all\",\"status\":\"$([ $rc -eq 0 ] && echo pass || echo fail)\",\"logs\":\"$LOGS\"}"
exit $rc
