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
REPORT_STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT_TMP="$(mktemp "$REPORT_DIR/github-network-$REPORT_STAMP-XXXXXX.json.tmp")"
REPORT_PATH="${REPORT_TMP%.tmp}"

set +e
ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 "$SSH_TARGET" \
  "python3 - --rounds $ROUNDS --timeout $TIMEOUT --workers $WORKERS --doh both --json" \
  < "$ROOT_DIR/scripts/check_github_network.py" > "$REPORT_TMP"
PROBE_STATUS=$?
set -e

if [ ! -s "$REPORT_TMP" ]; then
  echo "Cloud probe produced no report (ssh/probe exit $PROBE_STATUS)." >&2
  rm -f "$REPORT_TMP"
  if [ "$PROBE_STATUS" -ne 0 ]; then
    exit "$PROBE_STATUS"
  fi
  exit 2
fi

set +e
python3 - "$REPORT_TMP" "$REPORT_PATH" <<'PY'
import json
import os
import sys

report_tmp, report_path = sys.argv[1:]
try:
    with open(report_tmp, encoding="utf-8") as handle:
        report = json.load(handle)
    summary = report["summary"]
    if not isinstance(summary, dict) or not isinstance(summary.get("hosts", {}), dict):
        raise ValueError("summary or hosts has an invalid shape")
    output_lines = [
        f"Report: {report_path}",
        (
            "GitHub network: "
            f"{summary.get('successes', 0)}/{summary.get('attempts', 0)} passed; "
            f"failure rate {summary.get('failure_rate', 0):.2%}"
        ),
    ]
    for host, stats in summary.get("hosts", {}).items():
        output_lines.append(
            f"- {host}: "
            f"{stats.get('successes', 0)}/{stats.get('attempts', 0)} passed"
        )
except (
    AttributeError,
    KeyError,
    OSError,
    TypeError,
    ValueError,
    json.JSONDecodeError,
) as error:
    print(f"Invalid cloud network report: {error}", file=sys.stderr)
    raise SystemExit(2)

os.replace(report_tmp, report_path)
print("\n".join(output_lines))
PY
REPORT_STATUS=$?
set -e

if [ "$REPORT_STATUS" -ne 0 ]; then
  rm -f "$REPORT_TMP"
  if [ "$PROBE_STATUS" -ne 0 ]; then
    exit "$PROBE_STATUS"
  fi
  exit "$REPORT_STATUS"
fi

exit "$PROBE_STATUS"
