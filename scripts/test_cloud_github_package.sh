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
REPORT_PATH="$REPORT_DIR/github-package-$(date -u +%Y%m%dT%H%M%SZ).json"

set +e
ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 "$SSH_TARGET" \
  "python3 - --url '$PACKAGE_URL' --expected-size '$PACKAGE_SIZE' --expected-sha256 '$PACKAGE_SHA256' --rounds '$ROUNDS' --timeout '$TIMEOUT' --json" \
  < "$ROOT_DIR/scripts/check_github_package.py" > "$REPORT_PATH"
PROBE_STATUS=$?
set -e

if [ ! -s "$REPORT_PATH" ]; then
  echo "Cloud package probe produced no report (ssh/probe exit $PROBE_STATUS)." >&2
  rm -f "$REPORT_PATH"
  exit "$PROBE_STATUS"
fi

python3 - "$REPORT_PATH" <<'PY'
import json
import sys

report_path = sys.argv[1]
with open(report_path, encoding="utf-8") as handle:
    report = json.load(handle)

asset = report["asset"]
summary = report["summary"]
print(f"Report: {report_path}")
print(
    "GitHub immutable package: "
    f"{summary['success_count']}/{summary['attempt_count']} passed; "
    f"success rate {summary['success_rate']:.2%}"
)
print(f"Expected bytes: {asset['expected_size']}; sha256: {asset['expected_sha256']}")
for attempt in report["attempts"]:
    print(
        f"- round {attempt['round']}: {attempt['stage']}; "
        f"HTTP {attempt['status']}; {attempt['bytes_read']} bytes; "
        f"{attempt['total_ms']:.2f} ms; redirects={attempt['redirects']}"
    )
PY

exit "$PROBE_STATUS"
