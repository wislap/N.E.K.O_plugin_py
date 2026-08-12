from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.i18n import negotiate_locale, reset_locale, set_locale


class LocaleMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        locale = negotiate_locale(request.headers.get("accept-language"))
        token = set_locale(locale)
        try:
            response = await call_next(request)
            response.headers["Content-Language"] = locale
            return response
        finally:
            reset_locale(token)
