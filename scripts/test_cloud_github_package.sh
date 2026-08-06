#!/usr/bin/env sh
set -eu

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
SSH_TARGET="${MARKET_NETWORK_SSH_TARGET:-}"
ROUNDS="${MARKET_PACKAGE_ROUNDS:-3}"
TIMEOUT="${MARKET_PACKAGE_TIMEOUT:-30}"
REPORT_DIR="${MARKET_NETWORK_REPORT_DIR:-$ROOT_DIR/network-test-results}"

# Immutable release asset from GitHub release v0.1.0 (asset id 496702691).
PACKAGE_URL="https://github.com/StarrySerendipity/n.e.k.o_plugin_codex_adapter/releases/download/v0.1.0/codex_adapter.neko-plugin"
PACKAGE_SIZE="36393"
PACKAGE_SHA256="4a374de2d6b9ce3e65698fb522e286e91bbd81890f18d6d90f064b267a95f839"

if [ -z "$SSH_TARGET" ]; then
  echo "Set MARKET_NETWORK_SSH_TARGET (for example, user@server) before running." >&2
  exit 2
fi

case "$ROUNDS:$TIMEOUT" in
  *[!0-9.:]*)
    echo "Rounds and timeout must be positive numeric values." >&2
    exit 2
    ;;
esac

mkdir -p "$REPORT_DIR"
REPORT_STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT_TMP="$(mktemp "$REPORT_DIR/github-package-$REPORT_STAMP-XXXXXX.json.tmp")"
REPORT_PATH="${REPORT_TMP%.tmp}"

set +e
ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 "$SSH_TARGET" \
  "python3 - --url '$PACKAGE_URL' --expected-size '$PACKAGE_SIZE' --expected-sha256 '$PACKAGE_SHA256' --rounds '$ROUNDS' --timeout '$TIMEOUT' --json" \
  < "$ROOT_DIR/scripts/check_github_package.py" > "$REPORT_TMP"
PROBE_STATUS=$?
set -e

if [ ! -s "$REPORT_TMP" ]; then
  echo "Cloud package probe produced no report (ssh/probe exit $PROBE_STATUS)." >&2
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
    asset = report["asset"]
    summary = report["summary"]
    attempts = report["attempts"]
    if not isinstance(asset, dict) or not isinstance(summary, dict) or not isinstance(attempts, list):
        raise ValueError("asset, summary, or attempts has an invalid shape")
    output_lines = [
        f"Report: {report_path}",
        (
            "GitHub immutable package: "
            f"{summary['success_count']}/{summary['attempt_count']} passed; "
            f"success rate {summary['success_rate']:.2%}"
        ),
        (
            f"Expected bytes: {asset['expected_size']}; "
            f"sha256: {asset['expected_sha256']}"
        ),
    ]
    for attempt in attempts:
        output_lines.append(
            f"- round {attempt['round']}: {attempt['stage']}; "
            f"HTTP {attempt['status']}; {attempt['bytes_read']} bytes; "
            f"{attempt['total_ms']:.2f} ms; redirects={attempt['redirects']}"
        )
except (
    AttributeError,
    KeyError,
    OSError,
    TypeError,
    ValueError,
    json.JSONDecodeError,
) as error:
    print(f"Invalid cloud package report: {error}", file=sys.stderr)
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
