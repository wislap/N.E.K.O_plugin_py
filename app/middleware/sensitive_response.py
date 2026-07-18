"""Cache policy for responses containing current-user identity data."""

from starlette.requests import Request
from starlette.responses import Response


async def sensitive_response_middleware(request: Request, call_next) -> Response:
    response = await call_next(request)
    if request.url.path == "/api/v1/auth/me":
        response.headers["Cache-Control"] = "no-store"
    return response
