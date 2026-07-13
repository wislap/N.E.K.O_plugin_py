from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager

from app.core.config import settings
from app.core.database import engine, AsyncSessionLocal, ensure_development_schema
from app.errors.version_errors import VersionDomainError, ERROR_CODE_TO_HTTP
from app.routers import (
    auth,
    categories,
    internal_account_summary,
    me_installs,
    notifications,
    plugins,
    reviews,
    signatures,
    submissions,
    users,
    versions,
    zones,
)
from app.routers.admin import categories as admin_categories
from app.routers.admin import dashboard as admin_dashboard
from app.routers.admin import logs as admin_logs
from app.routers.admin import permissions as admin_permissions
from app.routers.admin import plugins as admin_plugins
from app.routers.admin import review as admin_review
from app.routers.admin import settings as admin_settings
from app.routers.admin import signatures as admin_signatures
from app.routers.admin import users as admin_users
from app.routers.admin import zones as admin_zones
from app.middleware.request_id import REQUEST_ID_HEADER, request_id_middleware
from app.services.bootstrap_service import BootstrapService
from app.services.permission_service import PermissionService


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 开发环境可自动补表；生产环境应通过 Alembic 管理数据库结构。
    if settings.ENVIRONMENT == "development" and settings.DEV_AUTO_CREATE_TABLES:
        await ensure_development_schema()

    async with AsyncSessionLocal() as db:
        await BootstrapService.ensure_initial_admin(db)
        await PermissionService().init_system_permissions(db)
    
    yield
    
    # 关闭时清理资源
    await engine.dispose()


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="N.E.K.O 插件市场后端 API",
    lifespan=lifespan
)

app.middleware("http")(request_id_middleware)


@app.exception_handler(VersionDomainError)
async def _version_domain_exception_handler(request, exc: VersionDomainError):
    """统一处理版本管理子系统抛出的领域错误。

    `ReleaseFetchError` 继承 `VersionDomainError`，由同一个 handler 兜住。
    未在 `ERROR_CODE_TO_HTTP` 注册的 code 视为内部错误，回落到 500。
    """
    http_status = ERROR_CODE_TO_HTTP.get(exc.code, 500)
    return JSONResponse(
        status_code=http_status,
        content={"detail": exc.message, "code": exc.code},
    )


# 配置 CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_HOSTS,
    allow_origin_regex=settings.DESKTOP_LOOPBACK_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[REQUEST_ID_HEADER],
)

# 注册路由
app.include_router(auth.router, prefix="/api/v1", tags=["auth"])
app.include_router(plugins.router, prefix="/api/v1", tags=["plugins"])
app.include_router(categories.router, prefix="/api/v1", tags=["categories"])
app.include_router(zones.router, prefix="/api/v1", tags=["zones"])
app.include_router(users.router, prefix="/api/v1", tags=["users"])
app.include_router(reviews.router, prefix="/api/v1", tags=["reviews"])
app.include_router(versions.router, prefix="/api/v1", tags=["versions"])
app.include_router(signatures.router, prefix="/api/v1/signatures", tags=["signatures"])
app.include_router(notifications.router, prefix="/api/v1/notifications", tags=["notifications"])
app.include_router(submissions.router, prefix="/api/v1", tags=["review-submissions"])
app.include_router(me_installs.router, prefix="/api/v1", tags=["me-installs"])
app.include_router(internal_account_summary.router, prefix="/api/v1", tags=["internal-account-summary"])
app.include_router(admin_dashboard.router, prefix="/api/v1/admin", tags=["admin-dashboard"])
app.include_router(admin_review.router, prefix="/api/v1/admin", tags=["admin-review"])
app.include_router(admin_users.router, prefix="/api/v1/admin", tags=["admin-users"])
app.include_router(admin_plugins.router, prefix="/api/v1/admin", tags=["admin-plugins"])
app.include_router(admin_permissions.router, prefix="/api/v1/admin", tags=["admin-permissions"])
app.include_router(admin_categories.router, prefix="/api/v1/admin", tags=["admin-categories"])
app.include_router(admin_zones.router, prefix="/api/v1/admin", tags=["admin-zones"])
app.include_router(admin_signatures.router, prefix="/api/v1/admin", tags=["admin-signatures"])
app.include_router(admin_settings.router, prefix="/api/v1/admin", tags=["admin-settings"])
app.include_router(admin_logs.router, prefix="/api/v1/admin", tags=["admin-logs"])


@app.get("/")
async def root():
    return {
        "message": "Welcome to N.E.KO Plugin Market API",
        "version": settings.VERSION,
        "docs": "/docs"
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy"}
