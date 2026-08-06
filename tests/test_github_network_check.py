from __future__ import annotations

import socket

from scripts.check_github_network import (
    EXIT_DNS_FAILURE,
    EXIT_HTTP_FAILURE,
    EXIT_OK,
    EXIT_UNSTABLE,
    ProbeResult,
    TARGETS,
    Target,
    assess,
    compare_dns_answers,
    is_acceptable_status,
    normalize_addresses,
    probe,
    resolve_system,
)


def _result(host: str, *, ok: bool, stage: str = "ok") -> ProbeResult:
    return ProbeResult(
        host=host,
        round=1,
        ok=ok,
        stage=stage,
        error=None if ok else f"{stage} failed",
        system_addresses=["192.0.2.1"] if stage != "dns" else [],
        remote_ip="192.0.2.1" if ok else None,
        status=200 if ok else None,
        bytes_read=1 if ok else 0,
        timings_ms={"dns": 1.0, "connect": 2.0, "tls": 3.0, "ttfb": 4.0, "total": 10.0},
    )


def test_normalize_addresses_deduplicates_and_orders_ip_versions():
    assert normalize_addresses(["2001:db8::1", "192.0.2.2", "192.0.2.2", "192.0.2.1"]) == [
        "192.0.2.1",
        "192.0.2.2",
        "2001:db8::1",
    ]


def test_resolve_system_keeps_unique_ipv4_and_ipv6(monkeypatch):
    def fake_getaddrinfo(host, port, type):
        assert (host, port, type) == ("github.com", 443, socket.SOCK_STREAM)
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 443, 0, 0)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    addresses, elapsed = resolve_system("github.com")
    assert addresses == [(socket.AF_INET, "192.0.2.1"), (socket.AF_INET6, "2001:db8::1")]
    assert elapsed >= 0


def test_dns_failure_is_classified_without_using_the_network(monkeypatch):
    def fail_resolution(host):
        raise socket.gaierror("simulated resolver failure")

    monkeypatch.setattr("scripts.check_github_network.resolve_system", fail_resolution)
    result = probe(Target("github.com"), round_number=1, timeout=0.1)
    assert not result.ok
    assert result.stage == "dns"
    assert result.timings_ms["dns"] is not None
    assert result.timings_ms["total"] is not None
    assert "simulated resolver failure" in result.error


def test_doh_cdn_difference_is_only_an_explicit_warning():
    comparison = compare_dns_answers(["192.0.2.1"], ["192.0.2.2"])
    assert comparison["different"] is True
    assert comparison["overlap"] == []
    assert "not proof of DNS pollution" in comparison["warning"]


def test_matching_doh_answers_have_no_warning():
    comparison = compare_dns_answers(["192.0.2.1"], ["192.0.2.1"])
    assert comparison == {"overlap": ["192.0.2.1"], "different": False, "warning": None}


def test_targets_cover_all_required_github_hosts():
    assert {target.host for target in TARGETS} == {
        "github.com",
        "api.github.com",
        "raw.githubusercontent.com",
        "codeload.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }


def test_http_status_acceptance_rejects_rate_limit_and_server_errors():
    normal = Target("api.github.com")
    cdn_root = Target("objects.githubusercontent.com", accepted_statuses=(403, 404))
    assert is_acceptable_status(normal, 200)
    assert not is_acceptable_status(normal, 429)
    assert not is_acceptable_status(normal, 500)
    assert is_acceptable_status(cdn_root, 404)


def test_assess_all_success_is_healthy():
    code, summary = assess([_result("github.com", ok=True)], max_failure_rate=0)
    assert code == EXIT_OK
    assert summary["failure_rate"] == 0


def test_assess_complete_dns_failure_has_specific_exit_code():
    code, summary = assess(
        [_result("github.com", ok=False, stage="dns"), _result("api.github.com", ok=False, stage="dns")],
        max_failure_rate=0,
    )
    assert code == EXIT_DNS_FAILURE
    assert summary["failures_by_stage"] == {"dns": 2}


def test_assess_complete_http_failure_has_specific_exit_code():
    code, _summary = assess([_result("github.com", ok=False, stage="http")], max_failure_rate=0)
    assert code == EXIT_HTTP_FAILURE


def test_assess_partial_round_failure_is_unstable():
    failed = _result("github.com", ok=False, stage="tls")
    passed = _result("github.com", ok=True)
    passed.round = 2
    code, summary = assess([failed, passed], max_failure_rate=0)
    assert code == EXIT_UNSTABLE
    assert summary["hosts"]["github.com"]["failure_rate"] == 0.5


def test_allowed_failure_rate_can_keep_diagnostic_green():
    results = [_result("github.com", ok=False, stage="connect")]
    for round_number in (2, 3, 4):
        passed = _result("github.com", ok=True)
        passed.round = round_number
        results.append(passed)
    code, _summary = assess(results, max_failure_rate=0.25)
    assert code == EXIT_OK
