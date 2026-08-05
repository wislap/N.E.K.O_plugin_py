from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings
from app.middleware.request_id import REQUEST_ID_HEADER


def configure_cors(application: FastAPI, configured: Settings) -> None:
    """Apply the credentialed CORS policy from validated settings."""
    application.add_middleware(
        CORSMiddleware,
        allow_origins=configured.ALLOWED_HOSTS,
        allow_origin_regex=configured.DESKTOP_LOOPBACK_ORIGIN_REGEX,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER],
    )
