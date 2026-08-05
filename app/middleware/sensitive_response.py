"""Cache policy for responses containing private user or operator data."""

from starlette.requests import Request
from starlette.responses import Response


async def sensitive_response_middleware(request: Request, call_next) -> Response:
    response = await call_next(request)
    has_credentials = bool(
        request.headers.get("authorization") or request.headers.get("cookie")
    )
    is_private_response = (
        has_credentials
        or response.status_code in {401, 403}
        or request.url.path.startswith("/api/v1/internal/")
    )
    if is_private_response:
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response
