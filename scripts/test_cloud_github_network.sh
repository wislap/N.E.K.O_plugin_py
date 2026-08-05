#!/usr/bin/env sh
set -eu

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
SSH_TARGET="${MARKET_NETWORK_SSH_TARGET:-}"
ROUNDS="${MARKET_NETWORK_ROUNDS:-10}"
TIMEOUT="${MARKET_NETWORK_TIMEOUT:-8}"
WORKERS="${MARKET_NETWORK_WORKERS:-6}"
REPORT_DIR="${MARKET_NETWORK_REPORT_DIR:-$ROOT_DIR/network-test-results}"

if [ -z "$SSH_TARGET" ]; then
  echo "Set MARKET_NETWORK_SSH_TARGET (for example, user@server) before running." >&2
  exit 2
fi

case "$ROUNDS:$TIMEOUT:$WORKERS" in
  *[!0-9.:]*)
    echo "Rounds, timeout, and workers must be positive numeric values." >&2
    exit 2
    ;;
esac

mkdir -p "$REPORT_DIR"
REPORT_PATH="$REPORT_DIR/github-network-$(date -u +%Y%m%dT%H%M%SZ).json"

set +e
ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 "$SSH_TARGET" \
  "python3 - --rounds $ROUNDS --timeout $TIMEOUT --workers $WORKERS --doh both --json" \
  < "$ROOT_DIR/scripts/check_github_network.py" > "$REPORT_PATH"
PROBE_STATUS=$?
set -e

if [ ! -s "$REPORT_PATH" ]; then
  echo "Cloud probe produced no report (ssh/probe exit $PROBE_STATUS)." >&2
  rm -f "$REPORT_PATH"
  exit "$PROBE_STATUS"
fi

python3 - "$REPORT_PATH" <<'PY'
import json
import sys

report_path = sys.argv[1]
with open(report_path, encoding="utf-8") as handle:
    report = json.load(handle)

summary = report.get("summary", {})
print(f"Report: {report_path}")
print(
    "GitHub network: "
    f"{summary.get('successes', 0)}/{summary.get('attempts', 0)} passed; "
    f"failure rate {summary.get('failure_rate', 0):.2%}"
)
for host, stats in summary.get("hosts", {}).items():
    print(
        f"- {host}: "
        f"{stats.get('successes', 0)}/{stats.get('attempts', 0)} passed"
    )
PY

exit "$PROBE_STATUS"
