from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List, Optional
import secrets


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ENVIRONMENT: str = "production"
    PROJECT_NAME: str = "N.E.K.O Plugin Market"
    VERSION: str = "1.0.0"
    
    # 数据库配置
    DATABASE_URL: str = "sqlite+aiosqlite:///./plugin_market.db"
    DEV_AUTO_CREATE_TABLES: bool = True
    
    # CORS 配置
    ALLOWED_HOSTS: List[str] = ["*"]
    DESKTOP_LOOPBACK_ORIGIN_REGEX: str = r"^http://(localhost|127\.0\.0\.1)(:\d+)?$"
    
    # 安全配置 - 生产环境必须从环境变量读取
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    AUTH_LOGIN_MAX_FAILURES: int = 5
    AUTH_LOGIN_LOCKOUT_MINUTES: int = 15
    FRONTEND_BASE_URL: str = "http://127.0.0.1:5173"
    EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES: int = 30
    EMAIL_VERIFICATION_RESEND_COOLDOWN_SECONDS: int = 60
    EMAIL_DELIVERY_MODE: str = "disabled"  # disabled | log | smtp

    # Debug auth. Development only; keep disabled in production.
    DEBUG_AUTH_ENABLED: bool = False
    DEBUG_AUTH_USERNAME: str = "debug_user"
    DEBUG_AUTH_EMAIL: str = "debug@example.com"
    DEBUG_AUTH_IS_ADMIN: bool = False

    # Initial administrator bootstrap. Used only when no admin user exists.
    # 分页配置
    DEFAULT_PAGE_SIZE: int = 20
    MAX_PAGE_SIZE: int = 100
    
    # 签名配置 - 统一私钥（从环境变量或配置文件读取）
    # 如果设置了 SIGNING_PRIVATE_KEY，则使用统一的私钥
    # 否则使用数据库存储的密钥对
    SIGNING_PRIVATE_KEY: Optional[str] = None  # EC 私钥 PEM 格式
    SIGNING_PUBLIC_KEY: Optional[str] = None   # EC 公钥 PEM 格式（可选，可以从私钥推导）
    
    # GitHub 配置
    GITHUB_TOKEN: Optional[str] = None
    
    # AI 审核配置
    AI_API_KEY: Optional[str] = None
    AI_API_BASE: str = "https://api.openai.com/v1"
    AI_MODEL: str = "gpt-4"
    
    # JWT 密钥轮换配置
    JWT_KEY_ROTATION_DAYS: int = 30  # 密钥轮换周期（天）
    JWT_KEY_KEEP_COUNT: int = 3  # 保留的密钥数量
    
    # AI 沙箱配置
    AI_SANDBOX_TIMEOUT: int = 300  # 沙箱执行超时（秒）
    AI_MAX_CONCURRENT: int = 3  # 最大并发任务数
    AI_MAX_CALLS_PER_DAY: int = 1000  # 每日最大调用次数
    
    # 日志保留配置
    REVIEW_LOG_RETENTION_DAYS: int = 90  # 审核日志保留天数
    SANDBOX_LOG_RETENTION_DAYS: int = 30  # 沙箱日志保留天数
    PERMISSION_AUDIT_RETENTION_DAYS: int = 180  # 权限审计日志保留天数
    LOG_CLEANUP_INTERVAL_HOURS: int = 24  # 自动清理间隔（小时）
    
    # SMTP 邮件配置
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_SSL: bool = False
    SMTP_TLS: bool = True
    SMTP_FROM: Optional[str] = None  # 发件人地址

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
    COMMUNITY_SERVICE_URL: str = "http://127.0.0.1:8000"
    PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN: str = "local-dev-profile-directory-market-token"
    PERSONALIZATION_TIMEOUT_SECONDS: float = 3.0
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # 如果没有设置 SECRET_KEY，生成一个随机密钥（仅用于开发环境）
        if not self.SECRET_KEY:
            import os
            # 检查是否在开发环境
            if self.ENVIRONMENT == "development":
                self.SECRET_KEY = secrets.token_urlsafe(32)
            else:
                raise ValueError(
                    "生产环境必须设置 SECRET_KEY 环境变量！"
                    "请运行: export SECRET_KEY=$(openssl rand -hex 32)"
                )
        if (
            self.ENVIRONMENT != "development"
            and self.ACCOUNT_SUMMARY_INTERNAL_TOKEN == "local-dev-account-summary-token"
        ):
            raise ValueError("生产环境必须设置 ACCOUNT_SUMMARY_INTERNAL_TOKEN 环境变量！")
        if (
            self.ENVIRONMENT != "development"
            and (
                not self.AUTH_DOMAIN_SERVICE_URL.strip()
                or not self.AUTHORIZATION_INTERNAL_TOKEN.strip()
                or self.AUTHORIZATION_INTERNAL_TOKEN == "local-dev-authorization-token"
            )
        ):
            raise ValueError("生产环境必须配置 Auth 权限服务地址和独立内部凭据！")
        if self.ENVIRONMENT != "development":
            personalization_values = {
                "AUTH_DOMAIN_MARKET_TOKEN": self.AUTH_DOMAIN_MARKET_TOKEN,
                "PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN": (
                    self.PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN
                ),
            }
            for name, value in personalization_values.items():
                if (
                    not value.strip()
                    or value.startswith("local-dev-")
                    or value.startswith("replace-with-")
                ):
                    raise ValueError(f"生产环境必须配置独立的 {name}！")
            if self.COMMUNITY_SERVICE_URL.strip() in {
                "",
                "http://127.0.0.1:8000",
                "http://localhost:8000",
            }:
                raise ValueError("生产环境必须配置 COMMUNITY_SERVICE_URL！")
            protected_values = {
                self.SECRET_KEY,
                self.ACCOUNT_SUMMARY_INTERNAL_TOKEN,
                self.AUTHORIZATION_INTERNAL_TOKEN,
                *personalization_values.values(),
            }
            if len(protected_values) != 5:
                raise ValueError("生产环境内部凭据必须互不相同！")
            if self.PERSONALIZATION_TIMEOUT_SECONDS <= 0:
                raise ValueError("PERSONALIZATION_TIMEOUT_SECONDS 必须大于 0！")

    @property
    def debug_auth_enabled(self) -> bool:
        return self.ENVIRONMENT == "development" and self.DEBUG_AUTH_ENABLED


settings = Settings()
