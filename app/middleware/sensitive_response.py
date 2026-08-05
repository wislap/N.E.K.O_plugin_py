"""Cache policy for responses containing private user or operator data."""

from starlette.requests import Request
from starlette.responses import Response


PRIVATE_API_PATHS = {
    "/api/v1/plugins/mine",
}
PRIVATE_API_PREFIXES = (
    "/api/v1/admin",
    "/api/v1/auth/",
    "/api/v1/internal/",
    "/api/v1/me/",
    "/api/v1/notifications",
    "/api/v1/review/submissions",
    "/api/v1/users/",
)


async def sensitive_response_middleware(request: Request, call_next) -> Response:
    response = await call_next(request)
    path = request.url.path
    if path in PRIVATE_API_PATHS or path.startswith(PRIVATE_API_PREFIXES):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response
