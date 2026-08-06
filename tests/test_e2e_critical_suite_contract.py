import json
import shlex
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]


def test_critical_e2e_suite_includes_required_full_flow_specs():
    package = json.loads(
        (REPOSITORY / "NEKO_Plugins_Market/package.json").read_text(encoding="utf-8")
    )
    required_specs = (
        "e2e/login-upload-full-flow.spec.ts",
        "e2e/auth-refresh-write-replay.spec.ts",
        "e2e/auth-my-plugins-session-recovery.spec.ts",
        "e2e/ui-approval-publish-download.spec.ts",
        "e2e/publish-response-recovery-full-flow.spec.ts",
        "e2e/yank-response-recovery-full-flow.spec.ts",
        "e2e/submission-approval-publish.spec.ts",
        "e2e/download-response-loss-recovery.spec.ts",
        "e2e/plugin-download-full-flow.spec.ts",
        "e2e/auth-navigation-logout.spec.ts",
        "e2e/upload-network-recovery.spec.ts",
        "e2e/upload-two-tab-concurrency.spec.ts",
        "e2e/approval-network-recovery.spec.ts",
        "e2e/oauth-code-response-recovery.spec.ts",
        "e2e/upload-draft-page-close-recovery.spec.ts",
        "e2e/revision-response-recovery-full-flow.spec.ts",
        "e2e/withdraw-response-recovery-full-flow.spec.ts",
        "e2e/reject-response-recovery-full-flow.spec.ts",
    )
    command = package["scripts"]["test:e2e:critical"]
    assert "\n" not in command and "\r" not in command
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    lexer.commenters = ""
    tokens = list(lexer)
    assert tokens[:2] == ["playwright", "test"]
    assert not {";", "&", "&&", "|", "||"}.intersection(tokens)
    selected_specs = tokens[2:]
    assert selected_specs
    assert all(spec.startswith("e2e/") and spec.endswith(".spec.ts") for spec in selected_specs)
    e2e_root = (REPOSITORY / "NEKO_Plugins_Market/e2e").resolve()
    selected_paths = [
        (REPOSITORY / "NEKO_Plugins_Market" / spec).resolve()
        for spec in selected_specs
    ]
    assert all(path.is_relative_to(e2e_root) for path in selected_paths)
    assert len(selected_paths) == len(set(selected_paths))
    for spec in required_specs:
        assert tokens.count(spec) == 1
        assert (REPOSITORY / "NEKO_Plugins_Market" / spec).is_file()
    assert all(path.is_file() for path in selected_paths)


def test_critical_e2e_runner_serializes_shared_auth_and_market_ports():
    critical_runner = REPOSITORY / "scripts/test_critical_flows.sh"
    all_runner = REPOSITORY / "scripts/test_all_e2e.sh"
    runner = critical_runner.read_text(encoding="utf-8")
    full_runner = all_runner.read_text(encoding="utf-8")

    lock_default = (
        'E2E_LOCK_FILE="${MARKET_E2E_LOCK_FILE:-/tmp/neko-market-e2e.lock}"'
    )
    assert runner.count(lock_default) == 1
    assert full_runner.count(lock_default) == 1
    assert "command -v flock" in runner
    assert 'exec 9>"$E2E_LOCK_FILE"' in runner
    assert "flock 9" in runner
    assert runner.index("flock 9") < runner.index("npm run test:e2e:critical")
