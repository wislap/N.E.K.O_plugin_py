import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.cors import configure_cors


def production_settings(**overrides) -> Settings:
    values = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": "production-secret-key",
        "ACCOUNT_SUMMARY_INTERNAL_TOKEN": "account-summary-token",
        "AUTH_DOMAIN_SERVICE_URL": "https://auth.example.test:8443",
        "AUTHORIZATION_INTERNAL_TOKEN": "authorization-token",
        "AUTH_DOMAIN_MARKET_TOKEN": "auth-domain-market-token",
        "ALLOWED_HOSTS": ["https://market.example.test"],
        "COMMUNITY_SERVICE_URL": "https://servers.example.test",
        "PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN": "profile-directory-market-token",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_production_accepts_independent_personalization_credentials() -> None:
    configured = production_settings()

    assert configured.AUTH_DOMAIN_MARKET_TOKEN == "auth-domain-market-token"
    assert configured.PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN == (
        "profile-directory-market-token"
    )


def test_production_accepts_an_explicitly_disabled_community_profile_source() -> None:
    configured = production_settings(
        COMMUNITY_SERVICE_URL="",
        PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN="",
    )

    assert configured.community_profile_enabled is False


@pytest.mark.parametrize("allowed_hosts", ([], ["*"], ["https://market.example.test", "*"]))
def test_production_rejects_missing_or_wildcard_cors_origins(
    allowed_hosts: list[str],
) -> None:
    with pytest.raises(ValueError, match="ALLOWED_HOSTS"):
        production_settings(ALLOWED_HOSTS=allowed_hosts)


def test_development_rejects_wildcard_credentialed_cors() -> None:
    with pytest.raises(ValueError, match="ALLOWED_HOSTS"):
        Settings(
            _env_file=None,
            ENVIRONMENT="development",
            ALLOWED_HOSTS=["*"],
        )


def test_production_rejects_an_unbounded_desktop_loopback_origin_regex() -> None:
    with pytest.raises(ValueError, match="DESKTOP_LOOPBACK_ORIGIN_REGEX"):
        production_settings(DESKTOP_LOOPBACK_ORIGIN_REGEX=".*")


def test_production_cors_preflight_allows_trusted_origins_and_rejects_attacker() -> None:
    configured = production_settings(
        ALLOWED_HOSTS=[
            "https://market.example.test",
            "https://auth.example.test",
        ]
    )
    application = FastAPI()
    configure_cors(application, configured)
    client = TestClient(application)
    headers = {
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "Authorization",
    }

    for origin in configured.ALLOWED_HOSTS:
        response = client.options(
            "/api/v1/plugins",
            headers={"Origin": origin, **headers},
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert response.headers["access-control-allow-credentials"] == "true"

    attacker = client.options(
        "/api/v1/plugins",
        headers={"Origin": "https://attacker.invalid", **headers},
    )
    assert attacker.status_code == 400
    assert "access-control-allow-origin" not in attacker.headers


@pytest.mark.parametrize(
    "override",
    (
        {
            "COMMUNITY_SERVICE_URL": "https://servers.example.test",
            "PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN": "",
        },
        {
            "COMMUNITY_SERVICE_URL": "",
            "PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN": "profile-directory-market-token",
        },
    ),
)
def test_production_rejects_a_partially_configured_community_profile_source(
    override: dict[str, object],
) -> None:
    with pytest.raises(ValueError, match="必须同时配置或同时留空"):
        production_settings(**override)


def test_development_rejects_a_partially_configured_community_profile_source() -> None:
    with pytest.raises(ValueError, match="必须同时配置或同时留空"):
        Settings(
            _env_file=None,
            ENVIRONMENT="development",
            COMMUNITY_SERVICE_URL="http://community:8000",
            PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN="",
        )


@pytest.mark.parametrize(
    ("override", "message"),
    (
        ({"REVIEW_JOB_MAX_ATTEMPTS": 0}, "REVIEW_JOB_MAX_ATTEMPTS"),
        ({"REVIEW_JOB_MAX_ATTEMPTS": 11}, "REVIEW_JOB_MAX_ATTEMPTS"),
        ({"REVIEW_JOB_RETRY_DELAY_SECONDS": -1}, "REVIEW_JOB_RETRY_DELAY_SECONDS"),
        (
            {"REVIEW_JOB_RETRY_DELAY_SECONDS": 86_401},
            "REVIEW_JOB_RETRY_DELAY_SECONDS",
        ),
    ),
)
def test_review_retry_configuration_has_finite_nonnegative_bounds(
    override: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        production_settings(**override)


@pytest.mark.parametrize(
    ("override", "message"),
    (
        ({"AUTH_DOMAIN_MARKET_TOKEN": "local-dev-auth-domain-market-token"}, "AUTH_DOMAIN_MARKET_TOKEN"),
        ({"AUTH_DOMAIN_MARKET_TOKEN": "replace-with-auth-domain-market-token"}, "AUTH_DOMAIN_MARKET_TOKEN"),
        ({"COMMUNITY_SERVICE_URL": "http://127.0.0.1:8000"}, "COMMUNITY_SERVICE_URL"),
        ({"PERSONALIZATION_TIMEOUT_SECONDS": 0}, "PERSONALIZATION_TIMEOUT_SECONDS"),
        ({"AUTH_DOMAIN_MARKET_TOKEN": "authorization-token"}, "互不相同"),
    ),
)
def test_production_rejects_unsafe_personalization_configuration(
    override: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        production_settings(**override)
