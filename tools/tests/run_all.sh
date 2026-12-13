#!/bin/sh
# Run every red/green test of tools/ and write the logs.
# Toolkit layout (research repo): sh toolkit/tools/tests/run_all.sh  -> logs in toolkit/evidence/gates/
# Game repo layout (ADR-007):     sh tools/tests/run_all.sh          -> logs in .evidence/tests/ (not committed)
# Optional first argument: another log directory.
# Needs the tools venv with jsonschema: toolkit/.venv (toolkit) or tools/.venv (game repo),
#   python3.13 -m venv <venv> && <venv>/bin/pip install -r tools/requirements.txt
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
TOOLS="$(cd "$HERE/.." && pwd)"
ROOT="$(cd "$TOOLS/.." && pwd)"
if [ -d "$ROOT/skills" ] && [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"; LOGS="${1:-$ROOT/evidence/gates}"
elif [ -x "$TOOLS/.venv/bin/python" ]; then
  PY="$TOOLS/.venv/bin/python"; LOGS="${1:-$ROOT/.evidence/tests}"
else
  echo '{"tool":"run_all","error":"no venv: toolkit/.venv or tools/.venv"}'; exit 2
fi
mkdir -p "$LOGS"
rc=0
"$PY" "$HERE/redgreen.py" --logs "$LOGS" || rc=1
"$PY" "$HERE/test_harness.py" --logs "$LOGS" || rc=1
"$PY" "$HERE/test_accept.py" --logs "$LOGS" || rc=1
echo "{\"tool\":\"run_all\",\"status\":\"$([ $rc -eq 0 ] && echo pass || echo fail)\",\"logs\":\"$LOGS\"}"
exit $rc
