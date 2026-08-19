from app.i18n import tr
import secrets
from pathlib import Path
from typing import List, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_REVIEW_JOB_ATTEMPTS = 10
MAX_REVIEW_JOB_RETRY_DELAY_SECONDS = 86_400
SAFE_DESKTOP_LOOPBACK_ORIGIN_REGEX = r"^http://(localhost|127\.0\.0\.1)(:\d+)?$"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ENVIRONMENT: str = "production"
    PROJECT_NAME: str = "N.E.K.O Plugin Market"
    VERSION: str = "1.0.0"
    
    # 数据库配置
    DATABASE_URL: str = "sqlite+aiosqlite:///./plugin_market.db"
    DATABASE_URL_FILE: str = ""
    DEV_AUTO_CREATE_TABLES: bool = True
    DATABASE_POOL_SIZE: int = 5
    DATABASE_MAX_OVERFLOW: int = 5
    
    # CORS 配置
    ALLOWED_HOSTS: List[str] = []
    DESKTOP_LOOPBACK_ORIGIN_REGEX: str = SAFE_DESKTOP_LOOPBACK_ORIGIN_REGEX
    
    # 安全配置 - 生产环境必须从环境变量读取
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    AUTH_LOGIN_MAX_FAILURES: int = 5
    AUTH_LOGIN_LOCKOUT_MINUTES: int = 15
    FRONTEND_BASE_URL: str = "http://127.0.0.1:5173"
    # Debug auth. Development only; keep disabled in production.
    DEBUG_AUTH_ENABLED: bool = False
    DEBUG_AUTH_USERNAME: str = "debug_user"
    DEBUG_AUTH_EMAIL: str = "debug@example.com"
    DEBUG_AUTH_IS_ADMIN: bool = False
    DEBUG_AUTH_TOKEN: str = ""

    # Initial administrator bootstrap. Used only when no admin user exists.
    # 分页配置
    DEFAULT_PAGE_SIZE: int = 20
    MAX_PAGE_SIZE: int = 100
    MAX_REQUEST_BODY_BYTES: int = 262_144
    
    # 签名配置 - 统一私钥（从环境变量或配置文件读取）
    # 如果设置了 SIGNING_PRIVATE_KEY，则使用统一的私钥
    # 否则使用数据库存储的密钥对
    SIGNING_PRIVATE_KEY: Optional[str] = None  # EC 私钥 PEM 格式
    SIGNING_PUBLIC_KEY: Optional[str] = None   # EC 公钥 PEM 格式（可选，可以从私钥推导）
    
    # GitHub 配置
    GITHUB_TOKEN: Optional[str] = None
    GITHUB_API_BASE_URL: str = "https://api.github.com"
    GITHUB_API_BASE_URLS: str = ""
    GITHUB_API_AUTH_BASE_URLS: str = "https://api.github.com"
    GITHUB_API_TIMEOUT_SECONDS: float = 10.0
    REVIEW_AUTO_ENQUEUE_ON_SUBMIT: bool = False
    REVIEW_JOB_MAX_ATTEMPTS: int = 10
    REVIEW_JOB_RETRY_DELAY_SECONDS: int = 60
    REVIEW_WORKFLOW_DISCOVERY_MAX_ATTEMPTS: int = 3
    REVIEW_WORKFLOW_DISCOVERY_RETRY_DELAY_SECONDS: int = 20
    REVIEW_KEEP_RUNS_PER_SNAPSHOT: int = 3
    REVIEW_JOB_RETENTION_DAYS: int = 30
    REVIEW_EVIDENCE_RETENTION_DAYS: int = 90
    
    # JWT 密钥轮换配置
    JWT_KEY_ROTATION_DAYS: int = 30  # 密钥轮换周期（天）
    JWT_KEY_KEEP_COUNT: int = 3  # 保留的密钥数量
    
    # 日志保留配置
    REVIEW_LOG_RETENTION_DAYS: int = 90  # 审核日志保留天数
    PERMISSION_AUDIT_RETENTION_DAYS: int = 180  # 权限审计日志保留天数
    LOG_CLEANUP_INTERVAL_HOURS: int = 24  # 自动清理间隔（小时）
    
    # Ory local PoC integration. Hydra admin is used for token introspection,
    # and Hydra public is used for userinfo/token endpoints from trusted code.
    ORY_HYDRA_ADMIN_URL: str = "http://127.0.0.1:4445"
    ORY_HYDRA_PUBLIC_URL: str = "http://127.0.0.1:4444"
    ORY_ISSUER: str = "http://127.0.0.1:4444/"
    ORY_REQUIRED_SCOPES: List[str] = ["openid"]
    DESKTOP_OAUTH_CLIENT_ID: str = "neko-desktop"
    REQUIRE_EMAIL_VERIFICATION: bool = True
    ACCOUNT_SUMMARY_INTERNAL_TOKEN: str = "local-dev-account-summary-token"
    AUTH_DOMAIN_SERVICE_URL: str = "http://127.0.0.1:4470"
    AUTHORIZATION_TIMEOUT_SECONDS: float = 3.0
    AUTHORIZATION_INTERNAL_TOKEN: str = "local-dev-authorization-token"
    AUTH_DOMAIN_MARKET_TOKEN: str = "local-dev-auth-domain-market-token"
    COMMUNITY_SERVICE_URL: str = ""
    PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN: str = ""
    PERSONALIZATION_TIMEOUT_SECONDS: float = 3.0
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if self.DATABASE_URL_FILE:
            try:
                database_url = Path(self.DATABASE_URL_FILE).read_text(
                    encoding="utf-8"
                ).strip()
            except OSError as exc:
                raise ValueError(
                    tr('api.auto.config.unableToReadDatabaseUrlFileValue', value1=self.DATABASE_URL_FILE)
                ) from exc
            if not database_url:
                raise ValueError(tr('api.auto.config.databaseUrlFileCannotBeEmpty'))
            self.DATABASE_URL = database_url
        if any(
            not origin.strip() or origin.strip() == "*"
            for origin in self.ALLOWED_HOSTS
        ):
            raise ValueError(
                tr('api.auto.config.allowedHostsCanOnlyContainExplicitTrustedCors')
            )
        if self.ENVIRONMENT != "development" and not self.ALLOWED_HOSTS:
            raise ValueError(
                tr('api.auto.config.productionEnvironmentsMustBeConfiguredWithAnExplicit')
            )
        if self.DESKTOP_LOOPBACK_ORIGIN_REGEX not in (
            "",
            SAFE_DESKTOP_LOOPBACK_ORIGIN_REGEX,
        ):
            raise ValueError(
                tr('api.auto.config.desktopLoopbackOriginRegexCanOnlyBeDisabled')
            )
        # 如果没有设置 SECRET_KEY，生成一个随机密钥（仅用于开发环境）
        if not self.SECRET_KEY:
            # 检查是否在开发环境
            if self.ENVIRONMENT == "development":
                self.SECRET_KEY = secrets.token_urlsafe(32)
            else:
                raise ValueError(
                    tr('api.auto.config.theProductionEnvironmentMustSetTheSecretKey')
                )
        if (
            self.ENVIRONMENT != "development"
            and self.ACCOUNT_SUMMARY_INTERNAL_TOKEN == "local-dev-account-summary-token"
        ):
            raise ValueError(tr('api.auto.config.theProductionEnvironmentMustSetTheAccountSummary'))
        if (
            self.ENVIRONMENT != "development"
            and (
                not self.AUTH_DOMAIN_SERVICE_URL.strip()
                or not self.AUTHORIZATION_INTERNAL_TOKEN.strip()
                or self.AUTHORIZATION_INTERNAL_TOKEN == "local-dev-authorization-token"
            )
        ):
            raise ValueError(tr('api.auto.config.theProductionEnvironmentMustBeConfiguredWithThe'))

        community_url = self.COMMUNITY_SERVICE_URL.strip()
        community_token = self.PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN.strip()
        if bool(community_url) != bool(community_token):
            raise ValueError(
                tr('api.auto.config.communityServiceUrlAndProfileDirectoryMarketService')
            )
        if self.REVIEW_KEEP_RUNS_PER_SNAPSHOT < 1:
            raise ValueError(tr('api.auto.config.reviewKeepRunsPerSnapshotMustBeAt'))
        if self.DATABASE_POOL_SIZE < 1:
            raise ValueError(tr('api.auto.config.databasePoolSizeMustBeAtLeast1'))
        if self.DATABASE_MAX_OVERFLOW < 0:
            raise ValueError(tr('api.auto.config.databaseMaxOverflowCannotBeLessThan0'))
        if self.MAX_REQUEST_BODY_BYTES < 1:
            raise ValueError(tr('api.auto.config.maxRequestBodyBytesMustBeAtLeast'))
        if self.GITHUB_API_TIMEOUT_SECONDS <= 0:
            raise ValueError(tr('api.auto.config.githubApiTimeoutSecondsMustBeGreaterThan'))
        if self.REVIEW_JOB_MAX_ATTEMPTS < 1:
            raise ValueError(tr('api.auto.config.reviewJobMaxAttemptsMustBeAtLeast'))
        if self.REVIEW_JOB_MAX_ATTEMPTS > MAX_REVIEW_JOB_ATTEMPTS:
            raise ValueError(
                tr('api.auto.config.reviewJobMaxAttemptsCannotExceedValue', value1=MAX_REVIEW_JOB_ATTEMPTS)
            )
        if self.REVIEW_JOB_RETRY_DELAY_SECONDS < 0:
            raise ValueError(tr('api.auto.config.reviewJobRetryDelaySecondsCannotBeLess'))
        if (
            self.REVIEW_JOB_RETRY_DELAY_SECONDS
            > MAX_REVIEW_JOB_RETRY_DELAY_SECONDS
        ):
            raise ValueError(
                tr('api.auto.config.reviewJobRetryDelaySecondsCannotExceedValue', value1=MAX_REVIEW_JOB_RETRY_DELAY_SECONDS)
            )
        if self.REVIEW_WORKFLOW_DISCOVERY_MAX_ATTEMPTS < 1:
            raise ValueError(tr('api.auto.config.reviewWorkflowDiscoveryMaxAttemptsMustBeAt'))
        if self.REVIEW_WORKFLOW_DISCOVERY_MAX_ATTEMPTS > MAX_REVIEW_JOB_ATTEMPTS:
            raise ValueError(
                tr('api.auto.config.reviewWorkflowDiscoveryMaxAttemptsCannotExceedValue', value1=MAX_REVIEW_JOB_ATTEMPTS)
            )
        if self.REVIEW_WORKFLOW_DISCOVERY_RETRY_DELAY_SECONDS < 0:
            raise ValueError(
                tr('api.auto.config.reviewWorkflowDiscoveryRetryDelaySecondsCannotBe')
            )
        if (
            self.REVIEW_WORKFLOW_DISCOVERY_RETRY_DELAY_SECONDS
            > MAX_REVIEW_JOB_RETRY_DELAY_SECONDS
        ):
            raise ValueError(
                tr('api.auto.config.reviewWorkflowDiscoveryRetryDelaySecondsCannotExceed', value1=MAX_REVIEW_JOB_RETRY_DELAY_SECONDS)
            )
        if self.REVIEW_JOB_RETENTION_DAYS < 1:
            raise ValueError(tr('api.auto.config.reviewJobRetentionDaysMustBeAtLeast'))
        if self.REVIEW_EVIDENCE_RETENTION_DAYS < 1:
            raise ValueError(tr('api.auto.config.reviewEvidenceRetentionDaysMustBeAtLeast'))

        if self.ENVIRONMENT != "development":
            auth_domain_market_token = self.AUTH_DOMAIN_MARKET_TOKEN.strip()
            if (
                not auth_domain_market_token
                or auth_domain_market_token.startswith("local-dev-")
                or auth_domain_market_token.startswith("replace-with-")
            ):
                raise ValueError(tr('api.auto.config.theProductionEnvironmentMustBeConfiguredWithIndependent'))

            if self.community_profile_enabled:
                if community_token.startswith(("local-dev-", "replace-with-")):
                    raise ValueError(
                        tr('api.auto.config.theProductionEnvironmentMustBeConfiguredWithAn')
                    )
                if community_url in {
                    "http://127.0.0.1:8000",
                    "http://localhost:8000",
                }:
                    raise ValueError(tr('api.auto.config.theProductionEnvironmentMustBeConfiguredWithCommunity'))

            protected_values = [
                self.SECRET_KEY,
                self.ACCOUNT_SUMMARY_INTERNAL_TOKEN,
                self.AUTHORIZATION_INTERNAL_TOKEN,
                auth_domain_market_token,
            ]
            if self.community_profile_enabled:
                protected_values.append(community_token)
            if len(set(protected_values)) != len(protected_values):
                raise ValueError(tr('api.auto.config.credentialsMustBeUniqueWithinTheProductionEnvironment'))
            if self.PERSONALIZATION_TIMEOUT_SECONDS <= 0:
                raise ValueError(tr('api.auto.config.personalizationTimeoutSecondsMustBeGreaterThan0'))

    @property
    def debug_auth_enabled(self) -> bool:
        return self.ENVIRONMENT == "development" and self.DEBUG_AUTH_ENABLED

    @property
    def community_profile_enabled(self) -> bool:
        return bool(
            self.COMMUNITY_SERVICE_URL.strip()
            and self.PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN.strip()
        )


settings = Settings()
