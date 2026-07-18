from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]


def _production_example() -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in (ROOT / ".env.production.example").read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key] = value
    return values


def test_server_side_auth_resources_use_the_restricted_listener() -> None:
    env = _production_example()
    public = urlparse(env["ORY_HYDRA_PUBLIC_URL"])

    for key in ("ORY_HYDRA_ADMIN_URL", "AUTH_DOMAIN_SERVICE_URL"):
        restricted = urlparse(env[key])
        assert restricted.scheme == "https"
        assert restricted.hostname == public.hostname
        assert restricted.port == 8443


def test_browser_oauth_stays_on_the_public_listener() -> None:
    env = _production_example()

    for key in ("ORY_HYDRA_PUBLIC_URL", "VITE_ORY_HYDRA_PUBLIC_URL"):
        public = urlparse(env[key])
        assert public.scheme == "https"
        assert public.port is None


def test_production_example_declares_personalization_sources_and_credentials() -> None:
    env = _production_example()

    assert env["AUTH_DOMAIN_SERVICE_URL"] == "https://auth.example.com:8443"
    assert env["AUTH_DOMAIN_MARKET_TOKEN"] == "replace-with-auth-domain-market-token"
    assert env["COMMUNITY_SERVICE_URL"] == "https://servers.example.com"
    assert env["PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN"] == (
        "replace-with-profile-directory-market-token"
    )
    assert float(env["PERSONALIZATION_TIMEOUT_SECONDS"]) > 0
    assert len(
        {
            env["AUTHORIZATION_INTERNAL_TOKEN"],
            env["AUTH_DOMAIN_MARKET_TOKEN"],
            env["PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN"],
            env["ACCOUNT_SUMMARY_INTERNAL_TOKEN"],
        }
    ) == 4
